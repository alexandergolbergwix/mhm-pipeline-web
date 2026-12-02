"""Rule W-405: a new person needs notability evidence before CREATE."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.pipeline import wikidata_person_notability as gate
from app.pipeline.wikidata_creation_safety import creation_errors
from app.pipeline.wikidata_person_notability import (
    MENTION_ONLY,
    SCHOLARLY_ENTRY_NEEDED,
    ManuscriptLink,
    _parse_source,
    manuscript_links_for,
    person_notability,
    reviewed_person_sources,
)
from converter.wikidata.item_models import WikidataItem, WikidataStatement
from converter.wikidata.property_mapping import hmo_wikibase_item_url
from converter.wikidata.uploader import WikidataUploader

RECORD = "990000776020205171"
OTHER_RECORD = "990001219490205171"
J9U = "987007000000005171"


def _person(*statements: WikidataStatement, records=(RECORD,), label="אהרן אמטו") -> WikidataItem:
    return WikidataItem(
        local_id="person:p", entity_type="person", labels={"he": label} if label else {},
        descriptions={"en": "former owner of a Hebrew manuscript"},
        statements=[WikidataStatement("P31", "Q5", "item"), *statements], records=list(records),
    )


def _source(**changes) -> dict:
    row = {
        "name": "אהרן אמטו", "control_numbers": [RECORD], "kind": "biography",
        "url": "https://example.org/biography", "title": "A biography", "reviewed_by": "curator",
        "names_person": True,
    }
    row.update(changes)
    return row


def test_a_proved_nli_authority_gives_create() -> None:
    decision = person_notability(_person(WikidataStatement("P8189", J9U, "external-id")))

    assert decision.result == "CREATE"
    assert decision.reason.startswith("(a)")


def test_a_record_number_in_p8189_is_not_authority_evidence() -> None:
    decision = person_notability(_person(WikidataStatement("P8189", RECORD, "external-id")), manuscript_links=())

    assert decision.result == "HOLD_FOR_REVIEW"


def test_a_rejected_pair_is_not_authority_evidence() -> None:
    item = _person(
        WikidataStatement("P8189", "987007257211705171", "external-id"),
        WikidataStatement("P2888", hmo_wikibase_item_url("Q1187"), "url"),
    )

    assert person_notability(item, manuscript_links=()).result == "HOLD_FOR_REVIEW"


def test_another_authority_database_gives_create() -> None:
    decision = person_notability(_person(WikidataStatement("P214", "12345678", "external-id")))

    assert decision.result == "CREATE"
    assert decision.reason.startswith("(b)")


def test_a_manuscript_mention_only_is_held_with_the_reason() -> None:
    link = ManuscriptLink("manuscript:m", "Q141175796", "P3342")

    decision = person_notability(_person(), manuscript_links=[link], sources=())

    assert decision.result == "HOLD_FOR_REVIEW"
    assert decision.reason == MENTION_ONLY
    assert "a second distinct NLI record" in decision.missing
    assert "NOTABILITY_HOLD_FOR_REVIEW: manuscript mention only" in decision.render()


def test_a_reviewed_independent_source_gives_create() -> None:
    source = _parse_source(_source())

    decision = person_notability(_person(), manuscript_links=(), sources=[source])

    assert decision.result == "CREATE"
    assert "https://example.org/biography" in decision.evidence


def test_a_reviewed_source_must_bind_the_exact_record() -> None:
    source = _parse_source(_source(control_numbers=[OTHER_RECORD]))

    assert person_notability(_person(), manuscript_links=(), sources=[source]).result == "HOLD_FOR_REVIEW"


@pytest.mark.parametrize(
    "changes",
    [{"kind": "catalogue"}, {"url": "http://example.org"}, {"names_person": False},
     {"reviewed_by": ""}, {"control_numbers": []}],
)
def test_an_incomplete_reviewed_source_is_refused(changes) -> None:
    with pytest.raises(ValueError):
        _parse_source(_source(**changes))


def test_the_reviewed_source_file_loads() -> None:
    reviewed_person_sources.cache_clear()
    assert isinstance(reviewed_person_sources(), tuple)


def test_two_records_and_a_manuscript_on_wikidata_stay_held_without_a_scholarly_entry() -> None:
    item = _person(records=(RECORD, OTHER_RECORD))

    on_wikidata = person_notability(item, manuscript_links=[ManuscriptLink("m", "Q141175796", "P3342")], sources=())
    not_on_wikidata = person_notability(item, manuscript_links=[ManuscriptLink("m", None, "P3342")], sources=())
    no_context = person_notability(item, manuscript_links=None, sources=())

    assert on_wikidata.result == "HOLD_FOR_REVIEW"
    assert on_wikidata.reason == SCHOLARLY_ENTRY_NEEDED
    assert "manuscript on Wikidata: Q141175796" in on_wikidata.evidence
    with_source = person_notability(item, manuscript_links=[], sources=[_parse_source(_source())])
    assert with_source.result == "CREATE"
    assert not_on_wikidata.result == "HOLD_FOR_REVIEW"
    assert "a linking manuscript that is on Wikidata" in not_on_wikidata.missing
    assert no_context.result == "HOLD_FOR_REVIEW"
    assert "corpus context for the manuscript link" in no_context.missing


def test_no_name_or_no_evidence_gives_skip() -> None:
    assert person_notability(_person(label="")).result == "SKIP"
    assert person_notability(_person(records=())).result == "SKIP"


def test_manuscript_links_follow_local_role_statements() -> None:
    manuscript = WikidataItem(
        local_id="manuscript:m", entity_type="manuscript", existing_qid="Q141175796",
        statements=[
            WikidataStatement("P3342", "__LOCAL:person:p", "item"),
            WikidataStatement("P195", "__LOCAL:person:p", "item"),
            WikidataStatement("P11603", "__LOCAL:person:p", "item", rank="deprecated"),
        ],
    )

    links = manuscript_links_for([manuscript, _person()])

    assert links == {"person:p": (ManuscriptLink("manuscript:m", "Q141175796", "P3342"),)}


def test_create_errors_report_the_hold() -> None:
    errors = creation_errors(_person())

    assert any(error.startswith("NOTABILITY_HOLD_FOR_REVIEW: manuscript mention only") for error in errors)


def test_the_test_wiki_upload_blocks_a_held_person_with_a_receipt(monkeypatch) -> None:
    uploader = WikidataUploader(token="", is_test=True)
    monkeypatch.setattr(uploader, "_init_wbi", lambda: SimpleNamespace())
    monkeypatch.setattr(gate, "reviewed_person_sources", lambda: ())

    item = _person()
    item.statements = []  # An item value needs a test-wiki namespace; this test checks only the gate.

    result = uploader.upload_item(item)

    assert result.status == "blocked"
    assert "NOTABILITY_HOLD_FOR_REVIEW: manuscript mention only" in result.message
