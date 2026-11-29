"""A completion packet must retain gaps and require current public evidence."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from app.pipeline.wikidata_gila_completion import build_gila_completion_packet
from app.pipeline.wikidata_gila_repairs import entity_digest
from scripts.export_gila_completion import export_packet


def _entity(qid: str = "Q1", revision: int = 2) -> dict[str, object]:
    return {
        "id": qid,
        "lastrevid": revision,
        "labels": {},
        "descriptions": {},
        "aliases": {},
        "sitelinks": {},
        "claims": {
            "P3959": [
                {
                    "rank": "normal",
                    "mainsnak": {"snaktype": "value", "datavalue": {"value": "source-1"}},
                }
            ]
        },
    }


def _fact(**changes: object) -> dict[str, object]:
    return {
        "fact_id": "fact-1",
        "control_number": "source-1",
        "qid": "Q1",
        "property": "P1574",
        "scope": "content_occurrence",
        "expected_value": None,
        "live_status": "missing",
        "live_revision": 2,
        "live_provenance": "no_matching_claim",
        **changes,
    }


def _audit(
    facts: list[dict[str, object]], cases: list[dict[str, object]] | None = None
) -> dict[str, object]:
    return {
        "record_count": 1,
        "records": [{"control_number": "source-1", "qid": "Q1", "cases": cases or []}],
        "fact_comparison": {"facts": facts},
        "historical_repair_proposals": [],
    }


def test_an_unknown_work_needs_identity_review_instead_of_automatic_creation() -> None:
    result = build_gila_completion_packet(_audit([_fact()]), {"Q1": _entity()})
    assert result["cases"][0]["disposition"] == "manual_review"
    assert result["corrected_qids"] == []
    assert result["all_requirements_verified"] is False
    assert result["executable"] is False


def test_a_missing_known_work_remains_a_supported_correction() -> None:
    result = build_gila_completion_packet(_audit([_fact(expected_value="Q123")]), {"Q1": _entity()})
    assert result["cases"][0]["disposition"] == "repair_required"
    assert result["cases"][0]["points"] == [3, 6]


def test_a_present_value_with_the_wrong_source_is_not_verified() -> None:
    result = build_gila_completion_packet(
        _audit([_fact(live_status="present", live_provenance="source_mismatch")]), {"Q1": _entity()}
    )
    assert result["cases"][0]["disposition"] == "repair_required"


def test_a_present_value_with_a_known_conflicting_claim_is_not_verified() -> None:
    audit = _audit([_fact(
        expected_value="Q123", live_status="present", live_provenance="source_bound",
        contradictions=[{
            "statement_id": "Q1$old", "error": "work_link_conflicts_with_reviewed_source",
        }],
    )])

    result = build_gila_completion_packet(audit, {"Q1": _entity()})

    assert result["cases"][0]["disposition"] == "repair_required"
    assert result["cases"][0]["completion_reason"] == "source_claim_contradiction"
    assert result["requirement_coverage"]["verified_claims"] == 0


def test_an_audit_for_an_older_public_revision_requires_another_comparison() -> None:
    result = build_gila_completion_packet(
        _audit([_fact(live_status="present", live_provenance="source_bound")]),
        {"Q1": _entity(revision=3)},
    )
    assert result["cases"][0]["disposition"] == "not_checked"
    assert result["cases"][0]["completion_reason"] == "audit_snapshot_revision_mismatch"


def test_absent_source_data_remains_an_explicit_case_for_its_email_point() -> None:
    audit = _audit(
        [],
        [
            {
                "point": 7,
                "classification": "absent_in_source",
                "field": "300$a",
                "reason": "no_extent",
            }
        ],
    )
    result = build_gila_completion_packet(audit, {"Q1": _entity()})
    assert result["cases"][0]["classification"] == "absent_in_source"
    assert result["cases"][0]["disposition"] == "manual_review"
    assert result["email_points"][6]["status"] == "manual_review"


def test_a_second_public_manuscript_with_the_same_source_id_requires_identity_review() -> None:
    result = build_gila_completion_packet(_audit([]), {"Q1": _entity(), "Q2": _entity("Q2")})
    assert result["duplicate_catalog_identities"] == [
        {"control_number": "source-1", "qids": ["Q1", "Q2"], "disposition": "manual_review"}
    ]
    assert result["email_points"][2]["status"] == "manual_review"


def test_a_redirect_response_does_not_create_a_false_duplicate_manuscript() -> None:
    redirected = {**_entity(), "redirects": {"from": "Q2", "to": "Q1"}}
    result = build_gila_completion_packet(_audit([]), {"Q1": _entity(), "Q2": redirected})
    assert result["duplicate_catalog_identities"] == []


def test_correction_receipts_need_the_exact_current_entity_and_revision() -> None:
    receipts = [
        {"qid": "Q1", "status": "verified", "corrected": True, "after_revision": 2},
        {"qid": "Q2", "status": "verified", "corrected": True, "after_revision": 1},
        {"qid": "Q3", "status": "uncertain", "corrected": False, "after_revision": 2},
    ]
    result = build_gila_completion_packet(
        _audit([]), {"Q1": _entity(), "Q2": _entity("Q2")}, repair_receipts=receipts
    )
    assert result["corrected_qids"] == ["Q1"]
    assert result["requirement_coverage"]["verified_repair_receipts"] == 1
    assert result["requirement_coverage"]["repair_receipts_needing_review"] == 1
    assert result["receipts_requiring_verification"] == [
        {
            "qid": "Q2",
            "receipt_after_revision": 1,
            "live_revision": 2,
            "reason": "receipt_requires_fresh_verification",
        }
    ]


@pytest.mark.parametrize("proof_revision, extra_subfield, expected", [
    (2, False, "verified"), (1, False, "not_checked"), (2, True, "not_checked"),
])
def test_passage_needs_current_proof_for_its_entire_original_field(
    proof_revision, extra_subfield, expected,
) -> None:
    quote = 'קולופון (דף א): "שמואל(?)"'
    subfields = [{"code": "a", "value": quote}]
    if extra_subfield:
        subfields.append({"code": "3", "value": "Scope still under review"})
    occurrence = {"tag": "957", "occurrence": 1, "indicators": [" ", " "], "subfields": subfields}
    audit = _audit([], [{
        "point": 8, "classification": "identity_or_scope_uncertain", "occurrence": "957:1:1",
        "source_value": quote, "property": "P1684", "verified": True,
        "verified_target_qid": "Q1", "verified_target_revision": proof_revision,
        "verified_matches": [{"statement_id": "Q1$quote", "value": "שמואל(?)"}],
    }])
    audit["records"][0]["source_passages"] = [{
        "passage_id": "quote", "source_key": "957:1", "source_field": "957",
        "control_number": "source-1", "source_occurrence": occurrence,
    }]
    public = _entity()
    public["claims"]["P1684"] = [{
        "id": "Q1$quote", "rank": "normal",
        "mainsnak": {"datavalue": {"value": {"text": "שמואל(?)", "language": "he"}}},
        "references": [{"snaks": {"P3959": [public["claims"]["P3959"][0]["mainsnak"]]}}],
    }]

    result = build_gila_completion_packet(audit, {"Q1": public})

    assert result["source_passages"][0]["disposition"] == expected
    assert result["requirement_coverage"]["verified_passages"] == (expected == "verified")
    assert result["requirement_coverage"]["unchecked_passages"] == (expected == "not_checked")
    if proof_revision != 2:
        assert result["cases"][0]["disposition"] == "not_checked"


def test_passage_identity_requires_the_original_control_field_and_an_unambiguous_mapping() -> None:
    audit = _audit([])
    audit["records"][0]["source_passages"] = [{
        "passage_id": "control-number", "source_key": "001:1", "source_field": "001",
        "control_number": "source-1",
        "source_occurrence": {"tag": "001", "occurrence": 1, "data": "source-1", "subfields": []},
    }]
    result = build_gila_completion_packet(audit, {"Q1": _entity()})
    assert result["source_passages"][0]["proof_property"] == "P3959"
    assert result["source_passages"][0]["live_revision"] == 2
    result = build_gila_completion_packet(audit, {"Q1": _entity(), "Q2": _entity("Q2")})
    assert result["source_passages"][0]["status"] == "unchecked_passage"


def test_a_verified_inscription_with_no_exact_source_reference_cannot_close_a_field() -> None:
    audit = _audit([], [{
        "point": 8, "classification": "identity_or_scope_uncertain", "occurrence": "957:1:1",
        "source_value": 'קולופון: "שמואל(?)"', "property": "P1684", "verified": True,
        "verified_target_qid": "Q1", "verified_target_revision": 2,
        "verified_matches": [{"statement_id": "Q1$quote", "value": "שמואל(?)"}],
    }])
    audit["records"][0]["source_passages"] = [{
        "passage_id": "quote", "source_key": "957:1", "source_field": "957",
        "control_number": "source-1", "source_occurrence": {"tag": "957", "occurrence": 1,
            "subfields": [{"code": "a", "value": 'קולופון: "שמואל(?)"'}]},
    }]
    public = _entity()
    public["claims"]["P1684"] = [{
        "id": "Q1$quote", "rank": "normal",
        "mainsnak": {"datavalue": {"value": {"text": "שמואל(?)", "language": "he"}}},
    }]

    result = build_gila_completion_packet(audit, {"Q1": public})

    assert result["source_passages"][0]["status"] == "unchecked_passage"


def test_the_packet_rejects_a_duplicate_source_fact_id() -> None:
    with pytest.raises(ValueError, match="unique ID"):
        build_gila_completion_packet(_audit([_fact(), _fact()]), {"Q1": _entity()})


def test_an_unchecked_manuscript_prevents_a_complete_corpus_read() -> None:
    result = build_gila_completion_packet(_audit([_fact()]), {})
    assert result["all_records_read"] is False
    assert result["checked_manuscripts"][0]["disposition"] == "not_checked"


def test_a_partial_entity_response_cannot_create_a_false_missing_description() -> None:
    partial = _entity()
    partial.pop("descriptions")
    audit = _audit([_fact(property="description:en", expected_value="Manuscript")])
    result = build_gila_completion_packet(audit, {"Q1": partial})
    assert result["all_records_read"] is False
    assert all(row["disposition"] == "not_checked" for row in result["cases"])


def test_a_historical_repair_appears_in_the_correction_inventory() -> None:
    audit = _audit([])
    audit["historical_repair_proposals"] = [
        {
            "qid": "Q1",
            "revision": 2,
            "entity_sha256": entity_digest(_entity()),
        }
    ]
    result = build_gila_completion_packet(audit, {"Q1": _entity()})
    assert result["disposition_counts"] == {"repair_required": 1}
    assert result["cases"][0]["case_id"] == "historical:Q1:0"
    assert result["email_points"][7]["status"] == "repair_required"
    report = build_gila_completion_packet(
        audit, {"Q1": _entity()}, read_only_qids=frozenset({"Q1"}),
    )
    assert report["disposition_counts"] == {"manual_review": 1}
    assert report["cases"][0]["completion_reason"] == "item_has_other_creator"
    assert report["email_points"][7]["status"] == "manual_review"


def test_source_repair_uses_the_creator_of_the_write_target_not_the_manuscript() -> None:
    audit = _audit([], [{
        "point": 8, "classification": "present_not_transferred", "occurrence": "650:1:1",
        "property": "P921", "source_repair": {"qid": "Q2"},
    }])
    result = build_gila_completion_packet(
        audit, {"Q1": _entity()}, read_only_qids=frozenset({"Q2"}),
    )

    case = result["cases"][0]
    assert case["qid"] == "Q1"
    assert case["repair_target_qid"] == "Q2"
    assert case["disposition"] == "manual_review"
    assert case["completion_reason"] == "item_has_other_creator"
    assert result["requirement_coverage"]["pending_repairs"] == 0


def test_a_stale_historical_proposal_cannot_enter_the_ready_correction_inventory() -> None:
    audit = _audit([])
    audit["historical_repair_proposals"] = [
        {
            "qid": "Q1",
            "revision": 2,
            "entity_sha256": entity_digest(_entity()),
        }
    ]
    result = build_gila_completion_packet(audit, {"Q1": _entity(revision=3)})
    assert result["cases"][0]["disposition"] == "not_checked"
    assert result["cases"][0]["completion_reason"] == "historical_snapshot_mismatch"


def test_the_export_keeps_every_case_and_writes_a_manifest(tmp_path: Path) -> None:
    audit = _audit([_fact(), _fact(fact_id="fact-2", expected_value="Q123")])
    before = deepcopy(audit)
    source_path, snapshot_path = tmp_path / "audit.json", tmp_path / "snapshot.json"
    source_path.write_text(json.dumps(audit))
    snapshot_path.write_text(json.dumps({"entities": {"Q1": _entity()}}))
    output = tmp_path / "packet"
    manifest = export_packet(source_path, snapshot_path, [], output)
    assert manifest["disposition_counts"] == {"manual_review": 1, "repair_required": 1}
    assert manifest["corrected_qids"] == []
    assert (output / "manual-review.csv").read_text().count("fact:fact-1") == 1
    assert (output / "supported-corrections.csv").read_text().count("fact:fact-2") == 1
    assert "completion.json" in manifest["outputs"]
    assert audit == before
