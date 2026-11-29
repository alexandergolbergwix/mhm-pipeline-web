"""Canonical Studio enrichment via legacy MARC merge (Rule W-125)."""

from __future__ import annotations

import converter.wikidata.item_builder  # noqa: F401  (import order)
from app.pipeline.wikidata_canonical_enrichment import (
    coalesce_person_items_by_strong_identity,
    dedupe_statements,
    merge_legacy_into_canonical,
    normalize_work_author_claims,
)
from app.pipeline.wikidata_export_quality_gate import wikidata_export_quality_findings
from app.pipeline.wikidata_local_refs import resolve_local_references
from converter.wikidata.item_models import WikidataItem, WikidataStatement


def _hmo_item_url(qid: str) -> str:
    return f"https://{'mhm-hmo.wikibase.cloud'}/wiki/Item:{qid}"


def _ms(local_id: str, cn: str, *stmts: WikidataStatement) -> WikidataItem:
    return WikidataItem(
        local_id=local_id,
        entity_type="manuscript",
        records=[cn],
        labels={"he": "כותרת"},
        statements=list(stmts),
    )


def test_canonical_merge_preserves_two_named_unknown_scribes() -> None:
    statements = [WikidataStatement(
        property_id="P11603", value=None, value_type="somevalue",
        qualifiers=[{"property": "P1932", "value": name, "type": "string"}],
    ) for name in ("אהרן בן יצחק", "משה בן יעקב")]
    canonical = _ms("canonical-ms", "990001", statements[0])
    legacy = _ms("marc:990001", "990001", *statements)
    merged = merge_legacy_into_canonical([canonical], [legacy])
    assert len([s for s in merged[0].statements if s.property_id == "P11603"]) == 2


def test_canonical_merge_adds_the_digital_collection_role() -> None:
    """Do not treat an unqualified assertion as evidence for the qualified claim."""
    canonical = _ms("canonical-ms", "990001", WikidataStatement(
        property_id="P361", value="Q118384267", value_type="item",
    ))
    legacy = _ms("marc:990001", "990001", WikidataStatement(
        property_id="P361", value="Q118384267", value_type="item",
        qualifiers=[{"property": "P3831", "value": "Q60474998", "type": "item"}],
    ))
    merged = merge_legacy_into_canonical([canonical], [legacy])
    claims = [s for s in merged[0].statements if s.property_id == "P361"]
    assert len(claims) == 2
    assert any(not claim.qualifiers for claim in claims)
    assert any(claim.qualifiers == legacy.statements[0].qualifiers for claim in claims)


def test_statement_dedup_keeps_distinct_folios_but_ignores_qualifier_order() -> None:
    first = WikidataStatement(
        property_id="P1574", value="Q123", value_type="item",
        qualifiers=[{"property": "P958", "value": "1א-2ב", "type": "string"},
                    {"property": "P1932", "value": "דרושים", "type": "string"}],
    )
    duplicate = WikidataStatement(
        property_id="P1574", value="Q123", value_type="item",
        qualifiers=list(reversed(first.qualifiers)),
    )
    second = WikidataStatement(
        property_id="P1574", value="Q123", value_type="item",
        qualifiers=[{"property": "P958", "value": "10א-11ב", "type": "string"}],
    )
    assert len(dedupe_statements([first, duplicate, second])) == 2


def test_canonical_merge_preserves_independently_sourced_bare_exemplar() -> None:
    bare = WikidataStatement(
        property_id="P1574", value="Q123", value_type="item",
        references=[{"property": "P854", "value": "https://example.org/hmo", "type": "url"}],
    )
    located = WikidataStatement(
        property_id="P1574", value="Q123", value_type="item",
        qualifiers=[{"property": "P958", "value": "א-ב", "type": "string"}],
    )
    merged = merge_legacy_into_canonical(
        [_ms("canonical-ms", "990001", bare)], [_ms("marc:990001", "990001", located)],
    )
    claims = [s for s in merged[0].statements if s.property_id == "P1574"]
    assert len(claims) == 2
    assert any(s.references == bare.references and not s.qualifiers for s in claims)


def test_canonical_merge_does_not_collapse_unknown_text_exemplars() -> None:
    bare = WikidataStatement(property_id="P1574", value="Q234460", value_type="item")
    located = WikidataStatement(
        property_id="P1574", value="Q234460", value_type="item",
        qualifiers=[{"property": "P958", "value": "א-ב", "type": "string"}],
    )
    merged = merge_legacy_into_canonical(
        [_ms("canonical-ms", "990001", bare)], [_ms("marc:990001", "990001", located)],
    )
    assert len([s for s in merged[0].statements if s.property_id == "P1574"]) == 2


def test_canonical_merge_does_not_restore_a_section_genre_on_the_manuscript() -> None:
    canonical = _ms("canonical-ms", "990001", WikidataStatement(
        property_id="P921", value="Q60797", value_type="item",
    ))
    legacy = _ms("marc:990001", "990001")
    legacy.work_candidate_evidence = [{
        "title": "דרשה על פרשת ויגש", "accepted": True, "source_field": "500",
        "scope": "contained_work", "genre_qid": "Q60797",
    }]
    merged = merge_legacy_into_canonical([canonical], [legacy])
    assert not [s for s in merged[0].statements if s.property_id == "P921" and s.value == "Q60797"]


def test_exact_marc_year_replaces_a_stale_canonical_circa_for_the_same_year() -> None:
    canonical = _ms("canonical-ms", "990001", WikidataStatement(
        property_id="P571", value="+1650-00-00T00:00:00Z", value_type="time",
        qualifiers=[{"property": "P1480", "value": "Q5727902", "type": "item"}],
    ))
    legacy = _ms("marc:990001", "990001", WikidataStatement(
        property_id="P571", value="+1650-00-00T00:00:00Z", value_type="time",
        qualifiers=[{"property": "P1932", "value": 'ת"י', "type": "string"}],
    ))
    merged = merge_legacy_into_canonical([canonical], [legacy])
    dates = [s for s in merged[0].statements if s.property_id == "P571"]
    assert len(dates) == 1
    assert not any(q.get("property") == "P1480" for q in dates[0].qualifiers)


def test_statement_dedup_preserves_distinct_source_references() -> None:
    first = WikidataStatement(
        property_id="P217", value="Ms. 1", value_type="string",
        references=[{"property": "P854", "value": "https://example.org/first", "type": "url"}],
    )
    second = WikidataStatement(
        property_id="P217", value="Ms. 1", value_type="string",
        references=[{"property": "P854", "value": "https://example.org/second", "type": "url"}],
    )
    combined = dedupe_statements([first, second])
    assert len(combined) == 1
    assert {r["value"] for r in combined[0].references} == {
        "https://example.org/first", "https://example.org/second",
    }


def test_canonical_same_fact_merge_keeps_both_citations() -> None:
    canonical = _ms("canonical-ms", "990001", WikidataStatement(
        property_id="P31", value="Q87167", value_type="wikibase-item",
        references=[{"property": "P854", "value": "https://example.org/hmo", "type": "url"}],
    ))
    legacy = _ms("marc:990001", "990001", WikidataStatement(
        property_id="P31", value="Q87167", value_type="item",
        references=[{"property": "P854", "value": "https://example.org/marc", "type": "url"}],
    ))
    merged = merge_legacy_into_canonical([canonical], [legacy])
    classes = [s for s in merged[0].statements if s.property_id == "P31"]
    assert len(classes) == 1
    assert {r["value"] for r in classes[0].references} == {
        "https://example.org/hmo", "https://example.org/marc",
    }


def _person(local_id: str, *, viaf: str = "", label: str = "Name") -> WikidataItem:
    stmts = [
        WikidataStatement(property_id="P31", value="Q5", value_type="item"),
    ]
    if viaf:
        stmts.append(WikidataStatement(property_id="P214", value=viaf, value_type="string"))
    return WikidataItem(
        local_id=local_id,
        entity_type="person",
        labels={"en": label},
        statements=stmts,
        authority_evidence=[{"kind": "viaf", "viaf_uri": viaf, "accepted": True}] if viaf else [],
    )


def test_coalesce_persons_with_same_strong_identity_rewrites_local_references() -> None:
    primary = _person("QDraft_Person_29", label="Primary")
    primary.records = ["record-29"]
    primary.statements.append(
        WikidataStatement(
            property_id="P8189",
            value="987007507328605171",
            value_type="external-id",
        ),
    )
    duplicate = _person("QDraft_Person_150", label="Duplicate")
    duplicate.records = ["record-150"]
    duplicate.statements.append(
        WikidataStatement(
            property_id="P8189",
            value="987007507328605171",
            value_type="external-id",
        ),
    )
    work = WikidataItem(
        local_id="QDraft_Work_1",
        entity_type="work",
        labels={"en": "A work"},
        statements=[
            WikidataStatement(
                property_id="P50",
                value="__LOCAL:QDraft_Person_150",
                value_type="item",
            ),
        ],
    )

    coalesced, merged_count = coalesce_person_items_by_strong_identity([primary, duplicate, work])

    assert merged_count == 1
    people = [item for item in coalesced if item.entity_type == "person"]
    assert [item.local_id for item in people] == ["QDraft_Person_150"]
    assert people[0].records == ["record-150", "record-29"]
    coalesced_work = next(item for item in coalesced if item.local_id == "QDraft_Work_1")
    assert coalesced_work.statements[0].value == "__LOCAL:QDraft_Person_150"
    assert not [
        finding
        for finding in wikidata_export_quality_findings(coalesced)
        if finding.code == "STRONG_EXTERNAL_ID_COLLISION"
    ]


def test_coalesce_persons_keeps_conflicting_existing_qids_separate() -> None:
    first = _person("QDraft_Person_29")
    first.existing_qid = "Q29"
    first.statements.append(
        WikidataStatement(
            property_id="P8189",
            value="987007507328605171",
            value_type="external-id",
        ),
    )
    second = _person("QDraft_Person_150")
    second.existing_qid = "Q150"
    second.statements.append(
        WikidataStatement(
            property_id="P8189",
            value="987007507328605171",
            value_type="external-id",
        ),
    )

    coalesced, merged_count = coalesce_person_items_by_strong_identity([first, second])

    assert merged_count == 0
    assert [item.local_id for item in coalesced] == ["QDraft_Person_29", "QDraft_Person_150"]
    assert any(
        finding.code == "STRONG_EXTERNAL_ID_COLLISION"
        for finding in wikidata_export_quality_findings(coalesced)
    )


def test_coalesce_persons_normalizes_viaf_urls_before_identity_matching() -> None:
    url_form = _person("QDraft_Person_url", viaf="https://viaf.org/viaf/123456789")
    id_form = _person("QDraft_Person_id", viaf="123456789")

    coalesced, merged_count = coalesce_person_items_by_strong_identity([url_form, id_form])

    assert merged_count == 1
    assert [item.local_id for item in coalesced] == ["QDraft_Person_id"]


def test_merge_adds_legacy_manuscript_claims_keeps_canonical_bridge() -> None:
    canonical = _ms(
        "MS_1",
        "9901",
        WikidataStatement(property_id="P31", value="Q87167", value_type="item"),
        WikidataStatement(
            property_id="P2888",
            value=_hmo_item_url("Q9"),
            value_type="url",
        ),
        WikidataStatement(property_id="P3959", value="9901", value_type="string"),
    )
    legacy = _ms(
        "legacy-ms-9901",
        "9901",
        WikidataStatement(property_id="P31", value="Q87167", value_type="item"),
        WikidataStatement(property_id="P571", value="+1600-00-00T00:00:00Z", value_type="time"),
        WikidataStatement(property_id="P407", value="Q9288", value_type="item"),
        WikidataStatement(property_id="P217", value="Heb. 1", value_type="string"),
        WikidataStatement(property_id="P186", value="Q226697", value_type="item"),
        WikidataStatement(
            property_id="P2888",
            value="https://example.invalid/wrong",
            value_type="url",
        ),
    )
    merged = merge_legacy_into_canonical([canonical], [legacy])
    assert len(merged) == 1
    item = merged[0]
    assert item.local_id == "MS_1"
    pids = {s.property_id for s in item.statements}
    assert {"P571", "P407", "P217", "P186", "P2888", "P31"} <= pids
    bridges = [s.value for s in item.statements if s.property_id == "P2888"]
    assert bridges == [_hmo_item_url("Q9")]


def test_merge_matches_persons_by_viaf_and_keeps_unmatched_legacy_person() -> None:
    canonical = _person("HMO_Person_1", viaf="123", label="Canonical")
    legacy_match = _person("legacy-p-123", viaf="123", label="Legacy Name")
    legacy_match.statements.append(
        WikidataStatement(property_id="P8189", value="9870123", value_type="string"),
    )
    legacy_extra = _person("legacy-p-999", viaf="999", label="Extra")
    merged = merge_legacy_into_canonical([canonical], [legacy_match, legacy_extra])
    assert len(merged) == 2
    primary = next(i for i in merged if i.local_id == "HMO_Person_1")
    assert any(s.property_id == "P8189" for s in primary.statements)
    assert any(i.local_id == "legacy-p-999" for i in merged)


def test_merge_matches_works_by_title_and_adds_author() -> None:
    canonical = WikidataItem(
        local_id="Work_1",
        entity_type="work",
        labels={"he": "משנה תורה"},
        statements=[
            WikidataStatement(property_id="P31", value="Q47461344", value_type="item"),
            WikidataStatement(property_id="P1476", value="משנה תורה", value_type="monolingualtext"),
        ],
    )
    legacy = WikidataItem(
        local_id="work:mishneh",
        entity_type="work",
        labels={"he": "משנה תורה"},
        statements=[
            WikidataStatement(property_id="P31", value="Q47461344", value_type="item"),
            WikidataStatement(property_id="P1476", value="משנה תורה", value_type="monolingualtext"),
            WikidataStatement(property_id="P50", value="Q1", value_type="item"),
        ],
        work_candidate_evidence=[{"title": "משנה תורה", "accepted": True}],
    )
    merged = merge_legacy_into_canonical([canonical], [legacy])
    assert len(merged) == 1
    assert any(s.property_id == "P50" and s.value == "Q1" for s in merged[0].statements)
    assert merged[0].work_candidate_evidence


def test_merge_rewrites_local_references_to_canonical_person_id() -> None:
    canonical_person = _person(
        "QDraft_Person_82",
        label="יהודה בן יעקב חנין",
    )
    canonical_person.statements.append(
        WikidataStatement(
            property_id="P8189",
            value="987007595556205171",
            value_type="external-id",
        ),
    )
    legacy_person = _person(
        "mazal:987007595556205171",
        label="יהודה בן יעקב חנין",
    )
    legacy_person.statements.append(
        WikidataStatement(
            property_id="P8189",
            value="987007595556205171",
            value_type="external-id",
        ),
    )
    canonical_work = WikidataItem(
        local_id="work:מנחת_יהודה",
        entity_type="work",
        labels={"he": "מנחת יהודה"},
        records=["990001238980205171"],
        statements=[
            WikidataStatement(
                property_id="P31",
                value="Q47461344",
                value_type="item",
            ),
            WikidataStatement(
                property_id="P1476",
                value="מנחת יהודה",
                value_type="monolingualtext",
            ),
        ],
    )
    legacy_work = WikidataItem(
        local_id="legacy-work:מנחת_יהודה",
        entity_type="work",
        labels={"he": "מנחת יהודה"},
        records=["990001238980205171"],
        statements=[
            WikidataStatement(
                property_id="P1476",
                value="מנחת יהודה",
                value_type="monolingualtext",
            ),
            WikidataStatement(
                property_id="P50",
                value="__LOCAL:mazal:987007595556205171",
                value_type="item",
                qualifiers=[
                    {
                        "property": "P580",
                        "value": "__LOCAL:mazal:987007595556205171",
                        "value_type": "item",
                    },
                ],
                references=[
                    {
                        "property": "P248",
                        "value": "__LOCAL:mazal:987007595556205171",
                        "value_type": "item",
                    },
                ],
            ),
        ],
    )

    merged = merge_legacy_into_canonical(
        [canonical_person, canonical_work],
        [legacy_person, legacy_work],
    )
    stats = resolve_local_references(merged)

    work = next(item for item in merged if item.entity_type == "work")
    claim = next(statement for statement in work.statements if statement.property_id == "P50")
    assert claim.value == "__LOCAL:QDraft_Person_82"
    assert claim.qualifiers[0]["value"] == "__LOCAL:QDraft_Person_82"
    assert claim.references[0]["value"] == "__LOCAL:QDraft_Person_82"
    assert stats["dropped"] == 0


def test_merge_prefers_safe_p50_over_legacy_p2093() -> None:
    person = _person("person:author", viaf="123", label="שמעון אבן חביב")
    person.records = ["990001"]
    person.aliases = {"he": ["חביב, שמעון אבן"]}
    qualifier = {"property": "P958", "value": "1r", "type": "string"}
    canonical_source = [
        {"property": "P3959", "value": "990001", "type": "external-id"},
        {"property": "P854", "value": "https://example.org/canonical", "type": "url"},
    ]
    legacy_source = [
        {"property": "P3959", "value": "990001", "type": "external-id"},
        {"property": "P854", "value": "https://example.org/legacy", "type": "url"},
    ]
    canonical_work = WikidataItem(
        local_id="work:canonical",
        entity_type="work",
        labels={"he": "פסק דין"},
        records=["990001"],
        statements=[
            WikidataStatement(
                property_id="P50",
                value="__LOCAL:person:author",
                value_type="item",
                qualifiers=[qualifier],
                references=canonical_source,
                reference_blocks=[canonical_source],
            ),
        ],
    )
    legacy_work = WikidataItem(
        local_id="work:legacy",
        entity_type="work",
        labels={"he": "פסק דין"},
        records=["990001"],
        statements=[
            WikidataStatement(
                property_id="P2093",
                value="חביב, שמעון אבן",
                value_type="string",
                qualifiers=[qualifier],
                references=legacy_source,
                reference_blocks=[legacy_source],
            ),
        ],
    )

    merged = merge_legacy_into_canonical([person, canonical_work], [legacy_work])
    work = next(item for item in merged if item.entity_type == "work")
    author_claims = [
        statement for statement in work.statements
        if statement.property_id in {"P50", "P2093"}
    ]

    assert [(claim.property_id, claim.value) for claim in author_claims] == [
        ("P50", "__LOCAL:person:author"),
    ]
    assert author_claims[0].reference_blocks == [canonical_source, legacy_source]
    assert author_claims[0].qualifiers == [qualifier]


def test_unresolved_p50_falls_back_to_p2093() -> None:
    """The resolver removes an unsourced dangling claim, not an author source."""
    work = WikidataItem(
        local_id="work:unresolved-author",
        entity_type="work",
        statements=[
            WikidataStatement(
                property_id="P50",
                value="__LOCAL:missing-person",
                value_type="item",
            ),
            WikidataStatement(
                property_id="P2093",
                value="מחבר לא מזוהה",
                value_type="string",
            ),
        ],
    )

    assert normalize_work_author_claims([work]) == 0
    assert resolve_local_references([work])["dropped"] == 1
    assert [(statement.property_id, statement.value) for statement in work.statements] == [
        ("P2093", "מחבר לא מזוהה"),
    ]


def test_qid_p50_replaces_p2093_fallback() -> None:
    person = WikidataItem(
        local_id="person:42", entity_type="person", existing_qid="Q42",
        labels={"en": "Douglas Adams"}, records=["990001"],
    )
    source = [{"property": "P3959", "value": "990001", "type": "external-id"}]
    work = WikidataItem(
        local_id="work:qid-author",
        entity_type="work",
        records=["990001"],
        statements=[
            WikidataStatement(property_id="P50", value="Q42", value_type="item"),
            WikidataStatement(
                property_id="P2093",
                value="Douglas Adams",
                value_type="string",
                references=source,
            ),
        ],
    )

    assert normalize_work_author_claims([person, work]) == 1
    assert [(statement.property_id, statement.value) for statement in work.statements] == [
        ("P50", "Q42"),
    ]
    assert work.statements[0].reference_blocks == [source]


def test_merge_drops_identifierless_person_items() -> None:
    """Canonical enrichment must never reintroduce a non-notable person."""
    invalid = _person("person:identifierless", label="Aaron")
    valid = _person("person:with-mazal", label="Aaron ben David")
    valid.statements.append(
        WikidataStatement(
            property_id="P8189",
            value="987000000000000002",
            value_type="string",
        ),
    )

    assert merge_legacy_into_canonical([], [invalid]) == []
    assert [item.local_id for item in merge_legacy_into_canonical([], [valid])] == [
        "person:with-mazal",
    ]
    assert [item.local_id for item in merge_legacy_into_canonical([invalid], [valid])] == [
        "person:with-mazal",
    ]

    assert merge_legacy_into_canonical([invalid], []) == []


def test_recover_viaf_from_accepted_evidence() -> None:
    from app.pipeline.wikidata_canonical_enrichment import (  # noqa: PLC0415
        is_publishable_person_item,
        recover_person_identifiers_from_evidence,
    )

    person = _person("no-id", label="Author")
    person.authority_evidence = [{
        "kind": "viaf",
        "viaf_id": "123456789",
        "accepted": True,
        "name_type": "Personal",
    }]
    assert recover_person_identifiers_from_evidence(person) is True
    assert is_publishable_person_item(person)
    assert any(s.property_id == "P214" and s.value == "123456789" for s in person.statements)


def test_untrusted_identity_not_recovered() -> None:
    from app.pipeline.wikidata_canonical_enrichment import (  # noqa: PLC0415
        is_publishable_person_item,
        recover_person_identifiers_from_evidence,
    )

    person = _person("maurizio", label="Maurizio")
    person.authority_evidence = [{
        "kind": "viaf",
        "viaf_id": "999",
        "accepted": True,
        "guard_flags": ["wikidata_crosscheck_fail"],
    }]
    assert recover_person_identifiers_from_evidence(person) is False
    assert not is_publishable_person_item(person)


def test_prepare_upload_omits_identifierless_and_rollups_p2093() -> None:
    from app.pipeline.wikidata_canonical_enrichment import (  # noqa: PLC0415
        prepare_wikidata_upload_native_items,
    )

    person = _person("person:1", label="Anonymous Scribe")
    work = WikidataItem(
        local_id="work:1",
        entity_type="work",
        labels={"he": "ספר"},
        statements=[
            WikidataStatement(
                property_id="P50",
                value="__LOCAL:person:1",
                value_type="item",
            ),
        ],
    )
    kept = prepare_wikidata_upload_native_items([person, work])
    assert [i.local_id for i in kept] == ["work:1"]
    assert any(
        s.property_id == "P2093" and s.value == "Anonymous Scribe"
        for s in work.statements
    )


def test_recover_legacy_viaf_uri_without_kind_or_accepted() -> None:
    from app.pipeline.wikidata_canonical_enrichment import (  # noqa: PLC0415
        is_publishable_person_item,
        recover_person_identifiers_from_evidence,
    )

    person = _person("legacy-shape", label="Author")
    person.authority_evidence = [{
        "source": "viaf",
        "viaf_uri": "https://viaf.org/viaf/123456789",
        "name_type": "Personal",
    }]
    assert recover_person_identifiers_from_evidence(person) is True
    assert is_publishable_person_item(person)
    assert any(s.property_id == "P214" and s.value == "123456789" for s in person.statements)


def test_recover_combined_legacy_row_stamps_each_kind() -> None:
    from app.pipeline.wikidata_canonical_enrichment import (  # noqa: PLC0415
        recover_person_identifiers_from_evidence,
    )

    person = _person("combined", label="Author")
    person.authority_evidence = [{
        "viaf_uri": "https://viaf.org/viaf/111222333",
        "mazal_id": "987000000000000003",
        "wikidata_qid": "Q1218",
        "name_type": "Personal",
    }]
    assert recover_person_identifiers_from_evidence(person) is True
    assert person.existing_qid == "Q1218"
    assert any(s.property_id == "P214" and s.value == "111222333" for s in person.statements)
    assert any(
        s.property_id == "P8189" and s.value == "987000000000000003"
        for s in person.statements
    )


def test_recover_skips_explicit_rejected_evidence() -> None:
    from app.pipeline.wikidata_canonical_enrichment import (  # noqa: PLC0415
        is_publishable_person_item,
        recover_person_identifiers_from_evidence,
    )

    person = _person("rejected", label="Author")
    person.authority_evidence = [{
        "kind": "viaf",
        "viaf_id": "123456789",
        "accepted": False,
        "name_type": "Personal",
    }]
    assert recover_person_identifiers_from_evidence(person) is False
    assert not is_publishable_person_item(person)


def test_merge_recovers_legacy_viaf_uri_before_omit() -> None:
    canonical = _person("HMO_Person_viaf_uri", label="Author")
    canonical.authority_evidence = [{
        "viaf_uri": "https://viaf.org/viaf/123456789",
        "name_type": "Personal",
    }]
    merged = merge_legacy_into_canonical([canonical], [])
    assert [item.local_id for item in merged] == ["HMO_Person_viaf_uri"]
    assert any(
        s.property_id == "P214" and s.value == "123456789"
        for s in merged[0].statements
    )


def test_prepare_upload_recovers_legacy_viaf_uri() -> None:
    from app.pipeline.wikidata_canonical_enrichment import (  # noqa: PLC0415
        prepare_wikidata_upload_native_items,
    )

    person = _person("person:viaf", label="Named Author")
    person.authority_evidence = [{
        "viaf_uri": "https://viaf.org/viaf/123456789",
        "name_type": "Personal",
    }]
    kept = prepare_wikidata_upload_native_items([person])
    assert [item.local_id for item in kept] == ["person:viaf"]
    assert any(s.property_id == "P214" and s.value == "123456789" for s in kept[0].statements)


def test_exact_legacy_year_keeps_a_sourced_canonical_circa_claim() -> None:
    """A sourced circa date is evidence; an exact legacy date must not erase it."""
    source = {"property": "P854", "value": "https://example.org/hmo-date", "type": "url"}
    canonical = _ms("canonical-ms", "990001", WikidataStatement(
        property_id="P571", value="+1650-00-00T00:00:00Z", value_type="time",
        qualifiers=[{"property": "P1480", "value": "Q5727902", "type": "item"}],
        references=[source],
        reference_blocks=[[source]],
    ))
    legacy = _ms("marc:990001", "990001", WikidataStatement(
        property_id="P571", value="+1650-00-00T00:00:00Z", value_type="time",
    ))
    merged = merge_legacy_into_canonical([canonical], [legacy])
    dates = [s for s in merged[0].statements if s.property_id == "P571"]
    assert len(dates) == 2
    circa = [
        s for s in dates
        if any(q.get("property") == "P1480" for q in s.qualifiers)
    ]
    assert len(circa) == 1
    assert circa[0].reference_blocks == [[source]]


def test_canonical_preferred_p31_keeps_a_distinct_qualified_legacy_class() -> None:
    """A qualified legacy P31 is a distinct claim, not a duplicate of the canonical P31."""
    canonical = _ms("canonical-ms", "990001", WikidataStatement(
        property_id="P31", value="Q87167", value_type="item",
    ))
    legacy = _ms("marc:990001", "990001", WikidataStatement(
        property_id="P31", value="Q87167", value_type="item",
        qualifiers=[{"property": "P1932", "value": "כתב יד", "type": "string"}],
    ))
    merged = merge_legacy_into_canonical([canonical], [legacy])
    classes = [s for s in merged[0].statements if s.property_id == "P31"]
    assert len(classes) == 2
    assert [s.qualifiers for s in classes if s.qualifiers] == [legacy.statements[0].qualifiers]


def test_work_merge_keeps_a_sourced_title_that_differs_from_the_label() -> None:
    """A sourced P1476 is evidence; the single-title rule must not drop it."""
    source = {"property": "P854", "value": "https://example.org/title-source", "type": "url"}
    canonical = WikidataItem(
        local_id="work:מנחת_יהודה",
        entity_type="work",
        labels={"he": "מנחת יהודה"},
        records=["990001238980205171"],
        statements=[WikidataStatement(
            property_id="P1476", value="מנחת יהודה", value_type="monolingualtext",
        )],
    )
    legacy = WikidataItem(
        local_id="legacy-work:מנחת_יהודה",
        entity_type="work",
        labels={"he": "מנחת יהודה"},
        records=["990001238980205171"],
        statements=[WikidataStatement(
            property_id="P1476", value="מנחת יהודה - חלק ב", value_type="monolingualtext",
            references=[source],
            reference_blocks=[[source]],
        )],
    )
    merged = merge_legacy_into_canonical([canonical], [legacy])
    titles = [s for s in merged[0].statements if s.property_id == "P1476"]
    sourced = [s for s in titles if s.value == "מנחת יהודה - חלק ב"]
    assert len(sourced) == 1
    assert sourced[0].reference_blocks == [[source]]


def test_statement_dedup_merges_hedged_and_sourced_copies_of_one_excerpt_link() -> None:
    qualifiers = [{"property": "P1932", "value": "דרשה על פרשת ויגש", "type": "string"}]
    hedged = WikidataStatement(
        property_id="P1574", value="Q142031614", value_type="item",
        qualifiers=[*qualifiers, {"property": "P1480", "value": "Q18122778", "type": "item"}],
    )
    sourced = WikidataStatement(
        property_id="P1574", value="Q142031614", value_type="item",
        qualifiers=list(qualifiers),
    )
    merged = dedupe_statements([hedged, sourced])
    assert len(merged) == 1
    assert [q["property"] for q in merged[0].qualifiers] == ["P1932"]


def test_statement_dedup_keeps_a_hedge_when_both_copies_are_hedged() -> None:
    hedge = {"property": "P1480", "value": "Q18122778", "type": "item"}
    first = WikidataStatement(
        property_id="P1574", value="Q9", value_type="item", qualifiers=[hedge],
    )
    second = WikidataStatement(
        property_id="P1574", value="Q9", value_type="item", qualifiers=[dict(hedge)],
    )
    merged = dedupe_statements([first, second])
    assert len(merged) == 1
    assert [q["property"] for q in merged[0].qualifiers] == ["P1480"]


def test_statement_dedup_merges_two_script_labels_into_one_script_claim() -> None:
    plain = WikidataStatement(property_id="P9302", value="Q121094898", value_type="item")
    named = WikidataStatement(
        property_id="P9302", value="Q121094898", value_type="item",
        qualifiers=[{"property": "P1932", "value": "קראית-אשכנזית", "type": "string"}],
    )
    merged = dedupe_statements([plain, named])
    assert len(merged) == 1
    assert [q["value"] for q in merged[0].qualifiers] == ["קראית-אשכנזית"]
