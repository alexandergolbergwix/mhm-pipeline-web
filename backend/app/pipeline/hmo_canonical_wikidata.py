"""Safe preparation of Wikidata candidates from canonical HMO entities."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Any

from converter.authority.evidence import (
    evidence_row_ids,
    normalize_authority_id,
    normalize_viaf_id,
    normalize_wikidata_qid,
)
from converter.wikidata.hmo_wikidata_pq_mapper import (
    HMO_CLASS_TO_WIKIDATA_QID,
    map_hmo_claim_to_wikidata,
    map_local_name_to_wikidata_pid,
    map_property_to_wikidata_pid,
    ontology_local_name,
)
from converter.wikidata.item_models import (
    WikidataItem,
    WikidataStatement,
    matching_qualifiers,
    merge_statement_references,
    snak_identity,
    validate_statement_references,
)
from converter.wikidata.item_validator import ValidationIssue
from converter.wikidata.projection_coverage import STRATEGY_BY_LOCAL_NAME, ProjectionStrategy
from converter.wikidata.property_mapping import (
    P_AUTHOR,
    P_AUTHOR_NAME_STRING,
    P_DESCRIBED_AT_URL,
    P_EXACT_MATCH,
    P_INSTANCE_OF,
    P_NLI_CATALOG_ID,
    Q_HUMAN,
    Q_MANUSCRIPT,
    Q_WRITTEN_WORK,
    is_browseable_hmo_wikibase_url,
    nli_reference,
    resolve_hmo_bridge_url,
)

from app.pipeline.hmo_canonical import CanonicalHmoEntity, assert_canonical_entities
from app.pipeline.wikidata_person_authority_proof import (
    PersonProofs, apply_proven_710_owners, strip_unproved_person_ids, strip_unproved_person_roles,
)
from app.pipeline.marc_verify_context import (
    canonical_control_number,
    primary_control_number_for,
)

logger = logging.getLogger(__name__)

_QID = re.compile(r"^Q[1-9][0-9]*$")
_MAX_DESCRIPTION_LENGTH = 250

_BOILERPLATE_DESCRIPTION = (
    re.compile(r"^Person(?: \([^)]*\))? linked to manuscript \d+", re.I),
    re.compile(r"^Offline HMO Wikibase draft for ", re.I),
    re.compile(r"^Linked to \d+ manuscripts", re.I),
    re.compile(r" linked to manuscript \d+\.?$", re.I),
    re.compile(r" in the Hebrew manuscripts corpus\.?$", re.I),
    re.compile(r"^(F\d+_|E\d+_)[A-Za-z_ ]+\.?"),
    re.compile(r"^[A-Za-z][A-Za-z0-9_ ]+ linked to manuscript \d+\.?$"),
    re.compile(r"^Literary work '.*' in manuscript \d+\.?$"),
    re.compile(r"^Author linked to manuscript\.?$"),
    re.compile(r"^person associated with Hebrew manuscripts\.?$", re.I),
    re.compile(r"^Work preserved in a Hebrew manuscript\.?$", re.I),
)

_PERSON_IDENTIFIER_PIDS = frozenset({"P214", "P8189", "P244", "P227", "P213", "P268"})

PUBLIC_WIKIDATA_ENTITY_TYPES = frozenset({"manuscript", "person", "work"})
CURRENT_942_VALIDATION_CODES = frozenset({
    "CURRENT_942_SHELFMARK_MISMATCH", "CURRENT_942_LABEL_MISMATCH",
})

_HARD_REJECT_AUTHORITY_FLAGS = frozenset({
    "placeholder_name",
    "non_person_heading",
    "date_conflict",
    "biographical_inconsistency",
    "modern_person",
})
# "We cannot confirm this identity for this heading" — not "this is not a person".
# The item survives on its MARC attestation, but its dates and its authority-derived
# label do not (Rule W-166). Deliberately NOT added to the hard-reject set, which
# drives `_drop_conflicted_person_items`: a soft flag must never remove the item.
_SOFT_REJECT_AUTHORITY_FLAGS = frozenset({"wikidata_crosscheck_fail"})
_DATE_SUPPRESSING_AUTHORITY_FLAGS = (
    _HARD_REJECT_AUTHORITY_FLAGS | _SOFT_REJECT_AUTHORITY_FLAGS
)
# P921 values too broad to say anything about a manuscript. Q9190 used to be in
# here because `QID_LABELS` glossed it as "Jews" — it is actually **Exodus**, so
# this filter was silently dropping a perfectly specific biblical subject while
# believing it dropped a generic one. Verified live 2026-08-05 (Rule W-26).
_BROAD_MAIN_SUBJECT_QIDS = frozenset({"Q7325"})  # Jewish people
# The HMO graph gave eight manuscripts a work object for copyright status; every
# other manuscript in the corpus carries public domain, the only P6216 value the
# projection writes (live: Q19652 on all eight).
_PUBLIC_DOMAIN_QID = "Q19652"
# Gittin (Q176506) is a Mishnah tractate, not a genre; the graph used it as P136.
_NON_GENRE_QIDS = frozenset({"Q176506"})
# Bible-book P921 QIDs that require a topical (not person) subject hit (W-170).
_BIBLE_BOOK_P921_QIDS: dict[str, str] = {
    "Q9184": "Genesis",
    "Q9190": "Exodus",
    "Q123243": "Leviticus",
    "Q43016": "Numbers",
    "Q43020": "Deuteronomy",
    "Q131737": "Joshua",
    "Q181620": "Samuel",
    "Q131740": "Kings",
    "Q131466": "Isaiah",
    "Q131605": "Jeremiah",
    "Q4107": "Psalms",
    "Q172356": "Proverbs",
    "Q179692": "Job",
}
_PERSON_BIOGRAPHY_PIDS = frozenset({"P569", "P570"})
# Soft-reject / heading-mismatch: these identity claims must not ship when the
# authority row is unconfirmed (Rule W-170). Leaving P8189 on CREATE while
# blocking W-168 adoption is exactly the corner the judge fails under W-139.
_UNCONFIRMED_IDENTITY_PIDS = (
    _PERSON_BIOGRAPHY_PIDS | _PERSON_IDENTIFIER_PIDS | frozenset({"P1559"})
)


def identity_control_number(entity: CanonicalHmoEntity) -> str:
    """The control number this entity is about (Rule W-137).

    HMO propagates linked CNs onto derived nodes (Rule W-48); identity —
    labels, shelfmark, description, the legacy MARC join — must use the CN in
    the entity's own source URI / local id.
    """
    return primary_control_number_for(
        entity.control_numbers,
        entity.source_uri,
        entity.local_id,
    )


def identity_records_for(entity: CanonicalHmoEntity, wd_type: str) -> list[str]:
    """Manuscripts and MS-scoped works carry only their own record."""
    if wd_type == "manuscript" or (
        wd_type == "work"
        and re.search(r"MS_\d{9,}", f"{entity.source_uri or ''} {entity.local_id or ''}")
    ):
        cn = identity_control_number(entity)
        return [cn] if cn else []
    return list(entity.control_numbers)


def is_public_wikidata_studio_item(
    item: Mapping[str, Any],
    *,
    source: str = "canonical",
) -> bool:
    """True when a cached Studio row is a public WPM item (manuscript/person/work)."""
    entity_type = str(item.get("entity_type") or "")
    if entity_type in PUBLIC_WIKIDATA_ENTITY_TYPES:
        return True
    if entity_type:
        return False
    return source == "legacy"


def filter_public_wikidata_items(
    items: Iterable[Mapping[str, Any]],
    *,
    source: str = "canonical",
) -> list[dict[str, Any]]:
    """Drop HMO ontology rows that must never reach verify/export/UI."""
    from app.pipeline.wikidata_verdict_cache import record_ids_for_wikidata_item  # noqa: PLC0415

    filtered: list[dict[str, Any]] = []
    for raw in items:
        if not is_public_wikidata_studio_item(raw, source=source):
            continue
        item = dict(raw)
        record_ids = record_ids_for_wikidata_item(item)
        if record_ids:
            item["record_ids"] = record_ids
            if not item.get("records"):
                item["records"] = list(record_ids)
        filtered.append(item)
    return filtered


def studio_cache_has_non_public_items(
    items: Iterable[Mapping[str, Any]] | None,
    *,
    source: str = "canonical",
) -> bool:
    """Detect pre-W-117 canonical caches that still store HMO class entity_type values."""
    if source != "canonical" or not items:
        return False
    return any(
        not is_public_wikidata_studio_item(item, source=source)
        for item in items
    )

# HMO classes whose summarized claims roll onto work items (not manuscripts).
_WORK_ROLLUP_ENTITY_TYPES = frozenset({"F27_Work_Creation", "Work_Creation"})

# Backward-compatible aliases — prefer ``hmo_wikidata_pq_mapper``.
_HMO_PROPERTY_TO_WIKIDATA_PID = {
    name: pid for name, pid in (
        (k, map_local_name_to_wikidata_pid(k)) for k in (
            "viaf_id", "external_identifier_nli", "external_uri_nli", "authority_id",
            "mazal_id", "shelfmark", "inventory_number", "has_language", "has_script_type",
            "has_material", "has_number_of_folios", "has_title", "has_genre",
            "has_main_subject", "has_iiif_manifest_url", "has_described_at_url",
            "has_full_work_url", "has_copyright_status", "has_condition",
            "has_date_of_creation", "has_location_of_creation", "has_occupation",
            "has_date_of_birth", "has_date_of_death", "has_native_name",
        )
    ) if pid
}
_INSTANCE_QIDS = dict(HMO_CLASS_TO_WIKIDATA_QID)


@dataclass
class CanonicalStudioContext:
    """Optional MARC + authority context for production-grade descriptions."""

    marc_by_cn: dict[str, dict[str, Any]] = field(default_factory=dict)
    person_proofs: PersonProofs | None = None
    matches_by_viaf: dict[str, dict[str, Any]] = field(default_factory=dict)
    matches_by_mazal: dict[str, dict[str, Any]] = field(default_factory=dict)
    matches_by_qid: dict[str, dict[str, Any]] = field(default_factory=dict)
    matches_by_name: dict[str, dict[str, Any]] = field(default_factory=dict)


def canonical_studio_context(
    marc_records: Iterable[Mapping[str, Any]] | None = None,
    approved_matches: Iterable[Mapping[str, Any]] | None = None,
    entities_by_cn: Mapping[str, Iterable[Mapping[str, Any]]] | None = None,
    person_proofs: PersonProofs | None = None,
) -> CanonicalStudioContext:
    """Build MARC context and attach approved authority and NER evidence."""
    from converter.rdf.rdf_helpers import sanitize_work_title  # noqa: PLC0415

    from app.pipeline.marc_ingest import prepare_record_for_pipeline  # noqa: PLC0415

    marc_by_cn: dict[str, dict[str, Any]] = {}
    for raw in marc_records or []:
        record = prepare_record_for_pipeline(dict(raw))
        cn = canonical_control_number(
            str(record.get("_control_number") or record.get("control_number") or ""),
        )
        if cn:
            marc_by_cn[cn] = record

    matches_by_viaf: dict[str, dict[str, Any]] = {}
    matches_by_mazal: dict[str, dict[str, Any]] = {}
    matches_by_qid: dict[str, dict[str, Any]] = {}
    matches_by_name: dict[str, dict[str, Any]] = {}
    # The work projection resolves a work's author off the record's own
    # ``marc_authority_matches``. The canonical context indexed the matches for
    # its own lookups but never stamped them back onto the records, so
    # ``_find_work_author_match`` had nothing to read and every work degraded to
    # a P2093 author *name string* — 43 of 105, against 1 P50 (Rule W-146).
    # Must be the *desktop* shape the builder reads (`name`, `viaf_uri`, quote-
    # stripped `role`), not the raw DB row — a raw row has no `name` at all, so
    # every person failed the Wikidata:Notability check for want of an identifier.
    from app.pipeline.wikidata_studio import (  # noqa: PLC0415
        _approved_match_to_desktop_shape,
    )

    matches_by_cn: dict[str, list[dict[str, Any]]] = {}
    for raw in approved_matches or []:
        cn = canonical_control_number(str(raw.get("control_number") or ""))
        if cn:
            matches_by_cn.setdefault(cn, []).append(
                _approved_match_to_desktop_shape(dict(raw)),
            )
    for cn, record in marc_by_cn.items():
        record["marc_authority_matches"] = matches_by_cn.get(cn, [])

    if entities_by_cn:
        from app.pipeline.rdf_enrichment import merge_approved_ner  # noqa: PLC0415

        for raw_cn, entities in entities_by_cn.items():
            cn = canonical_control_number(str(raw_cn))
            record = marc_by_cn.get(cn) if cn else None
            if record is None:
                continue
            approved_entities = [
                dict(entity)
                for entity in entities
                if entity.get("approved", True) is not False
            ]
            if approved_entities:
                merge_approved_ner(record, approved_entities)

    for raw in approved_matches or []:
        match = dict(raw)
        viaf = normalize_viaf_id(match.get("viaf_id"))
        if viaf:
            matches_by_viaf[viaf] = match
        mazal = normalize_authority_id(match.get("mazal_id"))
        if mazal:
            matches_by_mazal[mazal] = match
        qid = normalize_wikidata_qid(match.get("wikidata_qid"))
        if qid:
            matches_by_qid[qid] = match
        for key in ("entity_text", "matched_name"):
            name = str(match.get(key) or "").strip()
            if not name:
                continue
            matches_by_name[name.casefold()] = match
            sanitized = sanitize_work_title(name).casefold().strip(" .,;:/-\"'")
            if sanitized:
                matches_by_name[sanitized] = match
    return CanonicalStudioContext(
        marc_by_cn=marc_by_cn,
        person_proofs=person_proofs,
        matches_by_viaf=matches_by_viaf,
        matches_by_mazal=matches_by_mazal,
        matches_by_qid=matches_by_qid,
        matches_by_name=matches_by_name,
    )


def wikidata_candidates_from_hmo(
    entities: Iterable[CanonicalHmoEntity],
    *,
    on_progress: Callable[[int, int], None] | None = None,
) -> list[dict[str, Any]]:
    """Return projection records grounded exclusively in HMO state."""
    all_entities = list(entities)
    materialized = uploadable_entities_from_hmo(all_entities)
    assert_canonical_entities(materialized)
    entities_by_cn = _index_entities_by_control_number(all_entities)
    uploadable_ids = {
        entity.local_id
        for entity in all_entities
        if _wikidata_entity_type(entity)
    }
    candidates: list[dict[str, Any]] = []
    total = len(materialized)
    for index, entity in enumerate(materialized, start=1):
        candidates.append({
            "local_id": entity.local_id,
            "source_uri": entity.source_uri,
            "hmo_wikibase_id": entity.wikibase_id,
            "labels": dict(entity.labels),
            "descriptions": dict(entity.descriptions),
            "aliases": dict(entity.aliases),
            "claims": native_wikidata_claims(
                entity,
                rollup_sources=_rollup_sources_for(
                    entity,
                    _wikidata_entity_type(entity) or "",
                    all_entities,
                    entities_by_cn,
                    uploadable_ids=uploadable_ids,
                ),
            ),
            "authority_evidence": [
                evidence for evidence in entity.authority_evidence
                if evidence.get("accepted") is True
            ],
            "projection_source": "hmo_wikibase",
            "source_fingerprint": entity.source_fingerprint,
            "entity_type": _wikidata_entity_type(entity),
            "control_numbers": list(entity.control_numbers),
        })
        if on_progress is not None and total and (index == total or index % 25 == 0):
            on_progress(index, total)
    return candidates


def canonical_wikidata_fingerprint(
    entities: Iterable[CanonicalHmoEntity],
    *,
    enrichment_fingerprint: str | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> str:
    candidates = wikidata_candidates_from_hmo(entities, on_progress=on_progress)
    payload = json.dumps(candidates, ensure_ascii=False, sort_keys=True, default=str)
    # v9: MARC/authority enrichment merge (Rule W-125) participates in the salt.
    # v10 — Rule W-137 (manuscript identity scoping, one catalog id per
    # manuscript, generated descriptions, deduped claims).
    # v11 — Rule W-138 (unwrapped MARC values, one work title, evidence-gated
    # person dates, resolved local references).
    # v15 — merge per-fragment transcription claims (P1684/P1922/P3132) into
    # one claim per property with an NLI reference (run 47e03437 AI-verdict
    # fails: 62-claim spam drowned P31 in the judge prompt).
    # v17 — sole-content-work author fallback and colophon label stripping
    # (Rule W-300); canonical rows built before them must not revalidate.
    salt = "hmo-wikidata-v48:"  # Public-domain P6216 and no tractate P136 genre.
    if enrichment_fingerprint:
        salt = f"{salt}enrich={enrichment_fingerprint}:"
    return hashlib.sha256((salt + payload).encode()).hexdigest()


def uploadable_entities_from_hmo(
    entities: Iterable[CanonicalHmoEntity],
    on_progress: Callable[[int, int], None] | None = None,
) -> list[CanonicalHmoEntity]:
    """Keep only HMO classes that map to public Wikidata items."""
    all_entities = list(entities)
    total = len(all_entities)
    uploadable: list[CanonicalHmoEntity] = []
    for index, entity in enumerate(all_entities, start=1):
        wd_type = _wikidata_entity_type(entity)
        if not wd_type:
            continue
        if wd_type == "manuscript" and not entity.control_numbers:
            continue
        if wd_type == "work" and not (entity.labels.get("he") or entity.labels.get("en")):
            continue
        if wd_type == "person" and not _person_has_upload_identifier(entity):
            continue
        uploadable.append(entity)
        if on_progress is not None and (index == total or index % 25 == 0):
            on_progress(index, total)
    return uploadable


_STATEMENT_RANKS = frozenset({"normal", "preferred", "deprecated"})
_EVIDENCE_KEYS = ("rank", "qualifiers", "reference_blocks")


def _snak_rows(raw: object, *, local_id: str, field_name: str) -> list[dict[str, object]]:
    if not isinstance(raw, list) or not all(isinstance(snak, Mapping) for snak in raw):
        raise ValueError(f"HMO_CLAIM_EVIDENCE_UNMAPPED {local_id}: {field_name} must be a list of snaks")
    return [dict(snak) for snak in raw]


def _claim_evidence(claim: Mapping[str, Any], *, local_id: str) -> dict[str, object]:
    """Return the rank, qualifiers, and reference blocks that a native row keeps."""
    if claim.get("references"):
        raise ValueError(f"HMO_CLAIM_EVIDENCE_UNMAPPED {local_id}: flat references need reference_blocks")
    rank = str(claim.get("rank") or "normal")
    if rank not in _STATEMENT_RANKS:
        raise ValueError(f"HMO_CLAIM_EVIDENCE_UNMAPPED {local_id}: unsupported rank {rank!r}")
    evidence: dict[str, object] = {}
    if rank != "normal":
        evidence["rank"] = rank
    if claim.get("qualifiers"):
        evidence["qualifiers"] = _snak_rows(claim["qualifiers"], local_id=local_id, field_name="qualifiers")
    raw_blocks = claim.get("reference_blocks")
    if raw_blocks:
        if not isinstance(raw_blocks, list):
            raise ValueError(f"HMO_CLAIM_EVIDENCE_UNMAPPED {local_id}: reference_blocks must be a list")
        blocks = [_snak_rows(block, local_id=local_id, field_name="reference_blocks") for block in raw_blocks]
        if not all(blocks):
            raise ValueError(f"HMO_CLAIM_EVIDENCE_UNMAPPED {local_id}: reference block is empty")
        evidence["reference_blocks"] = blocks
    return evidence


def _row_evidence(row: Mapping[str, object]) -> dict[str, object]:
    return {key: row[key] for key in _EVIDENCE_KEYS if key in row}


def _statement_from_native_row(row: Mapping[str, object], *, local_id: str) -> WikidataStatement:
    """Build one upload statement, keeping the rank, qualifiers, and sources of the row."""
    value = str(row["value"])
    property_id = str(row["property"])
    blocks = [
        _snak_rows(block, local_id=local_id, field_name="reference_blocks")
        for block in (row.get("reference_blocks") or [])
    ]
    return WikidataStatement(
        property_id=property_id,
        value=_claim_value_for(property_id, value),
        value_type=str(row.get("value_type") or ("wikibase-item" if _QID.fullmatch(value) else "string")),
        language=str(row.get("language") or "he"),
        rank=str(row.get("rank") or "normal"),
        qualifiers=_snak_rows(row.get("qualifiers") or [], local_id=local_id, field_name="qualifiers"),
        references=[snak for block in blocks for snak in block],
        reference_blocks=blocks,
    )


def native_wikidata_claims(
    entity: CanonicalHmoEntity,
    *,
    ontology_uri_by_project_pid: Mapping[str, str] | None = None,
    rollup_sources: Iterable[CanonicalHmoEntity] | None = None,
) -> list[dict[str, object]]:
    native: list[dict[str, object]] = []
    seen: set[tuple[str, str]] = set()
    evidence_by_key: dict[tuple[str, str], dict[str, object]] = {}
    wd_type = _wikidata_entity_type(entity) or ""

    def _append_mapped(claim_dict: dict[str, object]) -> None:
        key = (str(claim_dict["property"]), str(claim_dict["value"]))
        evidence = _row_evidence(claim_dict)
        if key in seen:
            if evidence != evidence_by_key.get(key, {}):
                raise ValueError(
                    f"CONFLICTING_CLAIM_EVIDENCE {entity.local_id}: {key[0]} repeats with a different rank or source"
                )
            return
        seen.add(key)
        evidence_by_key[key] = evidence
        native.append(claim_dict)

    def _require_author_metadata_mapping(claim: Mapping[str, Any], pid: str) -> None:
        if pid in {P_AUTHOR, P_AUTHOR_NAME_STRING} and (
            claim.get("qualifiers") or claim.get("references") or claim.get("reference_blocks")
            or claim.get("rank", "normal") != "normal"
        ):
            raise ValueError(
                f"AUTHOR_EVIDENCE_UNVERIFIED {entity.local_id}: "
                "HMO author metadata requires a verified public mapping"
            )

    def _mapped_property(claim: Mapping[str, Any]) -> str | None:
        return map_property_to_wikidata_pid(
            wikidata_property=str(claim.get("wikidata_property") or ""),
            property_uri=str(claim.get("property_uri") or ""),
            property_local_name=str(claim.get("property_local_name") or ""),
            project_property_id=str(claim.get("property_id") or ""),
            ontology_uri_by_project_pid=ontology_uri_by_project_pid,
        )

    for claim in entity.claims:
        mapped = map_hmo_claim_to_wikidata(
            claim,
            entity_type=wd_type,
            ontology_uri_by_project_pid=ontology_uri_by_project_pid,
            project_item_qid=entity.wikibase_id,
        )
        if mapped is None:
            if wd_type == "work":
                _require_author_metadata_mapping(claim, _mapped_property(claim) or "")
            continue
        property_id = mapped.property_id
        _require_author_metadata_mapping(claim, property_id)
        raw = mapped.value
        if property_id == "P8189" and not str(raw).startswith("9870"):
            if wd_type == "manuscript" and str(raw).startswith("990"):
                property_id = P_NLI_CATALOG_ID
            else:
                continue
        row: dict[str, object] = {"property": property_id, "value": str(raw)}
        if mapped.value_type:
            row["value_type"] = mapped.value_type
        if mapped.language:
            row["language"] = mapped.language
        row.update(_claim_evidence(claim, local_id=entity.local_id))
        _append_mapped(row)

    for source in rollup_sources or ():
        allowed_pids = _allowed_rollup_pids(source)
        if not allowed_pids:
            continue
        for claim in source.claims:
            mapped = map_hmo_claim_to_wikidata(
                claim,
                entity_type=wd_type,
                ontology_uri_by_project_pid=ontology_uri_by_project_pid,
                project_item_qid=source.wikibase_id,
            )
            if mapped is None:
                pid = _mapped_property(claim) if wd_type == "work" else None
                if pid and pid in allowed_pids:
                    _require_author_metadata_mapping(claim, pid)
                continue
            if mapped.property_id not in allowed_pids:
                continue
            property_id = mapped.property_id
            _require_author_metadata_mapping(claim, property_id)
            raw = mapped.value
            if property_id == "P8189" and not str(raw).startswith("9870"):
                if wd_type == "manuscript" and str(raw).startswith("990"):
                    property_id = P_NLI_CATALOG_ID
                else:
                    continue
            row: dict[str, object] = {"property": property_id, "value": str(raw)}
            if mapped.value_type:
                row["value_type"] = mapped.value_type
            if mapped.language:
                row["language"] = mapped.language
            row.update(_claim_evidence(claim, local_id=entity.local_id))
            _append_mapped(row)

    # One catalog id per manuscript — its own. Emitting a P3959 per linked CN
    # put 4–5 NNL ids on every item and claimed other manuscripts' records
    # (Rule W-137).
    if wd_type == "manuscript":
        cn = identity_control_number(entity)
        key = (P_NLI_CATALOG_ID, cn)
        if cn and key not in seen:
            seen.add(key)
            native.append({"property": P_NLI_CATALOG_ID, "value": cn})

    for evidence in entity.authority_evidence:
        if evidence.get("accepted") is not True:
            continue
        ids = evidence_row_ids(evidence)
        viaf = normalize_viaf_id(ids.get("viaf") or "")
        if viaf:
            key = ("P214", viaf)
            if key not in seen:
                seen.add(key)
                native.append({"property": "P214", "value": viaf})
        mazal = normalize_authority_id(ids.get("mazal") or "") or str(ids.get("mazal") or "")
        if mazal.startswith("9870"):
            key = ("P8189", mazal)
            if key not in seen:
                seen.add(key)
                native.append({"property": "P8189", "value": mazal})

    instance_qid = _default_instance_qid(wd_type)
    if instance_qid:
        key = (P_INSTANCE_OF, instance_qid)
        if key not in seen:
            seen.add(key)
            native.append({"property": P_INSTANCE_OF, "value": instance_qid})

    return native


_TRANSCRIPTION_PIDS = frozenset({"P1684", "P1922", "P3132"})
_MERGED_TRANSCRIPTION_CHARS = 4000


def _merge_transcription_statements(
    statements: list[WikidataStatement], *, control_number: str,
) -> None:
    """Join transcription fragments only when their complete provenance matches.

    The HMO stage emits one P1684/P1922/P3132 claim per colophon or scribal
    intervention — 60+ inscription rows on a single manuscript. On Wikidata
    that is claim spam, and the AI judge drowns in it: it missed the P31
    that sits behind the fragments and failed 111 items for "no instance of"
    that was present all along (run 47e03437). Placeholder catalogue notes
    are dropped before joining (same filter as the sanitize pass), and every
    surviving transcription claim carries the NLI catalogue reference when known.
    """
    from converter.wikidata.catalog_notes import (  # noqa: PLC0415
        is_catalog_note_placeholder,
    )

    normalized_texts: dict[int, str] = {}
    for index, statement in enumerate(statements):
        if statement.property_id in _TRANSCRIPTION_PIDS:
            if not statement.references and not statement.reference_blocks and control_number:
                statement.set_fresh_source(nli_reference(control_number))
            raw_val = str(statement.value or "").strip().replace('""', '"')
            while len(raw_val) >= 2 and raw_val.startswith('"') and (
                raw_val.endswith('"') or raw_val.endswith('".')
            ):
                raw_val = (
                    raw_val[1:-2].strip()
                    if raw_val.endswith('".')
                    else raw_val[1:-1].strip()
                )
            if "\n" in raw_val or "\r" in raw_val:
                raw_val = " | ".join(
                    p.strip() for p in re.split(r"[\r\n]+", raw_val) if p.strip()
                )
            normalized_texts[index] = raw_val

    grouped: dict[tuple, list[int]] = {}
    for index, statement in enumerate(statements):
        if statement.property_id not in _TRANSCRIPTION_PIDS:
            continue
        validate_statement_references(statement)
        if not statement.reference_blocks or not all(statement.reference_blocks):
            continue
        sources = tuple(sorted({
            tuple(sorted({snak_identity(snak) for snak in block}))
            for block in statement.reference_blocks
        }))
        metadata = (
            statement.property_id, statement.value_type, statement.language,
            statement.precision, statement.unit, statement.rank,
            tuple(sorted(snak_identity(snak) for snak in statement.qualifiers or [])),
        )
        grouped.setdefault((metadata, sources), []).append(index)

    removed: set[int] = set()
    for indices in grouped.values():
        if len(indices) < 2:
            continue
        texts: list[str] = []
        for index in indices:
            text = normalized_texts[index]
            if not text or is_catalog_note_placeholder(text):
                continue
            texts.append(text)
        texts = list(dict.fromkeys(texts))
        if not texts:
            continue
        merged = " | ".join(texts)
        if len(merged) > _MERGED_TRANSCRIPTION_CHARS:
            continue
        first = statements[indices[0]]
        first.value = merged
        removed.update(indices[1:])

    # Equal complete texts can share sources, but never add a fragment's source
    # to a different text that only contains that fragment.
    complete: dict[tuple, WikidataStatement] = {}
    for (metadata, _sources), indices in grouped.items():
        for index in indices:
            if index in removed:
                continue
            statement = statements[index]
            key = (metadata, statement.value)
            if key in complete:
                merge_statement_references(complete[key], statement)
                removed.add(index)
            else:
                complete[key] = statement
    statements[:] = [
        statement for index, statement in enumerate(statements) if index not in removed
    ]


def _split_work_title_claims(statements: list[WikidataStatement]) -> None:
    """ISBD-split a work's P1476 in place (main part stays P1476).

    The HMO snapshot title claim carries the full catalog string
    ("תורה : עם ניקוד וטעמים, מסורה קטנה וגדולה") while the marc.title
    evidence slice quotes the MAIN part — the title rule read a mismatch
    on every such work (2026-10-06). The manuscript path splits the same
    way (Rule 33); the remainder becomes P1680 when no subtitle exists.
    """
    from converter.wikidata.isbd_title import split_isbd_title_subtitle  # noqa: PLC0415

    for index, statement in enumerate(list(statements or [])):
        if str(statement.property_id or "") != "P1476":
            continue
        value = str(statement.value or "")
        main, subtitle = split_isbd_title_subtitle(value, None)
        if not main or main == value:
            continue
        # A colon inside a parenthetical (verse ranges: "תורה (דברים לב :
        # א-לב:נב)") is not an ISBD break — splitting truncates the title
        # mid-parenthetical. Keep the original when the main part would end
        # with an unbalanced paren (2026-10-06 regression).
        if main.count("(") != main.count(")"):
            continue
        statement.value = main
        if subtitle and not any(
            str(s.property_id or "") == "P1680" for s in statements
        ):
            statements.insert(
                index + 1,
                WikidataStatement(
                    property_id="P1680",
                    value=subtitle,
                    value_type="monolingualtext",
                    language=statement.language,
                    references=deepcopy(statement.references),
                    reference_blocks=deepcopy(statement.reference_blocks),
                ),
            )



def _reject_fabricated_245_evidence(
    work_evidence: list[dict[str, Any]],
    context: CanonicalStudioContext | None,
    entity: Any,
) -> list[dict[str, Any]]:
    """A work-evidence row citing MARC 245 must match the record's title.

    Run 3494ebf5 shipped works whose only accepted evidence row claimed
    ``source_field=245`` with ``source_text=תורה`` on a record whose real
    245 title is ``שער שברי לוחות`` — the judge correctly read the title
    claim as unevidenced. Fail closed: the row is marked unaccepted so the
    work drops under the W-68 no-accepted-evidence rule (Rule W-70).
    """
    if not work_evidence or context is None:
        return work_evidence
    from converter.wikidata.item_builder import _normalise_label  # noqa: PLC0415

    marc_by_cn = context.marc_by_cn
    changed = False
    for row in work_evidence:
        if not isinstance(row, dict) or row.get("accepted") is not True:
            continue
        if str(row.get("source_field") or "").strip().upper() != "245":
            continue
        cn = canonical_control_number(str(row.get("source_record_id") or ""))
        record = marc_by_cn.get(cn) if cn else None
        if record is None:
            continue
        record_title = _normalise_label(str(record.get("title") or ""))
        if not record_title:
            continue
        claimed = " ".join(str(row.get(key) or "") for key in
                           ("source_text", "raw_title", "title"))
        claimed_main = _normalise_label(
            split_work_title_main(claimed) or claimed,
        )
        if (_normalise_label(row.get("source_text") or "") in record_title
                or record_title in claimed_main
                or claimed_main in record_title):
            continue
        row["accepted"] = False
        row["reason"] = "fabricated_245_evidence"
        changed = True
    if changed:
        logger.warning(
            "work evidence: rejected fabricated 245 rows for %s",
            getattr(entity, "local_id", "") or "",
        )
    return work_evidence


def split_work_title_main(title: str) -> str:
    from converter.wikidata.isbd_title import split_isbd_title_subtitle  # noqa: PLC0415

    main, _subtitle = split_isbd_title_subtitle(str(title or ""), None)
    return main



def native_items_from_hmo(
    entities: Iterable[CanonicalHmoEntity],
    *,
    context: CanonicalStudioContext | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> list[WikidataItem]:
    """Adapt live HMO snapshots to the guarded Wikidata upload model."""
    all_entities = list(entities)
    materialized = uploadable_entities_from_hmo(all_entities, on_progress=on_progress)
    assert_canonical_entities(materialized)
    entities_by_cn = _index_entities_by_control_number(all_entities)
    uploadable_ids = {
        entity.local_id
        for entity in all_entities
        if _wikidata_entity_type(entity)
    }
    items: list[WikidataItem] = []
    entity_total = len(materialized)

    def _tick(index: int) -> None:
        if on_progress is not None and entity_total and (
            index == 1 or index == entity_total or index % 25 == 0
        ):
            on_progress(index, entity_total)

    for index, entity in enumerate(materialized, start=1):
        wd_type = _wikidata_entity_type(entity) or ""
        uri_sources = (
            _corroborated_work_uri_sources(entity, context)
            if wd_type == "work" and context is not None else None
        )
        if uri_sources == []:
            _tick(index)
            continue
        assert wd_type in PUBLIC_WIKIDATA_ENTITY_TYPES
        existing_qid = _accepted_wikidata_qid(entity)
        if wd_type == "work" and not existing_qid:
            from converter.wikidata.property_mapping import (
                known_work_qid_for_title,  # noqa: PLC0415
            )

            for title in _work_title_candidates(entity):
                existing_qid = known_work_qid_for_title(title)
                if existing_qid:
                    break
        rollup_sources = _rollup_sources_for(
            entity, wd_type, all_entities, entities_by_cn, uploadable_ids=uploadable_ids,
        )
        statements = [
            _statement_from_native_row(claim, local_id=entity.local_id)
            for claim in native_wikidata_claims(entity, rollup_sources=rollup_sources)
        ]
        if wd_type == "work" and context is not None:
            _append_context_work_author(entity, context, statements)
        if wd_type == "work":
            _split_work_title_claims(statements)
        _append_manuscript_bridge_statements(entity, wd_type, statements)
        _merge_transcription_statements(
            statements, control_number=identity_control_number(entity),
        )
        labels, aliases = _wikidata_labels_and_aliases(entity, wd_type, context=context)
        work_evidence = (
            _work_candidate_evidence_for(entity, context=context)
            if wd_type == "work"
            else []
        )
        # A candidate accepted *because* a known Wikidata work exists must carry
        # that QID. Without this, `הגדה של פסח` was accepted via
        # `known_wikidata_work` and then minted as a local CREATE — a duplicate
        # of an item that already exists on Wikidata (Rule W-114 / W-138).
        if wd_type == "work" and not existing_qid:
            existing_qid = _known_qid_from_work_evidence(work_evidence)
        work_evidence = _reject_fabricated_245_evidence(
            work_evidence, context, entity,
        )
        if uri_sources:
            source_names = {cn: name for cn, _record, name in uri_sources}
            for evidence in work_evidence:
                name = source_names.get(str(evidence.get("source_record_id") or ""))
                if name:
                    evidence["author_name"] = name
                    evidence["identity_evidence"] = "source_uri_title_author"
        # Fail closed: a person with no source record is a name-only ghost
        # (minted from a bare mention) — no claim, no MARC presence; the
        # judge's "empty MARC context forces no" was correct every time
        # (2026-10-06, run a6e1b67d: 8 person fails with record_ids=[]).
        if (
            wd_type == "person"
            and not identity_records_for(entity, wd_type)
            and not statements
        ):
            _tick(index)
            continue
        # Fail closed: never emit a CREATE work without accepted source evidence
        # (Rule W-68 / WORK_WITHOUT_SOURCE_EVIDENCE). Existing QIDs may UPDATE.
        if (
            wd_type == "work"
            and not existing_qid
            and not any(row.get("accepted") is True for row in work_evidence)
        ):
            _tick(index)
            continue
        items.append(WikidataItem(
            labels=labels,
            descriptions=_upload_descriptions(entity, wd_type, context=context),
            aliases=aliases,
            statements=statements,
            existing_qid=existing_qid,
            entity_type=wd_type,
            local_id=entity.local_id,
            records=sorted({cn for cn, _record, _name in uri_sources})
            if uri_sources else identity_records_for(entity, wd_type),
            authority_evidence=[
                evidence for evidence in entity.authority_evidence
                if evidence.get("accepted") is True
            ],
            work_candidate_evidence=work_evidence,
        ))
        _tick(index)
    # Fail closed on the FINAL shape: a person whose every claim was dropped
    # by later hygiene passes (the rollup's structural claims, sanitized
    # name-strings) ships as a bare label — the judge's "empty MARC context
    # forces no" was right every time (2026-10-11, run 3494ebf5: 10 such
    # fails). Mint-time checks cannot catch this; only the final shape can.
    items = [
        item for item in items
        if not (
            str(item.entity_type or "") == "person"
            and not item.records
            and not item.statements
        )
    ]
    return items


def _author_claim_has_metadata(statement: WikidataStatement) -> bool:
    return bool(
        statement.references or statement.reference_blocks or statement.qualifiers
        or statement.rank != "normal"
    )


def _public_author_qid(value: object) -> str | None:
    # Namespace-marked string subclasses must not become public QIDs.
    if type(value) is not str:
        return None
    text = value.strip()
    if re.fullmatch(r"Q[1-9][0-9]*", text, re.IGNORECASE):
        return text.upper()
    match = re.fullmatch(
        r"https?://www\.wikidata\.org/(?:entity|wiki)/(Q[1-9][0-9]*)/?",
        text, re.IGNORECASE,
    )
    return match.group(1).upper() if match else None


def _append_context_work_author(
    entity: CanonicalHmoEntity,
    context: CanonicalStudioContext,
    statements: list[WikidataStatement],
) -> None:
    """Carry an approved primary anchor-record author onto a canonical work (W-201/W-206)."""
    uri_sources = _corroborated_work_uri_sources(entity, context)
    if uri_sources is not None:
        if not uri_sources or any(
            statement.property_id in {P_AUTHOR, P_AUTHOR_NAME_STRING} for statement in statements
        ):
            return
        from converter.wikidata.item_builder import _normalise_label  # noqa: PLC0415

        names = {_normalise_label(name).casefold() for _cn, _record, name in uri_sources}
        if len(names) != 1:
            return
        statement = WikidataStatement(
            P_AUTHOR_NAME_STRING, uri_sources[0][2], "string",
            references=nli_reference(uri_sources[0][0]),
        )
        for cn, _record, name in uri_sources[1:]:
            merge_statement_references(statement, WikidataStatement(
                P_AUTHOR_NAME_STRING, name, "string", references=nli_reference(cn),
            ))
        statements.append(statement)
        return
    if len({canonical_control_number(cn) for cn in entity.control_numbers if cn}) != 1:
        return
    control_number = identity_control_number(entity)
    record = context.marc_by_cn.get(control_number)
    if not record:
        return
    if not any(_titles_match(title, str(record.get("title") or ""))
               for title in _work_title_candidates(entity)):
        return
    from converter.wikidata.item_builder import (  # noqa: PLC0415
        _normalise_label,
        _strip_name_quotes,
    )

    candidates = [
        match for match in record.get("marc_authority_matches") or []
        if isinstance(match, dict)
        and match.get("approved") is not False
        and str(match.get("role") or "").strip().casefold()
        in {"author", "presumed author"}
        and str(match.get("entity_kind") or "person").strip().casefold() == "person"
    ]
    if not candidates:
        candidates = [
            author for author in record.get("authors") or []
            if isinstance(author, dict)
            and str(author.get("name") or "").strip()
            and str(author.get("role") or "author").strip().casefold()
            in {"author", "attributed author", "presumed author"}
        ]
    candidate_names = {
        _normalise_label(_strip_name_quotes(str(
            candidate.get("name") or candidate.get("entity_text")
            or candidate.get("matched_name") or "",
        ))).rstrip(" .,;:/-").casefold()
        for candidate in candidates
    } - {""}
    candidate_qids = {
        qid for candidate in candidates
        if (qid := _public_author_qid(candidate.get("wikidata_qid")))
    }
    if len(candidate_names) != 1 or len(candidate_qids) > 1:
        return
    for candidate in candidates:
        name = str(
            candidate.get("name")
            or candidate.get("entity_text")
            or candidate.get("matched_name")
            or "",
        ).strip()
        if not name:
            continue
        from converter.wikidata.work_projection import _find_work_author_match

        verified_match = _find_work_author_match(name, record)
        qid = _public_author_qid((verified_match or {}).get("wikidata_qid"))
        clean_author_name = _normalise_label(_strip_name_quotes(name)).rstrip(
            " .,;:/-",
        )
        expected_name = clean_author_name.casefold()
        kept: list[WikidataStatement] = []
        for statement in statements:
            if statement.property_id not in {P_AUTHOR, P_AUTHOR_NAME_STRING}:
                kept.append(statement)
                continue
            value = str(statement.value or "").strip()
            statement_name = _normalise_label(
                _strip_name_quotes(value),
            ).rstrip(" .,;:/-").casefold()
            if (
                (qid and value == qid)
                or (statement.property_id == P_AUTHOR and value.startswith("__LOCAL:"))
                or (
                    statement.property_id == P_AUTHOR_NAME_STRING
                    and statement_name == expected_name
                )
            ):
                if statement.property_id == P_AUTHOR_NAME_STRING:
                    statement = replace(statement, value=clean_author_name)
                kept.append(statement)
            elif _author_claim_has_metadata(statement):
                raise ValueError(
                    f"AUTHOR_EVIDENCE_UNVERIFIED {entity.local_id}: "
                    "author identity or evidence could not be verified"
                )
        if any(
            statement.property_id in {P_AUTHOR, P_AUTHOR_NAME_STRING}
            for statement in kept
        ):
            statements[:] = kept
            return
        kept.append(
            WikidataStatement(
                property_id=P_AUTHOR if qid else P_AUTHOR_NAME_STRING,
                value=qid or clean_author_name,
                value_type="item" if qid else "string",
                qualifiers=[{"property": "P1932", "value": clean_author_name, "type": "string"}]
                if qid else [],
                references=nli_reference(control_number),
            ),
        )
        statements[:] = kept
        return


def _context_work_author_evidence(
    item: WikidataItem,
    context: CanonicalStudioContext,
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Return structured work-author names before parent-record authors."""
    from converter.rdf.rdf_helpers import parse_contents_entry  # noqa: PLC0415
    from converter.wikidata.item_builder import (
        _PERSON_NAME_SIGNALS_RE,
        _normalise_label,
        _split_work_title_author,
        _strip_name_quotes,
    )  # noqa: PLC0415

    def name_key(value: object) -> str:
        return _normalise_label(_strip_name_quotes(str(value or ""))).rstrip(
            " .,;:/-",
        ).casefold()

    explicit_names: dict[str, set[str]] = {}

    def add_name(value: object, source_cn: str) -> None:
        name = str(value or "").strip()
        key = name_key(name)
        if key and source_cn:
            explicit_names.setdefault(key, set()).add(source_cn)

    def title_matches(value: object) -> bool:
        candidate = str(value or "").strip()
        return bool(candidate) and any(
            _titles_match(title, candidate)
            for title in _work_title_candidates_from_item(item)
        )

    for raw_cn in item.records or []:
        source_cn = canonical_control_number(str(raw_cn))
        record = context.marc_by_cn.get(source_cn)
        if not record:
            continue
        for content in record.get("contents") or []:
            content_title, _folio, _sequence, source_text, _source_field = (
                _contents_row_fields(content, parse_contents_entry)
            )
            from converter.wikidata.content_projection import (  # noqa: PLC0415
                _content_author,
                structured_work_attribution,
            )

            entry = content if isinstance(content, Mapping) else {"title": content}
            attribution = structured_work_attribution(entry)
            if title_matches(attribution.title):
                add_name(_content_author(record, attribution), source_cn)
            if not title_matches(content_title):
                continue
            if isinstance(content, Mapping):
                for key in ("author", "author_name", "work_author"):
                    add_name(content.get(key), source_cn)
            _title, embedded_author = _split_work_title_author(source_text)
            if embedded_author and _PERSON_NAME_SIGNALS_RE.search(embedded_author):
                add_name(embedded_author, source_cn)
        if title_matches(record.get("title")):
            for author in record.get("authors") or []:
                if isinstance(author, Mapping):
                    add_name(author.get("name") or author.get("heading"), source_cn)
                else:
                    add_name(author, source_cn)

        entities = [
            entity for entity in record.get("entities") or []
            if isinstance(entity, Mapping) and entity.get("source") == "contents_ner"
        ]
        for work_entity in (
            entity for entity in entities if entity.get("type") == "WORK"
        ):
            work_title, _embedded_author = _split_work_title_author(
                str(work_entity.get("text") or "")
            )
            if not title_matches(work_title):
                continue
            for author_entity in (
                entity for entity in entities if entity.get("type") == "WORK_AUTHOR"
            ):
                if abs(
                    int(author_entity.get("start") or 0)
                    - int(work_entity.get("end") or 0)
                ) < 20:
                    add_name(author_entity.get("text"), source_cn)

    record_ids = {canonical_control_number(cn) for cn in item.records or []}
    for evidence in item.work_candidate_evidence or []:
        if (not isinstance(evidence, Mapping) or evidence.get("accepted") is not True
                or evidence.get("source_scope") == "authority"):
            continue
        source_cn = canonical_control_number(evidence.get("source_record_id"))
        if source_cn not in record_ids:
            continue
        if source_cn not in context.marc_by_cn:
            continue
        raw_title = str(evidence.get("raw_title") or "").strip()
        _title, embedded_author = _split_work_title_author(raw_title)
        if embedded_author and _PERSON_NAME_SIGNALS_RE.search(embedded_author):
            add_name(embedded_author, source_cn)
            continue
        source_text = str(evidence.get("source_text") or "").strip()
        if "—" not in source_text:
            continue
        _title, candidate = source_text.rsplit("—", 1)
        candidate = candidate.strip().strip('"\'')
        if len(candidate.split()) >= 2:
            add_name(candidate, source_cn)
    if explicit_names:
        from converter.wikidata.work_projection import _find_work_author_match  # noqa: PLC0415

        explicit_qids: dict[str, set[str]] = {}
        for name, source_cns in explicit_names.items():
            for source_cn in source_cns:
                record = context.marc_by_cn[source_cn]
                match = _find_work_author_match(name, record)
                qid = _public_author_qid((match or {}).get("wikidata_qid"))
                if qid:
                    explicit_qids.setdefault(qid, set()).add(source_cn)
        return explicit_names, explicit_qids

    names: dict[str, set[str]] = {}
    qids: dict[str, set[str]] = {}
    for raw_cn in item.records or []:
        source_cn = canonical_control_number(str(raw_cn))
        record = context.marc_by_cn.get(source_cn)
        if not record or not title_matches(record.get("title")):
            continue
        candidates = [
            match for match in record.get("marc_authority_matches") or []
            if isinstance(match, Mapping)
            and match.get("approved") is not False
            and str(match.get("role") or "").strip().casefold()
            in {"author", "presumed author"}
        ]
        if not candidates:
            candidates = [
                author for author in record.get("authors") or []
                if isinstance(author, Mapping)
                and str(author.get("name") or "").strip()
                and str(author.get("role") or "author").strip().casefold()
                in {"author", "presumed author"}
            ]
        for candidate in candidates:
            name = str(
                candidate.get("name")
                or candidate.get("entity_text")
                or candidate.get("matched_name")
                or "",
            ).strip()
            if name:
                names.setdefault(name_key(name), set()).add(source_cn)
            from converter.wikidata.work_projection import _find_work_author_match

            verified_match = _find_work_author_match(name, record)
            qid = _public_author_qid((verified_match or {}).get("wikidata_qid"))
            if qid and name:
                qids.setdefault(qid, set()).add(source_cn)
    return names, qids


def _work_title_candidates_from_item(item: WikidataItem) -> list[str]:
    """Return the label and title claims used to match record evidence."""
    candidates: list[str] = []
    for value in (item.labels or {}).values():
        if value:
            candidates.append(str(value))
    for values in (item.aliases or {}).values():
        candidates.extend(str(value) for value in values or [] if value)
    for statement in item.statements or []:
        if statement.property_id in {"P1476", "P1680"} and statement.value:
            candidates.append(str(statement.value))
    return candidates


def _norm_designation_shelfmark(text: str) -> str:
    return re.sub(r"[\s.]+", "", str(text or "")).upper()


def _disambiguate_shared_manuscript_labels(
    items: list[WikidataItem],
    context: CanonicalStudioContext | None,
) -> None:
    """Keep two real catalog records that share one shelfmark distinct.

    The designation is the holder plus the shelfmark. When each record's own
    MARC shelfmark is that shelfmark and each item has its own catalog id,
    append the catalog id. A shelfmark copied from another record stays
    unchanged, and the quality gate still blocks that collision (Rule W-137).
    """
    if context is None:
        return
    groups: dict[tuple[str, str], list[WikidataItem]] = {}
    for item in items:
        if str(item.entity_type or "").strip().lower() != "manuscript":
            continue
        label = str((item.labels or {}).get("en") or (item.labels or {}).get("he") or "").strip()
        shelfmarks = [
            str(statement.value or "").strip()
            for statement in item.statements or []
            if statement.property_id == "P217" and str(statement.value or "").strip()
        ]
        if not label or not shelfmarks:
            continue
        key = (label.casefold(), _norm_designation_shelfmark(shelfmarks[0]))
        groups.setdefault(key, []).append(item)
    for group in groups.values():
        if len(group) < 2:
            continue
        rows: list[tuple[WikidataItem, str]] = []
        distinct = True
        for item in group:
            record = None
            for raw_cn in item.records or []:
                record = context.marc_by_cn.get(canonical_control_number(str(raw_cn)))
                if record:
                    break
            catalog_ids = [
                str(statement.value or "").strip()
                for statement in item.statements or []
                if statement.property_id == "P3959" and str(statement.value or "").strip()
            ]
            projected = next(
                (
                    _norm_designation_shelfmark(str(statement.value or ""))
                    for statement in item.statements or []
                    if statement.property_id == "P217"
                ),
                "",
            )
            source_shelf = _norm_designation_shelfmark(
                str((record or {}).get("shelfmark") or ""),
            )
            if (
                record is None
                or len(catalog_ids) != 1
                or not source_shelf
                or source_shelf != projected
            ):
                distinct = False
                break
            rows.append((item, catalog_ids[0]))
        if not distinct or len({catalog_id for _item, catalog_id in rows}) != len(rows):
            continue
        for item, catalog_id in rows:
            labels = dict(item.labels or {})
            for language in ("en", "he"):
                current = str(labels.get(language) or "").strip()
                if current and catalog_id not in current:
                    labels[language] = f"{current} · {catalog_id}"
            item.labels = labels


def _sanitize_work_authors_against_context(
    items: list[WikidataItem],
    context: CanonicalStudioContext | None,
) -> int:
    """Remove work-author claims that the work evidence does not support (W-206)."""
    def require_context_for_local_authors(item: WikidataItem) -> None:
        if str(item.entity_type or "").strip().lower() != "work":
            return
        if any(
            statement.property_id == P_AUTHOR
            and str(statement.value or "").strip().startswith("__LOCAL:")
            for statement in item.statements or []
        ):
            raise ValueError(
                f"AUTHOR_IDENTITY_UNVERIFIED {item.local_id}: "
                "local author identity requires record evidence"
            )

    if context is None:
        for item in items:
            require_context_for_local_authors(item)
        return 0
    from converter.wikidata.item_builder import _normalise_label, _strip_name_quotes
    from converter.wikidata.semantic_policy import DEFAULT_SEMANTIC_POLICY
    from converter.wikidata.work_author_claims import (
        _author_sources_match,
        _has_identity_warning,
        _has_safe_identity,
        _identity_collision_members,
    )

    def name_key(value: object) -> str:
        return _normalise_label(_strip_name_quotes(str(value or ""))).rstrip(
            " .,;:/-",
        ).casefold()

    def person_names(person: WikidataItem) -> set[str]:
        names = {name_key(value) for value in (person.labels or {}).values()}
        for aliases in (person.aliases or {}).values():
            names.update(name_key(value) for value in aliases)
        names.update(name_key(s.value) for s in person.statements or [] if s.property_id == "P1559")
        return names - {""}

    by_local_id: dict[str, list[WikidataItem]] = {}
    person_qid_owners: dict[str, set[str]] = {}
    people = [candidate for candidate in items
              if str(candidate.entity_type or "").strip().lower() == "person"]
    collisions = _identity_collision_members(people, DEFAULT_SEMANTIC_POLICY)
    trusted_people: set[int] = set()
    people_by_name: dict[str, list[WikidataItem]] = {}
    for person in people:
        if (
            not person.local_id or person.local_id in collisions
            or not _has_safe_identity(person, DEFAULT_SEMANTIC_POLICY)
            or _has_identity_warning(person)
            or any(isinstance(row, Mapping) and row.get("accepted") is False
                   for row in person.authority_evidence or [])
        ):
            continue
        trusted_people.add(id(person))
        for name in person_names(person):
            people_by_name.setdefault(name, []).append(person)
    for candidate in items:
        local_id = str(candidate.local_id or "").strip()
        if not local_id:
            continue
        by_local_id.setdefault(local_id, []).append(candidate)
        qid = _public_author_qid(candidate.existing_qid)
        if str(candidate.entity_type or "").strip().lower() == "person" and qid:
            person_qid_owners.setdefault(qid, set()).add(local_id)

    def source_blocks(statement: WikidataStatement) -> list[list[dict[str, object]]] | None:
        if statement.reference_blocks:
            return statement.reference_blocks
        if len(statement.references or []) == 1:
            return [statement.references]
        return None

    def snak_record(snak: dict[str, object]) -> str:
        value = snak.get("value")
        data = snak.get("datavalue")
        if value is None and isinstance(data, Mapping):
            value = data.get("value")
        return canonical_control_number(value)

    def source_records(statement: WikidataStatement) -> set[str] | None:
        blocks = source_blocks(statement)
        if not blocks:
            return None
        records: set[str] = set()
        for block in blocks:
            block_records = [snak_record(snak) for snak in block
                             if (snak.get("property") or snak.get("property_id")) == "P3959"]
            if not block_records or not all(block_records):
                return None
            records.update(block_records)
        return records

    def declared_source_records(statement: WikidataStatement) -> set[str] | None:
        records = [snak_record(snak) for snak in statement.references or []
                   if (snak.get("property") or snak.get("property_id")) == "P3959"]
        return set(records) if all(records) else None

    def rejected_qid_is_covered(
        statement: WikidataStatement, item: WikidataItem,
        names: dict[str, set[str]],
    ) -> bool:
        qid = _public_author_qid(statement.value)
        records = source_records(statement)
        blocks = source_blocks(statement)
        if not qid or not records or not blocks or len(names) != 1:
            return False
        rejected: set[str] = set()
        for cn in records:
            record = context.marc_by_cn.get(cn) or {}
            for row in record.get("marc_authority_matches") or []:
                if not isinstance(row, Mapping):
                    continue
                row_name = name_key(
                    row.get("name") or row.get("entity_text") or row.get("matched_name"),
                )
                if (
                    _public_author_qid(row.get("wikidata_qid")) == qid
                    and str(row.get("role") or "").strip().casefold()
                    in {"author", "attributed author", "presumed author"}
                    and row_name in names and cn in names[row_name]
                    and (row.get("approved") is False or row.get("guard_flags")
                         or row.get("rejection_reason"))
                ):
                    rejected.add(cn)
        if not records <= rejected:
            return False
        original = {tuple(sorted(snak_identity(snak) for snak in block)) for block in blocks}
        for candidate in item.statements or []:
            if (candidate.property_id != P_AUTHOR_NAME_STRING
                    or name_key(candidate.value) not in names
                    or not records <= names[name_key(candidate.value)]
                    or not matching_qualifiers(statement, candidate)):
                continue
            other = source_blocks(candidate)
            if other and original <= {
                tuple(sorted(snak_identity(snak) for snak in block)) for block in other
            }:
                return True
        return False

    changed = 0
    planned: list[tuple[WikidataItem, list[WikidataStatement]]] = []
    for item in items:
        if str(item.entity_type or "").strip().lower() != "work":
            continue
        has_context_record = any(
            canonical_control_number(str(raw_cn)) in context.marc_by_cn
            for raw_cn in item.records or []
        )
        if not has_context_record:
            require_context_for_local_authors(item)
            continue
        names, qids = _context_work_author_evidence(item, context)
        kept: list[WikidataStatement] = []
        for statement in item.statements or []:
            if statement.property_id in {P_AUTHOR, P_AUTHOR_NAME_STRING}:
                validate_statement_references(statement)
            if statement.property_id == P_AUTHOR_NAME_STRING:
                author_name = name_key(statement.value)
                declared_records = declared_source_records(statement)
                keep = bool(
                    author_name in names and declared_records is not None
                    and (not declared_records or declared_records <= names[author_name])
                )
            elif statement.property_id == P_AUTHOR:
                value = str(statement.value or "").strip()
                if value.startswith("__LOCAL:"):
                    target_id = value.removeprefix("__LOCAL:")
                    candidates = by_local_id.get(target_id, [])
                    person = candidates[0] if len(candidates) == 1 else None
                    person_qid = _public_author_qid(person.existing_qid) if person else None
                    person_trusted = bool(
                        person and id(person) in trusted_people
                        and (not person.existing_qid or (
                            person_qid is not None and re.fullmatch(
                                r"Q[1-9][0-9]*", str(person.existing_qid),
                            )
                        ))
                    )
                    records = source_records(statement)
                    declared_records = declared_source_records(statement)
                    target_names = person_names(person) if person else set()
                    keep = bool(
                        person_trusted and person
                        and person_qid and person_qid in qids
                        and person_qid_owners.get(person_qid) == {target_id}
                        and (not target_names or not names or bool(target_names & names.keys()))
                        and declared_records is not None
                        and (not declared_records or declared_records <= qids[person_qid])
                        and (
                            len(qids) == 1
                            or (records is not None and records <= qids[person_qid])
                        )
                    )
                    if not keep and person_trusted and person and not qids and not person_qid:
                        matching_names = {
                            name for name in person_names(person) & names.keys()
                            if records and records <= names[name]
                        }
                        possible = {id(candidate): candidate for name in matching_names
                                    for candidate in people_by_name.get(name, [])}
                        matching_people = [candidate for candidate in possible.values()
                                           if _author_sources_match(statement, item, candidate)]
                        keep = bool(records and matching_names and len(matching_people) == 1
                                    and matching_people[0] is person
                                    and _author_sources_match(statement, item, person))
                    if not keep:
                        raise ValueError(
                            f"AUTHOR_IDENTITY_UNVERIFIED {item.local_id}: "
                            "local author identity or evidence could not be verified"
                        )
                else:
                    keep = value in qids
                    if keep:
                        declared_records = declared_source_records(statement)
                        keep = declared_records is not None and (
                            not declared_records or declared_records <= qids[value]
                        )
            else:
                keep = True
            if keep:
                kept.append(statement)
            else:
                if (_author_claim_has_metadata(statement)
                        and not rejected_qid_is_covered(statement, item, names)):
                    raise ValueError(
                        f"AUTHOR_EVIDENCE_UNVERIFIED {item.local_id}: "
                        "author identity or evidence could not be verified"
                    )
                changed += 1

        if any(
            statement.property_id in {P_AUTHOR, P_AUTHOR_NAME_STRING}
            for statement in kept
        ):
            planned.append((item, kept))
            continue
        if len(names) != 1 or len(qids) > 1:
            planned.append((item, kept))
            continue
        value = next(iter(qids)) if qids else next(iter(names))
        source_cns = qids[value] if qids else names[value]
        if not source_cns:
            planned.append((item, kept))
            continue
        prop = P_AUTHOR if qids else P_AUTHOR_NAME_STRING
        value_type = "item" if qids else "string"
        sources = iter(sorted(source_cns))
        statement = WikidataStatement(
            prop, value, value_type, references=nli_reference(next(sources)),
        )
        for source_cn in sources:
            merge_statement_references(
                statement, WikidataStatement(prop, value, value_type,
                                              references=nli_reference(source_cn)),
            )
        kept.append(statement)
        planned.append((item, kept))
    for item, statements in planned:
        item.statements = statements
    return changed


class _AssemblyProgress:
    """Map several full passes onto one rising item count.

    The tray reads ``done`` of ``item_count``. A later pass must not move
    that count backwards (Rule W-259).
    """

    def __init__(
        self,
        item_count: int,
        labels: tuple[str, ...],
        callback: Callable[[int, int, str], None] | None,
    ) -> None:
        self.item_count = max(int(item_count), 1)
        self.labels = labels
        self.passes = len(labels)
        self.callback = callback
        self.pass_index = 0
        self.shown = 0
        self.opened = False

    def observer(self) -> Callable[[int, int], None]:
        def _on(done: int, total: int) -> None:
            self.report(done, total)
        return _on

    def report(self, done: int, total: int) -> None:
        if self.callback is None or self.passes == 0:
            return
        span = max(int(total), 1)
        done_in_pass = min(max(int(done), 0), span)
        if self.pass_index >= self.passes:
            shown = self.item_count
        else:
            numer = self.pass_index * span + done_in_pass
            denom = self.passes * span
            shown = (numer * self.item_count + denom - 1) // denom
            shown = min(self.item_count, shown)
        if shown < self.shown:
            shown = self.shown
        label = self.labels[min(self.pass_index, self.passes - 1)]
        if shown == self.shown and self.opened:
            return
        self.opened = True
        self.shown = shown
        self.callback(shown, self.item_count, label)

    def finish_pass(self) -> None:
        self.report(1, 1)
        self.pass_index += 1
        if self.pass_index >= self.passes:
            self.report(1, 1)


def build_canonical_studio_result(
    entities: Iterable[CanonicalHmoEntity],
    *,
    overrides: dict[str, dict[str, Any]] | None = None,
    return_native: bool = False,
    reconcile: bool = True,
    context: CanonicalStudioContext | None = None,
    legacy_native_items: list[Any] | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Build serialised Wikidata Studio items from durable HMO snapshots.

    When ``legacy_native_items`` is provided (Rule W-125), merge the rich
    MARC/authority projection onto canonical items while keeping HMO
    ``local_id`` / bridge / ``existing_qid`` identity.
    """
    from converter.wikidata.item_validator import validate_item  # noqa: PLC0415
    from converter.wikidata.quickstatements import QuickStatementsExporter  # noqa: PLC0415

    from app.pipeline import wikidata_studio  # noqa: PLC0415
    from app.pipeline.wikidata_canonical_enrichment import (  # noqa: PLC0415
        coalesce_person_items_by_strong_identity,
        is_publishable_person_item,
        merge_legacy_into_canonical,
        normalize_work_author_claims,
        recover_person_identifiers_from_evidence,
    )
    from app.pipeline.wikidata_upload import _reconcile_sync  # noqa: PLC0415

    materialized = list(entities)
    meter = _AssemblyProgress(
        len(materialized),
        (
            "preparing entities",
            "native items",
            "merging records",
            "claims",
            "local references",
            "validation",
            "serialising",
        ),
        on_progress,
    )
    meter.report(0, max(len(materialized), 1))
    uploadable = uploadable_entities_from_hmo(
        materialized, on_progress=meter.observer(),
    )
    rollup_stats = _rollup_summary_stats(
        materialized, uploadable, on_progress=meter.observer(),
    )
    meter.finish_pass()
    native_items = native_items_from_hmo(
        materialized, context=context, on_progress=meter.observer(),
    )
    meter.finish_pass()
    if legacy_native_items:
        native_items = merge_legacy_into_canonical(
            native_items,
            list(legacy_native_items),
            on_progress=meter.observer(),
        )
    meter.finish_pass()
    _disambiguate_shared_manuscript_labels(native_items, context)
    _sanitize_work_authors_against_context(native_items, context)
    entities_by_local_id = {entity.local_id: entity for entity in materialized}
    person_proofs = context.person_proofs if context is not None else None
    if person_proofs is not None:
        apply_proven_710_owners(native_items, person_proofs)

    if overrides:
        for item in native_items:
            ov = overrides.get(item.local_id)
            if ov:
                wikidata_studio._apply_override(item, ov)

    _sanitize_canonical_claims(native_items, context)
    if reconcile and native_items:
        from converter.wikidata.reconciler import (  # noqa: PLC0415
            prewarm_reconciler_for_items,
        )

        from app.pipeline.wikidata_upload import _make_reconciler  # noqa: PLC0415

        prewarm_reconciler_for_items(_make_reconciler(), native_items)
        for item, outcome in zip(native_items, _reconcile_sync(native_items), strict=True):
            if outcome.existing_qid and not item.existing_qid:
                item.existing_qid = outcome.existing_qid

    claim_total = max(len(native_items), 1)
    claim_progress = meter.observer()
    for index, item in enumerate(native_items, start=1):
        recover_person_identifiers_from_evidence(item)
        if index == claim_total or index % 25 == 0:
            claim_progress(index, claim_total)

    dropped_person_ids = [
        item.local_id
        for item in native_items
        if (
            str(item.entity_type or "").strip().lower() == "person"
            and not is_publishable_person_item(item)
        )
    ]
    if dropped_person_ids:
        logger.warning(
            "Dropping identifierless canonical Wikidata persons before validation: %s",
            ", ".join(dropped_person_ids),
        )
        native_items = [
            item
            for item in native_items
            if (
                str(item.entity_type or "").strip().lower() != "person"
                or is_publishable_person_item(item)
            )
        ]

    conflicted_person_ids = _drop_conflicted_person_items(native_items, context)
    if conflicted_person_ids:
        logger.warning(
            "Dropping authority-conflicted canonical Wikidata persons: %s",
            ", ".join(conflicted_person_ids),
        )
        native_items = [
            item for item in native_items
            if item.local_id not in set(conflicted_person_ids)
        ]

    unconfirmed_ids = _suppress_unconfirmed_person_identity(native_items, context)
    if unconfirmed_ids:
        logger.warning(
            "Suppressing identity claims on persons whose authority is unconfirmed "
            "(wikidata_crosscheck_fail / heading_mismatch / preferred↔label): %s",
            ", ".join(unconfirmed_ids),
        )
    # Soft-reject may have stripped the only publishable IDs — drop those persons
    # before local-ref resolve (Rule W-154 / W-170).
    after_strip_dropped = [
        item.local_id
        for item in native_items
        if (
            str(item.entity_type or "").strip().lower() == "person"
            and not is_publishable_person_item(item)
        )
    ]
    if after_strip_dropped:
        logger.warning(
            "Dropping persons left identifierless after unconfirmed-identity strip: %s",
            ", ".join(after_strip_dropped),
        )
        native_items = [
            item
            for item in native_items
            if (
                str(item.entity_type or "").strip().lower() != "person"
                or is_publishable_person_item(item)
            )
        ]

    awaiting_review = []
    if person_proofs is not None:
        reviewed_choices = {
            key for key, override in (overrides or {}).items()
            if override.get("person_identity_choice") and override.get("approved") is True
        }
        if reviewed_choices:
            # A saved choice records the exact prior pooled projection. Rebuild
            # that input for validation without carrying its merges into new
            # automatic person or role claims.
            previous_people, _ = coalesce_person_items_by_strong_identity(
                [deepcopy(item) for item in native_items if item.entity_type == "person"],
            )
            awaiting_review = [item for item in previous_people if item.local_id in reviewed_choices]
        native_items = strip_unproved_person_ids(
            [item for item in native_items if item.local_id not in reviewed_choices], person_proofs,
        )
    native_items, coalesced_persons = coalesce_person_items_by_strong_identity(native_items)
    native_items.extend(awaiting_review)

    _sanitize_canonical_claims(native_items, context)
    if context is not None:
        from app.pipeline.wikidata_reviewed_person_roles import (
            apply_reviewed_person_roles, exclude_reviewed_person_roles,
        )

        apply_reviewed_person_roles(native_items, context.marc_by_cn)
    _align_person_p1559_to_hebrew_label(native_items)
    _scrub_person_aliases(native_items)
    from converter.wikidata.work_author_claims import (
        promote_safe_work_author_claims,  # noqa: PLC0415
    )

    promote_safe_work_author_claims(native_items)
    normalize_work_author_claims(native_items)
    meter.finish_pass()

    # Apply overrides before resolving placeholders. A curator statement edit
    # may itself add a __LOCAL target, and the resolver must see the final item
    # set after identifierless/conflicted persons have been removed.
    from app.pipeline.wikidata_local_refs import (  # noqa: PLC0415
        drop_orphan_significant_person_claims,
        drop_redundant_unknown_text_exemplars,
        resolve_local_references,
    )

    from app.pipeline.wikidata_person_identity_choice import apply_choice, validate_incoming_scope  # noqa: PLC0415

    from app.pipeline.wikidata_source_choices import SOURCE, apply_choices  # noqa: PLC0415

    applied_source_choices = set()
    for item in native_items:
        item.authority_evidence = [row for row in item.authority_evidence if row.get("source") != SOURCE]
        choices = (overrides or {}).get(item.local_id, {}).get("source_review_choices")
        if choices:
            if context is None:
                raise ValueError("The source choices have no current record context.")
            apply_choices(item, choices, context.marc_by_cn)
            applied_source_choices.add(item.local_id)
    expected_source_choices = {key for key, override in (overrides or {}).items()
                               if override.get("source_review_choices") and key in entities_by_local_id}
    if applied_source_choices != expected_source_choices:
        raise ValueError("A reviewed source item disappeared from the canonical projection.")

    applied_choices = set()
    for index, item in enumerate(native_items):
        choice = (overrides or {}).get(item.local_id, {}).get("person_identity_choice")
        if not choice:
            continue
        if (overrides or {}).get(item.local_id, {}).get("approved") is not True:
            raise ValueError("The source person choice no longer has current item approval.")
        source_entity = entities_by_local_id.get(item.local_id)
        if source_entity is None or context is None:
            raise ValueError("The person choice has no current canonical source.")
        chosen = apply_choice(
            wikidata_studio.native_item_payload(item), choice,
            source=source_entity.to_dict(), records=context.marc_by_cn,
        )
        native_items[index] = wikidata_studio.native_item_from_payload(chosen)
        applied_choices.add(item.local_id)
    expected_choices = {key for key, override in (overrides or {}).items()
                        if override.get("person_identity_choice") and key in entities_by_local_id}
    if expected_choices != applied_choices:
        raise ValueError("A reviewed person identity disappeared from the canonical projection.")
    if context is not None:
        exclude_reviewed_person_roles(native_items, context.marc_by_cn)
        if person_proofs is not None:
            native_items = strip_unproved_person_ids(native_items, person_proofs, reviewed_ids=applied_choices)
            strip_unproved_person_roles(native_items, context.marc_by_cn, person_proofs)
    validate_incoming_scope([wikidata_studio.native_item_payload(item) for item in native_items])

    local_ref_stats = resolve_local_references(
        native_items, on_progress=meter.observer(),
    )
    meter.finish_pass()
    drop_orphan_significant_person_claims(native_items)
    drop_redundant_unknown_text_exemplars(native_items)

    per_item_issues: list[list[dict[str, Any]]] = []
    validate_total = max(len(native_items), 1)
    validate_progress = meter.observer()
    for index, item in enumerate(native_items, start=1):
        issue_dicts: list[dict[str, Any]] = []
        for issue in [*validate_item(item), *_resolved_holding_issues(item, context)]:
            sev = issue.severity if hasattr(issue, "severity") else str(issue)
            code = issue.code if hasattr(issue, "code") else ""
            msg = issue.message if hasattr(issue, "message") else str(issue)
            log_fn = logger.error if sev == "error" else logger.warning
            log_fn("validate_item [%s] %s: %s", sev.upper(), code, msg)
            issue_dicts.append({"code": code, "severity": sev, "message": msg})
        per_item_issues.append(issue_dicts)
        if index == validate_total or index % 25 == 0:
            validate_progress(index, validate_total)
    meter.finish_pass()

    serialised = [wikidata_studio._serialise_item(item) for item in native_items]
    serial_total = max(len(native_items), 1)
    serial_progress = meter.observer()
    for index, (item_dict, item, issues) in enumerate(
        zip(serialised, native_items, per_item_issues, strict=True), start=1,
    ):
        public_type = str(item_dict.get("entity_type") or "")
        if public_type not in PUBLIC_WIKIDATA_ENTITY_TYPES:
            raise ValueError(
                f"Wikidata Studio item {item.local_id} has non-public entity_type: {public_type}",
            )
        entity = entities_by_local_id.get(item.local_id)
        item_dict.update({
            "source_uri": entity.source_uri if entity else item_dict.get("source_uri"),
            "hmo_wikibase_id": entity.wikibase_id if entity else item_dict.get("hmo_wikibase_id"),
            "projection_source": (
                "hmo_wikibase+marc" if legacy_native_items and entity
                else ("marc" if legacy_native_items and not entity else "hmo_wikibase")
            ),
            "source_fingerprint": entity.source_fingerprint if entity else None,
            "validation_issues": issues,
        })
        if index == serial_total or index % 25 == 0:
            serial_progress(index, serial_total)

    meter.finish_pass()
    exporter = QuickStatementsExporter()

    def _on_quickstatements(done: int, total: int) -> None:
        if on_progress is not None:
            on_progress(done, total, "writing QuickStatements")

    exportable = [
        item for item, issues in zip(native_items, per_item_issues, strict=True)
        if not any(issue["code"] in CURRENT_942_VALIDATION_CODES for issue in issues)
    ]
    quickstatements = exporter.export(exportable, on_progress=_on_quickstatements)
    if len(exportable) != len(native_items):
        quickstatements = "/* Some manuscripts need current MARC 942 review. */\n" + quickstatements
    return {
        "items": serialised,
        "native_items": native_items if return_native else None,
        "quickstatements": quickstatements,
        "summary": {
            "total_items": len(serialised),
            "manuscripts": sum(1 for item in native_items if item.entity_type == "manuscript"),
            "persons": sum(1 for item in native_items if item.entity_type == "person"),
            "works": sum(1 for item in native_items if item.entity_type == "work"),
            "statements": sum(len(item.statements) for item in native_items),
            "skipped_entities": max(0, len(materialized) - len(native_items)),
            "rolled_up_entities": rollup_stats["rolled_up_entities"],
            "summarized_hmo_nodes": rollup_stats["summarized_hmo_nodes"],
            "legacy_enriched": bool(legacy_native_items),
            "local_references_degraded": local_ref_stats["degraded"],
            "local_references_dropped": local_ref_stats["dropped"],
            "conflicted_persons_dropped": len(conflicted_person_ids),
            "unconfirmed_person_identity_suppressed": len(unconfirmed_ids),
            "identifierless_after_soft_reject": len(after_strip_dropped),
            "strong_identity_persons_coalesced": coalesced_persons,
        },
    }


def _person_identifier_keys(item: WikidataItem) -> set[str]:
    keys: set[str] = set()
    for statement in item.statements or []:
        pid = str(statement.property_id or "")
        value = str(statement.value or "").strip()
        if not value:
            continue
        if pid == "P214":
            keys.add(f"viaf:{normalize_viaf_id(value) or value.rstrip('/').rsplit('/', 1)[-1]}")
        elif pid == "P8189":
            keys.add(f"mazal:{normalize_authority_id(value) or value}")
        elif pid in _PERSON_IDENTIFIER_PIDS and pid not in {"P214", "P8189"}:
            keys.add(f"id:{pid}:{value}")
    if item.existing_qid:
        keys.add(f"qid:{normalize_wikidata_qid(item.existing_qid) or item.existing_qid}")
    for row in item.authority_evidence or []:
        if not isinstance(row, dict):
            continue
        viaf = normalize_viaf_id(row.get("viaf_uri") or row.get("viaf_id"))
        mazal = normalize_authority_id(row.get("mazal_id") or row.get("identifier"))
        qid = normalize_wikidata_qid(row.get("wikidata_qid") or row.get("identifier"))
        if viaf:
            keys.add(f"viaf:{viaf}")
        if mazal:
            keys.add(f"mazal:{mazal}")
        if qid:
            keys.add(f"qid:{qid}")
    return keys


def _authority_match_keys(match: Mapping[str, Any]) -> set[str]:
    payload = match.get("payload") or {}
    if not isinstance(payload, Mapping):
        payload = {}
    keys: set[str] = set()
    viaf = normalize_viaf_id(match.get("viaf_id") or payload.get("viaf_uri"))
    mazal = normalize_authority_id(match.get("mazal_id"))
    qid = normalize_wikidata_qid(match.get("wikidata_qid") or payload.get("wikidata_qid"))
    if viaf:
        keys.add(f"viaf:{viaf}")
    if mazal:
        keys.add(f"mazal:{mazal}")
    if qid:
        keys.add(f"qid:{qid}")
    return keys


def _authority_match_conflicts(
    match: Mapping[str, Any],
    record: Mapping[str, Any],
) -> bool:
    payload = match.get("payload") or {}
    if not isinstance(payload, Mapping):
        payload = {}
    flags = set(match.get("guard_flags") or []) | set(payload.get("guard_flags") or [])
    if flags & _HARD_REJECT_AUTHORITY_FLAGS:
        return True
    from converter.authority.stage3_guards import (  # noqa: PLC0415
        evaluate_date_conflict,
        evaluate_modern_person_conflict,
    )

    from app.pipeline.marc_date_sources import manuscript_production_year  # noqa: PLC0415

    ms_year = manuscript_production_year(dict(record))
    birth = match.get("birth_year") or payload.get("birth_year")
    death = match.get("death_year") or payload.get("death_year")
    try:
        birth_year = int(birth) if birth is not None else None
    except (TypeError, ValueError):
        birth_year = None
    try:
        death_year = int(death) if death is not None else None
    except (TypeError, ValueError):
        death_year = None
    if evaluate_modern_person_conflict(ms_year, birth_year):
        return True
    return bool(
        evaluate_date_conflict(
            role=str(match.get("role") or ""),
            ms_year=ms_year,
            person_birth_year=birth_year,
            person_death_year=death_year,
        )
    )


def _item_label_texts(item: WikidataItem) -> list[str]:
    return [
        str(value).strip()
        for value in (item.labels or {}).values()
        if str(value or "").strip()
    ]


def _preferred_names_from_evidence(item: WikidataItem) -> list[str]:
    prefs: list[str] = []
    for row in item.authority_evidence or []:
        if not isinstance(row, Mapping):
            continue
        for key in ("preferred_name_heb", "preferred_name_lat", "matched_name"):
            text = str(row.get(key) or "").strip()
            if text and text not in prefs:
                prefs.append(text)
    return prefs


def _preferred_names_from_context(
    item: WikidataItem,
    context: CanonicalStudioContext | None,
) -> list[str]:
    """Recover Mazal preferred names via emitted P8189 when evidence was slimmed."""
    if context is None:
        return []
    prefs: list[str] = []
    for statement in item.statements or []:
        if str(statement.property_id or "") != "P8189":
            continue
        mazal = normalize_authority_id(statement.value)
        if not mazal:
            continue
        match = context.matches_by_mazal.get(mazal) or {}
        for key in ("preferred_name_heb", "preferred_name_lat", "matched_name", "entity_text"):
            text = str(match.get(key) or "").strip()
            if text and text not in prefs:
                prefs.append(text)
    return prefs


def _same_family_different_person(label: str, preferred: str) -> bool:
    """True when surnames match but given names do not (Sara Molho vs Shabtai Molho).

    Broader preferred↔label mismatch is common on *passing* rows (family vs
    personal headings, toponymic bynames). Stripping those is a regression.
    Same-family / different-given is the conflation that must never ship.
    Surname comparison ignores internal spaces (``אל חמדי`` vs ``אלחמדי``) and
    reunites a split ``אל`` particle so natural-order tokenisation does not
    drop the article from the family name.
    """
    from converter.authority.heading_fidelity import (  # noqa: PLC0415
        _given_and_surname,
        heading_matches,
    )
    from converter.authority.wikidata_crosscheck import hebrew_label_matches  # noqa: PLC0415

    if not label or not preferred or heading_matches(label, preferred):
        return False
    label_given, label_surname = _given_and_surname(label)
    pref_given, pref_surname = _given_and_surname(preferred)
    if not (label_given and pref_given and label_surname and pref_surname):
        return False

    def _surname_keys(text: str) -> list[str]:
        compact = re.sub(r"[\s\u05be\-]+", "", text)
        keys = {compact, text}
        # ``אל חמדי`` tokenises to surname ``חמדי``; ``אלחמדי`` stays whole.
        if compact.startswith("אל") and len(compact) > 2:
            keys.add(compact[2:])
        else:
            keys.add("אל" + compact)
        return [k for k in keys if k]

    surname_ok = any(
        hebrew_label_matches(a, [b], max_distance=1)
        for a in _surname_keys(label_surname)
        for b in _surname_keys(pref_surname)
    )
    if not surname_ok:
        return False
    return not hebrew_label_matches(label_given, [pref_given], max_distance=1)


def _same_family_heading_conflict(item: WikidataItem, prefs: list[str]) -> bool:
    """True when a preferred form is the same family but a different person."""
    labels = _item_label_texts(item)
    if not prefs or not labels:
        return False
    from converter.authority.heading_fidelity import heading_matches  # noqa: PLC0415

    if any(heading_matches(label, preferred) for label in labels for preferred in prefs):
        return False
    return any(
        _same_family_different_person(label, preferred)
        for label in labels
        for preferred in prefs
    )


def _hebrew_preferred_heading_mismatch(item: WikidataItem, prefs: list[str]) -> bool:
    """True when a Hebrew Mazal preferred heading names someone else (W-173).

    Export-34 Person_147/95/32 kept P8189 because same-family conflict only
    fires when surnames match. Completely different Hebrew preferred forms
    (``עלי בן סולימאן`` vs ``סלימן בן סאלם``) must also strip identifiers.
    Latin-only preferred rows are ignored here so HE label + EN preferred
    pairs that already ship as full are not over-stripped.
    """
    labels = _item_label_texts(item)
    if not prefs or not labels:
        return False
    from converter.authority.heading_fidelity import heading_matches  # noqa: PLC0415
    from converter.wikidata.item_builder import _has_hebrew_script  # noqa: PLC0415

    hebrew_prefs = [p for p in prefs if _has_hebrew_script(p)]
    if not hebrew_prefs:
        return False
    if any(heading_matches(label, preferred) for label in labels for preferred in prefs):
        return False
    from converter.authority.heading_fidelity import (  # noqa: PLC0415
        _name_tokens,
        given_names_match,
    )
    from converter.authority.wikidata_crosscheck import hebrew_label_matches  # noqa: PLC0415

    # A byname can be absent, but shared ancestors cannot establish identity
    # when the person's own given name differs.
    for label in labels:
        label_tokens = [token for token in _name_tokens(label) if token != "בן"]
        for preferred in hebrew_prefs:
            preferred_tokens = [
                token for token in _name_tokens(preferred) if token != "בן"
            ]
            if not given_names_match(label, preferred):
                continue
            shared = sum(
                hebrew_label_matches(left, [right], max_distance=1)
                for left in label_tokens
                for right in preferred_tokens
            )
            if shared >= 2:
                return False
    return not any(
        heading_matches(label, preferred)
        for label in labels
        for preferred in hebrew_prefs
    )


def _item_has_biographical_dates(item: WikidataItem) -> bool:
    return any(
        str(statement.property_id or "") in _PERSON_BIOGRAPHY_PIDS
        for statement in item.statements or []
    )


def _patronymic_father_id_with_dates(item: WikidataItem, prefs: list[str]) -> bool:
    """True when Mazal dates name a relative embedded in the MARC heading.

    Export-28 Person_91: label ``יהויכין בן מרדכי`` (19th-c. loans) carried
    Mazal ``מרדכי בן יהושע`` (1290–1355). Broader patronymic strip hits ~12
    full-passing rows; gating on emitted P569/P570 keeps the passer hit count
    at zero while still stripping the chronologically impossible identity.
    """
    if not prefs or not _item_has_biographical_dates(item):
        return False
    labels = _item_label_texts(item)
    if not labels:
        return False
    from converter.authority.heading_fidelity import (  # noqa: PLC0415
        _given_and_surname,
        _name_tokens,
        heading_matches,
    )
    from converter.authority.wikidata_crosscheck import hebrew_label_matches  # noqa: PLC0415

    for label in labels:
        for preferred in prefs:
            if heading_matches(label, preferred):
                continue
            label_given, _ = _given_and_surname(label)
            pref_given, _ = _given_and_surname(preferred)
            if not (label_given and pref_given):
                continue
            if hebrew_label_matches(label_given, [pref_given], max_distance=1):
                continue
            label_parts = _name_tokens(label)
            preferred_parts = _name_tokens(preferred)
            if any(
                hebrew_label_matches(token, [pref_given], max_distance=1)
                for token in label_parts[1:]
            ):
                return True
            if any(
                hebrew_label_matches(token, [label_given], max_distance=1)
                for token in preferred_parts[1:]
            ):
                return True
    return False


def _suppress_unconfirmed_person_identity(
    items: list[WikidataItem],
    context: CanonicalStudioContext | None = None,
) -> list[str]:
    """Strip identity claims from an unconfirmed authority row (Rule W-170).

    ``wikidata_crosscheck_fail`` means no Wikidata label for that cluster is
    within two edits of the MARC name — we cannot confirm the identity for this
    heading. ``heading_mismatch`` means Mazal preferred_name names someone else.
    Canonical HMO can still emit P8189 without that flag; recover only the
    same-family / different-given conflation (Sara≠Shabtai) and the
    date-gated patronymic father-ID case (יהויכין vs מרדכי 1290–1355) from
    evidence or the Mazal row behind P8189 — not every preferred↔label
    disagreement (those ship on many full-passing rows). Strip identifiers and
    P1559; clear a bad ``existing_qid``; the later W-154 gate drops the person
    when nothing publishable remains. Dates go with the same pass (Rule W-166).
    """
    from converter.authority.heading_fidelity import heading_mismatch_reason  # noqa: PLC0415

    suppressed: list[str] = []
    for item in items:
        if str(item.entity_type or "").strip().lower() != "person":
            continue
        flags: set[str] = set()
        for row in item.authority_evidence or []:
            if isinstance(row, Mapping):
                flags |= {str(f) for f in (row.get("guard_flags") or [])}
        prefs = _preferred_names_from_evidence(item) or _preferred_names_from_context(
            item, context,
        )
        family_conflict = _same_family_heading_conflict(item, prefs)
        father_dates_conflict = _patronymic_father_id_with_dates(item, prefs)
        heb_pref_conflict = _hebrew_preferred_heading_mismatch(item, prefs)
        conflict = family_conflict or father_dates_conflict or heb_pref_conflict
        if conflict and not getattr(item, "heading_mismatch", None):
            labels = _item_label_texts(item)
            item.heading_mismatch = {
                "marc": labels[0] if labels else "",
                "authority": prefs[0] if prefs else "",
                "reason": heading_mismatch_reason(
                    labels[0] if labels else "",
                    prefs[0] if prefs else "",
                ),
            }
        untrusted = bool(flags & _SOFT_REJECT_AUTHORITY_FLAGS) or bool(
            getattr(item, "heading_mismatch", None)
        ) or conflict
        if not untrusted:
            continue
        if item.existing_qid:
            item.existing_qid = None
        kept = [
            statement for statement in item.statements or []
            if str(statement.property_id or "") not in _UNCONFIRMED_IDENTITY_PIDS
        ]
        if len(kept) != len(item.statements or []):
            item.statements = kept
            suppressed.append(item.local_id)
        elif item.local_id not in suppressed and (
            conflict or getattr(item, "heading_mismatch", None)
        ):
            suppressed.append(item.local_id)
        for lang, text in list((item.descriptions or {}).items()):
            cleaned = re.sub(r"\s*\([^)]*\d{3,4}[^)]*\)", "", str(text or "")).strip()
            if cleaned != text:
                item.descriptions[lang] = cleaned
    return suppressed


def _suppress_unconfirmed_person_dates(
    items: list[WikidataItem],
    context: CanonicalStudioContext | None = None,
) -> list[str]:
    """Compat alias — identity strip now covers dates too (Rule W-170)."""
    return _suppress_unconfirmed_person_identity(items, context)


def _align_person_p1559_to_hebrew_label(items: list[WikidataItem]) -> None:
    """After merge, P1559 MUST equal ``labels["he"]`` (Rule W-170)."""
    for item in items:
        if str(item.entity_type or "").strip().lower() != "person":
            continue
        he_label = str((item.labels or {}).get("he") or "").strip()
        without = [
            statement for statement in item.statements or []
            if str(statement.property_id or "") != "P1559"
        ]
        if he_label:
            without.append(
                WikidataStatement(
                    property_id="P1559",
                    value=he_label,
                    value_type="monolingualtext",
                    language="he",
                )
            )
        item.statements = without


def _scrub_person_aliases(items: list[WikidataItem]) -> None:
    """Drop different-person aliases that survived label assembly (W-173)."""
    for item in items:
        if str(item.entity_type or "").strip().lower() != "person":
            continue
        labels = dict(item.labels or {})
        aliases = {
            lang: list(values)
            for lang, values in (item.aliases or {}).items()
            if isinstance(values, list)
        }
        item.aliases = _filter_person_aliases(_dedupe_aliases(aliases, labels), labels)


def _drop_conflicted_person_items(
    items: list[WikidataItem],
    context: CanonicalStudioContext | None,
) -> list[str]:
    if context is None:
        return []
    dropped: list[str] = []
    for item in items:
        if str(item.entity_type or "").strip().lower() != "person":
            continue
        if not any(
            str(statement.property_id or "") in _PERSON_BIOGRAPHY_PIDS
            for statement in item.statements or []
        ) and not item.authority_evidence:
            continue
        identifiers = _person_identifier_keys(item)
        matched: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for raw_cn in item.records or []:
            cn = canonical_control_number(raw_cn)
            record = context.marc_by_cn.get(cn)
            if not record:
                continue
            for raw_match in record.get("marc_authority_matches") or []:
                if not isinstance(raw_match, dict):
                    continue
                if identifiers & _authority_match_keys(raw_match):
                    matched.append((record, raw_match))
        if matched and all(_authority_match_conflicts(match, record) for record, match in matched):
            dropped.append(str(item.local_id or ""))
    return [local_id for local_id in dropped if local_id]


def _resolved_holding_issues(
    item: WikidataItem, context: CanonicalStudioContext | None,
) -> list[ValidationIssue]:
    if item.entity_type != "manuscript" or context is None or len(item.records) != 1:
        return []
    cn = canonical_control_number(item.records[0])
    record = context.marc_by_cn.get(cn) or {}
    shelfmark = str(record.get("holding_942_shelfmark") or "").strip()
    holder = str(record.get("holding_942_name") or "").strip()
    if not shelfmark or not holder:
        return []

    from converter.wikidata.holding_institutions import resolve_holder
    from converter.wikidata.item_builder import manuscript_en_label

    issues = []
    shelfmarks = [
        unicodedata.normalize("NFC", str(s.value or "").strip()) for s in item.statements
        if s.property_id == "P217" and s.rank != "deprecated"
    ]
    if shelfmarks != [unicodedata.normalize("NFC", shelfmark)]:
        issues.append(ValidationIssue(
            "error", "CURRENT_942_SHELFMARK_MISMATCH",
            "The item needs exactly one active shelfmark from the resolved current MARC 942.",
        ))
    expected = {
        unicodedata.normalize("NFC", manuscript_en_label(shelfmark, name, record))
        for name in (holder, resolve_holder(holder).display_name)
    }
    label = unicodedata.normalize("NFC", item.labels.get("en") or "")
    if label not in expected and not any(label == f"{value} · {cn}" for value in expected):
        issues.append(ValidationIssue(
            "error", "CURRENT_942_LABEL_MISMATCH",
            "The English label must match the resolved current MARC 942 holding and shelfmark.",
        ))
    return issues


def _sanitize_canonical_claims(
    items: list[WikidataItem],
    context: CanonicalStudioContext | None,
) -> None:
    """Remove known broad subjects and unsupported canonical holder claims."""
    from converter.wikidata.catalog_notes import is_catalog_note_placeholder  # noqa: PLC0415
    from converter.wikidata.catalog_references import catalog_reference_code, catalog_reference_text
    from converter.wikidata.content_projection import letter_content_occurrences
    from converter.wikidata.holding_institutions import current_shelfmark_requires_review
    from converter.wikidata.item_builder import WikidataItemBuilder  # noqa: PLC0415
    from converter.wikidata.manuscript_projection import (  # noqa: PLC0415
        _current_holder_names,
        _current_holder_qid,
        _place_qid_for_label,
    )
    from converter.wikidata.marc_subject_resolve import (  # noqa: PLC0415
        canonical_reference_grounded_in_subjects,
    )

    form_builder = WikidataItemBuilder()

    for item in items:
        kept: list[WikidataStatement] = []
        record: dict[str, Any] | None = None
        if context is not None and str(item.entity_type or "").lower() == "manuscript":
            cn = next(
                (
                    canonical_control_number(raw_cn)
                    for raw_cn in item.records or []
                    if canonical_control_number(raw_cn)
                ),
                "",
            )
            record = context.marc_by_cn.get(cn)
        holder_qid = None
        current_shelfmark = ""
        shelfmark_requires_review = False
        expected_script_qids: set[str] | None = None
        expected_instance_qids: set[str] | None = None
        replaced_catalog_values: set[str] = set()
        letter_occurrences = []
        attestation_qids: set[str] = set()
        if record is not None:
            from converter.wikidata.item_builder import (  # noqa: PLC0415
                SCRIPT_MODE_TO_QID,
                SCRIPT_TYPE_TO_QID,
            )

            holder_qid = _current_holder_qid(record, _current_holder_names(record))
            current_shelfmark = unicodedata.normalize(
                "NFC", str(record.get("holding_942_shelfmark") or "").strip(),
            )
            shelfmark_requires_review = current_shelfmark_requires_review(record)
            expected_instance_qids = set(form_builder._determine_instance_type(record))
            expected_script_qids = set()
            st = record.get("script_type")
            if st and str(st) in SCRIPT_TYPE_TO_QID:
                expected_script_qids.add(SCRIPT_TYPE_TO_QID[str(st)])
            sm = record.get("script_mode")
            if sm and str(sm) in SCRIPT_MODE_TO_QID:
                expected_script_qids.add(SCRIPT_MODE_TO_QID[str(sm)])
            replaced_catalog_values = {
                catalog_reference_text(reference)
                for reference in record.get("catalog_references") or []
                if catalog_reference_text(reference) != catalog_reference_code(reference)
            }
            letter_occurrences = letter_content_occurrences(record)
            attestation_qids = {
                qid
                for entry in record.get("related_places") or []
                if isinstance(entry, dict)
                and str(entry.get("role") or "").casefold()
                in {
                    "place of attestation",
                    "attestation place",
                }
                and (
                    qid := _place_qid_for_label(str(entry.get("name") or entry.get("place") or ""))
                )
            }
        for statement in item.statements or []:
            pid = str(statement.property_id or "")
            value = str(statement.value or "")
            if pid == "P217":
                if shelfmark_requires_review or (
                    current_shelfmark
                    and unicodedata.normalize("NFC", value.strip()) != current_shelfmark
                ):
                    continue
            if pid == "P528" and value in replaced_catalog_values:
                continue
            if (
                record is not None and not letter_occurrences and pid == "P3342"
                and any(q.get("property") == "P3831" and q.get("value") == "Q10359183" for q in statement.qualifiers)
            ):
                continue
            if letter_occurrences:
                if pid == "P136" and value == "Q133492":
                    continue
                if (
                    pid == "P3342"
                    and not any(q.get("property") == "P958" for q in statement.qualifiers)
                    and any(
                        q.get("property") == "P3831"
                        and q.get("value") in {"Q10359183", "Q28008314"}
                        for q in statement.qualifiers
                    )
                ):
                    continue
            if (
                pid == "P7153"
                and record is not None
                and record.get("related_places")
                and value not in attestation_qids
                and any(
                    q.get("property") == "P3831" and q.get("value") == "Q127695525"
                    for q in statement.qualifiers
                )
            ):
                continue
            if pid == "P921" and value in _BROAD_MAIN_SUBJECT_QIDS:
                continue
            book = _BIBLE_BOOK_P921_QIDS.get(value)
            if pid == "P921" and book and record is not None:
                if not canonical_reference_grounded_in_subjects(
                    record, {"hierarchy": "Bible", "book": book},
                ):
                    continue
            if pid == "P195" and record is not None and value != holder_qid:
                continue
            if (
                pid == "P31" and value == "Q123172729"
                and expected_instance_qids is not None and value not in expected_instance_qids
            ):
                continue
            if pid == "P9302" and expected_script_qids is not None and value not in expected_script_qids:
                continue
            if pid == "P1684" and is_catalog_note_placeholder(value):
                continue
            if pid in {"P1104", "P2048", "P2049", "P2635"} and str(statement.value_type or "").lower() != "quantity":
                continue
            if pid == "P2093" and value:
                # WikidataStatement has no value_label field — the label the
                # judge sees is stamped later from value. Normalize value in
                # place; non-frozen dataclass, direct assignment is safe.
                fixed = _latin_author_casing(value)
                if fixed != value:
                    statement.value = fixed
            if pid == "P136" and value in _NON_GENRE_QIDS:
                continue
            if pid == "P6216" and value != _PUBLIC_DOMAIN_QID:
                statement = replace(statement, value=_PUBLIC_DOMAIN_QID)
            kept.append(statement)
        item.statements = kept

        if record is not None:
            from app.pipeline.wikidata_colophon_cleanup import (  # noqa: PLC0415
                collapse_source_colophon_wrappers,
            )

            collapse_source_colophon_wrappers(
                item, source_text=str(record.get("colophon_text") or ""),
                control_number=cn,
            )


_LATIN_LOWER_RE = re.compile(r"^[a-z0-9 ,.\-'\u2019]+$")


def _latin_author_casing(value: str) -> str:
    """Title-case an all-lowercase Latin author string.

    The HMO snapshot stores author name strings verbatim from 505/500
    responsibility text — several arrive lowercased ("levi, benedetto"),
    which the judge reads as a name that matches no evidence channel
    (2026-10-04: 134 work partials). Hebrew strings pass through untouched.
    """
    text = str(value or "").strip()
    if not text or not _LATIN_LOWER_RE.match(text):
        return text
    out: list[str] = []
    for word in text.split(" "):
        if not word:
            out.append(word)
        elif word[0].isalpha():
            out.append(word[0].upper() + word[1:])
        else:
            out.append(word)
    return " ".join(out)


def quickstatements_from_canonical(entities: Iterable[CanonicalHmoEntity]) -> str:
    from converter.wikidata.quickstatements import QuickStatementsExporter  # noqa: PLC0415

    return QuickStatementsExporter().export(native_items_from_hmo(entities))


def _wikidata_entity_type(entity: CanonicalHmoEntity) -> str:
    strategy = STRATEGY_BY_LOCAL_NAME.get(entity.entity_type or "")
    if strategy and strategy.projection_status == "direct_wikidata_item":
        return strategy.item_entity_type
    return ""


def _projection_strategy(entity: CanonicalHmoEntity) -> ProjectionStrategy | None:
    return STRATEGY_BY_LOCAL_NAME.get(entity.entity_type or "")


def _index_entities_by_control_number(
    entities: Iterable[CanonicalHmoEntity],
) -> dict[str, list[CanonicalHmoEntity]]:
    by_cn: dict[str, list[CanonicalHmoEntity]] = {}
    seen_by_cn: dict[str, set[str]] = {}
    for entity in entities:
        strategy = _projection_strategy(entity)
        if strategy is None or strategy.projection_status != "summarized_in_wikidata":
            continue
        if _wikidata_entity_type(entity):
            continue
        for raw_cn in entity.control_numbers:
            cn = canonical_control_number(str(raw_cn))
            if not cn:
                continue
            seen = seen_by_cn.setdefault(cn, set())
            if entity.local_id not in seen:
                seen.add(entity.local_id)
                by_cn.setdefault(cn, []).append(entity)
    return by_cn


def _allowed_rollup_pids(entity: CanonicalHmoEntity) -> frozenset[str]:
    strategy = _projection_strategy(entity)
    if strategy is None or strategy.projection_status != "summarized_in_wikidata":
        return frozenset()
    return frozenset(strategy.wikidata_properties)


def _rollup_sources_for(
    target: CanonicalHmoEntity,
    target_wd_type: str,
    all_entities: list[CanonicalHmoEntity],
    entities_by_cn: dict[str, list[CanonicalHmoEntity]],
    *,
    uploadable_ids: set[str] | None = None,
) -> list[CanonicalHmoEntity]:
    """Collect summarized HMO nodes whose claims fold onto a public Wikidata item."""
    if target_wd_type not in PUBLIC_WIKIDATA_ENTITY_TYPES:
        return []
    if target_wd_type == "manuscript":
        own_cn = canonical_control_number(identity_control_number(target))
        target_cns = {own_cn} if own_cn else set()
    else:
        target_cns = {
            canonical_control_number(str(cn))
            for cn in target.control_numbers
            if canonical_control_number(str(cn))
        }
    if not target_cns:
        return []

    if uploadable_ids is None:
        uploadable_ids = {
            entity.local_id
            for entity in all_entities
            if _wikidata_entity_type(entity)
        }
    related: list[CanonicalHmoEntity] = []
    seen_local_ids: set[str] = set()

    for cn in target_cns:
        for entity in entities_by_cn.get(cn, ()):
            if entity.local_id == target.local_id:
                continue
            if entity.local_id in seen_local_ids:
                continue
            if entity.local_id in uploadable_ids:
                continue
            strategy = _projection_strategy(entity)
            if strategy is None or strategy.projection_status != "summarized_in_wikidata":
                continue
            if target_wd_type == "work" and entity.entity_type not in _WORK_ROLLUP_ENTITY_TYPES:
                continue
            if target_wd_type == "manuscript":
                if entity.entity_type in _WORK_ROLLUP_ENTITY_TYPES:
                    continue
                ent_own_cn = canonical_control_number(identity_control_number(entity))
                if ent_own_cn and ent_own_cn not in target_cns:
                    continue
            seen_local_ids.add(entity.local_id)
            related.append(entity)
    return related


def _rollup_summary_stats(
    materialized: list[CanonicalHmoEntity],
    uploadable: list[CanonicalHmoEntity],
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, int]:
    entities_by_cn = _index_entities_by_control_number(materialized)
    uploadable_ids = {
        entity.local_id
        for entity in materialized
        if _wikidata_entity_type(entity)
    }
    rolled_up_ids: set[str] = set()
    summarized_nodes = 0
    scan_total = len(materialized) + len(uploadable)
    scanned = 0

    def _tick() -> None:
        nonlocal scanned
        scanned += 1
        if on_progress is not None and (scanned == scan_total or scanned % 25 == 0):
            on_progress(scanned, scan_total)

    for entity in materialized:
        strategy = _projection_strategy(entity)
        if strategy and strategy.projection_status == "summarized_in_wikidata":
            summarized_nodes += 1
        _tick()
    for entity in uploadable:
        wd_type = _wikidata_entity_type(entity) or ""
        for source in _rollup_sources_for(
            entity, wd_type, materialized, entities_by_cn, uploadable_ids=uploadable_ids,
        ):
            rolled_up_ids.add(source.local_id)
        _tick()
    return {
        "rolled_up_entities": len(rolled_up_ids),
        "summarized_hmo_nodes": summarized_nodes,
    }


def _default_instance_qid(entity_type: str) -> str:
    if entity_type == "manuscript":
        return Q_MANUSCRIPT
    if entity_type == "work":
        return Q_WRITTEN_WORK
    if entity_type == "person":
        return Q_HUMAN
    return ""


def _property_local_name(property_uri: str) -> str:
    return ontology_local_name(property_uri)


def _claim_scalar_value(claim: dict[str, Any]) -> str:
    value = claim.get("value")
    if isinstance(value, dict):
        return str(value.get("text") or value.get("value") or "").strip()
    return str(value or claim.get("wikidata_value") or claim.get("target_qid") or "").strip()


def _accepted_wikidata_qid(entity: CanonicalHmoEntity) -> str | None:
    accepted_qids = {
        qid for qid in (
            normalize_wikidata_qid(evidence_row_ids(evidence).get("wikidata") or "")
            for evidence in entity.authority_evidence
            if evidence.get("accepted") is True
        )
        if qid
    }
    return next(iter(accepted_qids)) if len(accepted_qids) == 1 else None


def _person_has_upload_identifier(entity: CanonicalHmoEntity) -> bool:
    if _accepted_wikidata_qid(entity):
        return True
    for claim in native_wikidata_claims(entity):
        if claim["property"] in _PERSON_IDENTIFIER_PIDS:
            return True
    for evidence in entity.authority_evidence:
        if evidence.get("accepted") is not True:
            continue
        ids = evidence_row_ids(evidence)
        if normalize_viaf_id(ids.get("viaf") or ""):
            return True
        mazal = str(ids.get("mazal") or "")
        if mazal.startswith("9870"):
            return True
    for claim in entity.claims:
        property_name = _property_local_name(str(claim.get("property_uri") or ""))
        if property_name == "viaf_id" and normalize_viaf_id(_claim_scalar_value(claim)):
            return True
        if property_name in {"external_identifier_nli", "external_uri_nli", "authority_id", "mazal_id"}:
            value = normalize_authority_id(_claim_scalar_value(claim))
            if value and value.startswith("9870"):
                return True
    return False


def _is_boilerplate_description(text: str) -> bool:
    cleaned = str(text or "").strip()
    if not cleaned:
        return True
    return any(pattern.search(cleaned) for pattern in _BOILERPLATE_DESCRIPTION)


_CATALOG_NOTE_DESCRIPTION = (
    re.compile(r"MARC 33[678]"),
    re.compile(r"content type:|media type:|carrier type:", re.I),
    re.compile(r"^\s*(f|ff)\.?\s*\d+[ab]?\s*[:.]", re.I),
    re.compile(r"^\s*(According to|Related material|Formerly|Bound with)\b", re.I),
    re.compile(r"^\s*(דף|דפים|בסוף|בראש|בתוך)\s"),
)

_MAX_DESCRIPTION_PROSE_LENGTH = 180


def _is_catalog_note_description(text: str) -> bool:
    """True when a stored description is really a MARC note (Rule W-137)."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return True
    if len(cleaned) > _MAX_DESCRIPTION_PROSE_LENGTH:
        return True
    return any(pattern.search(cleaned) for pattern in _CATALOG_NOTE_DESCRIPTION)


def _truncate_description(text: str) -> str:
    cleaned = str(text or "").strip()
    if len(cleaned) <= _MAX_DESCRIPTION_LENGTH:
        return cleaned
    cut = cleaned[: _MAX_DESCRIPTION_LENGTH - 1]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip() + "…"


def _upload_labels(entity: CanonicalHmoEntity) -> dict[str, str]:
    """Backward-compatible label fallback (no type/context). Prefer
    ``_wikidata_labels_and_aliases``.
    """
    labels, _aliases = _wikidata_labels_and_aliases(entity, _wikidata_entity_type(entity) or "")
    return labels


def _wikidata_labels_and_aliases(
    entity: CanonicalHmoEntity,
    entity_type: str,
    *,
    context: CanonicalStudioContext | None = None,
) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Public Wikidata labels: script-correct slots, natural person order, MS shelfmark en."""
    from converter.wikidata.item_builder import (  # noqa: PLC0415
        _has_hebrew_script,
        _holding_institution_name,
        _is_placeholder_title,
        _normalise_label,
        _strip_person_name_qualifiers,
        _to_natural_name_order,
    )

    raw_labels = {
        str(lang): str(value).strip()
        for lang, value in (entity.labels or {}).items()
        if str(value).strip()
    }
    aliases: dict[str, list[str]] = {
        str(lang): [str(v).strip() for v in values if str(v).strip()]
        for lang, values in (entity.aliases or {}).items()
        if isinstance(values, list)
    }

    if entity_type == "manuscript":
        return _manuscript_labels_and_aliases(
            entity,
            raw_labels,
            aliases,
            context=context,
            normalise=_normalise_label,
            has_hebrew=_has_hebrew_script,
            is_placeholder=_is_placeholder_title,
            holding_name=_holding_institution_name,
        )
    if entity_type == "person":
        return _person_labels_and_aliases(
            entity,
            raw_labels,
            aliases,
            context=context,
            normalise=_normalise_label,
            has_hebrew=_has_hebrew_script,
            strip_qualifiers=_strip_person_name_qualifiers,
            to_natural=_to_natural_name_order,
        )
    if entity_type == "work":
        return _work_labels_and_aliases(
            raw_labels,
            aliases,
            normalise=_normalise_label,
            has_hebrew=_has_hebrew_script,
        )

    if raw_labels:
        return _route_labels_by_script(raw_labels, has_hebrew=_has_hebrew_script), aliases
    if entity.control_numbers:
        return {"en": f"NLI manuscript {identity_control_number(entity)}"}, aliases
    return {"en": entity.local_id.replace("QDraft_", "").replace("_", " ")}, aliases


def _route_labels_by_script(
    raw_labels: Mapping[str, str],
    *,
    has_hebrew,
) -> dict[str, str]:
    """Never leave Hebrew-only text in ``en`` or Latin-only text in ``he``."""
    out: dict[str, str] = {}
    for lang, value in raw_labels.items():
        text = str(value).strip()
        if not text:
            continue
        hebrew = has_hebrew(text)
        if lang == "en" and hebrew and not re.search(r"[A-Za-z]", text):
            out.setdefault("he", text)
            continue
        if lang == "he" and not hebrew and re.search(r"[A-Za-z]", text):
            out.setdefault("en", text)
            continue
        out[str(lang)] = text
    return out


def _manuscript_labels_and_aliases(
    entity: CanonicalHmoEntity,
    raw_labels: Mapping[str, str],
    aliases: dict[str, list[str]],
    *,
    context: CanonicalStudioContext | None,
    normalise,
    has_hebrew,
    is_placeholder,
    holding_name,
) -> tuple[dict[str, str], dict[str, list[str]]]:
    labels: dict[str, str] = {}
    record = _marc_record_for_entity(entity, context)
    title = ""
    if record:
        title = str(record.get("title") or "").strip()
    if not title:
        title = str(raw_labels.get("he") or raw_labels.get("en") or "").strip()
    title_clean = normalise(title) if title else ""
    title_has_hebrew = has_hebrew(title_clean)
    placeholder = is_placeholder(title_clean) if title_clean else False

    if title_clean and not placeholder and not title_has_hebrew:
        labels["en"] = title_clean
        aliases.setdefault("en", []).append(title_clean)

    from converter.wikidata.holding_institutions import current_shelfmark_requires_review

    shelfmark = ""
    unresolved_shelfmark = bool(record and current_shelfmark_requires_review(record))
    if record:
        shelfmark = (
            str(record.get("holding_942_shelfmark") or "").strip()
            or ("" if unresolved_shelfmark else normalise(str(record.get("shelfmark") or "")))
        )
    if not shelfmark and not unresolved_shelfmark:
        shelfmark = _shelfmark_from_claims(entity)
    cn = ""
    if record:
        cn = str(record.get("_control_number") or record.get("control_number") or "").strip()
    if not cn and entity.control_numbers:
        cn = identity_control_number(entity)

    # A manuscript is a physical carrier, so its label is a DESIGNATION — holder
    # plus shelfmark — not the title of a text it happens to contain. 64 of 68
    # manuscripts in run 48ba6c13 carried the MARC 245 in `labels.he`, which the
    # judge flagged as "the work title, not the manuscript" (Rule W-164). The
    # title stays searchable as an alias.
    designation_suffix = shelfmark or cn
    if designation_suffix:
        from converter.wikidata.item_builder import (  # noqa: PLC0415
            manuscript_en_label,
            manuscript_record_label,
        )

        holding = holding_name(record) if record else ""
        labels["en"] = (
            manuscript_en_label(shelfmark, holding, record) if shelfmark
            else manuscript_record_label(cn, record)
        )
        labels["he"] = _hebrew_manuscript_label(record, designation_suffix)
        if title_clean and title_has_hebrew:
            aliases.setdefault("he", []).append(title_clean)
    elif title_clean and title_has_hebrew and not placeholder:
        # Nothing better exists: no shelfmark and no control number, so the title
        # is the only designation available.
        labels["he"] = title_clean
    elif title_clean:
        aliases.setdefault("he", []).append(title_clean)

    if "en" not in labels and "he" not in labels:
        labels = _route_labels_by_script(raw_labels, has_hebrew=has_hebrew) or {
            "en": entity.local_id.replace("QDraft_", "").replace("_", " "),
        }

    labels_out = labels
    aliases_out = _dedupe_aliases(aliases, labels)
    # Mirror legacy W-171/W-174 work-title alias strip on the canonical path.
    if record:
        from converter.wikidata.item_models import WikidataItem  # noqa: PLC0415
        from converter.wikidata.manuscript_metadata import (  # noqa: PLC0415
            _restrict_aliases_under_designation,
            _strip_work_titles_from_aliases,
        )

        tmp = WikidataItem(labels=dict(labels_out), aliases=dict(aliases_out))
        _strip_work_titles_from_aliases(tmp, record)
        _restrict_aliases_under_designation(tmp, primary_title=title_clean)
        aliases_out = tmp.aliases
    return labels_out, aliases_out


def _person_labels_and_aliases(
    entity: CanonicalHmoEntity,
    raw_labels: Mapping[str, str],
    aliases: dict[str, list[str]],
    *,
    context: CanonicalStudioContext | None,
    normalise,
    has_hebrew,
    strip_qualifiers,
    to_natural,
) -> tuple[dict[str, str], dict[str, list[str]]]:
    labels: dict[str, str] = {}

    def _place(name: str, *, as_alias: bool = False) -> None:
        cleaned = normalise(_strip_ms_scope_suffix(strip_qualifiers(name)))
        if not cleaned:
            return
        natural = normalise(strip_qualifiers(to_natural(cleaned)))
        lang = "he" if has_hebrew(natural) else "en"
        if as_alias or (lang in labels and labels[lang] != natural):
            if natural and natural not in (aliases.get(lang) or []):
                aliases.setdefault(lang, []).append(natural)
            return
        labels[lang] = natural
        if cleaned != natural and cleaned not in (aliases.get(lang) or []):
            aliases.setdefault(lang, []).append(cleaned)

    primary = str(raw_labels.get("he") or raw_labels.get("en") or "").strip()
    if primary:
        _place(_strip_ms_scope_suffix(primary))

    for lang, value in raw_labels.items():
        text = str(value).strip()
        if text and text != primary:
            _place(_strip_ms_scope_suffix(text), as_alias=lang in labels)

    if context is not None:
        match = _authority_match_for_entity(entity, context)
        if match:
            from converter.authority.heading_fidelity import (  # noqa: PLC0415
                heading_matches,
            )

            primary_label = labels.get("he") or labels.get("en") or ""
            for key in ("preferred_name_heb", "preferred_name_lat", "matched_name", "entity_text"):
                pref = str(match.get(key) or "").strip()
                if not pref:
                    continue
                if primary_label and not heading_matches(primary_label, pref):
                    continue
                _place(pref, as_alias=True)

    if not labels:
        labels = _route_labels_by_script(raw_labels, has_hebrew=has_hebrew)
    if not labels:
        labels = {"en": entity.local_id.replace("QDraft_", "").replace("_", " ")}
    return labels, _filter_person_aliases(_dedupe_aliases(aliases, labels), labels)


def _work_labels_and_aliases(
    raw_labels: Mapping[str, str],
    aliases: dict[str, list[str]],
    *,
    normalise,
    has_hebrew,
) -> tuple[dict[str, str], dict[str, list[str]]]:
    labels: dict[str, str] = {}
    for lang, value in raw_labels.items():
        stripped = re.sub(r"\s*\(MS\s+\d+\)\s*$", "", str(value).strip(), flags=re.IGNORECASE)
        title = normalise(stripped)
        if not title:
            continue
        if has_hebrew(title):
            labels.setdefault("he", title)
        else:
            labels.setdefault("en", title)
            if title not in (aliases.get("en") or []):
                aliases.setdefault("en", []).append(title)
    if not labels:
        labels = _route_labels_by_script(raw_labels, has_hebrew=has_hebrew)
    return labels, _dedupe_aliases(aliases, labels)


def _dedupe_aliases(
    aliases: Mapping[str, list[str]],
    labels: Mapping[str, str],
) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for lang, values in aliases.items():
        seen: set[str] = set()
        kept: list[str] = []
        label = str(labels.get(lang) or "").strip()
        for raw in values:
            text = str(raw or "").strip()
            if not text or text == label or text in seen:
                continue
            seen.add(text)
            kept.append(text)
        if kept:
            out[lang] = kept
    return out


def _filter_person_aliases(
    aliases: Mapping[str, list[str]],
    labels: Mapping[str, str],
) -> dict[str, list[str]]:
    """Drop aliases that name a different person than the item label (W-172)."""
    from converter.authority.heading_fidelity import heading_matches  # noqa: PLC0415

    primary = str(labels.get("he") or labels.get("en") or "").strip()
    if not primary:
        return dict(aliases)
    out: dict[str, list[str]] = {}
    for lang, values in aliases.items():
        kept = [text for text in values if heading_matches(primary, text)]
        if kept:
            out[lang] = kept
    return out


def _marc_record_for_entity(
    entity: CanonicalHmoEntity,
    context: CanonicalStudioContext | None,
) -> dict[str, Any] | None:
    """The MARC record this entity *is about* — its own, never a linked one.

    Everything downstream of this decides identity (label, shelfmark, holder,
    description). Taking "the first linked record that exists" is what let one
    manuscript's shelfmark label three others (Rule W-137).
    """
    if context is None:
        return None
    cn = identity_control_number(entity)
    record = context.marc_by_cn.get(cn) if cn else None
    return dict(record) if record else None


def _corroborated_work_uri_sources(
    entity: CanonicalHmoEntity,
    context: CanonicalStudioContext,
) -> list[tuple[str, dict[str, object], str]] | None:
    """Corroborate a local author-qualified URI with current source title and author."""
    from converter.transformer.uri_generator import UriGenerator  # noqa: PLC0415
    from converter.rdf.rdf_helpers import (  # noqa: PLC0415
        disambiguate_work_label, sanitize_work_title, shorten_isbd_label,
    )
    from converter.wikidata.content_projection import (  # noqa: PLC0415
        _content_author,
        structured_work_attribution,
    )

    generator = UriGenerator()
    source_uri = str(entity.source_uri or "")
    if not source_uri.startswith(f"{generator.namespace}Work_") or "_by_" not in source_uri:
        return None
    titles = _work_title_candidates(entity)
    if any(str(generator.work_uri(title)) == source_uri for title in titles):
        return None
    matches: dict[tuple[str, str], tuple[str, dict[str, object], str]] = {}
    for raw_cn in entity.control_numbers:
        cn = canonical_control_number(raw_cn)
        record = context.marc_by_cn.get(cn)
        if not record:
            continue
        pairs: list[tuple[str, str]] = []
        main_title = str(record.get("title") or "")
        for author in record.get("authors") or []:
            if isinstance(author, Mapping):
                role = str(author.get("role") or "author").casefold()
                if role not in {"author", "attributed author", "presumed author"}:
                    continue
                name = str(author.get("name") or author.get("heading") or "")
            else:
                name = str(author or "")
            pairs.append((main_title, name))
        for content in record.get("contents") or []:
            if not isinstance(content, dict) or content.get("rejected") is True:
                continue
            attribution = structured_work_attribution(content)
            pairs.append((attribution.title, _content_author(record, attribution) or ""))
        for title, name in pairs:
            sanitized = sanitize_work_title(title) or title
            shortened = shorten_isbd_label(sanitized)
            forms = {title, shortened, disambiguate_work_label(shortened, cn) or shortened}
            if (name.strip() and any(_titles_match(title, candidate) for candidate in titles)
                    and any(str(generator.work_uri(form, name)) == source_uri for form in forms)):
                matches[(cn, name)] = (cn, dict(record), name)
    return [matches[key] for key in sorted(matches)]


def _work_identity_record(
    entity: CanonicalHmoEntity,
    context: CanonicalStudioContext | None,
) -> tuple[str, dict[str, Any] | None]:
    """The single record this WORK item is attested from (Rule W-165).

    Manuscripts have had this anchor since Rule W-137; works had none, so the
    label came from the HMO snapshot, the description's "attested in NLI record X"
    clause came from the first control number that happened to index, and
    `work_candidate_evidence` came from an independent third walk. `QDraft_Work_37`
    ended up naming three different records at once.

    Precedence:
      1. ``identity_control_number(entity)`` when it indexes in ``marc_by_cn``;
      2. the UNIQUE control number whose MARC 245 / contents / mentions / related
         works strictly match this work's own label;
      3. ``("", None)`` — fail closed rather than pick one.
    """
    if context is None:
        return "", None

    uri_sources = _corroborated_work_uri_sources(entity, context)
    if uri_sources is not None:
        return (uri_sources[0][0], uri_sources[0][1]) if uri_sources else ("", None)

    identity_cn = identity_control_number(entity)
    if identity_cn:
        record = context.marc_by_cn.get(identity_cn)
        if record:
            return identity_cn, dict(record)

    titles = _work_title_candidates(entity)
    if not titles:
        return "", None

    matches: list[tuple[str, dict[str, Any]]] = []
    for raw_cn in entity.control_numbers:
        cn = canonical_control_number(str(raw_cn)) or ""
        record = context.marc_by_cn.get(cn) if cn else None
        if not record:
            continue
        if any(_titles_match(t, cn_title) for t in titles for cn_title in _record_titles(record)):
            matches.append((cn, dict(record)))
    if len(matches) == 1:
        return matches[0]
    return "", None


def _record_titles(record: dict[str, Any]) -> list[str]:
    """Every title a record attests, for anchoring a work to it."""
    from converter.rdf.rdf_helpers import parse_contents_entry  # noqa: PLC0415

    titles: list[str] = []
    main = str(record.get("title") or "").strip()
    if main:
        titles.append(main)
    for content in record.get("contents") or []:
        title = _contents_row_fields(content, parse_contents_entry)[0]
        if title:
            titles.append(title)
    for key in ("work_mentions", "related_works"):
        for row in record.get(key) or []:
            text = (
                str(row.get("title") or row.get("name") or "")
                if isinstance(row, dict) else str(row)
            ).strip()
            if text:
                titles.append(text)
    return titles


def _shelfmark_from_claims(entity: CanonicalHmoEntity) -> str:
    from converter.wikidata.item_builder import _normalise_label  # noqa: PLC0415

    for claim in entity.claims:
        local = ontology_local_name(str(claim.get("property_uri") or ""))
        pid = str(claim.get("property_id") or claim.get("wikidata_property") or "")
        if local == "shelfmark" or pid in {"P217", "inventory_number"}:
            value = str(claim.get("value") or "").strip()
            if value:
                return _normalise_label(value)
    return ""


def _work_candidate_evidence_for(
    entity: CanonicalHmoEntity,
    *,
    context: CanonicalStudioContext | None,
) -> list[dict[str, object]]:
    """Stamp accepted W-68 evidence for a CREATE work, or leave empty to drop."""
    from converter.rdf.rdf_helpers import parse_contents_entry, sanitize_work_title  # noqa: PLC0415
    from converter.wikidata.item_builder import _is_placeholder_title  # noqa: PLC0415
    from converter.wikidata.property_mapping import known_work_qid_for_title  # noqa: PLC0415
    from converter.wikidata.work_candidates import assess_work_candidate  # noqa: PLC0415

    titles = _work_title_candidates(entity)
    if not titles:
        return []

    known_qid = _accepted_wikidata_qid(entity)
    for candidate in titles:
        known_qid = known_qid or known_work_qid_for_title(candidate)

    def _try_assess(
        title: str,
        *,
        source_field: str,
        approved: bool = False,
        known: str | None = None,
        candidate_kind: str = "",
        folio_range: str = "",
        sequence: object = None,
        source_text: str = "",
        source_record_id: str = "",
        source_scope: str = "record",
    ) -> list[dict[str, object]] | None:
        decision = assess_work_candidate(
            title,
            source_field=source_field,
            approved=approved,
            known_qid=known or known_qid,
            candidate_kind=candidate_kind,
            folio_range=folio_range,
            sequence=sequence,
            source_text=source_text or title,
        )
        if decision.accepted:
            evidence = decision.evidence()
            # Always present, even when empty: "no record backs this row" is a
            # stated fact, not a missing key. 45 of 106 rows in the export carried
            # no `source_record_id` at all (Rule W-165).
            evidence["source_record_id"] = source_record_id or ""
            evidence["source_scope"] = source_scope
            return [evidence]
        return None

    if context is not None:
        for title in titles:
            match = _authority_work_match(title, context)
            if match:
                hit = _try_assess(
                    title,
                    source_field="AUTHORITY",
                    approved=True,
                    known=normalize_wikidata_qid(match.get("wikidata_qid")),
                    source_text=str(
                        match.get("entity_text") or match.get("matched_name") or title
                    ),
                    source_record_id=_work_identity_record(entity, context)[0],
                    source_scope="authority",
                )
                if hit:
                    return hit

        # ONE record, not an independent walk of every linked control number.
        # The description cites the anchor, so the evidence must come from the same
        # record or the item names two sources at once (Rule W-165).
        anchor_cn, anchor_record = _work_identity_record(entity, context)
        for raw_cn, record in (
            [(anchor_cn, anchor_record)] if anchor_record is not None else []
        ):
            for content in record.get("contents") or []:
                content_title, folio, sequence, source_text, source_field = (
                    _contents_row_fields(content, parse_contents_entry)
                )
                if not any(_titles_match(t, content_title) for t in titles):
                    continue
                hit = _try_assess(
                    content_title or titles[0],
                    source_field=source_field,
                    folio_range=folio,
                    sequence=sequence,
                    source_text=source_text,
                    source_record_id=canonical_control_number(str(raw_cn)),
                )
                if hit:
                    return hit

            for mention in record.get("work_mentions") or []:
                if isinstance(mention, dict):
                    mention_title = str(
                        mention.get("title") or mention.get("text") or ""
                    ).strip()
                    kind = str(
                        mention.get("kind") or mention.get("candidate_kind") or "named_work"
                    )
                    source_text = str(mention.get("source_text") or mention_title)
                else:
                    mention_title = str(mention).strip()
                    kind = "named_work"
                    source_text = mention_title
                if not any(_titles_match(t, mention_title) for t in titles):
                    continue
                hit = _try_assess(
                    mention_title or titles[0],
                    source_field="500",
                    candidate_kind=kind,
                    source_text=source_text,
                    source_record_id=canonical_control_number(str(raw_cn)),
                )
                if hit:
                    return hit

            for related in record.get("related_works") or []:
                if isinstance(related, dict):
                    related_title = str(
                        related.get("title") or related.get("text") or ""
                    ).strip()
                    related_qid = normalize_wikidata_qid(
                        related.get("wikidata_qid") or related.get("qid")
                    ) or known_work_qid_for_title(related_title)
                    source_text = str(related.get("source_text") or related_title)
                else:
                    related_title = str(related).strip()
                    related_qid = known_work_qid_for_title(related_title)
                    source_text = related_title
                if not any(_titles_match(t, related_title) for t in titles):
                    continue
                hit = _try_assess(
                    related_title or titles[0],
                    source_field="RELATED",
                    known=related_qid,
                    approved=bool(related_qid),
                    source_text=source_text,
                    source_record_id=canonical_control_number(str(raw_cn)),
                )
                if hit:
                    return hit

            # Main MARC 245 work (GraphBuilder always mints F1_Work from 245).
            marc_title = sanitize_work_title(str(record.get("title") or "")).strip()
            if (
                marc_title
                and not _is_placeholder_title(marc_title)
                and any(_titles_match(t, marc_title) for t in titles)
            ):
                has_catalog_creators = bool(
                    record.get("authors") or record.get("author")
                )
                source_field = "100/245" if has_catalog_creators else "245"
                hit = _try_assess(
                    marc_title,
                    source_field=source_field,
                    candidate_kind=(
                            "marc_title_author"
                            if has_catalog_creators
                            else "marc_245_title"
                    ),
                    source_text=marc_title,
                    source_record_id=canonical_control_number(str(raw_cn)),
                )
                if hit:
                    return hit

    # These two rest on a known QID rather than on a record, so they say so
    # instead of leaving `source_record_id` silently absent (Rule W-165).
    if known_qid:
        hit = _try_assess(
            titles[0], source_field="HMO", known=known_qid, source_scope="hmo_wikibase",
        )
        if hit:
            return hit

    for title in titles:
        mapped = known_work_qid_for_title(title)
        if mapped:
            hit = _try_assess(
                title, source_field="KNOWN_ALIAS", known=mapped,
                source_scope="known_wikidata_work",
            )
            if hit:
                return hit

    return []


def _work_title_candidates(entity: CanonicalHmoEntity) -> list[str]:
    from converter.rdf.rdf_helpers import sanitize_work_title  # noqa: PLC0415

    seen: set[str] = set()
    out: list[str] = []

    def _add(raw: object) -> None:
        text = sanitize_work_title(str(raw or "")).strip()
        if not text:
            return
        for candidate in (text, _strip_ms_scope_suffix(text)):
            key = candidate.casefold()
            if not candidate or key in seen:
                continue
            seen.add(key)
            out.append(candidate)

    for lang in ("he", "en"):
        _add((entity.labels or {}).get(lang))
    for values in (entity.aliases or {}).values():
        if isinstance(values, list):
            for value in values:
                _add(value)
    for claim in entity.claims:
        local = ontology_local_name(str(claim.get("property_uri") or ""))
        if local in {"has_title", "title"}:
            _add(claim.get("value"))
    return out


_TITLE_VALUE_PIDS = frozenset({"P1476", "P1680", "P1932"})


def _claim_value_for(property_id: str, value: str) -> str:
    """Sanitise title-valued claims the same way labels are sanitised.

    `P1476` shipped raw ISBD pairs like `"הגדה של פסח :" "מנהג אשכנז."` while the
    label carried the clean form — the same string, quoted twice, disagreeing
    with itself (Rule W-45 / W-50 hygiene, enforced on the canonical claim path
    at Rule W-138).
    """
    if property_id not in _TITLE_VALUE_PIDS:
        return value
    from converter.rdf.rdf_helpers import sanitize_work_title  # noqa: PLC0415

    cleaned = sanitize_work_title(str(value or ""))
    return cleaned or value


def _known_qid_from_work_evidence(work_evidence: list[dict[str, Any]]) -> str:
    """Resolve the known Wikidata QID that made a work candidate acceptable.

    ``assess_work_candidate`` accepts a candidate with ``reason
    known_wikidata_work`` when its *evidence* title matches a known work, but
    the item's own label may be a longer ISBD form that no longer matches
    exactly (Rule W-78). Recovering the QID from the evidence titles keeps the
    two decisions consistent (Rule W-138 follow-up).
    """
    from converter.rdf.rdf_helpers import sanitize_work_title  # noqa: PLC0415
    from converter.wikidata.property_mapping import known_work_qid_for_title  # noqa: PLC0415

    for row in work_evidence:
        if not isinstance(row, dict) or row.get("accepted") is not True:
            continue
        for key in ("title", "raw_title", "source_text"):
            candidate = str(row.get(key) or "").strip()
            if not candidate:
                continue
            for form in (candidate, sanitize_work_title(candidate)):
                qid = known_work_qid_for_title(form)
                if qid:
                    return qid
    return ""


def _strip_ms_scope_suffix(title: str) -> str:
    return re.sub(
        r"\s*\(MS\s+[\d\"']+\)\s*$",
        "",
        str(title or "").strip(),
        flags=re.IGNORECASE,
    ).strip()


def _authority_work_match(
    title: str,
    context: CanonicalStudioContext,
) -> dict[str, Any] | None:
    from converter.rdf.rdf_helpers import sanitize_work_title  # noqa: PLC0415

    keys = {
        title.casefold(),
        sanitize_work_title(title).casefold().strip(" .,;:/-\"'"),
        _strip_ms_scope_suffix(title).casefold(),
    }
    work_roles = {
        "work", "contained_work", "contained work", "related_work",
        "related work", "subject",
    }
    for key in keys:
        if not key:
            continue
        match = context.matches_by_name.get(key)
        if not match:
            continue
        kind = str(match.get("entity_kind") or "").casefold().replace("-", "_")
        role = str(match.get("role") or "").casefold().replace("-", "_")
        if kind == "work" or role in work_roles or role.replace(" ", "_") in {
            "contained_work", "related_work",
        }:
            return match
    return None


def _contents_row_fields(
    content: object,
    parse_contents_entry,
) -> tuple[str, str, object, str, str]:
    if isinstance(content, dict):
        raw = str(
            content.get("raw")
            or content.get("source_text")
            or content.get("title")
            or content.get("text")
            or ""
        ).strip()
        parsed = parse_contents_entry(raw) if raw else {}
        content_title = str(
            content.get("title") or content.get("text") or parsed.get("title") or ""
        ).strip()
        if not content_title and parsed.get("title"):
            content_title = str(parsed["title"]).strip()
        folio = str(
            content.get("folio")
            or content.get("folio_range")
            or parsed.get("folio_range")
            or ""
        )
        sequence = content.get("sequence") or content.get("seq") or parsed.get("sequence")
        source_text = raw or content_title
        source_field = str(content.get("source_field") or "505").strip().upper() or "505"
        if source_field not in {"505", "500"}:
            source_field = "505"
        return content_title, folio, sequence, source_text, source_field

    raw = str(content).strip()
    parsed = parse_contents_entry(raw) if raw else {}
    content_title = str(parsed.get("title") or raw).strip()
    return (
        content_title,
        str(parsed.get("folio_range") or ""),
        parsed.get("sequence"),
        raw or content_title,
        "505",
    )


_TITLE_MATCH_STRICT = "strict"
_TITLE_MATCH_LOOSE = "loose"
# A loose match needs enough text to mean anything. "מחזור" matching
# "מחזור מנהג אשכנז המערבי (וורמיזא) לכל השנה" is how QDraft_Work_37 bound to the
# wrong record.
_LOOSE_MATCH_MIN_CHARS = 8
_LOOSE_MATCH_MIN_TOKENS = 2


def _normalise_work_title(text: str) -> str:
    from converter.rdf.rdf_helpers import sanitize_work_title  # noqa: PLC0415

    return _strip_ms_scope_suffix(
        sanitize_work_title(str(text or "")),
    ).casefold().strip(" .,;:/-\"'")


def _isbd_stem(text: str) -> str:
    """The part before an ISBD subtitle break, so `A : B` matches `A`."""
    for sep in (" : ", ". ", " — ", " - "):
        head, found, _tail = text.partition(sep)
        if found and head.strip():
            return head.strip(" .,;:/-\"'")
    return text


def _titles_match(left: str, right: str, *, mode: str = _TITLE_MATCH_STRICT) -> bool:
    """Do two titles name the same work?

    ``strict`` is the only mode allowed to establish identity or to ACCEPT
    evidence: equality after work-title sanitisation, optionally up to an ISBD
    subtitle break. ``loose`` keeps the old substring behaviour for discovery and
    ranking only, floored so a single short word cannot match a long title
    (Rule W-165).
    """
    a = _normalise_work_title(left)
    b = _normalise_work_title(right)
    if not a or not b:
        return False
    if a == b:
        return True
    if _isbd_stem(a) == _isbd_stem(b):
        return True
    if mode == _TITLE_MATCH_STRICT:
        return False
    shorter = a if len(a) <= len(b) else b
    if len(shorter) < _LOOSE_MATCH_MIN_CHARS:
        return False
    if len(shorter.split()) < _LOOSE_MATCH_MIN_TOKENS:
        return False
    return a in b or b in a


def _upload_descriptions(
    entity: CanonicalHmoEntity,
    entity_type: str,
    *,
    context: CanonicalStudioContext | None = None,
) -> dict[str, str]:
    from converter.wikidata.item_validator import is_generated_person_description

    # Manuscripts: the generated form wins. HMO manuscript descriptions are
    # `rdfs:comment` catalog notes ("According to Louis Levin…", "Related
    # material: AHW-14", RDA 33x carrier terms) — evidence, not descriptions.
    # Every manuscript carrying one was judged partial/fail; the generated
    # "<language> manuscript, <date>, <holder>" form passed (Rule W-137).
    if entity_type == "manuscript" and context is not None:
        enriched = _enriched_description(entity, entity_type, context)
        if enriched:
            return enriched

    cleaned: dict[str, str] = {}
    label_words = {
        word.casefold()
        for value in entity.labels.values()
        for word in re.findall(r"[\w\u0590-\u05ff]+", str(value or ""))
        if word
    }
    for lang, value in entity.descriptions.items():
        text = str(value or "").strip().rstrip("·").strip()
        if not text or _is_boilerplate_description(text):
            continue
        if entity_type == "person" and is_generated_person_description(text):
            continue
        if entity_type == "manuscript" and _is_catalog_note_description(text):
            continue
        # A description that is the entity's own name (in any word order —
        # the authority heading vs the natural-order label) describes
        # nothing (2026-10-06: 'נשיא, דוד בן אהרן ·' shipped against the
        # natural-order label and the judge failed the identity).
        desc_words = {
            word.casefold()
            for word in re.findall(r"[\w\u0590-\u05ff]+", text)
            if word
        }
        if entity_type == "person" and desc_words and desc_words <= label_words:
            continue
        slot = _description_language_slot(str(lang), text)
        if not slot:
            continue
        cleaned.setdefault(slot, _truncate_description(text))
    if cleaned:
        return cleaned

    if context is not None:
        enriched = _enriched_description(entity, entity_type, context)
        if enriched:
            return enriched

    if entity_type == "manuscript":
        return {"en": _truncate_description("Hebrew manuscript, National Library of Israel")}
    if entity_type == "person":
        return {"en": _truncate_description("person associated with Hebrew manuscripts")}
    if entity_type == "work":
        return {"en": _truncate_description("Work preserved in a Hebrew manuscript")}
    return {}


_HEBREW_CHARS = re.compile(r"[֐-׿]")
_LATIN_CHARS = re.compile(r"[A-Za-z]")

# Israeli holders whose Hebrew name is the institution's *own* name, not a
# translation. Foreign institutions intentionally keep their Latin name here
# rather than have us invent a Hebrew form — extend this map only with a
# name the institution itself uses (Rule W-140).
def _description_language_slot(lang: str, text: str) -> str:
    """Route a description to the language it is actually written in.

    45 work items shipped Hebrew text in the ``en`` slot (Rule W-69 covered the
    generated form only, not stored HMO comments). A mixed-script description
    cannot be trusted as either language, so it is dropped and the generated
    form takes over (Rule W-137).
    """
    hebrew = bool(_HEBREW_CHARS.search(text))
    latin = bool(_LATIN_CHARS.search(text))
    if hebrew and latin:
        return "" if lang == "en" else lang
    if hebrew:
        return "he"
    if latin:
        return "en"
    return lang


def _hebrew_manuscript_label(record: dict[str, Any] | None, suffix: str) -> str:
    """`he` designation label — delegates to the one builder in the mirror."""
    from converter.wikidata.item_builder import (  # noqa: PLC0415
        manuscript_he_designation,
    )

    return manuscript_he_designation(record, suffix)


def _hebrew_manuscript_description(record: dict[str, Any]) -> str:
    """Hebrew counterpart of the generated manuscript description.

    Keeps the ``he`` slot from falling back to a MARC note (Rule W-137). Only
    evidenced fragments are used — no invented date or holder.
    """
    # The language word follows the record, exactly as the `en` description
    # does — a hardcoded "עברי" made 10 Arabic/Italian manuscripts contradict
    # their own English description (Rule W-140).
    from converter.wikidata.item_builder import (  # noqa: PLC0415  # noqa: PLC0415
        _LANG_CODE_TO_HEBREW,
        HEBREW_INSTITUTION_NAMES,
        _holding_institution_name,
        _is_printed_facsimile_record,
    )

    languages = record.get("languages") or []
    primary = str(languages[0]) if languages else "heb"
    language_word = _LANG_CODE_TO_HEBREW.get(primary, "עברי")
    # A photostatic reprint is not a manuscript; the `en` description already
    # said so while `he` still called it כתב יד (Rule W-142 / W-77).
    parts = [
        f"מהדורת פקסימיליה מודפסת {language_word}"
        if _is_printed_facsimile_record(record)
        else f"כתב יד {language_word}"
    ]
    dates = record.get("dates")
    if isinstance(dates, dict):
        # Same precision gate as the English description (Rule W-164 / W-170):
        # never put a century midpoint (1001/1501) into the Hebrew description.
        from converter.wikidata.item_builder import _description_date_fragment  # noqa: PLC0415

        fragment = _description_date_fragment(dates)
        if fragment and re.match(r"\d{3,4}$", fragment):
            parts.append(fragment)
        elif fragment and "century" in fragment:
            # Keep HE free of English century prose; omit rather than invent מאה.
            pass
        # else: Hebrew-only century in original_string already handled by fragment
        # returning an English century string — omit from he description.
    holder = _holding_institution_name(record)
    if holder:
        parts.append(HEBREW_INSTITUTION_NAMES.get(holder, holder))
    # Do NOT append shelfmark here. The HE label already uses holder+shelfmark;
    # repeating it made `descriptions.he` identical to `labels.he` whenever the
    # century fragment was omitted (export-33 / Rule W-172). English descriptions
    # also stop at holder.
    if len(parts) == 1:
        return ""
    return ", ".join(parts)


def _enriched_description(
    entity: CanonicalHmoEntity,
    entity_type: str,
    context: CanonicalStudioContext,
) -> dict[str, str]:
    from converter.wikidata.item_builder import (  # noqa: PLC0415
        _build_manuscript_description,
        _build_person_description,
        _build_work_description,
    )

    if entity_type == "manuscript":
        # Its own record only — a linked manuscript's title/date/holder must
        # never describe this one (Rule W-137).
        cn = identity_control_number(entity)
        record = context.marc_by_cn.get(cn) if cn else None
        if record:
            marc = dict(record)
            marc["_control_number"] = cn
            out = {"en": _truncate_description(_build_manuscript_description(marc))}
            hebrew = _hebrew_manuscript_description(marc)
            if hebrew:
                out["he"] = _truncate_description(hebrew)
            return out

    if entity_type == "person":
        match = _authority_match_for_entity(entity, context)
        if match:
            role = str(match.get("role") or "").strip()
            # Dates only from an identifier-backed match. A name-keyed match is
            # a string coincidence: it described a scribe of a 1642 manuscript
            # as "(1786-1874)" — a homonym's lifespan (Rule W-138 / W-67).
            dated_match = _authority_match_for_entity(
                entity, context, identifier_only=True,
            )
            dates = _authority_date_range(dated_match) if dated_match else ""
            return {
                "en": _truncate_description(
                    _build_person_description(
                        role=role,
                        dates_str=dates,
                        is_org=str(match.get("entity_kind") or "").lower() == "organization",
                    ),
                ),
            }

    if entity_type == "work":
        title = entity.labels.get("he") or entity.labels.get("en") or ""
        # The attestation clause must cite the record this work is anchored to, not
        # the first control number that happens to index. It also used to look the
        # CN up as a raw string rather than canonicalising it (Rule W-66), and the
        # `title` computed here was never consulted at all (Rule W-165).
        anchor_cn, anchor_record = _work_identity_record(entity, context)
        if anchor_record is not None:
            marc = dict(anchor_record)
            marc["_control_number"] = anchor_cn
            return {
                "en": _truncate_description(
                    _work_description_with_attestation(entity, marc, context),
                ),
            }
        if title:
            # No anchor: describe the work, but claim no attestation.
            return {
                "en": _truncate_description(
                    _build_work_description(author_name=None, century=None),
                ),
            }
    return {}


def _work_description_with_attestation(
    entity: CanonicalHmoEntity,
    marc: dict[str, Any],
    context: CanonicalStudioContext,
) -> str:
    """Disambiguate a work by century, author and the manuscript attesting it.

    82 works shipped the bare fallback `"Work preserved in a Hebrew
    manuscript"`, which disambiguates nothing — Wikidata descriptions exist to
    tell same-label items apart. Every fragment here is evidence-derived
    (Rule W-138).
    """
    from converter.wikidata.item_builder import (  # noqa: PLC0415
        _build_work_description_for_record,
        _has_hebrew_script,
    )

    author_name = ""
    match = _authority_match_for_entity(entity, context, identifier_only=True)
    if match:
        payload = match.get("payload") or {}
        if isinstance(payload, Mapping):
            candidate = str(payload.get("preferred_name_lat") or "").strip()
            if candidate and not _has_hebrew_script(candidate):
                author_name = candidate

    description = _build_work_description_for_record(
        author_name=author_name or None,
        century=_century_hint_from_record(marc),
        source_record=marc,
    )

    # Cite the control number, not the shelfmark: it is in the item's own
    # record_ids / P3959 and therefore verifiable from the evidence pack
    # (Rule W-138 follow-up — a cited shelfmark read as unsupported on all 105
    # works because a work's evidence does not carry one).
    control_number = canonical_control_number(marc.get("_control_number"))
    if control_number:
        description = f"{description}, attested in NLI record {control_number}"
    return description


def _authority_date_range(match: Mapping[str, Any]) -> str:
    """`birth-death` from an authority payload, or empty when unknown."""
    payload = match.get("payload") or {}
    if not isinstance(payload, Mapping):
        return ""
    birth = payload.get("birth_year")
    death = payload.get("death_year")
    if not birth and not death:
        return ""
    return f"{birth or '?'}-{death or '?'}"


def _authority_match_for_entity(
    entity: CanonicalHmoEntity,
    context: CanonicalStudioContext,
    *,
    identifier_only: bool = False,
) -> dict[str, Any] | None:
    """Resolve the authority match behind an entity.

    ``identifier_only`` refuses the label fallback. A name-keyed match is a
    string coincidence, not an identity: it gave a scribe in a 1642 manuscript
    the dates ``(1786-1874)`` from a homonym. Anything that asserts biographical
    fact (P569/P570 or a dated description) MUST pass ``identifier_only=True``
    (Rule W-138, and Rule W-67's exact-ID requirement).
    """
    for evidence in entity.authority_evidence:
        if evidence.get("accepted") is not True:
            continue
        ids = evidence_row_ids(evidence)
        qid = normalize_wikidata_qid(ids.get("wikidata") or "")
        if qid and qid in context.matches_by_qid:
            return context.matches_by_qid[qid]
        viaf = normalize_viaf_id(ids.get("viaf") or "")
        if viaf and viaf in context.matches_by_viaf:
            return context.matches_by_viaf[viaf]
        mazal = str(ids.get("mazal") or "")
        if mazal and mazal in context.matches_by_mazal:
            return context.matches_by_mazal[mazal]
    for claim in entity.claims:
        property_name = _property_local_name(str(claim.get("property_uri") or ""))
        value = _claim_scalar_value(claim)
        if property_name == "viaf_id":
            viaf = normalize_viaf_id(value)
            if viaf and viaf in context.matches_by_viaf:
                return context.matches_by_viaf[viaf]
        if property_name in {"external_identifier_nli", "external_uri_nli", "authority_id", "mazal_id"}:
            mazal = normalize_authority_id(value)
            if mazal and mazal in context.matches_by_mazal:
                return context.matches_by_mazal[mazal]
    if identifier_only:
        return None
    for label in entity.labels.values():
        key = str(label or "").strip().casefold()
        if key and key in context.matches_by_name:
            return context.matches_by_name[key]
    return None


def _century_hint_from_record(record: Mapping[str, Any]) -> str | None:
    dates = record.get("dates") or {}
    if not isinstance(dates, Mapping):
        return None
    original = str(dates.get("original_string") or "").strip()
    match = re.search(r"\d{1,2}(?:th|st|nd|rd)\s*century", original, re.IGNORECASE)
    return match.group(0).lower() if match else None


def _append_manuscript_bridge_statements(
    entity: CanonicalHmoEntity,
    entity_type: str,
    statements: list[WikidataStatement],
) -> None:
    if entity_type != "manuscript" or not entity.control_numbers:
        return
    control_number = identity_control_number(entity)
    if not control_number:
        return
    # Drop ontology IRIs / dead MS_ slugs that may have been rolled up from
    # live HMO claims before attaching the browseable Item:Q bridge.
    kept: list[WikidataStatement] = []
    for stmt in statements:
        if stmt.property_id in (P_EXACT_MATCH, P_DESCRIBED_AT_URL):
            if not is_browseable_hmo_wikibase_url(str(stmt.value or "")):
                continue
        kept.append(stmt)
    statements.clear()
    statements.extend(kept)

    wikibase_url = resolve_hmo_bridge_url(
        control_number,
        {control_number: entity.wikibase_id},
        wikibase_qid=entity.wikibase_id,
    )
    if not wikibase_url:
        return
    existing = {(stmt.property_id, str(stmt.value or "")) for stmt in statements}
    if (P_EXACT_MATCH, wikibase_url) not in existing:
        statements.append(WikidataStatement(property_id=P_EXACT_MATCH, value=wikibase_url, value_type="url"))
    if (P_DESCRIBED_AT_URL, wikibase_url) not in existing:
        statements.append(WikidataStatement(property_id=P_DESCRIBED_AT_URL, value=wikibase_url, value_type="url"))
