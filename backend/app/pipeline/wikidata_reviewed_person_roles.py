"""Project manuscript role claims that have exact, reviewed MARC evidence."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from app.pipeline import marc_occurrences as marc
from app.pipeline.wikidata_local_refs import LOCAL_PREFIX
from converter.wikidata.item_models import (
    WikidataItem,
    WikidataStatement,
    merge_statement_references,
)
from converter.wikidata.property_mapping import Q_FORMER_OWNER_ROLE, Q_KTIV, nli_catalog_url


@dataclass(frozen=True)
class ReviewedPersonRole:
    field: str
    name: str
    field_digest: str
    note_field: str
    note_digest: str
    property_id: str
    person_qid: str | None
    legacy_digest: str = ""
    role_qid: str | None = None
    urls: tuple[str, ...] = ()
    replaces_scribe: str | None = None
    folio: str | None = None
    authority_id: str | None = None
    authority_property_id: str = "P8189"
    excluded_qid: str | None = None
    identity_url: str | None = None
    hebrew_sitelink: str | None = None

    @property
    def is_marc_700_former_owner(self) -> bool:
        return (
            bool(self.person_qid) and self.field.startswith("700:")
            and self.property_id == "P3342" and self.role_qid == Q_FORMER_OWNER_ROLE
        )

    def statement(self, control: str) -> WikidataStatement:
        if self.excluded_qid:
            raise ValueError("A reviewed exclusion cannot create a statement.")
        reference = [
            {"property": "P248", "value": Q_KTIV, "type": "item", "value_namespace": "wikidata"},
            {"property": "P3959", "value": control, "type": "external-id"},
            *[
                {"property": "P854", "value": url, "type": "url"}
                for url in (nli_catalog_url(control), *self.urls)
            ],
        ]
        if self.folio:
            reference.append({"property": "P304", "value": self.folio, "type": "string"})
        qualifiers = [{"property": "P1932", "value": self.name, "type": "string"}]
        if self.role_qid:
            qualifiers.append({"property": "P3831", "value": self.role_qid, "type": "item"})
        return WikidataStatement(
            self.property_id,
            self.person_qid,
            "item" if self.person_qid else "somevalue",
            qualifiers=qualifiers,
            references=reference,
            reference_blocks=[reference],
        )


_REVIEWED = {
    control: tuple(
        ReviewedPersonRole(**{**entry, "urls": tuple(entry.get("urls", ()))}) for entry in entries
    )
    for control, entries in json.loads(
        Path(__file__).with_name("wikidata_reviewed_role_sources.json").read_text(encoding="utf-8")
    ).items()
}


def _digest(payload: object) -> str:
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _field_digest(field: Mapping[str, object]) -> str:
    return _digest([field["tag"], field["indicators"], field["subfields"]])


def legacy_source_digest(record: Mapping[str, object]) -> str:
    """Pin the legacy import that the reviewer compared with the full MARC."""
    fields = {k: v for k, v in record.items() if re.fullmatch(r"[0-9]{3}\$[a-z0-9]", k)}
    for key in (
        "title",
        "authors",
        "contributors",
        "provenance",
        "notes",
        "colophon",
        "shelfmark",
        "genres",
    ):
        fields[key] = record.get(key) or None
    return _digest(fields)


def reviewed_roles(control: str, record: Mapping[str, object]) -> tuple[ReviewedPersonRole, ...]:
    """Accept a review only when both original MARC occurrences still agree."""
    candidates = _REVIEWED.get(control)
    if not candidates:
        return ()
    fields = {marc.source_key(row): row for row in marc.occurrences(record)}
    if not fields and not record.get("fields"):
        signature = legacy_source_digest(record)
        return tuple(proof for proof in candidates if proof.legacy_digest == signature)
    return tuple(
        proof
        for proof in candidates
        if (source := fields.get(proof.field))
        and (note := fields.get(proof.note_field))
        and _field_digest(source) == proof.field_digest
        and _field_digest(note) == proof.note_digest
    )


def _heading(value: object) -> str:
    return " ".join(str(value or "").strip(" ,.;:\"'").casefold().split())


def _qualifier_values(statement: WikidataStatement, property_id: str) -> list[object]:
    return [row.get("value") for row in statement.qualifiers if row.get("property") == property_id]


def reviewed_role_excludes(
    control: str, record: Mapping[str, object], field: str, property_id: str,
    role_qid: str | None, candidate_qid: object,
) -> bool:
    return any(
        proof.excluded_qid and proof.excluded_qid == candidate_qid
        and (proof.field, proof.property_id, proof.role_qid) == (field, property_id, role_qid)
        for proof in reviewed_roles(control, record)
    )


def _apply_role(item: WikidataItem, control: str, proof: ReviewedPersonRole) -> None:
    reviewed = proof.statement(control)
    candidate_names = {_heading(proof.name), _heading(proof.replaces_scribe)} - {""}
    role = [proof.role_qid] if proof.role_qid else []
    retained = []
    existing = None
    for statement in item.statements:
        if statement.property_id != proof.property_id or statement.rank == "deprecated":
            retained.append(statement)
            continue
        names = {_heading(name) for name in _qualifier_values(statement, "P1932")}
        matching_role = _qualifier_values(statement, "P3831") == role
        matching_value = proof.person_qid and statement.value == proof.person_qid
        if not matching_role or (not matching_value and not names.intersection(candidate_names)):
            retained.append(statement)
            continue
        if statement.value != reviewed.value or statement.value_type != reviewed.value_type:
            continue
        if proof.person_qid is None and _heading(proof.name) not in names:
            continue
        statement.qualifiers = [
            reviewed.qualifiers[0],
            *[q for q in statement.qualifiers if q.get("property") != "P1932"],
        ]
        if existing is None:
            existing = statement
            retained.append(statement)
        elif statement.qualifiers != existing.qualifiers:
            retained.append(statement)
        else:
            merge_statement_references(existing, statement)
    if existing is None:
        retained.append(reviewed)
    else:
        merge_statement_references(existing, reviewed)
    item.statements = retained


def _item_reviews(
    items: list[WikidataItem],
    records: Mapping[str, Mapping[str, object]],
) -> Iterator[tuple[WikidataItem, str, ReviewedPersonRole]]:
    for item in items:
        if item.entity_type != "manuscript":
            continue
        controls = {str(stmt.value) for stmt in item.statements if stmt.property_id == "P3959"}
        if len(controls) != 1:
            continue
        control = next(iter(controls))
        if control in _REVIEWED and control in records:
            for proof in reviewed_roles(control, records[control]):
                yield item, control, proof


def apply_reviewed_person_roles(
    items: list[WikidataItem],
    records: Mapping[str, Mapping[str, object]],
) -> None:
    """Attach sourced roles to the manuscript projection for the exact record."""
    for item, control, proof in _item_reviews(items, records):
        if not proof.excluded_qid:
            _apply_role(item, control, proof)


def exclude_reviewed_person_roles(
    items: list[WikidataItem],
    records: Mapping[str, Mapping[str, object]],
) -> None:
    """Suppress reviewed false links after the builder applies source choices."""
    local_qids = {
        f"{LOCAL_PREFIX}{item.local_id}": item.existing_qid
        for item in items if item.entity_type == "person" and item.existing_qid
    }
    for item, _, proof in _item_reviews(items, records):
        if not proof.excluded_qid:
            continue
        item.statements = [
            statement for statement in item.statements
            if not (
                statement.property_id == proof.property_id
                and statement.rank != "deprecated"
                and proof.role_qid in _qualifier_values(statement, "P3831")
                and local_qids.get(str(statement.value), statement.value) == proof.excluded_qid
            )
        ]
