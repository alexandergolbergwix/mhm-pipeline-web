import pytest

from app.pipeline.authority_hardening import _viaf_id_from
from converter.authority.evidence import is_nli_j9u_id
from converter.rdf.graph_builder import GraphBuilder
from converter.wikidata.item_models import WikidataStatement
from converter.wikidata.removal_ledger import RemovalLedger, parse_removal_ledger
from converter.wikidata.uploader import ClaimBuildError, WikidataUploader
from tests.unit import test_wikidata_owner_metadata as owner_fixture

# Kept before the autouse fixture replaces the method with an empty ledger.
_REAL_REMOVAL_LEDGER = WikidataUploader._removal_ledger
_CREATOR = "Alexander Goldberg IL"

# The real history of Q141953231 (read 2026-12-02), newest first.
_Q141953231 = [
    {"user": "Geagea", "comment": "/* wbremoveclaims-remove:1| */ [[Property:P8189]]: 987007260765205171"},
    {"user": _CREATOR, "comment": "/* wbeditentity-statements-single-property-update:1||2 */ [[Property:P8189]], MHM"},
    {"user": "אביעדר", "comment": "/* wbsetclaim-create:2||1 */ [[Property:P8189]]: 987015168052505171"},
    {"user": "אביעדר", "comment": "/* wbremoveclaims-remove:1| */ [[Property:P8189]]: 987007260765205171"},
    {"user": _CREATOR, "comment": "/* wbsetclaim-create:1||1 */ [[Property:P8189]]: 987007260765205171, MHM Pipeline"},
]


def test_a_value_another_editor_removed_is_blocked():
    ledger = parse_removal_ledger(_Q141953231, _CREATOR)
    assert ledger.blocks("P8189", "987007260765205171")
    assert not ledger.blocks("P8189", "987015168052505171")
    assert not ledger.blocks("P1559", "987007260765205171")


def test_the_creator_own_removals_are_not_in_the_ledger():
    history = [{"user": _CREATOR, "comment": "/* wbremoveclaims-remove:1| */ [[Property:P214]]: 123"}]
    assert not parse_removal_ledger(history, _CREATOR).blocks("P214", "123")


def test_an_item_value_and_an_editor_summary_are_normalized():
    history = [{"user": "Other", "comment": "/* wbremoveclaims-remove:1| */ [[Property:P106]]: [[Q36180]], wrong job"}]
    assert parse_removal_ledger(history, _CREATOR).blocks("P106", "Q36180")


def test_a_changed_claim_or_several_removals_block_the_property():
    history = [
        {"user": "Other", "comment": "/* wbsetclaimvalue:1| */ [[Property:P569]]: 1500"},
        {"user": "Other", "comment": "/* wbremoveclaims-remove:2| */ [[Property:P214]]: 1, 2"},
    ]
    ledger = parse_removal_ledger(history, _CREATOR)
    assert ledger.blocks("P569", "1600")
    assert ledger.blocks("P214", "3")
    assert not ledger.blocks("P570", "1600")


def test_a_j9u_id_is_never_a_viaf_id():
    assert is_nli_j9u_id("987007257211705171")
    assert not is_nli_j9u_id("97223111")
    assert _viaf_id_from({"viaf_id": "987007257211705171"}) == ""
    assert _viaf_id_from({"payload": {"viaf_uri": "https://viaf.org/viaf/987007257211705171"}}) == ""
    assert _viaf_id_from({"viaf_id": "97223111"}) == "97223111"


def test_the_graph_builder_makes_no_viaf_url_from_a_j9u_id():
    builder = GraphBuilder.__new__(GraphBuilder)
    found = builder._extract_authority_identifiers(["https://viaf.org/viaf/987007257211705171"])
    assert not found.get("viaf_id")
    assert not any("viaf.org" in uri for uri in found["same_as_uris"])


def _uploader_with_ledger(monkeypatch, ledger, live=()):
    uploader, entity, payloads = owner_fixture._setup(monkeypatch, list(live))
    monkeypatch.setattr(uploader, "_removal_ledger", lambda qid: ledger)
    return uploader, payloads


def test_the_uploader_skips_a_removed_claim_and_records_it(monkeypatch):
    ledger = RemovalLedger(removed_values=frozenset({("P973", "https://example.org/removed")}))
    uploader, payloads = _uploader_with_ledger(monkeypatch, ledger)
    item = owner_fixture._item([
        WikidataStatement("P973", "https://example.org/removed", "url"),
        WikidataStatement("P973", "https://example.org/kept", "url"),
    ])
    result = uploader.upload_item(item, owner_only_qid="Q123")
    assert result.status == "updated" and len(payloads) == 1
    written = {claim["mainsnak"]["datavalue"]["value"] for claim in payloads[0][0]["claims"]["P973"]}
    assert written == {"https://example.org/kept"}
    skip = {"qid": "Q123", "local_id": "QDraft_MS_10001", "property": "P973", "value": "https://example.org/removed"}
    assert uploader.removal_ledger_skips == [skip]
    # The receipt of the item carries its own skips (plan step 6.1).
    assert result.ledger_skips == [skip]


def test_the_item_receipt_lists_each_skip_once_and_only_its_own(monkeypatch):
    ledger = RemovalLedger(removed_values=frozenset({("P973", "https://example.org/removed")}))
    uploader, _payloads = _uploader_with_ledger(monkeypatch, ledger)
    other = {"qid": "Q9", "local_id": "other", "property": "P31", "value": "Q5"}
    uploader.removal_ledger_skips.append(other)
    start = len(uploader.removal_ledger_skips)
    own = {"qid": "Q123", "local_id": "QDraft_MS_10001", "property": "P973", "value": "x"}
    uploader.removal_ledger_skips += [own, dict(own), other]

    assert uploader._ledger_skips_for("QDraft_MS_10001", start) == [own]


def test_progress_rows_and_link_outcomes_read_the_skips():
    from types import SimpleNamespace

    from app.pipeline.wikidata_upload import UploadOutcome
    from app.pipeline.wikidata_upload_job import ledger_skip_keys, slim_upload_progress_outcome

    skip = {"qid": "Q1", "local_id": "m", "property": "P50", "value": "Q42"}
    outcome = UploadOutcome("m", "M", "manuscript", "Q1", "updated", "", [], ledger_skips=[skip])

    assert slim_upload_progress_outcome(outcome)["ledger_skips"] == [skip]
    assert ledger_skip_keys(outcome) == {("P50", "Q42")}
    assert ledger_skip_keys(SimpleNamespace()) == set()
    assert ledger_skip_keys(None) == set()
    assert UploadOutcome(**outcome.__dict__).ledger_skips == [skip]


def test_a_blocked_claim_that_is_still_live_is_kept(monkeypatch):
    live = WikidataStatement("P973", "https://example.org/live", "url")
    ledger = RemovalLedger(blocked_properties=frozenset({"P973"}))
    uploader, _payloads = _uploader_with_ledger(monkeypatch, ledger, live=[live])
    uploader.upload_item(owner_fixture._item([live]), owner_only_qid="Q123")
    assert uploader.removal_ledger_skips == []


def test_an_unreadable_history_fails_closed(monkeypatch):
    import requests

    uploader = WikidataUploader(token="fixture", allow_live=True)
    uploader._creator_cache["Q123"] = _CREATOR

    def refuse(*_args, **_kwargs):
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(requests, "get", refuse)
    with pytest.raises(ClaimBuildError, match="REMOVAL_LEDGER"):
        _REAL_REMOVAL_LEDGER(uploader, "Q123")
