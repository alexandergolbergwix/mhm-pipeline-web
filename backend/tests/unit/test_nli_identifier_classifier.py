"""Rule W-404: an NLI catalogue record (99…) never reaches an authority property."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.pipeline.authority import DesktopMatcher
from app.pipeline.authority_hardening import _viaf_id_from
from app.pipeline.wikidata_person_authority_proof import (
    _REJECTED_MAZAL_MATCHES,
    PersonProof,
    PersonProofs,
    _names,
    strip_unproved_person_ids,
)
from converter.authority.evidence import (
    authority_value_fits,
    identify_nli_identifier,
    is_nli_catalogue_record,
    is_nli_j9u_id,
    normalize_viaf_id,
)
from converter.rdf.graph_builder import GraphBuilder
from converter.wikidata.item_models import WikidataItem, WikidataStatement
from converter.wikidata.item_validator import validate_item
from converter.wikidata.property_mapping import hmo_wikibase_item_url

RECORD = "990000776020205171"
J9U = "987007257211705171"
NAME = "אמטו, אהרן"


@pytest.mark.parametrize(
    ("value", "kind"),
    [
        (RECORD, "catalogue_record"),
        ("990038384110205171", "catalogue_record"),
        (J9U, "authority_j9u"),
        ("12345678", "unknown"),
        ("", "unknown"),
        (None, "unknown"),
        ("99123", "unknown"),
    ],
)
def test_the_classifier_separates_record_numbers_from_authority_ids(value, kind) -> None:
    assert identify_nli_identifier(value) == kind
    assert is_nli_catalogue_record(value) == (kind == "catalogue_record")
    assert is_nli_j9u_id(value) == (kind == "authority_j9u")


@pytest.mark.parametrize(
    ("pid", "value", "fits"),
    [
        ("P8189", J9U, True),
        ("P8189", RECORD, False),
        ("P8189", "12345678", False),
        ("P214", RECORD, False),
        ("P214", J9U, False),
        ("P214", "12345678", True),
        ("P244", RECORD, False),
        ("P3959", RECORD, True),
    ],
)
def test_authority_properties_take_only_the_right_kind(pid, value, fits) -> None:
    assert authority_value_fits(pid, value) is fits


def test_a_record_number_never_becomes_a_viaf_id() -> None:
    builder = SimpleNamespace(_is_http_uri=GraphBuilder._is_http_uri)
    for raw in (RECORD, f"https://viaf.org/viaf/{RECORD}", f"(VIAF) {RECORD}"):
        result = GraphBuilder._extract_authority_identifiers(builder, [raw])
        assert "viaf_id" not in result
        assert not any("viaf.org" in uri for uri in result["same_as_uris"])
    assert normalize_viaf_id(RECORD) is None
    assert DesktopMatcher._viaf_id_from_uri(RECORD) == ""
    assert DesktopMatcher._viaf_id_from_uri(f"https://viaf.org/viaf/{RECORD}") == ""
    assert _viaf_id_from({"viaf_id": RECORD}) == ""
    assert _viaf_id_from({"viaf_id": "12345678"}) == "12345678"


def _person(*statements: WikidataStatement, hmo: str = "") -> WikidataItem:
    rows = [WikidataStatement("P31", "Q5", "item"), *statements]
    if hmo:
        rows.append(WikidataStatement("P2888", hmo_wikibase_item_url(hmo), "url"))
    return WikidataItem(
        local_id="person:test", entity_type="person", labels={"he": "אהרן אמטו"},
        descriptions={"en": "former owner of a Hebrew manuscript"}, statements=rows, records=[RECORD],
    )


def test_the_validator_rejects_nli_numbers_in_authority_properties() -> None:
    codes = {issue.code for issue in validate_item(_person(WikidataStatement("P8189", RECORD, "external-id")))}
    assert "P8189_BAD_PREFIX" in codes
    codes = {issue.code for issue in validate_item(_person(WikidataStatement("P214", J9U, "external-id")))}
    assert "NLI_NUMBER_IN_AUTHORITY" in codes


def _proofs(*identifiers: tuple[str, str]) -> PersonProofs:
    proof = PersonProof(names=frozenset(_names(NAME)), property_id="P3342", role_qid=None,
                        identifiers=frozenset(identifiers))
    return PersonProofs(by_control={RECORD: [proof]})


def test_the_proof_gate_drops_a_record_number_even_with_a_proof() -> None:
    item = _person(WikidataStatement("P8189", RECORD, "external-id"),
                   WikidataStatement("P214", RECORD, "external-id"))

    saved = strip_unproved_person_ids([item], _proofs(("P8189", RECORD), ("P214", RECORD)))

    assert not any(st.property_id in {"P8189", "P214"} for st in item.statements)
    assert saved == []


def test_an_unproved_j9u_id_never_reaches_p8189() -> None:
    item = _person(WikidataStatement("P8189", J9U, "external-id"))

    strip_unproved_person_ids([item], PersonProofs())

    assert not any(st.property_id == "P8189" for st in item.statements)


@pytest.mark.parametrize(("wikidata_qid", "hmo", "aid"), _REJECTED_MAZAL_MATCHES)
def test_the_known_wrong_pairs_stay_blocked(wikidata_qid, hmo, aid) -> None:
    item = _person(WikidataStatement("P8189", aid, "external-id"), hmo=hmo)

    strip_unproved_person_ids([item], _proofs(("P8189", aid)))

    assert not any(st.property_id == "P8189" for st in item.statements)
