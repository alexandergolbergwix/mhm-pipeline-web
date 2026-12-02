from app.pipeline.wikidata_creation_safety import creation_errors
from converter.wikidata.community_deleted import COMMUNITY_DELETED, community_deletion_block
from converter.wikidata.item_models import WikidataItem, WikidataStatement
from converter.wikidata.uploader import WikidataUploader


def _person(*, existing_qid=None, hmo="Q1187"):
    return WikidataItem(
        local_id="QDraft_Person_261", entity_type="person", existing_qid=existing_qid,
        labels={"he": "אהרן אמיטו"}, descriptions={"en": "person associated with Hebrew manuscripts"},
        statements=[
            WikidataStatement("P31", "Q5", "item"),
            WikidataStatement("P2888", f"https://mhm-hmo.wikibase.cloud/wiki/Item:{hmo}", "url"),
        ],
    )


def test_the_list_has_the_13_deleted_items():
    assert len(COMMUNITY_DELETED) == 13 and len(set(COMMUNITY_DELETED.values())) == 13


def test_a_deleted_qid_or_its_hmo_link_is_blocked():
    assert "Q141758224" in community_deletion_block(_person(existing_qid="Q141758224"))
    assert "Q141758224" in community_deletion_block(_person())
    assert community_deletion_block(_person(hmo="Q9999999")) is None


def test_the_create_safety_check_refuses_a_deleted_person():
    assert any(error.startswith("COMMUNITY_DELETED") for error in creation_errors(_person()))


def test_a_live_upload_refuses_a_deleted_person_before_any_network_call(monkeypatch):
    uploader = WikidataUploader(token="fixture", allow_live=True)
    monkeypatch.setattr(uploader, "_check_moratorium_for_live", lambda: None)
    monkeypatch.setattr(uploader, "_init_wbi", lambda: (_ for _ in ()).throw(AssertionError("no network")))
    result = uploader.upload_item(_person())
    assert result.status == "blocked" and result.message.startswith("COMMUNITY_DELETED")


def test_no_reviewed_role_points_to_a_deleted_person():
    import json
    from pathlib import Path

    import app.pipeline.wikidata_reviewed_person_roles as roles

    data = json.loads(Path(roles.__file__).with_name("wikidata_reviewed_role_sources.json").read_text(encoding="utf-8"))
    linked = {entry.get(key) for entries in data.values() for entry in entries for key in ("person_qid", "excluded_qid")}
    assert not linked & set(COMMUNITY_DELETED)


def test_a_former_deleted_link_becomes_a_named_unknown_value():
    from app.pipeline.wikidata_reviewed_person_roles import _REVIEWED

    proof = next(p for p in _REVIEWED["990001253400205171"] if p.field == "700:1")
    statement = proof.statement("990001253400205171")
    assert statement.value_type == "somevalue" and statement.value is None
    assert {"property": "P1932", "value": "הוניק, יצחק בן אלכסנדר", "type": "string"} in statement.qualifiers
    assert not any("mhm-hmo" in str(row.get("value")) for row in statement.references)
