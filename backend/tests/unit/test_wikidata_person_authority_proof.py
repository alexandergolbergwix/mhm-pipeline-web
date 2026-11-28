"""Source proof for projected Wikidata person identifiers and role claims."""

import pytest

from app.pipeline.wikidata_gila_authority_reads import MazalPersonAuthority
from app.pipeline import wikidata_person_authority_proof as owner_proof
from app.pipeline.wikidata_local_refs import drop_orphan_significant_person_claims
from app.pipeline.wikidata_person_authority_proof import (
    apply_proven_710_owners,
    collect_person_proofs,
    strip_unproved_person_ids,
    strip_unproved_person_roles,
)
from converter.wikidata import troki_author_repair as troki
from converter.wikidata.item_builder import WikidataItemBuilder
from converter.wikidata.item_models import WikidataItem, WikidataStatement
from converter.wikidata.property_mapping import Q_FORMER_OWNER_ROLE, Q_SENDER_ROLE


CONTROL = "990001205840205171"
ALTERNATE = "990001922610205171"
ALTIRI = "אלטירי, חיים בן יחיא"
HAGER_ID = "987007392804105171"
HAGER_VIAF = "61151963608200310750"
OWNER_ID = "987007000001105171"


def field(tag, occurrence, subfields, indicators=(" ", " ")):
    return {"tag": tag, "occurrence": occurrence, "indicators": list(indicators),
            "subfields": [{"code": code, "value": value} for code, value in subfields]}


def record(name=ALTIRI, aid=HAGER_ID, *, role="former owner", public_note=True, year="1689"):
    return {"title": "Test work", "marc_occurrences": [
        field("700", 1, [("a", name), ("e", role), ("0", f"(NNL){aid}")]),
        field("561", 1, [("a", f"Former owner: {name}")], ("1" if public_note else "0", " ")),
        field("260", 1, [("c", year)]),
    ]}


def identity(name, aid, *, qid=None):
    return WikidataItem(entity_type="person", local_id="person", existing_qid=qid,
        labels={"he": name}, records=[CONTROL], statements=[
            WikidataStatement("P8189", aid, "external-id"),
            WikidataStatement("P214", HAGER_VIAF, "external-id"),
        ])


def role_statement(value, role=Q_FORMER_OWNER_ROLE):
    return WikidataStatement("P3342", value, "item", qualifiers=[
        {"property": "P3831", "value": role, "type": "item"},
        {"property": "P1932", "value": ALTIRI, "type": "string"},
    ])


def manuscript(control=CONTROL, role=Q_FORMER_OWNER_ROLE):
    return WikidataItem(entity_type="manuscript", local_id="ms", statements=[
        WikidataStatement("P3959", control, "external-id"), role_statement("__LOCAL:person", role),
    ])


def test_altiri_id_cannot_borrow_hager_authority_even_when_marc_cites_the_id():
    source = {CONTROL: record()}
    authorities = {HAGER_ID: MazalPersonAuthority(frozenset({"האגער, יוסף אלטיר בן חיים"}), "1820-1879")}
    proofs = collect_person_proofs(source, authorities)
    person = identity(ALTIRI, HAGER_ID, qid="Q141175664")
    item = manuscript()
    result = strip_unproved_person_ids([person, item], proofs)
    strip_unproved_person_roles(result, source, proofs)
    assert result == [item]
    assert [s.property_id for s in item.statements] == ["P3959"]


def test_exact_owner_proof_keeps_only_the_proved_id_and_role_on_the_same_copy():
    source = {CONTROL: record(aid=OWNER_ID), ALTERNATE: record(aid=OWNER_ID, public_note=False)}
    authorities = {OWNER_ID: MazalPersonAuthority(frozenset({ALTIRI}), "")}
    proofs = collect_person_proofs(source, authorities)
    person = identity(ALTIRI, OWNER_ID)
    owner = manuscript()
    sender = manuscript(role=Q_SENDER_ROLE)
    other_copy = manuscript(ALTERNATE)
    items = strip_unproved_person_ids([person, owner, sender, other_copy], proofs)
    strip_unproved_person_roles(items, source, proofs)
    assert [(s.property_id, s.value) for s in person.statements] == [("P8189", OWNER_ID)]
    assert [s.property_id for s in owner.statements] == ["P3959", "P3342"]
    assert [s.property_id for s in sender.statements] == ["P3959"]
    assert [s.property_id for s in other_copy.statements] == ["P3959"]


def test_owner_link_rejects_authority_that_predates_the_copy():
    source = {CONTROL: record(name="סעדיה בן יוסף")}
    authorities = {HAGER_ID: MazalPersonAuthority(frozenset({"סעדיה בן יוסף"}), "882-942")}
    assert not collect_person_proofs(source, authorities).by_control


def test_audit_proof_preserves_its_existing_qid_for_the_exact_role():
    source = {CONTROL: record()}
    audits = [{
        "control_number": CONTROL, "occurrence": "700:1", "source_value": ALTIRI,
        "person_role": "former owner", "reason": "verified_person_authority",
        "property": "P3342", "matches": [{"value": "Q141175664"}],
    }]
    proofs = collect_person_proofs(source, {}, audits)
    item = manuscript()
    item.statements[-1].value = "Q141175664"
    strip_unproved_person_roles([item], source, proofs)
    assert item.statements[-1].value == "Q141175664"
    item.statements[-1].value = "Q328748"
    strip_unproved_person_roles([item], source, proofs)
    assert [s.property_id for s in item.statements] == ["P3959"]


def test_unproved_work_author_link_keeps_only_the_attested_name():
    source = {CONTROL: {"title": "Test work", "authors": [{"name": ALTIRI, "role": "author"}]}}
    work = WikidataItem(entity_type="work", records=[CONTROL], labels={"en": "Test work"},
        statements=[WikidataStatement("P50", "Q141175664", "item")])
    strip_unproved_person_roles([work], source, collect_person_proofs(source, {}))
    assert [(s.property_id, s.value) for s in work.statements] == [("P2093", ALTIRI)]


@pytest.mark.parametrize("difference", [
    None, "heading", "role", "dates", "authority", "different_work", "different_qid", "other_person",
])
def test_troki_work_link_requires_the_full_source_heading_role_and_authority(difference):
    control = troki.WORK_SOURCE
    name = "יצחק בן אברהם"
    source = {control: {"title": troki.WORK_HEBREW_TITLE, "marc_occurrences": [
        field("100", 1, [
            ("a", name + ","),
            ("c", "מטרוקי," if difference != "heading" else "מטולדו,"),
            ("d", "1533-1594" if difference != "dates" else "1533-1597"),
            ("e", "author" if difference != "role" else "scribe"),
        ]),
    ]}}
    preferred = name if difference != "authority" else "Some other person"
    authorities = {troki.AUTHOR_MAZAL_ID: MazalPersonAuthority(frozenset({preferred}), "1533-1594")}
    work = WikidataItem(
        entity_type="work",
        local_id=troki.WORK_LOCAL_ID if difference != "different_work" else "work:other",
        existing_qid="Q99" if difference == "different_qid" else None,
        records=[control],
        labels={"he": troki.WORK_HEBREW_TITLE},
        statements=[WikidataStatement("P50", troki.AUTHOR_QID if difference != "other_person" else "Q99", "item",
            qualifiers=[{"property": "P1932", "value": troki.AUTHOR_HEADING, "type": "string"}])],
    )
    strip_unproved_person_roles([work], source, collect_person_proofs(source, authorities))
    assert any(statement.property_id == "P50" for statement in work.statements) is (difference is None)


@pytest.mark.parametrize("difference", [None, "wrong_authority", "wrong_shelfmark", "conflicting_id", "late_copy"])
def test_builder_retains_the_adler_claim_only_with_exact_710_proof(difference):
    heading = "Adler, Elkan Nathan"
    aid = "987007257445105171"
    owner_fields = [("a", heading), ("e", "former owner")]
    if difference == "conflicting_id":
        owner_fields.append(("0", f"(NNL){HAGER_ID}"))
    raw = {"001": CONTROL, "_control_number": CONTROL, "245$a": "Test work",
           "710$a": heading, "710$e": "former owner",
           "marc_occurrences": [
               field("710", 1, owner_fields, ("2", " ")),
               field("942", 1, [("a", heading if difference != "wrong_shelfmark" else "Other owner"),
                                ("z", "Ms. 858")]),
               field("260", 1, [("c", "1947" if difference == "late_copy" else "1700")]),
           ]}
    from app.pipeline.marc_ingest import prepare_record_for_pipeline

    record = prepare_record_for_pipeline(raw)
    items = WikidataItemBuilder().build_all([record])
    manuscript = next(item for item in items if item.entity_type == "manuscript")
    assert any(s.property_id == "P3342" and s.value == "Q1170731" for s in manuscript.statements)
    preferred_name = "Joseph Alter Hager" if difference == "wrong_authority" else heading
    authorities = {aid: MazalPersonAuthority(frozenset({preferred_name}), "1861-1946")}
    source = {CONTROL: record}
    strip_unproved_person_roles(items, source, collect_person_proofs(source, authorities))
    assert any(s.property_id == "P3342" and s.value == "Q1170731" for s in manuscript.statements) is (difference is None)


@pytest.mark.parametrize("old_projection", [False, True])
def test_full_710_proof_supplies_the_role_or_shelfmark_when_flat_source_omits_it(old_projection):
    heading = "Adler, Elkan Nathan"
    aid = "987007257445105171"
    source = {CONTROL: {"marc_occurrences": [
        field("710", 1, [("a", heading), ("e", "former owner")]),
        field("942", 1, [("a", heading), ("z", "Ms. 858")]),
    ]}}
    authority = {aid: MazalPersonAuthority(frozenset({heading}), "1861-1946")}
    item = WikidataItem(entity_type="manuscript", local_id="ms", statements=[
        WikidataStatement("P3959", CONTROL, "external-id"),
    ])
    if old_projection:
        item.statements.append(WikidataStatement(
            "P3342", "Q1170731", "item",
            qualifiers=[{"property": "P3831", "value": Q_FORMER_OWNER_ROLE, "type": "item"}],
        ))
    proofs = collect_person_proofs(source, authority)
    apply_proven_710_owners([item], proofs)
    apply_proven_710_owners([item], proofs)
    strip_unproved_person_roles([item], source, proofs)
    (role,) = [s for s in item.statements if s.property_id == "P3342"]
    assert role.value == "Q1170731"
    assert [s["value"] for s in role.qualifiers if s["property"] == "P217"] == ["Ms. 858"]
    if not old_projection:
        assert any(s["property"] == "P3959" and s["value"] == CONTROL for s in role.references)


@pytest.mark.parametrize("difference", [None, "copy", "country", "note", "authority"])
def test_reviewed_710_owner_requires_the_reviewed_copy_role_note_and_authority(monkeypatch, difference):
    source = field("710", 1, [("a", "Collector, David"), ("x", "Paris"), ("c", "France"),
                              ("e", "former owner")], ("2", " "))
    note = field("581", 1, [("a", "Sale of the David Collector collection, lot 11")])
    monkeypatch.setattr(owner_proof, "_REVIEWED_710", {CONTROL: {"710:1": owner_proof.ReviewedOwner710(
        field_digest=owner_proof._field_digest(source),
        evidence={"581:1": owner_proof._field_digest(note)},
        qid="Q123",
        authority_id=OWNER_ID,
        authority_name="Collector, David Solomon",
        reference_urls=("https://example.org/lot/11",),
    )}})
    control = ALTERNATE if difference == "copy" else CONTROL
    if difference == "country":
        source["subfields"][2]["value"] = "Germany"
    if difference == "note":
        note["subfields"][0]["value"] = "Sale of a different collection, lot 11"
    records = {control: {"001": control, "marc_occurrences": [source, note]}}
    heading = "Another Person" if difference == "authority" else "Collector, David Solomon"
    proofs = collect_person_proofs(records, {OWNER_ID: MazalPersonAuthority(frozenset({heading}), "1900-1970")})
    item = WikidataItem(entity_type="manuscript", local_id="ms", statements=[
        WikidataStatement("P3959", control, "external-id"),
    ])
    apply_proven_710_owners([item], proofs)
    strip_unproved_person_roles([item], records, proofs)
    drop_orphan_significant_person_claims([item])
    projected = [st for st in item.statements if st.property_id == "P3342"]
    if difference is None:
        statement, = projected
        assert statement.value == "Q123"
        assert {q["property"]: q["value"] for q in statement.qualifiers} == {
            "P3831": Q_FORMER_OWNER_ROLE, "P1932": "Collector, David",
        }
        assert "https://example.org/lot/11" in [r["value"] for r in statement.references]
    else:
        assert not projected


@pytest.mark.parametrize("identity", ["public", "bridge"])
def test_rejected_authority_cannot_return_through_an_older_choice(identity):
    from app.pipeline.wikidata_person_identity_choice import SOURCE
    from app.pipeline.wikidata_person_authority_proof import PersonProofs, strip_unproved_person_ids

    aid = "987007298284205171"
    choice = {
        "source": SOURCE,
        "accepted": True,
        "proof_hash": "old-proof",
        "nli_authority_id": aid,
    }
    item = WikidataItem(
        local_id="person", entity_type="person",
        existing_qid="Q141748474" if identity == "public" else None,
        authority_evidence=[choice],
        statements=[WikidataStatement("P8189", aid, "external-id")],
    )
    if identity == "bridge":
        item.statements.append(
            WikidataStatement("P2888", "https://mhm-hmo.wikibase.cloud/wiki/Item:Q1137", "url"),
        )
    unrelated = WikidataItem(
        local_id="other", entity_type="person", authority_evidence=[choice],
        statements=[WikidataStatement("P8189", aid, "external-id")],
    )

    result = strip_unproved_person_ids(
        [item, unrelated], PersonProofs(), reviewed_ids={item.local_id, unrelated.local_id},
    )

    assert result == [unrelated]
    assert item.authority_evidence == []
    assert "P8189" not in {statement.property_id for statement in item.statements}
