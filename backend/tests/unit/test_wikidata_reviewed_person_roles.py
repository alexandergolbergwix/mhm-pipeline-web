from copy import deepcopy

import pytest

from app.pipeline import marc_occurrences as marc
from app.pipeline import wikidata_reviewed_person_roles as reviewed
from app.pipeline.marc_ingest import prepare_record_for_pipeline
from app.pipeline.wikidata_gila_people import people_role_cases
from app.pipeline.wikidata_gila_people_batch import repair_claim_builder
from app.pipeline.wikidata_studio import build_items_for_run
from converter.wikidata.item_builder import WikidataItemBuilder
from converter.wikidata.item_models import WikidataItem, WikidataStatement
from converter.wikidata.property_mapping import Q_FORMER_OWNER_ROLE

CONTROL = "990000000010205171"
NAME = "יוסף בן שמואל"
PERSON = "Q98765"
REFERENCE = "https://example.org/ownership/383r"


def _field(tag, indicators, *subfields):
    return {
        "tag": tag,
        "indicators": list(indicators),
        "subfields": [{"code": key, "value": val} for key, val in subfields],
    }


def _item(*claims, control=CONTROL):
    return WikidataItem(
        local_id="ms",
        entity_type="manuscript",
        labels={"en": "Test manuscript"},
        statements=[WikidataStatement("P3959", control, "external-id"), *claims],
    )


@pytest.fixture
def owner_review(monkeypatch):
    record = {
        "_control_number": CONTROL,
        "title": "ספר בדיקה",
        "marc_occurrences": [
            _field("700", "1 ", ("a", NAME), ("e", "בעלים קודמים")),
            _field("561", "1 ", ("a", "ספר זה קניין כספי יוסף בן שמואל")),
        ],
    }
    legacy = {
        "_control_number": CONTROL,
        "title": "ספר בדיקה",
        "contributors": [{"name": NAME, "role": "former owner", "field": "700"}],
        "561$a": "ספר זה קניין כספי יוסף בן שמואל",
    }
    source, note = marc.occurrences(record)
    proof = reviewed.ReviewedPersonRole(
        "700:1",
        NAME,
        reviewed._field_digest(source),
        "561:1",
        reviewed._field_digest(note),
        "P3342",
        PERSON,
        legacy_digest=reviewed.legacy_source_digest(prepare_record_for_pipeline(legacy)),
        role_qid=Q_FORMER_OWNER_ROLE,
        urls=(REFERENCE,),
        folio="383r",
    )
    monkeypatch.setitem(reviewed._REVIEWED, CONTROL, (proof,))
    return record, legacy, proof


def test_role_rejects_source_drift_and_cross_record_items(owner_review):
    record, legacy, proof = owner_review
    assert reviewed.reviewed_roles(CONTROL, record) == (proof,)
    assert reviewed.reviewed_roles(CONTROL, prepare_record_for_pipeline(legacy)) == (proof,)

    revised = deepcopy(record)
    revised["marc_occurrences"][1]["subfields"][0]["value"] = "שם אחר"
    assert not reviewed.reviewed_roles(CONTROL, revised)
    legacy["561$a"] = "שם אחר"
    assert not reviewed.reviewed_roles(CONTROL, prepare_record_for_pipeline(legacy))

    other = _item(control="990000000020205171")
    ambiguous = _item(WikidataStatement("P3959", "990000000020205171", "external-id"))
    reviewed.apply_reviewed_person_roles([other, ambiguous], {CONTROL: record})
    assert all(st.property_id == "P3959" for item in (other, ambiguous) for st in item.statements)


@pytest.mark.asyncio
async def test_studio_build_projects_reviewed_owner_from_legacy_source(owner_review):
    _, legacy, proof = owner_review
    result = await build_items_for_run(
        marc_records=[legacy], approved_matches=[], return_native=True
    )
    (manuscript,) = [item for item in result["native_items"] if item.entity_type == "manuscript"]
    owners = [statement for statement in manuscript.statements if statement.property_id == "P3342"]
    assert owners == [proof.statement(CONTROL)]


def test_canonical_build_projects_the_same_reviewed_role(owner_review):
    from app.pipeline.hmo_canonical import normalize_live_entity
    from app.pipeline.hmo_canonical_wikidata import (
        build_canonical_studio_result,
        canonical_studio_context,
    )

    record, _, proof = owner_review
    manuscript = normalize_live_entity(
        {
            "local_id": f"QDraft_MS_{CONTROL}",
            "source_uri": f"https://w3id.org/mhm/ontology#MS_{CONTROL}",
            "wikibase_id": "Q9001",
            "entity_type": "F4_Manifestation_Singleton",
            "labels": {"he": "ספר בדיקה"},
            "control_numbers": [CONTROL],
        }
    )
    result = build_canonical_studio_result(
        [manuscript],
        context=canonical_studio_context(marc_records=[record]),
        reconcile=False,
        return_native=True,
    )
    (item,) = result["native_items"]
    owners = [statement for statement in item.statements if statement.property_id == "P3342"]
    assert owners == [proof.statement(CONTROL)]


def test_rebuild_merges_reviewed_references_without_duplicate_role(owner_review):
    record, _, proof = owner_review
    old_claim = proof.statement(CONTROL)
    old_claim.references = []
    old_claim.reference_blocks = []
    item = _item(old_claim)
    reviewed.apply_reviewed_person_roles([item], {CONTROL: record})
    reviewed.apply_reviewed_person_roles([item], {CONTROL: record})
    owners = [statement for statement in item.statements if statement.property_id == "P3342"]
    assert owners == [proof.statement(CONTROL)]


def test_reviewed_scribe_replaces_only_the_misattributed_scribe(monkeypatch):
    record = {
        "_control_number": CONTROL,
        "marc_occurrences": [
            _field("700", "1 ", ("a", NAME), ("e", "(מעתיק)")),
            _field("957", "  ", ("a", "אני הסופר יוסף בן שמואל")),
        ],
    }
    source, note = marc.occurrences(record)
    proof = reviewed.ReviewedPersonRole(
        "700:1",
        NAME,
        reviewed._field_digest(source),
        "957:1",
        reviewed._field_digest(note),
        "P11603",
        None,
        replaces_scribe="האיש שהוזכר",
    )
    monkeypatch.setitem(reviewed._REVIEWED, CONTROL, (proof,))

    def scribe(name):
        return WikidataStatement(
            "P11603",
            None,
            "somevalue",
            qualifiers=[{"property": "P1932", "value": name, "type": "string"}],
        )

    separate = scribe("מעתיק שני")
    item = _item(separate, scribe(proof.replaces_scribe))
    reviewed.apply_reviewed_person_roles([item], {CONTROL: record})
    assert item.statements[1:] == [separate, proof.statement(CONTROL)]


def test_live_audit_accepts_exact_reviewed_role_and_its_source(owner_review):
    record, _, proof = owner_review
    build = repair_claim_builder()
    control = build(WikidataStatement("P3959", CONTROL, "external-id"))
    role = build(proof.statement(CONTROL))
    target = {"id": "Q123", "lastrevid": 5, "claims": {"P3959": [control], "P3342": [role]}}
    role["id"] = "Q123$owner"
    entity = {"id": PERSON, "claims": {"P31": [build(WikidataStatement("P31", "Q5", "item"))]}}
    (case,) = people_role_cases(record, target, {PERSON: entity})
    assert case["verified"]
    without_scan = deepcopy(target)
    del without_scan["claims"]["P3342"][0]["references"][0]["snaks"]["P854"]
    (case,) = people_role_cases(record, without_scan, {PERSON: entity})
    assert not case["verified"]


def test_source_of_an_excerpt_does_not_become_a_letter_sender():
    record = {
        "_control_number": CONTROL,
        "title": "סידור",
        "contributors": [{"name": NAME, "role": "copied from", "field": "700"}],
    }
    manuscript = WikidataItemBuilder().build_manuscript_item(record)
    assert all(statement.property_id != "P3342" for statement in manuscript.statements)
    assert any(
        evidence.get("reason") == "person_role_scope_unresolved"
        for evidence in manuscript.work_candidate_evidence
    )
