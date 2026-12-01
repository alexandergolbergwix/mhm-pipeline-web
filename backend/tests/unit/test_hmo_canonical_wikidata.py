from unittest.mock import patch

import pytest

from app.pipeline.hmo_canonical import normalize_live_entity
from app.pipeline.hmo_canonical_wikidata import (
    PUBLIC_WIKIDATA_ENTITY_TYPES,
    _AssemblyProgress,
    build_canonical_studio_result,
    canonical_studio_context,
    canonical_wikidata_fingerprint,
    filter_public_wikidata_items,
    native_items_from_hmo,
    native_wikidata_claims,
    quickstatements_from_canonical,
    studio_cache_has_non_public_items,
    uploadable_entities_from_hmo,
    wikidata_candidates_from_hmo,
)


def _person_entity(**extra: object):
    base = {
        "local_id": "Person_A",
        "source_uri": "https://w3id.org/mhm/ontology#Person_A",
        "wikibase_id": "Q1252",
        "entity_type": "E21_Person",
        "labels": {"en": "A Person"},
        "authority_evidence": [
            {"kind": "viaf", "identifier": "123456789", "accepted": True},
        ],
    }
    base.update(extra)
    return normalize_live_entity(base)


def _manuscript_entity(**extra: object):
    base = {
        "local_id": "QDraft_MS_990001",
        "source_uri": "https://w3id.org/mhm/ontology#MS_990001",
        "wikibase_id": "Q9001",
        "entity_type": "F4_Manifestation_Singleton",
        "labels": {"he": "כתב יד"},
        "control_numbers": ["990001"],
        "descriptions": {"en": "Offline HMO Wikibase draft for F4_Manifestation_Singleton"},
    }
    base.update(extra)
    return normalize_live_entity(base)


def test_final_canonical_payload_preserves_specific_script_source_wording() -> None:
    from converter.wikidata.item_builder import WikidataItemBuilder

    context = canonical_studio_context(marc_records=[{
        "001": "990001", "245$a": "אגרת סוכה", "958$a": "קראית-אשכנזית",
    }])
    legacy = WikidataItemBuilder().build_all(list(context.marc_by_cn.values()))
    result = build_canonical_studio_result(
        [_manuscript_entity()], context=context, reconcile=False, legacy_native_items=legacy,
    )
    manuscript = next(item for item in result["items"] if item["entity_type"] == "manuscript")
    assert any(s["property"] == "P9302" and any(
        q.get("property") == "P1932" and q.get("value") == "קראית-אשכנזית" for q in s["qualifiers"]
    ) for s in manuscript["statements"])


def test_canonical_merge_retains_the_sourced_named_former_owner() -> None:
    from app.pipeline.wikidata_person_authority_proof import PersonProofs
    from converter.wikidata.item_builder import WikidataItemBuilder
    from converter.wikidata.property_mapping import Q_FORMER_OWNER_ROLE

    cn = "990001304360205171"
    context = canonical_studio_context(
        marc_records=[{"fields": [
            {"001": cn}, {"245": {"subfields": [{"a": "כתב יד"}]}},
            {"700": {"subfields": [
                {"a": "אברהם בן יוסף"}, {"9": "heb"}, {"e": "בעלים קודמים"},
                {"8": "PreferredLanguageHeading"},
            ]}},
        ]}],
        person_proofs=PersonProofs(),
    )
    legacy = WikidataItemBuilder().build_all(list(context.marc_by_cn.values()))
    entity = _manuscript_entity(
        local_id=f"QDraft_MS_{cn}", source_uri=f"https://w3id.org/mhm/ontology#MS_{cn}",
        control_numbers=[cn],
    )

    result = build_canonical_studio_result(
        [entity], context=context, reconcile=False, legacy_native_items=legacy,
    )

    manuscript, = [row for row in result["items"] if row["entity_type"] == "manuscript"]
    role, = [row for row in manuscript["statements"] if row["property"] == "P3342"]
    assert role["value_type"] == "somevalue"
    assert {q["property"]: q["value"] for q in role["qualifiers"]} == {
        "P3831": Q_FORMER_OWNER_ROLE, "P1932": "אברהם בן יוסף",
    }
    assert role["reference_blocks"]
    assert not any(issue["severity"] == "error" for issue in manuscript["validation_issues"])


def test_final_canonical_payload_does_not_restore_prose_as_a_catalogue_code() -> None:
    from converter.wikidata.item_builder import WikidataItemBuilder

    citation = "Weisz, Katalog, Budapest, 1906, page 123."
    context = canonical_studio_context(
        marc_records=[{"001": "990001", "245$a": "דרושים", "581$a": citation}]
    )
    manuscript = _manuscript_entity(claims=[{
        "wikidata_property": "P528", "property_id": "P528", "value": citation, "datatype": "string",
    }])
    legacy = WikidataItemBuilder().build_all(list(context.marc_by_cn.values()))
    result = build_canonical_studio_result(
        [manuscript], context=context, reconcile=False, legacy_native_items=legacy,
    )
    projected = next(item for item in result["items"] if item["entity_type"] == "manuscript")
    assert not [s for s in projected["statements"] if s["property"] == "P528"]


def test_ambiguous_current_holding_cannot_restore_a_microfilm_shelfmark() -> None:
    from converter.wikidata.item_builder import WikidataItemBuilder

    context = canonical_studio_context(marc_records=[{
        "001": "990001", "245$a": "אגרות ביידיש", "090$a": "F 39896",
        "942$a": "Lower Saxony State Archives of Hannover|Lower Saxony State Archives of Hannover",
        "942$x": "Hannover|Hannover", "942$c": "Germany|Germany",
        "942$z": "Ms. Cod. Br. 23|Ms. 775", "942$9": "lat|lat",
    }])
    legacy = WikidataItemBuilder().build_all(list(context.marc_by_cn.values()))
    entity = _manuscript_entity(claims=[{
        "wikidata_property": "P217", "value": "F 39896", "datatype": "string",
    }])

    result = build_canonical_studio_result(
        [entity], context=context, reconcile=False, legacy_native_items=legacy,
    )

    item = next(row for row in result["items"] if row["entity_type"] == "manuscript")
    assert not [s for s in item["statements"] if s["property"] == "P217"]
    assert "F 39896" not in item["labels"]["en"]


def test_missing_current_holding_cannot_restore_a_microfilm_shelfmark() -> None:
    from converter.wikidata.item_builder import WikidataItemBuilder

    context = canonical_studio_context(marc_records=[{
        "001": "990001", "245$a": "אגרות ביידיש", "090$a": "F 39896",
    }])
    legacy = WikidataItemBuilder().build_all(list(context.marc_by_cn.values()))
    entity = _manuscript_entity(claims=[{
        "wikidata_property": "P217", "value": "F 39896", "datatype": "string",
    }])

    result = build_canonical_studio_result(
        [entity], context=context, reconcile=False, legacy_native_items=legacy,
    )

    item = next(row for row in result["items"] if row["entity_type"] == "manuscript")
    assert not [s for s in item["statements"] if s["property"] == "P217"]
    assert "F 39896" not in item["labels"]["en"]


def test_resolved_holding_replaces_a_stale_hmo_shelfmark() -> None:
    from converter.wikidata.item_builder import WikidataItemBuilder

    context = canonical_studio_context(marc_records=[{
        "001": "990001", "245$a": "חזוק אמונה", "090$a": "F 28726",
        "942$a": "The Jewish Theological Seminary of America", "942$x": "New York, NY",
        "942$c": "USA", "942$z": "Ms. 2473", "942$9": "lat",
    }])
    legacy = WikidataItemBuilder().build_all(list(context.marc_by_cn.values()))
    entity = _manuscript_entity(claims=[{
        "wikidata_property": "P217", "value": "F 28726", "datatype": "string",
    }])

    result = build_canonical_studio_result(
        [entity], context=context, reconcile=False, legacy_native_items=legacy,
    )

    item = next(row for row in result["items"] if row["entity_type"] == "manuscript")
    shelfmarks = [row for row in item["statements"] if row["property"] == "P217"]
    assert [row["value"] for row in shelfmarks] == ["Ms. 2473"]
    assert shelfmarks[0]["reference_blocks"]
    assert item["labels"]["en"] == (
        "The Jewish Theological Seminary of America. New York, USA. Ms. 2473"
    )


def test_wrong_resolved_holding_label_blocks_the_canonical_item() -> None:
    from converter.wikidata.item_builder import WikidataItemBuilder

    context = canonical_studio_context(marc_records=[{
        "001": "990001", "245$a": "חזוק אמונה", "090$a": "F 28726",
        "942$a": "The Jewish Theological Seminary of America", "942$x": "New York, NY",
        "942$c": "USA", "942$z": "Ms. 2473", "942$9": "lat",
    }])
    legacy = WikidataItemBuilder().build_all(list(context.marc_by_cn.values()))

    result = build_canonical_studio_result(
        [_manuscript_entity()], context=context, reconcile=False, legacy_native_items=legacy,
        overrides={"QDraft_MS_990001": {"labels": {"en": "New York, JTS, F 28726"}}},
    )

    item = next(row for row in result["items"] if row["entity_type"] == "manuscript")
    assert any(
        issue["code"] == "CURRENT_942_LABEL_MISMATCH" and issue["severity"] == "error"
        for issue in item["validation_issues"]
    )
    assert "New York, JTS, F 28726" not in result["quickstatements"]


def test_holding_without_location_can_use_the_verified_library_name() -> None:
    from converter.wikidata.item_builder import WikidataItemBuilder

    context = canonical_studio_context(marc_records=[{
        "001": "990001", "245$a": "חזוק אמונה",
        "942$a": "The Jewish Theological Seminary of America",
        "942$z": "Ms. 2473", "942$9": "lat",
    }])
    legacy = WikidataItemBuilder().build_all(list(context.marc_by_cn.values()))

    result = build_canonical_studio_result(
        [_manuscript_entity()], context=context, reconcile=False, legacy_native_items=legacy,
    )

    item = next(row for row in result["items"] if row["entity_type"] == "manuscript")
    assert item["labels"]["en"] == "Jewish Theological Seminary Library, Ms. 2473"
    assert not any(
        issue["code"] == "CURRENT_942_LABEL_MISMATCH" for issue in item["validation_issues"]
    )


def test_pending_author_approval_does_not_authorize_discard_of_sourced_claim() -> None:
    import pytest
    from app.pipeline.hmo_canonical_wikidata import (
        CanonicalStudioContext,
        _sanitize_work_authors_against_context,
    )
    from converter.wikidata.item_models import WikidataItem, WikidataStatement
    from converter.wikidata.property_mapping import nli_reference

    work = WikidataItem(
        local_id="pending-work",
        entity_type="work",
        records=["990001"],
        labels={"he": "ספר אהרן"},
        statements=[
            WikidataStatement(
                property_id="P50",
                value="Q42",
                value_type="item",
                references=nli_reference("990001"),
            ),
        ],
    )
    context = CanonicalStudioContext(
        marc_by_cn={
            "990001": {
                "title": "ספר אהרן",
                "authors": [{"name": "אהרן בן יצחק"}],
                "marc_authority_matches": [
                    {
                        "name": "אהרן בן יצחק",
                        "role": "author",
                        "wikidata_qid": "Q42",
                        "approved": False,
                    }
                ],
            }
        }
    )
    with pytest.raises(ValueError, match="AUTHOR_EVIDENCE_UNVERIFIED"):
        _sanitize_work_authors_against_context([work], context)


def test_wikidata_projection_filters_unaccepted_evidence_and_maps_entity_type() -> None:
    entity = _person_entity(
        authority_evidence=[
            {"kind": "wikidata", "identifier": "Q42", "accepted": True},
            {"kind": "wikidata", "identifier": "Q43", "accepted": False},
        ],
    )
    result = wikidata_candidates_from_hmo([entity])
    assert len(result) == 1
    assert result[0]["projection_source"] == "hmo_wikibase"
    assert result[0]["entity_type"] == "person"
    assert [row["identifier"] for row in result[0]["authority_evidence"]] == ["Q42"]


def test_assembly_meter_names_each_pass_without_moving_backwards() -> None:
    calls: list[tuple[int, int, str]] = []
    labels = (
        "preparing entities",
        "native items",
        "merging records",
        "claims",
        "local references",
        "validation",
        "serialising",
    )
    meter = _AssemblyProgress(12, labels, lambda done, total, detail: calls.append((done, total, detail)))
    meter.report(0, 12)
    assert calls[0] == (0, 12, "preparing entities")
    for _label in labels:
        meter.report(12, 12)
        meter.finish_pass()
    assert [detail for _done, _total, detail in calls] == ["preparing entities", *labels]
    assert calls[-1] == (12, 12, "serialising")
    assert all(later[0] >= earlier[0] for earlier, later in zip(calls, calls[1:]))


def test_shared_shelfmark_labels_keep_the_catalog_id() -> None:
    from app.pipeline.hmo_canonical_wikidata import (
        CanonicalStudioContext,
        _disambiguate_shared_manuscript_labels,
    )
    from converter.wikidata.item_models import WikidataItem, WikidataStatement

    def manuscript(local_id: str, cn: str) -> WikidataItem:
        return WikidataItem(
            local_id=local_id,
            entity_type="manuscript",
            labels={"en": "Wallach, Isaac, F 25878"},
            records=[cn],
            statements=[
                WikidataStatement(property_id="P217", value="F 25878", value_type="string"),
                WikidataStatement(property_id="P3959", value=cn, value_type="external-id"),
            ],
        )

    first = manuscript("A", "990000633940205171")
    second = manuscript("B", "990034232700205171")
    context = CanonicalStudioContext(marc_by_cn={
        "990000633940205171": {"shelfmark": "F 25878"},
        "990034232700205171": {"shelfmark": "F 25878"},
    })
    _disambiguate_shared_manuscript_labels([first, second], context)
    assert first.labels["en"].endswith("990000633940205171")
    assert second.labels["en"].endswith("990034232700205171")
    assert first.labels["en"] != second.labels["en"]


def test_a_work_keeps_the_record_author_when_the_title_matches() -> None:
    from app.pipeline.hmo_canonical_wikidata import (
        CanonicalStudioContext,
        _sanitize_work_authors_against_context,
    )
    from converter.wikidata.item_models import WikidataItem

    work = WikidataItem(
        local_id="QDraft_Work",
        entity_type="work",
        labels={"en": "שלחן מלכים"},
        records=["990000633940205171"],
        statements=[],
    )
    context = CanonicalStudioContext(marc_by_cn={
        "990000633940205171": {
            "title": "שלחן מלכים",
            "authors": [{"name": "Moshe ben Yosef", "role": "author"}],
        },
    })
    _sanitize_work_authors_against_context([work], context)
    author_claims = [
        statement for statement in work.statements
        if statement.property_id == "P2093"
    ]
    assert author_claims
    assert "moshe ben yosef" in str(author_claims[0].value).casefold()


def test_full_canonical_work_author_cites_the_record_that_supports_it() -> None:
    from app.pipeline.hmo_canonical_wikidata import CanonicalStudioContext

    first, second = "990000000000000001", "990000000000000002"
    work = normalize_live_entity({
        "local_id": "Work_sources", "source_uri": "https://example.org/Work_sources",
        "wikibase_id": "Q6104", "entity_type": "F1_Work",
        "labels": {"en": "Example treatise"}, "control_numbers": [first, second],
        "authority_evidence": [{"kind": "wikidata", "identifier": "Q42", "accepted": True}],
    })
    context = CanonicalStudioContext(marc_by_cn={
        first: {"title": "Unrelated work"},
        second: {"title": "Example treatise", "authors": [{"name": "Moses Example"}]},
    })
    result = build_canonical_studio_result([work], context=context, reconcile=False)
    item = next(row for row in result["items"] if row["entity_type"] == "work")
    claim = next(s for s in item["statements"] if s["property"] == "P2093")
    assert claim["value"].casefold() == "moses example"
    assert {r["value"] for block in claim["reference_blocks"] for r in block
            if r["property"] == "P3959"} == {second}


def test_full_canonical_work_author_qid_cites_only_supporting_records() -> None:
    from app.pipeline.hmo_canonical_wikidata import CanonicalStudioContext

    first, second = "990000000000000001", "990000000000000002"
    work = normalize_live_entity({
        "local_id": "Work_qid", "source_uri": "https://example.org/Work_qid",
        "wikibase_id": "Q6104", "entity_type": "F1_Work",
        "labels": {"en": "Example treatise"}, "control_numbers": [first, second],
        "authority_evidence": [{"kind": "wikidata", "identifier": "Q42", "accepted": True}],
    })
    context = CanonicalStudioContext(marc_by_cn={
        first: {"title": "Unrelated work", "marc_authority_matches": [{
            "name": "Moses Example", "role": "author", "wikidata_qid": "Q123",
        }]},
        second: {"title": "Example treatise", "authors": [{"name": "Moses Example"}],
                 "marc_authority_matches": [{
                     "name": "Moses Example", "role": "author", "wikidata_qid": "Q456",
                 }]},
    })
    result = build_canonical_studio_result([work], context=context, reconcile=False)
    item = next(row for row in result["items"] if row["entity_type"] == "work")
    claim = next(s for s in item["statements"] if s["property"] == "P50")
    assert claim["value"] == "Q456"
    assert {r["value"] for block in claim["reference_blocks"] for r in block
            if r["property"] == "P3959"} == {second}


def test_full_canonical_work_author_keeps_all_matching_record_sources() -> None:
    from app.pipeline.hmo_canonical_wikidata import CanonicalStudioContext

    first, second = "990000000000000001", "990000000000000002"
    work = normalize_live_entity({
        "local_id": "Work_matching", "source_uri": "https://example.org/Work_matching",
        "wikibase_id": "Q6104", "entity_type": "F1_Work",
        "labels": {"en": "Example treatise"}, "control_numbers": [first, second],
        "authority_evidence": [{"kind": "wikidata", "identifier": "Q42", "accepted": True}],
    })
    context = CanonicalStudioContext(marc_by_cn={
        cn: {"title": "Example treatise", "authors": [{"name": "Moses Example"}]}
        for cn in (first, second)
    })
    result = build_canonical_studio_result([work], context=context, reconcile=False)
    item = next(row for row in result["items"] if row["entity_type"] == "work")
    claim = next(s for s in item["statements"] if s["property"] == "P2093")
    assert len(claim["reference_blocks"]) == 2
    assert {r["value"] for block in claim["reference_blocks"] for r in block
            if r["property"] == "P3959"} == {first, second}


def test_full_canonical_work_does_not_choose_between_conflicting_authors() -> None:
    from app.pipeline.hmo_canonical_wikidata import CanonicalStudioContext

    first, second = "990000000000000001", "990000000000000002"
    work = normalize_live_entity({
        "local_id": "Work_conflict", "source_uri": "https://example.org/Work_conflict",
        "wikibase_id": "Q6104", "entity_type": "F1_Work",
        "labels": {"en": "Example treatise"}, "control_numbers": [first, second],
        "authority_evidence": [{"kind": "wikidata", "identifier": "Q42", "accepted": True}],
    })
    context = CanonicalStudioContext(marc_by_cn={
        first: {"title": "Example treatise", "authors": [{"name": "Moses Example"}]},
        second: {"title": "Example treatise", "authors": [{"name": "David Example"}]},
    })
    result = build_canonical_studio_result([work], context=context, reconcile=False)
    item = next(row for row in result["items"] if row["entity_type"] == "work")
    assert not [s for s in item["statements"] if s["property"] in {"P50", "P2093"}]


def test_full_canonical_work_does_not_choose_between_conflicting_author_qids() -> None:
    from app.pipeline.hmo_canonical_wikidata import CanonicalStudioContext

    first, second = "990000000000000001", "990000000000000002"
    work = normalize_live_entity({
        "local_id": "Work_qid_conflict", "source_uri": "https://example.org/Work_qid_conflict",
        "wikibase_id": "Q6104", "entity_type": "F1_Work",
        "labels": {"en": "Example treatise"}, "control_numbers": [first, second],
        "authority_evidence": [{"kind": "wikidata", "identifier": "Q42", "accepted": True}],
    })
    context = CanonicalStudioContext(marc_by_cn={
        cn: {"title": "Example treatise", "authors": [{"name": "Moses Example"}],
             "marc_authority_matches": [{
                 "name": "Moses Example", "role": "author", "wikidata_qid": qid,
             }]}
        for cn, qid in ((first, "Q123"), (second, "Q456"))
    })
    result = build_canonical_studio_result([work], context=context, reconcile=False)
    item = next(row for row in result["items"] if row["entity_type"] == "work")
    assert not [s for s in item["statements"] if s["property"] in {"P50", "P2093"}]


def test_work_author_evidence_without_a_record_source_cannot_create_a_claim() -> None:
    from app.pipeline.hmo_canonical_wikidata import (
        CanonicalStudioContext,
        _sanitize_work_authors_against_context,
    )
    from converter.wikidata.item_models import WikidataItem

    cn = "990000000000000001"
    for source_id, source_scope in (("", "record"), ("other", "record"), (cn, "authority")):
        work = WikidataItem(
            entity_type="work", labels={"en": "Example treatise"}, records=[cn],
            work_candidate_evidence=[{
                "accepted": True, "source_record_id": source_id, "source_scope": source_scope,
                "source_text": "Example treatise — Moses Example",
            }],
        )
        context = CanonicalStudioContext(marc_by_cn={cn: {"title": "Unrelated work"}})
        _sanitize_work_authors_against_context([work], context)
        assert not [s for s in work.statements if s.property_id in {"P50", "P2093"}]


def test_full_canonical_build_does_not_restore_a_secondary_work_author() -> None:
    from converter.wikidata.item_builder import WikidataItemBuilder

    work = normalize_live_entity({
        "local_id": "Work_supplement", "source_uri": "https://w3id.org/mhm/ontology#Work_supplement",
        "wikibase_id": "Q6104", "entity_type": "F1_Work",
        "labels": {"he": "לקוטים בין השאר מספר עץ חיים"},
        "control_numbers": ["990000802880205171"],
        "claims": [{"wikidata_property": "P2093", "property_id": "P2093",
                    "value": "בגי, יוסף בן משה", "datatype": "string"}],
    })
    context = canonical_studio_context(marc_records=[{
        "001": "990000802880205171", "245$a": "אגרת סוכה", "100$a": "בגי, יוסף בן משה",
        "500$a": "בדפים 21ב-22ב: לקוטים בין השאר מספר עץ חיים.",
    }])
    legacy = WikidataItemBuilder().build_all(list(context.marc_by_cn.values()))
    result = build_canonical_studio_result(
        [work], context=context, reconcile=False, legacy_native_items=legacy,
    )
    supplement = next(
        item for item in result["items"]
        if item["labels"].get("he") == "לקוטים בין השאר מספר עץ חיים"
    )
    assert not [s for s in supplement["statements"] if s["property"] in {"P50", "P2093"}]


@pytest.mark.parametrize("attributed,expected", [(False, []), (True, ["Author name"])])
def test_author_qualified_work_uri_requires_the_contents_author(attributed, expected) -> None:
    from app.pipeline.hmo_canonical_wikidata import CanonicalStudioContext, _corroborated_work_uri_sources
    from converter.transformer.uri_generator import UriGenerator

    cn, title, author = "990000802880205171", "Secondary treatise", "Author name"
    work = normalize_live_entity({
        "local_id": "Work_supplement", "source_uri": str(UriGenerator().work_uri(title, author)),
        "wikibase_id": "Q6104", "entity_type": "F1_Work",
        "labels": {"en": title}, "control_numbers": [cn],
    })
    entry = {"title": title}
    if attributed:
        entry["author"] = author
    context = CanonicalStudioContext(marc_by_cn={cn: {
        "title": "Main treatise", "authors": [{"name": author}], "contents": [entry],
    }})
    assert [name for _, _, name in _corroborated_work_uri_sources(work, context)] == expected


def test_full_canonical_build_keeps_the_audited_cantarini_author() -> None:
    from converter.wikidata.item_builder import WikidataItemBuilder

    work = normalize_live_entity({
        "local_id": "Work_cantarini", "source_uri": "https://w3id.org/mhm/ontology#Work_cantarini",
        "wikibase_id": "Q3398", "entity_type": "F1_Work", "labels": {"he": "דרושים"},
        "control_numbers": ["990001915930205171"],
    })
    context = canonical_studio_context(marc_records=[{
        "001": "990001915930205171", "245$a": "דרושים", "100$a": "קנטריני, יצחק חיים,",
    }])
    legacy = WikidataItemBuilder().build_all(list(context.marc_by_cn.values()))
    result = build_canonical_studio_result(
        [work], context=context, reconcile=False, legacy_native_items=legacy,
    )
    projected = next(
        item for item in result["items"]
        if item["entity_type"] == "work" and item["labels"].get("he") == "דרושים"
    )
    assert [s["value"] for s in projected["statements"] if s["property"] == "P50"] == ["Q6076130"]


def test_canonical_codex_type_requires_physical_evidence_from_the_source() -> None:
    manuscript = _manuscript_entity(claims=[{
        "wikidata_property": "P31", "property_id": "P31",
        "value": "Q123172729", "datatype": "wikibase-item",
    }])
    context = canonical_studio_context(marc_records=[{
        "001": "990001", "245$a": "דרושים", "907$n": "leaf0003.tif",
    }])
    result = build_canonical_studio_result([manuscript], context=context, reconcile=False)
    projected = next(item for item in result["items"] if item["entity_type"] == "manuscript")
    assert not any(
        s["property"] == "P31" and s["value"] == "Q123172729"
        for s in projected["statements"]
    )


def test_full_canonical_build_does_not_restore_a_rejected_author_qid() -> None:
    from converter.wikidata.item_builder import WikidataItemBuilder

    work = normalize_live_entity({
        "local_id": "Work_guarded", "source_uri": "https://w3id.org/mhm/ontology#Work_guarded",
        "wikibase_id": "Q6104", "entity_type": "F1_Work", "labels": {"he": "ספר אהרן"},
        "control_numbers": ["990001"],
    })
    context = canonical_studio_context(
        marc_records=[{"001": "990001", "245$a": "ספר אהרן", "100$a": "אהרן בן יצחק"}],
        approved_matches=[{
            "control_number": "990001", "entity_text": "אהרן בן יצחק",
            "entity_kind": "person", "role": "author", "approved": True,
            "wikidata_qid": "Q42", "payload": {
                "preferred_name_heb": "משה בן יעקב", "name_type": "Personal",
                "guard_flags": ["wikidata_crosscheck_fail"],
            },
        }],
    )
    legacy = WikidataItemBuilder().build_all(list(context.marc_by_cn.values()))
    result = build_canonical_studio_result(
        [work], context=context, reconcile=False, legacy_native_items=legacy,
    )
    projected = next(item for item in result["items"] if item["entity_type"] == "work")
    assert not [s for s in projected["statements"] if s["property"] == "P50"]
    assert [s["value"] for s in projected["statements"] if s["property"] == "P2093"] == ["אהרן בן יצחק"]


@pytest.mark.parametrize("main_title", ["ספר תפילות", "קובץ"])
def test_full_canonical_build_scopes_the_record_author_to_the_main_title(main_title) -> None:
    from converter.wikidata.item_builder import WikidataItemBuilder

    work = normalize_live_entity({
        "local_id": "Work_505", "source_uri": "https://w3id.org/mhm/ontology#Work_505",
        "wikibase_id": "Q6104", "entity_type": "F1_Work", "labels": {"he": "ספר תפילות"},
        "control_numbers": ["990001"],
    })
    context = canonical_studio_context(
        marc_records=[{
            "001": "990001", "245$a": main_title, "100$a": "אהרן בן יצחק", "505$a": "ספר תפילות",
        }], approved_matches=[{
            "control_number": "990001", "entity_text": "אהרן בן יצחק",
            "entity_kind": "person", "role": "author", "approved": True,
            "mazal_id": "987007123456705171", "payload": {"name_type": "Personal"},
        }],
    )
    legacy = WikidataItemBuilder().build_all(list(context.marc_by_cn.values()))
    result = build_canonical_studio_result(
        [work], context=context, reconcile=False, legacy_native_items=legacy,
    )
    projected = next(item for item in result["items"] if item["entity_type"] == "work")
    authors = [s for s in projected["statements"] if s["property"] == "P50"]
    if main_title == "ספר תפילות":
        assert len(authors) == 1 and authors[0]["value"].startswith("__LOCAL:")
    else:
        assert not authors
    assert not [s for s in projected["statements"] if s["property"] == "P2093"]


def test_full_canonical_build_keeps_title_page_and_colophon_separate() -> None:
    """Keep the unqualified HMO aggregate separate from source-qualified MARC claims."""
    from converter.wikidata.item_builder import WikidataItemBuilder

    manuscript = _manuscript_entity(claims=[{
        "wikidata_property": "P1684", "property_id": "P1684",
        "value": text, "datatype": "string",
    } for text in ("ספר התורה", "תם ונשלם הספר")])
    context = canonical_studio_context(marc_records=[{
        "001": "990001", "245$a": "כותרת",
        "500$a": 'בשער שבראשו: "ספר התורה".',
        "957$a": 'קולופון (בדף 21א): "תם ונשלם הספר".',
    }])
    legacy = WikidataItemBuilder().build_all(list(context.marc_by_cn.values()))
    result = build_canonical_studio_result(
        [manuscript], context=context, reconcile=False, legacy_native_items=legacy,
    )
    item = next(row for row in result["items"] if row["entity_type"] == "manuscript")
    inscriptions = [s for s in item["statements"] if s["property"] == "P1684"]
    assert len(inscriptions) == 3
    qualified = [s for s in inscriptions if s["qualifiers"]]
    unqualified = [s for s in inscriptions if not s["qualifiers"]]
    assert {s["value"] for s in qualified} == {"ספר התורה", "תם ונשלם הספר"}
    assert all(any(q.get("property") == "P3831" for q in s["qualifiers"])
               for s in qualified)
    title_page = next(s for s in qualified if s["value"] == "ספר התורה")
    colophon = next(s for s in qualified if s["value"] == "תם ונשלם הספר")
    assert any(q.get("property") == "P3831" and q.get("value") == "Q1339862"
               for q in title_page["qualifiers"])
    assert any(q.get("property") == "P3831" and q.get("value") == "Q372474"
               for q in colophon["qualifiers"])
    assert any(q.get("property") == "P7416" and q.get("value") == "21א"
               for q in colophon["qualifiers"])
    assert [s["value"] for s in unqualified] == ["ספר התורה | תם ונשלם הספר"]
    assert all(any(ref.get("property") == "P3959" and ref.get("value") == "990001"
                   for ref in s["references"]) for s in inscriptions)


def test_full_canonical_build_keeps_transcription_sources_on_their_texts(monkeypatch) -> None:
    from app.pipeline import hmo_canonical_wikidata as canonical
    from converter.wikidata.property_mapping import nli_reference

    manuscript = _manuscript_entity(claims=[{
        "wikidata_property": "P1684", "property_id": "P1684",
        "value": text, "datatype": "string",
    } for text in ("alpha", "beta", '"alpha"', "gamma", '"gamma"', '""gamma""')])
    sources = iter(["1", "1", "2", "2", "3", "3"])
    monkeypatch.setattr(canonical, "nli_reference", lambda _cn: nli_reference(next(sources)))
    result = build_canonical_studio_result([manuscript], reconcile=False, return_native=True)
    native = next(item for item in result["native_items"] if item.entity_type == "manuscript")
    claims = [statement for statement in native.statements if statement.property_id == "P1684"]
    assert {claim.value for claim in claims} == {"alpha | beta", "alpha | gamma", "gamma"}
    for claim in claims:
        identifiers = {
            snak["value"] for block in claim.reference_blocks for snak in block
            if snak.get("property") == "P3959"
        }
        assert identifiers == {
            "alpha | beta": {"1"}, "alpha | gamma": {"2"}, "gamma": {"3"},
        }[claim.value]
    serialised = next(item for item in result["items"] if item["entity_type"] == "manuscript")
    assert {s["value"] for s in serialised["statements"] if s["property"] == "P1684"} == {
        "alpha | beta", "alpha | gamma", "gamma",
    }


def test_full_canonical_build_keeps_long_transcriptions_with_common_prefix(monkeypatch) -> None:
    from app.pipeline import hmo_canonical_wikidata as canonical
    from converter.wikidata.property_mapping import nli_reference

    prefix = "A" * 4000
    values = [prefix + " first", "first ending", prefix + " second", "second ending"]
    manuscript = _manuscript_entity(claims=[{
        "wikidata_property": "P1684", "property_id": "P1684",
        "value": text, "datatype": "string",
    } for text in values])
    sources = iter(["1", "1", "2", "2"])
    monkeypatch.setattr(canonical, "nli_reference", lambda _cn: nli_reference(next(sources)))
    result = build_canonical_studio_result([manuscript], reconcile=False, return_native=True)
    native = next(item for item in result["native_items"] if item.entity_type == "manuscript")
    claims = [s for s in native.statements if s.property_id == "P1684"]
    assert {s.value for s in claims} == set(values)
    for claim in claims:
        source = "1" if claim.value in values[:2] else "2"
        assert {r["value"] for block in claim.reference_blocks for r in block
                if r["property"] == "P3959"} == {source}
    serialised = next(item for item in result["items"] if item["entity_type"] == "manuscript")
    assert {s["value"] for s in serialised["statements"] if s["property"] == "P1684"} == set(values)


def test_canonical_fingerprint_reports_each_entity() -> None:
    calls: list[tuple[int, int]] = []
    canonical_wikidata_fingerprint(
        [_manuscript_entity(), _person_entity()],
        on_progress=lambda done, total: calls.append((done, total)),
    )
    assert calls
    assert calls[-1] == (calls[-1][1], calls[-1][1])
    assert all(later[0] >= earlier[0] for earlier, later in zip(calls, calls[1:]))


def test_canonical_assembly_reports_a_rising_item_count() -> None:
    calls: list[tuple[int, int, str]] = []

    def on_progress(done: int, total: int, detail: str) -> None:
        calls.append((done, total, detail))

    build_canonical_studio_result(
        [_manuscript_entity()],
        reconcile=False,
        on_progress=on_progress,
    )
    assert calls
    assert calls[0][2] == "preparing entities"
    assert calls[-1][0] == calls[-1][1] == 1
    # Sub-activity labels after the assembly meter (writing QuickStatements)
    # restart their own counter at 0 by design; only the meter passes are
    # held to the never-backwards rule (Rule W-259).
    meter_labels = {
        "preparing entities", "native items", "merging records", "claims",
        "local references", "validation", "serialising",
    }
    assembly_calls = [c for c in calls if c[2] in meter_labels]
    assert all(
        later[0] >= earlier[0]
        for earlier, later in zip(assembly_calls, assembly_calls[1:])
    )
    assert all(total == 1 for _done, total, _detail in calls)


def test_canonical_build_merges_legacy_marc_claims() -> None:
    from converter.wikidata.item_models import WikidataItem, WikidataStatement

    manuscript = _manuscript_entity()
    legacy = WikidataItem(
        local_id="legacy-ms",
        entity_type="manuscript",
        records=["990001"],
        labels={"he": "כתב יד"},
        statements=[
            WikidataStatement(property_id="P31", value="Q87167", value_type="item"),
            WikidataStatement(property_id="P3959", value="990001", value_type="string"),
            WikidataStatement(property_id="P571", value="+1600-00-00T00:00:00Z", value_type="time"),
            WikidataStatement(property_id="P407", value="Q9288", value_type="item"),
            WikidataStatement(property_id="P217", value="Heb. 1", value_type="string"),
            WikidataStatement(property_id="P186", value="Q226697", value_type="item"),
        ],
    )
    result = build_canonical_studio_result(
        [manuscript],
        reconcile=False,
        legacy_native_items=[legacy],
    )
    assert result["summary"]["legacy_enriched"] is True
    item = result["items"][0]
    pids = {s.get("property") or s.get("property_id") for s in item["statements"]}
    assert {"P571", "P407", "P217", "P186"} <= pids
    assert item["projection_source"] == "hmo_wikibase+marc"


def test_canonical_final_gate_drops_identifierless_person() -> None:
    from converter.wikidata.item_models import WikidataItem, WikidataStatement

    invalid = WikidataItem(
        local_id="person:identifierless",
        entity_type="person",
        labels={"en": "Aaron"},
        statements=[
            WikidataStatement(
                property_id="P1559",
                value="אהרן",
                value_type="monolingualtext",
            ),
        ],
    )
    with patch(
        "app.pipeline.hmo_canonical_wikidata.native_items_from_hmo",
        return_value=[invalid],
    ):
        result = build_canonical_studio_result([], reconcile=False)
    assert result["items"] == []
    assert result["summary"]["total_items"] == 0


def test_canonical_build_rejects_an_ancestor_identifier_despite_shared_names() -> None:
    person = _person_entity(
        local_id="QDraft_Person",
        labels={"he": "יוסף בן סעדיה בן יוסף בן דוד אבהר"},
        authority_evidence=[{
            "source": "mazal",
            "mazal_id": "987007300794605171",
            "accepted": True,
            "name_type": "Personal",
            "preferred_name_heb": "דנן, סעדיה בן יוסף",
            "preferred_name_lat": "Ibn Danan, Seʻadyah ben Yosef",
            "role": "scribe",
        }],
    )

    result = build_canonical_studio_result([person], reconcile=False)

    assert result["items"] == []


def test_canonical_build_coalesces_people_with_a_shared_strong_identity() -> None:
    from app.pipeline.wikidata_export_quality_gate import wikidata_export_quality_findings
    from converter.wikidata.item_models import WikidataItem, WikidataStatement

    first = WikidataItem(
        local_id="QDraft_Person_29",
        entity_type="person",
        labels={"en": "A person"},
        statements=[
            WikidataStatement(property_id="P31", value="Q5", value_type="item"),
            WikidataStatement(
                property_id="P8189",
                value="987007507328605171",
                value_type="external-id",
            ),
        ],
    )
    second = WikidataItem(
        local_id="QDraft_Person_150",
        entity_type="person",
        labels={"en": "A person"},
        statements=[
            WikidataStatement(property_id="P31", value="Q5", value_type="item"),
            WikidataStatement(
                property_id="P8189",
                value="987007507328605171",
                value_type="external-id",
            ),
        ],
    )
    with patch(
        "app.pipeline.hmo_canonical_wikidata.native_items_from_hmo",
        return_value=[first, second],
    ):
        result = build_canonical_studio_result([], reconcile=False, return_native=True)

    native_items = result["native_items"]
    assert native_items is not None
    assert [item.local_id for item in native_items] == ["QDraft_Person_150"]
    assert result["summary"]["strong_identity_persons_coalesced"] == 1
    assert not [
        finding
        for finding in wikidata_export_quality_findings(native_items)
        if finding.code == "STRONG_EXTERNAL_ID_COLLISION"
    ]


def test_canonical_final_gate_recovers_viaf_evidence_before_drop() -> None:
    from converter.wikidata.item_models import WikidataItem, WikidataStatement

    recoverable = WikidataItem(
        local_id="Person_viaf_evidence",
        entity_type="person",
        labels={"en": "Author"},
        statements=[
            WikidataStatement(
                property_id="P1559",
                value="מחבר",
                value_type="monolingualtext",
            ),
        ],
        authority_evidence=[{
            "viaf_uri": "https://viaf.org/viaf/123456789",
            "name_type": "Personal",
        }],
    )
    with patch(
        "app.pipeline.hmo_canonical_wikidata.native_items_from_hmo",
        return_value=[recoverable],
    ):
        result = build_canonical_studio_result([], reconcile=False)
    assert len(result["items"]) == 1
    pids = {
        stmt.get("property") or stmt.get("property_id")
        for stmt in result["items"][0]["statements"]
    }
    assert "P214" in pids


def test_native_claims_stamp_viaf_from_viaf_id_field() -> None:
    person = _person_entity(
        authority_evidence=[{"kind": "viaf", "viaf_id": "123456789", "accepted": True}],
    )
    claims = native_wikidata_claims(person)
    assert {"property": "P214", "value": "123456789"} in claims
    items = native_items_from_hmo([person])
    assert len(items) == 1
    assert any(s.property_id == "P214" and s.value == "123456789" for s in items[0].statements)


def test_canonical_summary_reports_soft_reject_identity_strip() -> None:
    """Regression: summary must not reference a renamed local (NameError on assemble)."""
    result = build_canonical_studio_result([], reconcile=False)
    summary = result["summary"]
    assert "unconfirmed_person_identity_suppressed" in summary
    assert "identifierless_after_soft_reject" in summary
    assert summary["unconfirmed_person_identity_suppressed"] == 0


def test_canonical_fingerprint_changes_with_enrichment_salt() -> None:
    entity = _manuscript_entity()
    assert canonical_wikidata_fingerprint([entity]) != canonical_wikidata_fingerprint(
        [entity], enrichment_fingerprint="marc-v1",
    )


def test_uploadable_filter_excludes_internal_graph_nodes_and_unidentified_persons() -> None:
    manuscript = _manuscript_entity()
    person = _person_entity()
    codicological = normalize_live_entity({
        "local_id": "CU_1",
        "source_uri": "https://w3id.org/mhm/ontology#CU_1",
        "wikibase_id": "Q77",
        "entity_type": "Codicological_Unit",
    })
    unidentified = normalize_live_entity({
        "local_id": "Person_unknown",
        "source_uri": "https://w3id.org/mhm/ontology#Person_unknown",
        "wikibase_id": "Q88",
        "entity_type": "E21_Person",
        "labels": {"en": "Unknown"},
    })
    uploadable = uploadable_entities_from_hmo([manuscript, person, codicological, unidentified])
    assert [entity.local_id for entity in uploadable] == ["QDraft_MS_990001", "Person_A"]


def test_native_claims_map_hmo_properties_and_control_numbers() -> None:
    manuscript = _manuscript_entity(
        claims=[
            {"property_uri": "https://w3id.org/mhm/ontology#shelfmark", "value": "Heb. 4"},
            {
                "property_uri": "https://w3id.org/mhm/ontology#has_author",
                "wikidata_value": "https://www.wikidata.org/entity/Q42",
                "value_type": "wikibase-item",
            },
            {
                "property_id": "P12",
                "target_qid": "Q1252",
                "value_type": "wikibase-item",
            },
        ],
    )
    claims = native_wikidata_claims(manuscript)
    assert {"property": "P3959", "value": "990001"} in claims
    assert {"property": "P217", "value": "Heb. 4", "value_type": "string"} in claims
    assert {"property": "P31", "value": "Q87167"} in claims
    # Manuscript must never emit P50; bare project QIDs must never leak.
    assert not any(c["property"] == "P50" for c in claims)
    assert not any(c["value"] == "Q1252" for c in claims)


def test_native_claims_map_project_pid_via_ontology_ledger() -> None:
    manuscript = _manuscript_entity(
        claims=[{"property_id": "P7", "value": "Ms. Or. 12"}],
    )
    claims = native_wikidata_claims(
        manuscript,
        ontology_uri_by_project_pid={
            "P7": "https://w3id.org/mhm/ontology#shelfmark",
        },
    )
    assert {"property": "P217", "value": "Ms. Or. 12", "value_type": "string"} in claims


def test_existing_qid_reads_identifier_field_from_evidence() -> None:
    person = _person_entity(
        authority_evidence=[{"kind": "wikidata", "identifier": "Q1218", "accepted": True}],
    )
    items = native_items_from_hmo([person])
    assert len(items) == 1
    assert items[0].existing_qid == "Q1218"
    assert items[0].entity_type == "person"


def test_descriptions_drop_offline_boilerplate_and_use_marc_when_available() -> None:
    manuscript = _manuscript_entity()
    context = canonical_studio_context(
        marc_records=[{
            "_control_number": "990001",
            "languages": ["heb"],
            "dates": {"original_string": "16th century"},
            "script_type": "sephardi",
            "materials": ["parchment"],
        }],
    )
    items = native_items_from_hmo([manuscript], context=context)
    description = items[0].descriptions["en"]
    assert "Offline" not in description
    assert "draft" not in description.lower()
    assert "16th century" in description
    assert "parchment" in description
    assert description.startswith("Hebrew manuscript")


def test_summarized_production_rolls_onto_manuscript_claims() -> None:
    manuscript = _manuscript_entity()
    production = normalize_live_entity({
        "local_id": "Prod_1",
        "source_uri": "https://w3id.org/mhm/ontology#Prod_1",
        "wikibase_id": "Q7001",
        "entity_type": "E12_Production",
        "control_numbers": ["990001"],
        "claims": [
            {
                "property_uri": "https://w3id.org/mhm/ontology#has_date_of_creation",
                "value": "1600",
            },
            {
                "property_uri": "https://w3id.org/mhm/ontology#has_location_of_creation",
                "wikidata_value": "https://www.wikidata.org/entity/Q1218",
                "value_type": "wikibase-item",
            },
            {
                "property_uri": "https://w3id.org/mhm/ontology#has_scribe",
                "wikidata_value": "https://www.wikidata.org/entity/Q42",
                "value_type": "wikibase-item",
            },
        ],
    })
    claims = native_wikidata_claims(manuscript, rollup_sources=[production])
    assert {"property": "P571", "value": "1600", "value_type": "string"} in claims
    assert {"property": "P1071", "value": "Q1218", "value_type": "wikibase-item"} in claims
    assert {"property": "P11603", "value": "Q42", "value_type": "wikibase-item"} in claims
    assert not any(c["property"] == "P50" for c in claims)


def test_codicological_unit_alone_is_not_a_studio_item() -> None:
    cu = normalize_live_entity({
        "local_id": "CU_rollup",
        "source_uri": "https://w3id.org/mhm/ontology#CU_rollup",
        "wikibase_id": "Q77",
        "entity_type": "Codicological_Unit",
        "control_numbers": ["990001"],
        "claims": [
            {
                "property_uri": "https://w3id.org/mhm/ontology#has_number_of_folios",
                "value": "120",
            },
        ],
    })
    manuscript = _manuscript_entity()
    uploadable = uploadable_entities_from_hmo([manuscript, cu])
    assert [entity.local_id for entity in uploadable] == ["QDraft_MS_990001"]
    items = native_items_from_hmo([manuscript, cu])
    folio_claims = [s for s in items[0].statements if s.property_id == "P1104"]
    assert folio_claims
    assert folio_claims[0].value == "120"


def test_fingerprint_changes_when_rolled_up_claim_changes() -> None:
    manuscript = _manuscript_entity()
    production = normalize_live_entity({
        "local_id": "Prod_fp",
        "source_uri": "https://w3id.org/mhm/ontology#Prod_fp",
        "wikibase_id": "Q7002",
        "entity_type": "E12_Production",
        "control_numbers": ["990001"],
        "claims": [
            {
                "property_uri": "https://w3id.org/mhm/ontology#has_date_of_creation",
                "value": "1700",
            },
        ],
    })
    without = canonical_wikidata_fingerprint([manuscript])
    with_prod = canonical_wikidata_fingerprint([manuscript, production])
    assert without != with_prod


def test_manuscript_bridge_statements_include_p2888_and_p973() -> None:
    items = native_items_from_hmo([_manuscript_entity()])
    props = {stmt.property_id for stmt in items[0].statements}
    assert "P2888" in props
    assert "P973" in props
    bridges = [
        stmt.value
        for stmt in items[0].statements
        if stmt.property_id in ("P2888", "P973")
    ]
    assert bridges
    assert all(str(v).endswith("/wiki/Item:Q9001") for v in bridges)


def test_manuscript_bridge_rewrites_ontology_iri_p2888() -> None:
    manuscript = _manuscript_entity(
        claims=[
            {
                "wikidata_property": "P2888",
                "value": "https://w3id.org/mhm/ontology#MS_990001",
                "datatype": "url",
            }
        ]
    )
    items = native_items_from_hmo([manuscript])
    p2888 = [s.value for s in items[0].statements if s.property_id == "P2888"]
    assert p2888 == ["https://mhm-hmo.wikibase.cloud/wiki/Item:Q9001"]
    assert "https://w3id.org/mhm/ontology#MS_990001" not in p2888


def test_build_summary_reports_rollup_counts() -> None:
    manuscript = _manuscript_entity()
    production = normalize_live_entity({
        "local_id": "Prod_sum",
        "source_uri": "https://w3id.org/mhm/ontology#Prod_sum",
        "wikibase_id": "Q7003",
        "entity_type": "E12_Production",
        "control_numbers": ["990001"],
        "claims": [],
    })
    result = build_canonical_studio_result([manuscript, production], reconcile=False)
    assert result["summary"]["rolled_up_entities"] == 1
    assert result["summary"]["summarized_hmo_nodes"] == 1
    assert all(
        item["entity_type"] in PUBLIC_WIKIDATA_ENTITY_TYPES
        for item in result["items"]
    )


def test_filter_public_wikidata_items_drops_hmo_classes() -> None:
    rows = [
        {"local_id": "ms1", "entity_type": "manuscript"},
        {"local_id": "cu1", "entity_type": "Codicological_Unit"},
        {"local_id": "p1", "entity_type": "E21_Person"},
        {"local_id": "w1", "entity_type": "work"},
    ]
    filtered = filter_public_wikidata_items(rows, source="canonical")
    assert [row["local_id"] for row in filtered] == ["ms1", "w1"]


def test_studio_cache_has_non_public_items_detects_stale_canonical_cache() -> None:
    rows = [
        {"local_id": "ms1", "entity_type": "manuscript"},
        {"local_id": "view1", "entity_type": "PhilologicalView"},
    ]
    assert studio_cache_has_non_public_items(rows, source="canonical") is True
    assert studio_cache_has_non_public_items(rows, source="legacy") is False


def test_canonical_person_labels_uninvert_and_route_script() -> None:
    person = _person_entity(labels={"he": "מלינובסקי, יוסף בן מרדכי"})
    items = native_items_from_hmo([person])
    assert len(items) == 1
    assert items[0].labels.get("he") == "יוסף בן מרדכי מלינובסקי"
    assert "en" not in items[0].labels or not any(
        "\u0590" <= c <= "\u05ff" for c in items[0].labels.get("en", "")
    )
    assert "מלינובסקי, יוסף בן מרדכי" in (items[0].aliases.get("he") or [])


def test_canonical_manuscript_en_label_uses_shelfmark_not_hebrew_title() -> None:
    manuscript = _manuscript_entity(
        labels={"en": '"גלא עמיקתא (חלק א, ב)."', "he": "גלא עמיקתא (חלק א, ב)"},
        claims=[{"property_uri": "https://w3id.org/mhm/ontology#shelfmark", "value": "Heb. 8° 1234"}],
    )
    context = canonical_studio_context(
        marc_records=[{
            "_control_number": "990001",
            "title": "גלא עמיקתא (חלק א, ב)",
            "shelfmark": "Heb. 8° 1234",
        }],
    )
    items = native_items_from_hmo([manuscript], context=context)
    # A manuscript's label is a designation, not the title of a text inside it —
    # the MARC 245 stays searchable as an alias (Rule W-164).
    assert items[0].labels["he"] == "כתב יד עברי, Heb. 8° 1234"
    assert "גלא עמיקתא (חלק א, ב)" in items[0].aliases["he"]
    # No holder is attested on this record, so the label carries the shelfmark
    # alone. "Jerusalem, NLI" here would be an invented owner (Rule W-161).
    assert items[0].labels["en"] == "Heb. 8° 1234"
    assert not any("\u0590" <= c <= "\u05ff" for c in items[0].labels["en"])


def test_canonical_latin_title_does_not_land_in_he_label() -> None:
    manuscript = _manuscript_entity(
        labels={"he": "Meir Netiv in Latin.", "en": "Meir Netiv in Latin."},
        claims=[{"property_uri": "https://w3id.org/mhm/ontology#shelfmark", "value": "Ms. Or. 9"}],
    )
    context = canonical_studio_context(
        marc_records=[{
            "_control_number": "990001",
            "title": "Meir Netiv in Latin.",
            "shelfmark": "Ms. Or. 9",
        }],
    )
    items = native_items_from_hmo([manuscript], context=context)
    assert items[0].labels["en"] == "Ms. Or. 9"
    assert "he" not in items[0].labels or any(
        "\u0590" <= c <= "\u05ff" for c in items[0].labels.get("he", "א")
    )


def test_canonical_work_stamps_505_evidence_and_drops_unevidenced_creates() -> None:
    work_ok = normalize_live_entity({
        "local_id": "Work_505",
        "source_uri": "https://w3id.org/mhm/ontology#Work_505",
        "wikibase_id": "Q5051",
        "entity_type": "F1_Work",
        "labels": {"he": "סדור מנהג קרפנטרץ לראש השנה"},
        "control_numbers": ["990001"],
    })
    work_bad = normalize_live_entity({
        "local_id": "Work_orphan",
        "source_uri": "https://w3id.org/mhm/ontology#Work_orphan",
        "wikibase_id": "Q5052",
        "entity_type": "F1_Work",
        "labels": {"he": "יצירה ללא מקור"},
        "control_numbers": ["990001"],
    })
    context = canonical_studio_context(
        marc_records=[{
            "_control_number": "990001",
            "title": "קובץ פיוטים",
            "contents": [{"title": "סדור מנהג קרפנטרץ לראש השנה", "folio": "1r", "sequence": 1}],
        }],
    )
    items = native_items_from_hmo([work_ok, work_bad], context=context)
    assert [item.local_id for item in items] == ["Work_505"]
    evidence = items[0].work_candidate_evidence
    assert evidence and evidence[0]["accepted"] is True
    assert evidence[0]["reason"] == "named_work_in_505"
    assert evidence[0]["source_record_id"] == "990001"
    assert items[0].labels.get("he") == "סדור מנהג קרפנטרץ לראש השנה"
    assert "en" not in items[0].labels


def test_canonical_person_label_drops_manuscript_scope_suffix() -> None:
    person = _person_entity(labels={"he": "אברהם (MS 990001)"})

    items = native_items_from_hmo([person])

    assert items[0].labels["he"] == "אברהם"


def test_canonical_build_resolves_refs_after_dropping_invalid_person() -> None:
    from converter.wikidata.item_models import WikidataItem, WikidataStatement

    manuscript = WikidataItem(
        local_id="MS_1",
        entity_type="manuscript",
        records=["990001"],
        statements=[
            WikidataStatement(property_id="P3959", value="990001", value_type="string"),
            WikidataStatement(
                property_id="P3342",
                value="__LOCAL:Person_invalid",
                value_type="item",
            ),
        ],
    )
    invalid_person = WikidataItem(
        local_id="Person_invalid",
        entity_type="person",
        labels={"en": "Unknown"},
    )

    with patch(
        "app.pipeline.hmo_canonical_wikidata.native_items_from_hmo",
        return_value=[manuscript, invalid_person],
    ):
        result = build_canonical_studio_result([], reconcile=False)

    statements = result["items"][0]["statements"]
    assert not any(
        str(statement.get("value") or "").startswith("__LOCAL:")
        for statement in statements
    )


def test_canonical_build_drops_person_with_hard_authority_date_conflict() -> None:
    from converter.wikidata.item_models import WikidataItem, WikidataStatement

    person = WikidataItem(
        local_id="Person_modern",
        entity_type="person",
        records=["990001"],
        labels={"en": "Modern Person"},
        statements=[
            WikidataStatement(property_id="P31", value="Q5", value_type="item"),
            WikidataStatement(
                property_id="P8189",
                value="987000000000000001",
                value_type="external-id",
            ),
            WikidataStatement(
                property_id="P569",
                value="+1956-00-00T00:00:00Z",
                value_type="time",
            ),
        ],
        authority_evidence=[
            {"kind": "mazal", "mazal_id": "987000000000000001"},
        ],
    )
    context = canonical_studio_context(
        marc_records=[{"_control_number": "990001", "dates": {"year": 1672}}],
        approved_matches=[{
            "control_number": "990001",
            "entity_text": "Modern Person",
            "role": "signatory",
            "mazal_id": "987000000000000001",
            "payload": {
                "birth_year": 1956,
                "guard_flags": ["modern_person"],
            },
        }],
    )

    result = build_canonical_studio_result(
        [], context=context, reconcile=False, legacy_native_items=[person],
    )

    assert result["items"] == []
    assert result["summary"]["conflicted_persons_dropped"] == 1


def test_canonical_build_drops_broad_main_subject_claims() -> None:
    from converter.wikidata.item_models import WikidataItem, WikidataStatement

    manuscript = _manuscript_entity()
    legacy = WikidataItem(
        local_id="legacy-ms",
        entity_type="manuscript",
        records=["990001"],
        statements=[
            WikidataStatement(property_id="P3959", value="990001", value_type="string"),
            WikidataStatement(property_id="P921", value="Q7325", value_type="item"),
        ],
    )

    result = build_canonical_studio_result(
        [manuscript], reconcile=False, legacy_native_items=[legacy],
    )

    assert not any(
        statement.get("property_id") == "P921"
        and statement.get("value") == "Q7325"
        for statement in result["items"][0]["statements"]
    )


def test_canonical_work_with_existing_qid_kept_without_marc_join() -> None:
    work = normalize_live_entity({
        "local_id": "Work_qid",
        "source_uri": "https://w3id.org/mhm/ontology#Work_qid",
        "wikibase_id": "Q5053",
        "entity_type": "F1_Work",
        "labels": {"he": "תנ״ך"},
        "authority_evidence": [
            {"kind": "wikidata", "identifier": "Q83367", "accepted": True},
        ],
    })
    items = native_items_from_hmo([work])
    assert len(items) == 1
    assert items[0].existing_qid == "Q83367"
    assert items[0].work_candidate_evidence[0]["accepted"] is True


def test_canonical_main_245_work_recovered_with_marc_title_evidence() -> None:
    work = normalize_live_entity({
        "local_id": "Work_245",
        "source_uri": "https://w3id.org/mhm/ontology#Work_245",
        "wikibase_id": "Q6100",
        "entity_type": "F1_Work",
        "labels": {"he": "סדור מנהג קרפנטרץ לראש השנה"},
        "control_numbers": ["990001792890205171"],
    })
    context = canonical_studio_context(
        marc_records=[{
            "_control_number": "990001792890205171",
            "title": "סדור מנהג קרפנטרץ לראש השנה",
            "authors": ["יוסף בן מרדכי"],
            "shelfmark": "Heb. 8° 1",
        }],
    )
    items = native_items_from_hmo([work], context=context)
    assert len(items) == 1
    assert items[0].work_candidate_evidence[0]["accepted"] is True
    assert items[0].work_candidate_evidence[0]["reason"] in {
        "marc_title_author", "marc_245_title",
    }


def test_canonical_work_carries_approved_marc_author_claim() -> None:
    work = normalize_live_entity({
        "local_id": "Work_author",
        "source_uri": "https://w3id.org/mhm/ontology#Work_author",
        "wikibase_id": "Q6104",
        "entity_type": "F1_Work",
        "labels": {"he": "מנחת יהודה"},
        "control_numbers": ["990001238980205171"],
    })
    context = canonical_studio_context(
        marc_records=[{
            "_control_number": "990001238980205171",
            "title": "מנחת יהודה : פרוש על שמואל, מלכים וישעיהו",
        }],
        approved_matches=[{
            "control_number": "990001238980205171",
            "entity_text": "חנין, יהודה בן יעקב",
            "entity_kind": "person",
            "role": "author",
            "approved": True,
        }],
    )
    items = native_items_from_hmo([work], context=context)
    author_claims = [
        statement for statement in items[0].statements
        if statement.property_id in {"P50", "P2093"}
    ]
    assert [(claim.property_id, claim.value) for claim in author_claims] == [
        ("P2093", "חנין, יהודה בן יעקב"),
    ]
    assert author_claims[0].references


def test_canonical_work_replaces_attributed_author_with_primary_author() -> None:
    work = normalize_live_entity({
        "local_id": "Work_attributed",
        "source_uri": "https://w3id.org/mhm/ontology#Work_attributed",
        "wikibase_id": "Q6105",
        "entity_type": "F1_Work",
        "labels": {"he": "חזוק אמונה"},
        "control_numbers": ["990001379460205171"],
        "claims": [{
            "wikidata_property": "P2093",
            "property_id": "P2093",
            "value": "מולכו, שלמה",
            "datatype": "string",
        }],
    })
    context = canonical_studio_context(
        marc_records=[{
            "_control_number": "990001379460205171",
            "title": "חזוק אמונה",
            "authors": [{"name": "יצחק בן אברהם", "role": "author"}],
        }],
        approved_matches=[
            {
                "control_number": "990001379460205171",
                "entity_text": "מולכו, שלמה",
                "role": "attributed author",
                "approved": True,
            },
            {
                "control_number": "990001379460205171",
                "entity_text": "יצחק בן אברהם",
                "role": "author",
                "approved": True,
            },
        ],
    )

    items = native_items_from_hmo([work], context=context)
    author_claims = [
        statement for statement in items[0].statements
        if statement.property_id in {"P50", "P2093"}
    ]
    assert [(claim.property_id, claim.value) for claim in author_claims] == [
        ("P2093", "יצחק בן אברהם"),
    ]


def test_canonical_work_drops_title_fragment_when_record_has_no_author() -> None:
    work = normalize_live_entity({
        "local_id": "Work_title_fragment_author",
        "source_uri": "https://w3id.org/mhm/ontology#Work_title_fragment_author",
        "wikibase_id": "Q6107",
        "entity_type": "F1_Work",
        "labels": {"he": "סדור מנהג קרפנטרץ לראש השנה"},
        "control_numbers": ["990001830400205171"],
        "claims": [{
            "wikidata_property": "P2093",
            "property_id": "P2093",
            "value": "ראש השנה",
            "datatype": "string",
        }],
    })
    context = canonical_studio_context(
        marc_records=[{
            "_control_number": "990001830400205171",
            "title": "סדור מנהג קרפנטרץ לראש השנה",
            "authors": [],
        }],
    )

    items = native_items_from_hmo([work], context=context)
    result = build_canonical_studio_result(
        [work], context=context, reconcile=False, legacy_native_items=items,
    )

    result_work = next(item for item in result["items"] if item["entity_type"] == "work")
    assert not any(
        statement["property_id"] == "P2093"
        for statement in result_work["statements"]
    )


def test_canonical_context_recovers_approved_contents_author() -> None:
    work = normalize_live_entity({
        "local_id": "Work_contents_author",
        "source_uri": "https://w3id.org/mhm/ontology#Work_contents_author",
        "wikibase_id": "Q6108",
        "entity_type": "F1_Work",
        "labels": {"he": "פיוטים לפורים ולפסח"},
        "control_numbers": ["990001830400205171"],
        "claims": [{
            "wikidata_property": "P2093",
            "property_id": "P2093",
            "value": "פורים ולפסח",
            "datatype": "string",
        }],
    })
    context = canonical_studio_context(
        marc_records=[{
            "_control_number": "990001830400205171",
            "title": "קובץ פיוטים",
        }],
        entities_by_cn={
            "990001830400205171": [
                {
                    "source": "contents_ner",
                    "type": "WORK",
                    "text": "פיוטים לפורים ולפסח",
                    "start": 0,
                    "end": 20,
                    "approved": True,
                },
                {
                    "source": "contents_ner",
                    "type": "WORK_AUTHOR",
                    "text": "יהודה הלוי",
                    "start": 21,
                    "end": 31,
                    "approved": True,
                },
            ],
        },
    )

    items = native_items_from_hmo([work], context=context)
    result = build_canonical_studio_result(
        [work], context=context, reconcile=False, legacy_native_items=items,
    )

    result_work = next(item for item in result["items"] if item["entity_type"] == "work")
    assert [
        statement["value"]
        for statement in result_work["statements"]
        if statement["property_id"] == "P2093"
    ] == ["יהודה הלוי"]


def test_canonical_merge_removes_non_primary_work_author() -> None:
    from converter.wikidata.item_models import WikidataItem, WikidataStatement

    work = normalize_live_entity({
        "local_id": "Work_merged_author",
        "source_uri": "https://w3id.org/mhm/ontology#Work_merged_author",
        "wikibase_id": "Q6106",
        "entity_type": "F1_Work",
        "labels": {"he": "חזוק אמונה"},
        "control_numbers": ["990001379460205171"],
    })
    legacy = WikidataItem(
        local_id="legacy-work-merged-author",
        entity_type="work",
        records=["990001379460205171"],
        labels={"he": "חזוק אמונה"},
        statements=[
            WikidataStatement(
                property_id="P2093",
                value="מולכו, שלמה",
                value_type="string",
            ),
            WikidataStatement(
                property_id="P2093",
                value="יצחק בן אברהם",
                value_type="string",
            ),
        ],
    )
    context = canonical_studio_context(
        marc_records=[{
            "_control_number": "990001379460205171",
            "title": "חזוק אמונה",
            "authors": [{"name": "יצחק בן אברהם", "role": "author"}],
        }],
        approved_matches=[{
            "control_number": "990001379460205171",
            "entity_text": "יצחק בן אברהם",
            "role": "author",
            "approved": True,
        }],
    )

    result = build_canonical_studio_result(
        [work],
        context=context,
        reconcile=False,
        legacy_native_items=[legacy],
    )
    item = next(row for row in result["items"] if row["entity_type"] == "work")
    author_claims = [
        statement for statement in item["statements"]
        if statement["property_id"] in {"P50", "P2093"}
    ]
    assert [(claim["property_id"], claim["value"]) for claim in author_claims] == [
        ("P2093", "יצחק בן אברהם"),
    ]


def test_canonical_work_ms_scope_suffix_still_matches_245() -> None:
    work = normalize_live_entity({
        "local_id": "Work_scope",
        "source_uri": "https://w3id.org/mhm/ontology#Work_scope",
        "wikibase_id": "Q6101",
        "entity_type": "F1_Work",
        "labels": {"he": "אב הרחמים (MS 990000856010205171)"},
        "control_numbers": ["990000856010205171"],
    })
    context = canonical_studio_context(
        marc_records=[{
            "_control_number": "990000856010205171",
            "title": "אב הרחמים",
        }],
    )
    items = native_items_from_hmo([work], context=context)
    assert len(items) == 1
    assert items[0].work_candidate_evidence[0]["reason"] == "marc_245_title"


def test_collective_scripture_label_does_not_resolve_without_marc() -> None:
    work = normalize_live_entity({
        "local_id": "Work_tanakh",
        "source_uri": "https://w3id.org/mhm/ontology#Work_tanakh",
        "wikibase_id": "Q6102",
        "entity_type": "F1_Work",
        "labels": {"he": 'תנ"ך'},
    })
    items = native_items_from_hmo([work])
    assert items == []


def test_canonical_placeholder_245_work_still_dropped() -> None:
    work = normalize_live_entity({
        "local_id": "Work_kovetz",
        "source_uri": "https://w3id.org/mhm/ontology#Work_kovetz",
        "wikibase_id": "Q6103",
        "entity_type": "F1_Work",
        "labels": {"he": "קובץ."},
        "control_numbers": ["990099"],
    })
    context = canonical_studio_context(
        marc_records=[{"_control_number": "990099", "title": "קובץ."}],
    )
    assert native_items_from_hmo([work], context=context) == []


def test_build_canonical_result_has_no_blocking_label_or_work_errors() -> None:
    from converter.wikidata.item_validator import validate_item

    manuscript = _manuscript_entity(
        labels={"he": "שער שברי לוחות"},
        claims=[{"property_uri": "https://w3id.org/mhm/ontology#shelfmark", "value": "Heb. 4° 1"}],
    )
    person = _person_entity(labels={"he": "כרמי, ישראל בן יוסף"})
    work = normalize_live_entity({
        "local_id": "Work_ok",
        "source_uri": "https://w3id.org/mhm/ontology#Work_ok",
        "wikibase_id": "Q5054",
        "entity_type": "F1_Work",
        "labels": {"he": "מלאכת שלמה"},
        "control_numbers": ["990001"],
    })
    context = canonical_studio_context(
        marc_records=[{
            "_control_number": "990001",
            "title": "שער שברי לוחות",
            "shelfmark": "Heb. 4° 1",
            "contents": [{"title": "מלאכת שלמה"}],
        }],
    )
    result = build_canonical_studio_result(
        [manuscript, person, work], context=context, reconcile=False, return_native=True,
    )
    assert result["summary"]["total_items"] == 3
    for item in result["native_items"] or []:
        codes = {issue.code for issue in validate_item(item)}
        assert "EN_LABEL_IS_HEBREW" not in codes
        assert "INVERTED_NAME_LABEL" not in codes
        assert "HE_LABEL_IS_LATIN" not in codes
        assert "WORK_WITHOUT_SOURCE_EVIDENCE" not in codes
    for row in result["items"]:
        issues = row.get("validation_issues") or []
        codes = {str(i.get("code")) for i in issues}
        assert "EN_LABEL_IS_HEBREW" not in codes
        assert "INVERTED_NAME_LABEL" not in codes
        assert "WORK_WITHOUT_SOURCE_EVIDENCE" not in codes


def test_full_canonical_chain_has_no_legacy_authority_dependency() -> None:
    from app.pipeline.hmo_canonical_rdf import graph_from_canonical_entities

    entity = _person_entity(
        labels={"en": "Jerusalem", "he": "ירושלים"},
        descriptions={"en": "Historic place"},
        authority_evidence=[
            {"kind": "mazal", "identifier": "987007270341205171", "accepted": True},
        ],
        claims=[
            {
                "property_uri": "https://w3id.org/mhm/ontology#instance_of",
                "wikidata_property": "P31",
                "value_type": "wikibase-item",
                "target_qid": "Q515",
                "value": "Q515",
            },
        ],
    )
    graph = graph_from_canonical_entities([entity])
    candidates = wikidata_candidates_from_hmo([entity])
    assert len(graph) > 0
    assert candidates[0]["hmo_wikibase_id"] == "Q1252"
    assert {"property": "P31", "value": "Q515", "value_type": "wikibase-item"} in native_wikidata_claims(entity)
    assert "LAST\tP31\tQ515" in quickstatements_from_canonical([entity])


@pytest.mark.parametrize("pooled", [False, True])
def test_final_projection_applies_source_choice_without_reusing_the_pooled_person(pooled):
    from copy import deepcopy
    from app.pipeline.wikidata_person_authority_proof import PersonProofs
    from app.pipeline.wikidata_person_identity_choice import make_choice

    cn = "990001028160205171"
    source = _person_entity(
        labels={"he": "סעדיה בן שלמה"}, control_numbers=[cn],
        authority_evidence=[{"kind": "wikidata", "identifier": "Q20", "accepted": True},
                            {"kind": "mazal", "identifier": "987007507328605171", "accepted": True}],
        claims=[{"wikidata_property": "P8189", "property_id": "P8189",
                 "value": "987007507328605171", "datatype": "external-id"}],
    )

    entities = [source]
    records = [{"001": cn, "700$a": "סעדיה בן שלמה"}]
    if pooled:
        other = "990001028170205171"
        entities.append(_person_entity(
            local_id="Person_B", source_uri="https://w3id.org/mhm/ontology#Person_B",
            wikibase_id="Q1253", labels={"he": "סעדיה בן שלמה"}, control_numbers=[other],
            authority_evidence=[{"kind": "mazal", "identifier": "987007507328605171", "accepted": True}],
            claims=[{"wikidata_property": "P8189", "property_id": "P8189",
                     "value": "987007507328605171", "datatype": "external-id"}],
        ))
        records.append({"001": other, "700$a": "סעדיה בן שלמה"})
    context = canonical_studio_context(marc_records=records)
    baseline = build_canonical_studio_result(entities, context=context, reconcile=False)["items"][0]
    assert len(baseline["records"]) == (2 if pooled else 1)
    before = deepcopy(source.to_dict())
    choice = make_choice(
        baseline, source.to_dict(), context.marc_by_cn,
        {"qid": "Q100", "authority_id": "987007507328605171", "unique": True,
         "revision": 21, "entity_sha256": "b" * 64},
        control_numbers=[cn], expected_qid=baseline["existing_qid"],
        expected_fingerprint=source.source_fingerprint, approved=True,
    )
    context.person_proofs = PersonProofs()
    result = build_canonical_studio_result(
        entities, context=context, reconcile=False,
        overrides={source.local_id: {"person_identity_choice": choice, "approved": True}},
    )["items"][0]
    assert result["existing_qid"] == "Q100"
    assert result["records"] == [cn]
    assert {s["property_id"] for s in result["statements"]} == {"P31", "P8189"}
    assert source.to_dict() == before


def test_person_description_drops_the_joined_role_and_manuscript_list() -> None:
    description = (
        "Person (contributor) linked to manuscript 990000593730205171 · "
        "Person (scribe) linked to manuscript 990000593730205171 · "
        "Person (contributor) linked to manuscript 990001088900205171 · "
        "Person (scribe) linked to manuscript 990001088900205171 · Person…"
    )
    entity = _person_entity(descriptions={"en": description})
    before = dict(entity.descriptions)
    items = native_items_from_hmo([entity])
    assert items[0].descriptions == {"en": "person associated with Hebrew manuscripts"}
    assert entity.descriptions == before
    assert native_items_from_hmo([entity])[0].descriptions == items[0].descriptions


def test_person_description_preserves_a_specific_biographical_description() -> None:
    entity = _person_entity(descriptions={"en": "Yemeni scribe of Hebrew manuscripts"})
    assert native_items_from_hmo([entity])[0].descriptions == {
        "en": "Yemeni scribe of Hebrew manuscripts",
    }


def test_person_description_drops_a_named_role_and_manuscript_list() -> None:
    description = (
        "Person 'Camillo Jagel' (censor) linked to manuscript 990000961800205171 · "
        "Person 'Camillo Jagel' (censor) linked to manuscript 990001135400205171 · "
        "Person 'Camillo Jagel'…"
    )
    entity = _person_entity(descriptions={"en": description})
    before = entity.to_dict()

    item = native_items_from_hmo([entity])[0]

    assert item.descriptions == {"en": "person associated with Hebrew manuscripts"}
    assert entity.to_dict() == before


def test_copyright_status_is_always_public_domain() -> None:
    entity = _manuscript_entity(claims=[{
        "wikidata_property": "P6216", "value": "Q141754941", "datatype": "wikibase-item",
    }])

    result = build_canonical_studio_result([entity], context=None, reconcile=False)

    item = next(row for row in result["items"] if row["entity_type"] == "manuscript")
    copyright_values = [s["value"] for s in item["statements"] if s["property"] == "P6216"]
    assert copyright_values == ["Q19652"]


def test_gittin_tractate_is_not_a_genre() -> None:
    entity = _manuscript_entity(claims=[{
        "wikidata_property": "P136", "value": "Q176506", "datatype": "wikibase-item",
    }])

    result = build_canonical_studio_result([entity], context=None, reconcile=False)

    item = next(row for row in result["items"] if row["entity_type"] == "manuscript")
    assert not [s for s in item["statements"] if s["property"] == "P136" and s["value"] == "Q176506"]
