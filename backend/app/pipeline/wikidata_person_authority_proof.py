"""Gate projected person IDs and role links on exact catalogue evidence."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from app.pipeline import marc_occurrences as marc
from app.pipeline.marc_verify_context import canonical_control_number, index_marc_records
from app.pipeline.wikidata_reviewed_person_roles import _field_digest
from converter.authority.evidence import authority_value_fits, normalize_authority_id
from converter.wikidata import troki_author_repair as troki
from converter.wikidata.item_models import WikidataItem, WikidataStatement, merge_statement_references
from converter.wikidata.property_mapping import (
    Q_FORMER_OWNER_ROLE, Q_KTIV, Q_POSSIBLY, hmo_wikibase_item_url, nli_catalog_url,
)
from converter.wikidata.reviewed_owner_authority import REVIEWED_OWNER_AUTHORITIES

IDENTIFIER_PROPERTIES = frozenset({"P8189", "P214", "P244", "P227", "P213", "P268"})
_QID = re.compile(r"Q[1-9][0-9]*")
_LOCAL = "__LOCAL:"

_ADLER_NAME = "Adler, Elkan Nathan"


# Each row identifies the same project person on Wikidata and in HMO, then the rejected MAZAL ID.
_REJECTED_MAZAL_MATCHES = (
    ("Q141748465", "Q1095", "987007451406105171"),
    ("Q141748472", "Q1163", "987007305645905171"),
    ("Q141748474", "Q1137", "987007298284205171"),
    ("Q141748475", "Q1169", "987007258460505171"),
    ("Q141748509", "Q1068", "987007593128605171"),
    ("Q141749919", "Q1211", "987007306870005171"),
    ("Q141953245", "Q1125", "987007258572605171"),
    ("Q141953252", "Q1207", "987007316096305171"),
    ("Q141953254", "Q1214", "987007305889305171"),
    ("Q141953257", "Q1223", "987007307983105171"),
    # Each J9U ID below belongs to a different person (live NLI audit, 2026-12-02).
    ("Q141758224", "Q1187", "987007257211705171"),
    ("Q141953231", "Q1119", "987007260765205171"),
    ("Q141953258", "Q1245", "987007265556505171"),
    ("Q141953233", "Q1129", "987007297849505171"),
    ("Q141953259", "Q1030", "987007309253605171"),
    ("Q141953256", "Q1215", "987007309747205171"),
    ("Q141412152", "Q1085", "987007312004505171"),
    ("Q141953246", "Q1181", "987007358126105171"),
    ("Q141953263", "Q1072", "987007412341105171"),
)
_REJECTED_MAZAL_BY_WIKIDATA = {qid: aid for qid, _, aid in _REJECTED_MAZAL_MATCHES}
_REJECTED_MAZAL_BY_HMO = {hmo_wikibase_item_url(hmo): aid for _, hmo, aid in _REJECTED_MAZAL_MATCHES}


@dataclass
class PersonProofs:
    """Proofs from one build's independent authority and MARC inputs."""

    by_control: dict[str, list[PersonProof]] = field(default_factory=dict)


@dataclass(frozen=True)
class PersonProof:
    names: frozenset[str]
    property_id: str
    role_qid: str | None
    identifiers: frozenset[tuple[str, str]]
    qid: str | None = None
    work_qid: str | None = None
    work_title: str = ""
    holding_shelfmarks: frozenset[str] | None = None
    reference_urls: tuple[str, ...] = ()
    other_mazal_ids: frozenset[str] = frozenset()
    stated_as: str = ""
    identity_url: str = ""
    identity_names: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ReviewedOwner710:
    field_digest: str
    evidence: dict[str, str]
    qid: str = ""
    authority_id: str = ""
    authority_name: str = ""
    identity_qids: dict[str, str] = field(default_factory=dict)
    reference_urls: tuple[str, ...] = ()
    other_mazal_ids: frozenset[str] = frozenset()


_REVIEWED_710 = {
    control: {
        occurrence: ReviewedOwner710(
            **{
                **entry,
                "reference_urls": tuple(entry.get("reference_urls", ())),
                "other_mazal_ids": frozenset(entry.get("other_mazal_ids", ())),
            }
        )
        for occurrence, entry in entries.items()
    }
    for control, entries in json.loads(
        Path(__file__).with_name("wikidata_reviewed_710_owners.json").read_text(encoding="utf-8")
    ).items()
}
REVIEWED_710_MAZAL_IDS = {
    entry.authority_id for cases in _REVIEWED_710.values() for entry in cases.values() if entry.authority_id
}


def _names(value: object) -> set[str]:
    from app.pipeline.wikidata_gila_people import _heading

    text = str(value or "").strip(" ,")
    result = {_heading(text)}
    if "," in text:
        family, given = text.split(",", 1)
        result.add(_heading(f"{given} {family}"))
    return {name for name in result if len(name.split()) > 1}


def _owner_date_conflicts(record, role, authority_dates) -> bool:
    if role != "former owner":
        return False
    death = re.search(r"(?:[-–]|נפטר\s+)(\d{3,4})\s*$", authority_dates)
    copy_years = {
        int(year) for tag in ("260", "264") for entry in marc.occurrences(record, tag)
        for value in marc.values(entry, "c")
        if re.fullmatch(r"[^0-9]*\(?\d{4}\)?[. ]*", value.strip())
        for year in re.findall(r"\d{4}", value)
    }
    return bool(death and copy_years and min(copy_years) > int(death[1]))


def _public_ownership_note(record, names: frozenset[str]) -> bool:
    from app.pipeline.wikidata_gila_people import _heading

    notes = (
        f" {_heading(value)} " for row in marc.occurrences(record, "561")
        if row["indicators"][0] == "1" and not any(marc.values(row, code) for code in ("3", "5"))
        for value in marc.values(row, "a")
    )
    return any(f" {name} " in note for note in notes for name in names)


def _troki_author_proof(row, variants, title, roles, explicit, authorities) -> PersonProof | None:
    from app.pipeline.wikidata_gila_people import _exact_life_dates, exact_person_years

    if (
        title != troki.WORK_HEBREW_TITLE or row["tag"] != "100" or roles != ["author"]
        or any(marc.values(variant, "t") for variant in variants)
        or explicit - {("P8189", troki.AUTHOR_MAZAL_ID), ("P214", troki.AUTHOR_VIAF_ID)}
    ):
        return None
    name = " ".join(value.strip(" ,") for code in ("a", "c") for value in marc.values(row, code))
    profile = authorities.get(troki.AUTHOR_MAZAL_ID)
    years = _exact_life_dates(variants)
    if (
        name != troki.AUTHOR_HEADING or not years or not profile
        or exact_person_years(profile.dates) != years
        or not any(_names(marc.values(row, "a")[0]) & _names(label) for label in profile.preferred_names)
    ):
        return None
    return PersonProof(
        frozenset(_names(name)), "P50", None,
        frozenset({("P8189", troki.AUTHOR_MAZAL_ID)}), troki.AUTHOR_QID, troki.WORK_QID, title,
    )


def _reviewed_710_identity(variants):
    from converter.wikidata.person_projection import audited_person_authority

    if any(_ADLER_NAME in marc.values(variant, "a") for variant in variants):
        return audited_person_authority(_ADLER_NAME)
    return None


def _reviewed_710_owner(record, row) -> ReviewedOwner710 | None:
    control = canonical_control_number(record.get("_control_number") or record.get("001"))
    proof = _REVIEWED_710.get(control, {}).get(marc.source_key(row))
    if not proof or _field_digest(row) != proof.field_digest or not proof.evidence:
        return None
    fields = {marc.source_key(entry): entry for entry in marc.occurrences(record)}
    if all(key in fields and _field_digest(fields[key]) == digest for key, digest in proof.evidence.items()):
        return proof
    return None


def owner_710_authority_ids(records) -> set[str]:
    from app.pipeline.wikidata_gila_people import _authority_ids, _person_occurrences

    identifiers = set()
    for record in records:
        for row, variants in _person_occurrences(record, include_710=True):
            if row["tag"] != "710":
                continue
            identifiers.update(aid for prop, aid in _authority_ids(variants) if prop == "P8189")
            if reviewed := _reviewed_710_identity(variants):
                identifiers.add(str(reviewed["mazal_id"]))
            if (scoped := _reviewed_710_owner(record, row)) and scoped.authority_id:
                identifiers.add(scoped.authority_id)
    return identifiers


def _documented_710_proofs(control, scoped, names, shelfmarks, stated_as) -> tuple[PersonProof, ...]:
    if scoped.authority_id or len(set(scoped.identity_qids.values())) != len(scoped.identity_qids):
        return ()
    people = []
    for key, qid in scoped.identity_qids.items():
        source = REVIEWED_OWNER_AUTHORITIES.get(key)
        if not source or control not in source.controls or not _QID.fullmatch(qid):
            return ()
        identity_names = frozenset(_names(source.english_name) | _names(source.hebrew_name))
        people.append(PersonProof(
            names | identity_names, "P3342", Q_FORMER_OWNER_ROLE, frozenset(), qid,
            holding_shelfmarks=shelfmarks, reference_urls=scoped.reference_urls,
            stated_as=stated_as, identity_url=source.identity_url, identity_names=identity_names,
        ))
    return tuple(people)


def former_owner_710_proofs(record, row, variants, authorities) -> tuple[PersonProof, ...]:
    """Verify the exact copy role and the authorities for a MARC 710 heading."""
    from app.pipeline.wikidata_gila_people import (
        _authority_ids, _exact_life_dates, _row_roles, exact_person_years,
    )

    scoped = _reviewed_710_owner(record, row)
    if (
        _row_roles(row, variants) != ["former owner"]
        or row["indicators"][1] == "2"
        or len(marc.values(row, "a")) != 1
        or any(marc.values(v, code) for v in variants for code in ("b", "j", "n", "p", "t", "3", "5"))
        or any(marc.values(v, "c") and (not scoped or not marc.values(v, "x")) for v in variants)
        or any("?" in value or "？" in value for v in variants for value in marc.values(v, "a"))
    ):
        return ()
    names = frozenset(name for v in variants for value in marc.values(v, "a") for name in _names(value))
    shelfmarks = frozenset(
        value.strip()
        for holding in marc.occurrences(record, "942")
        if len(marc.values(holding, "a")) == len(marc.values(holding, "z")) == 1
        and names & _names(marc.values(holding, "a")[0])
        and (not scoped or (holding["indicators"][0] == "5" and marc.source_key(holding) in scoped.evidence))
        and not any(marc.values(holding, code) for code in ("3", "5"))
        for value in marc.values(holding, "z") if value.strip()
    )
    if not names or not (shelfmarks or scoped or _public_ownership_note(record, names)):
        return ()

    stated_as = marc.values(row, "a")[0].strip().rstrip(",")
    if scoped and scoped.identity_qids:
        if any(marc.values(v, code) for v in variants for code in ("0", "1", "d")):
            return ()
        control = canonical_control_number(record.get("_control_number") or record.get("001"))
        return _documented_710_proofs(control, scoped, names, shelfmarks, stated_as)

    explicit = {aid for prop, aid in _authority_ids(variants) if prop == "P8189"}
    years = _exact_life_dates(variants)
    reviewed = _reviewed_710_identity(variants)
    reviewed_id = scoped.authority_id if scoped else str(reviewed["mazal_id"]) if reviewed else None
    authority_names = frozenset(_names(scoped.authority_name)) if scoped else names
    if any(marc.values(v, code) for v in variants for code in ("0", "1")):
        if len(explicit) != 1 or (reviewed_id and explicit != {reviewed_id}):
            return ()
        candidates = explicit
    elif reviewed_id:
        candidates = {reviewed_id}
    elif years:
        candidates = {aid for aid, profile in authorities.items() if exact_person_years(profile.dates) == years}
    else:
        return ()
    matches = {
        aid for aid in candidates if (profile := authorities.get(aid))
        and any(authority_names & _names(label) for label in profile.preferred_names)
        and (not any(marc.values(v, "d") for v in variants) or (years and exact_person_years(profile.dates) == years))
        and not _owner_date_conflicts(record, "former owner", profile.dates)
    }
    if len(matches) != 1:
        return ()
    aid, = matches
    qid = scoped.qid if scoped else str(reviewed["wikidata_qid"]) if reviewed else None
    if scoped:
        names |= frozenset(name for label in authorities[aid].preferred_names for name in _names(label))
    return (PersonProof(
        names, "P3342", Q_FORMER_OWNER_ROLE, frozenset({("P8189", aid)}),
        qid, holding_shelfmarks=shelfmarks,
        reference_urls=scoped.reference_urls if scoped else (),
        other_mazal_ids=scoped.other_mazal_ids if scoped else frozenset(),
        stated_as=stated_as if scoped else "",
    ),)


def collect_person_proofs(records, authorities, audited=()) -> PersonProofs:
    """Accept exact role occurrences with a direct ID or exact identity dates."""
    from app.pipeline.wikidata_gila_linked_people import ROLE_PROPERTIES
    from app.pipeline.wikidata_gila_people import (
        _authority_ids, _exact_life_dates, _person_occurrences, _row_roles,
        _ROLE_QUALIFIERS, exact_person_years,
    )
    from converter.wikidata.content_projection import _work_title_key
    from converter.wikidata.property_mapping import ROLE_TO_PID

    by_occurrence = defaultdict(list)
    by_years = defaultdict(list)
    for aid, profile in authorities.items():
        if years := exact_person_years(profile.dates):
            by_years[years].append(aid)
    for row in audited:
        if row.get("reason") == "verified_person_authority":
            by_occurrence[(row.get("control_number"), row.get("occurrence"), row.get("person_role"))].append(row)
    by_control = {}
    for control, record in records.items():
        people = []
        title = _work_title_key(record.get("title", ""))
        for row, variants in _person_occurrences(record, include_710=True):
            if row["tag"] == "710":
                for proof in former_owner_710_proofs(record, row, variants, authorities):
                    if proof.qid:
                        people.append(proof)
                        continue
                    targets = {
                        match["value"]
                        for audit in by_occurrence.get((control, marc.source_key(row), "former owner"), ())
                        if audit.get("property") == "P3342" and proof.names & _names(audit.get("source_value"))
                        for match in audit.get("matches", ()) if _QID.fullmatch(str(match.get("value", "")))
                    }
                    if len(targets) == 1:
                        proof = replace(proof, qid=next(iter(targets)))
                    people.append(proof)
                continue
            names = frozenset(
                key for variant in variants for value in marc.values(variant, "a") for key in _names(value)
            )
            if (not names or len(marc.values(row, "a")) != 1
                    or any("?" in value or "？" in value for variant in variants for value in marc.values(variant, "a"))
                    or any(marc.values(variant, code) for variant in variants for code in ("3", "5", "j"))):
                continue
            explicit = _authority_ids(variants)
            exact_years = _exact_life_dates(variants)
            roles = _row_roles(row, variants)
            if exact_troki := _troki_author_proof(row, variants, title, roles, explicit, authorities):
                people.append(exact_troki)
                continue
            for role in roles:
                prop = "P3342" if role == "sender" else ROLE_PROPERTIES.get(role) or ROLE_TO_PID.get(role)
                if not prop:
                    continue
                evidence = by_occurrence.get((control, marc.source_key(row), role), ())
                targets = {
                    (match["value"], audit.get("qid") if prop == "P50" else None)
                    for audit in evidence if audit.get("property") == prop
                    and names & _names(audit.get("source_value"))
                    for match in audit.get("matches", ())
                    if _QID.fullmatch(str(match.get("value", "")))
                }
                if len(targets) == 1:
                    qid, work = next(iter(targets))
                else:
                    qid, work = None, None
                if any(marc.values(variant, "t") for variant in variants) and not qid:
                    continue
                candidates = {value for pid, value in explicit if pid == "P8189"}
                if not candidates and exact_years:
                    candidates = {
                        aid for aid in by_years.get(exact_years, ())
                        if any(names & _names(label) for label in authorities[aid].preferred_names)
                    }
                identifiers = set()
                role_attested = role != "former owner" or qid or _public_ownership_note(record, names)
                if len(candidates) == 1 and role_attested:
                    aid = next(iter(candidates))
                    profile = authorities.get(aid)
                    if (profile and any(names & _names(label) for label in profile.preferred_names)
                            and (not exact_years or exact_person_years(profile.dates) == exact_years)
                            and not _owner_date_conflicts(record, role, profile.dates)):
                        identifiers.add(("P8189", aid))
                if qid or identifiers:
                    people.append(PersonProof(
                        names, prop, _ROLE_QUALIFIERS.get(role), frozenset(identifiers), qid, work,
                        title if prop == "P50" else "",
                    ))
        if people:
            by_control[control] = people
    return PersonProofs(by_control)


async def read_person_proofs(db, run_id, records, matches) -> PersonProofs:
    """Read the exact source snapshot and the independent MAZAL authority index."""
    from sqlalchemy import select

    from app.models.run_job import RunJob
    from app.pipeline.wikidata_gila_audit_job import KIND, gila_audit_export, gila_people_marc, gila_record_fingerprint
    from app.pipeline.wikidata_gila_authority_reads import fill_reviewed_mazal_people, read_mazal_people
    from app.pipeline.wikidata_gila_people import _authority_ids, _person_occurrences

    source = index_marc_records(records)
    audited = ()
    latest = await db.scalar(
        select(RunJob).where(RunJob.run_id == run_id, RunJob.kind == KIND, RunJob.status == "succeeded")
        .order_by(RunJob.finished_at.desc()).limit(1)
    )
    if latest and latest.params.get("_gila_source_fingerprint") == gila_record_fingerprint(records):
        snapshot = gila_people_marc(latest)
        source = {cn: row if row.get("marc_occurrences") else snapshot.get(cn, row) for cn, row in source.items()}
        audited = (gila_audit_export(latest, "verified") or {}).get("verified_checks", ())
    ids = {
        value for record in source.values() for _, variants in _person_occurrences(record)
        for prop, value in _authority_ids(variants) if prop == "P8189"
    }
    ids.update(
        aid for match in matches
        if match.get("approved") is not False and (aid := normalize_authority_id(match.get("mazal_id")))
    )
    ids.update(owner_710_authority_ids(source.values()))
    if troki.WORK_SOURCE in source:
        ids.add(troki.AUTHOR_MAZAL_ID)
    authorities = await read_mazal_people(ids)
    authorities = await fill_reviewed_mazal_people(authorities, ids & REVIEWED_710_MAZAL_IDS)
    return collect_person_proofs(source, authorities, audited)


def _statement_values(rows, property_id) -> set[str]:
    return {str(row.get("value")) for row in rows if row.get("property") == property_id}


def _controls(item: WikidataItem) -> set[str]:
    if item.entity_type == "manuscript":
        return {canonical_control_number(s.value) for s in item.statements if s.property_id == "P3959"}
    return {canonical_control_number(cn) for cn in item.records}


def _controls_for_statement(statement: WikidataStatement, item: WikidataItem) -> set[str]:
    controls = _controls(item)
    references = _statement_values(statement.references, "P3959")
    for block in statement.reference_blocks or ():
        references |= _statement_values(block, "P3959")
    return references if references and references <= controls else controls if not references else set()


def _identity_ids(item: WikidataItem) -> set[tuple[str, str]]:
    return {(st.property_id, str(st.value)) for st in item.statements if st.property_id in IDENTIFIER_PROPERTIES}


def _item_names(item: WikidataItem) -> set[str]:
    return {
        name for value in (*item.labels.values(), *(alias for aliases in item.aliases.values() for alias in aliases))
        for name in _names(value)
    }


def _rejected_person_authorities(item: WikidataItem) -> set[str]:
    rejected = {
        _REJECTED_MAZAL_BY_HMO[url]
        for statement in item.statements
        if statement.property_id == "P2888" and (url := str(statement.value)) in _REJECTED_MAZAL_BY_HMO
    }
    if aid := _REJECTED_MAZAL_BY_WIKIDATA.get(item.existing_qid or ""):
        rejected.add(aid)
    return rejected


def strip_unproved_person_ids(items, proofs: PersonProofs, *, reviewed_ids=frozenset()) -> list[WikidataItem]:
    """Run before identity coalescence, and again after generic overrides."""
    from app.pipeline.wikidata_person_identity_choice import SOURCE

    saved = []
    for item in items:
        if item.entity_type != "person":
            saved.append(item)
            continue
        rejected = _rejected_person_authorities(item)
        if rejected:
            item.authority_evidence = [
                row for row in item.authority_evidence
                if not (isinstance(row, Mapping) and row.get("source") == SOURCE
                        and row.get("nli_authority_id") in rejected)
            ]
        excluded = {("P8189", aid) for aid in rejected}
        # Rule W-404: an NLI number in the wrong authority property is never proof.
        excluded |= {(pid, value) for pid, value in _identity_ids(item) if not authority_value_fits(pid, value)}
        identifiers = _identity_ids(item) - excluded
        names = _item_names(item)
        trusted = [
            proof for cn in _controls(item) for proof in proofs.by_control.get(cn, ())
            if names & proof.names and (
                proof.identifiers & identifiers or (proof.qid and proof.qid == item.existing_qid)
            )
        ]
        verified = {identifier for proof in trusted for identifier in proof.identifiers}
        # The caller lists only choices that passed current source validation.
        reviewed = [
            row for row in item.authority_evidence
            if item.local_id in reviewed_ids and isinstance(row, Mapping)
            and row.get("source") == SOURCE and row.get("accepted") is True and row.get("proof_hash")
        ]
        verified.update(("P8189", str(row["nli_authority_id"])) for row in reviewed)
        verified.difference_update(excluded)
        verified = {(pid, value) for pid, value in verified if authority_value_fits(pid, value)}
        if not reviewed and not any(proof.qid == item.existing_qid for proof in trusted):
            item.existing_qid = None
        item.statements = [
            st for st in item.statements
            if (
                (st.property_id, str(st.value)) in verified if st.property_id in IDENTIFIER_PROPERTIES
                else st.property_id not in {"P569", "P570"} or bool(trusted)
            )
        ]
        if verified & identifiers or item.existing_qid:
            saved.append(item)
    return saved


def proven_710_statement(control: str, proof: PersonProof) -> WikidataStatement:
    from app.pipeline.wikidata_gila_authority_reads import mazal_authority_url
    from converter.wikidata.property_mapping import nli_reference

    qualifiers = [{"property": "P3831", "value": proof.role_qid, "type": "item"}]
    if proof.stated_as:
        qualifiers.append({"property": "P1932", "value": proof.stated_as, "type": "string"})
    if len(proof.holding_shelfmarks or ()) == 1:
        qualifiers.append({"property": "P217", "value": next(iter(proof.holding_shelfmarks)), "type": "string"})
    identity_url = proof.identity_url
    if not identity_url:
        (_, aid), = proof.identifiers
        identity_url = mazal_authority_url(aid)
    source = [
        *nli_reference(control),
        {"property": "P854", "value": identity_url, "type": "url"},
    ]
    evidence = [{"property": "P854", "value": url, "type": "url"} for url in proof.reference_urls]
    return WikidataStatement(
        proof.property_id, proof.qid, "item", qualifiers=qualifiers, references=[*source, *evidence],
        reference_blocks=[source, *([snak] for snak in evidence)],
    )


def apply_proven_710_owners(items, proofs: PersonProofs) -> None:
    """Carry a proved 710 role onto its copy before the curator overrides."""
    for item in items:
        if item.entity_type != "manuscript" or len(controls := _controls(item)) != 1:
            continue
        control, = controls
        for proof in proofs.by_control.get(control, ()):
            if not proof.qid or proof.holding_shelfmarks is None:
                continue
            matches = [
                statement for statement in item.statements
                if statement.property_id == proof.property_id and statement.value == proof.qid
                and _statement_values(statement.qualifiers, "P3831") == {proof.role_qid}
            ]
            statement = proven_710_statement(control, proof)
            if matches:
                if len(matches) == 1 and matches[0].rank != "deprecated":
                    existing = {q["property"] for q in matches[0].qualifiers}
                    matches[0].qualifiers.extend(q for q in statement.qualifiers if q["property"] not in existing)
                continue
            item.statements.append(statement)


def _has_named_former_owner_source(item, statement, records) -> bool:
    from converter.wikidata.item_builder import _strip_name_quotes

    if (
        item.entity_type != "manuscript" or statement.value_type != "somevalue"
        or statement.value is not None or statement.rank != "normal"
    ):
        return False
    names = [q.get("value") for q in statement.qualifiers if q.get("property") == "P1932"]
    if len(names) != 1 or not isinstance(names[0], str) or not names[0].strip():
        return False
    name = names[0]
    expected = {"P3831": Q_FORMER_OWNER_ROLE, "P1932": name}
    if "?" in name or "？" in name:
        expected["P1480"] = Q_POSSIBLY
    if len(statement.qualifiers) != len(expected) or any(
        q.get("value") != expected.get(q.get("property")) for q in statement.qualifiers
    ):
        return False
    controls = _controls_for_statement(statement, item)
    if len(controls) != 1 or controls != {canonical_control_number(cn) for cn in item.records}:
        return False
    cn, = controls
    blocks = statement.reference_blocks or ()
    if not blocks or any(
        _statement_values(block, "P854") != {nli_catalog_url(cn)}
        or _statement_values(block, "P3959") != {cn}
        or _statement_values(block, "P248") != {Q_KTIV}
        or any(snak.get("property") not in {"P854", "P3959", "P248", "P813"} for snak in block)
        for block in blocks
    ):
        return False
    original = {"marc_occurrences": marc.occurrences(records.get(cn, {}), "700")}
    marc.apply_people(original)
    return any(
        row.get("role") == "former owner" and row.get("source_role_scope") == "whole_manuscript"
        and _strip_name_quotes(row.get("raw_name_a") or row["name"]).strip().rstrip(",;:") == name
        for row in original.get("contributors", [])
    )


def strip_unproved_person_roles(items, records, proofs: PersonProofs) -> None:
    """Accept only the target proven for this copy's exact role, or its reviewed role."""
    from app.pipeline.wikidata_gila_linked_people import COPY_ROLE_PROPERTIES
    from converter.wikidata.content_projection import _work_title_key
    from converter.wikidata.property_mapping import ROLE_TO_PID
    from app.pipeline.wikidata_reviewed_person_roles import reviewed_roles

    role_properties = (COPY_ROLE_PROPERTIES | set(ROLE_TO_PID.values())) - {"P127"}
    # P127 also describes institutional ownership. Its existing projector
    # distinguishes institutions from people before it emits that property.
    persons = {item.local_id: item for item in items if item.entity_type == "person"}
    from app.pipeline.hmo_canonical_wikidata import CanonicalStudioContext
    author_context = CanonicalStudioContext(marc_by_cn=records)
    for item in items:
        if item.entity_type not in {"manuscript", "work"}:
            continue
        work_titles = {
            _work_title_key(value) for value in item.labels.values()
        } if item.entity_type == "work" else set()
        work_qid = item.existing_qid
        if not work_qid and item.local_id == troki.WORK_LOCAL_ID and troki.WORK_HEBREW_TITLE in work_titles:
            work_qid = troki.WORK_QID
        retained = []
        lost_author_link = False
        for st in item.statements:
            if st.rank == "deprecated" or st.property_id not in role_properties:
                retained.append(st)
                continue
            roles = _statement_values(st.qualifiers, "P3831")
            if st.value_type not in {"item", "wikibase-item", "wikibase-entityid"}:
                if (
                    st.property_id != "P3342" or Q_FORMER_OWNER_ROLE not in roles
                    or _has_named_former_owner_source(item, st, records)
                ):
                    retained.append(st)
                continue
            value = str(st.value)
            person = persons.get(value.removeprefix(_LOCAL)) if value.startswith(_LOCAL) else None
            qid = person.existing_qid if person else value
            names = {name for v in _statement_values(st.qualifiers, "P1932") for name in _names(v)}
            shelfmarks = _statement_values(st.qualifiers, "P217")
            owner_claims = []

            def supports_role(cn: str) -> bool:
                if item.entity_type == "manuscript":
                    for proof in reviewed_roles(cn, records.get(cn, {})):
                        if (
                            proof.person_qid == qid and proof.person_qid and proof.property_id == st.property_id
                            and roles == ({proof.role_qid} if proof.role_qid else set())
                            and (not names or names & _names(proof.name))
                        ):
                            if proof.is_marc_700_former_owner:
                                owner_claims.append(proof.statement(cn))
                            return True
                matches = [
                    proof for proof in proofs.by_control.get(cn, ())
                    if proof.property_id == st.property_id
                    and roles == ({proof.role_qid} if proof.role_qid else set())
                    and (not names or names & proof.names)
                    and (proof.holding_shelfmarks is None or shelfmarks <= proof.holding_shelfmarks)
                    and (
                        item.entity_type == "manuscript" if st.property_id != "P50"
                        else item.entity_type == "work" and (
                            proof.work_qid == work_qid if proof.work_qid
                            else bool(proof.work_title and proof.work_title in work_titles)
                        )
                    )
                    and (proof.qid == qid and bool(proof.qid) or person and proof.identifiers & _identity_ids(person))
                ]
                if len(matches) != 1:
                    return False
                if matches[0].holding_shelfmarks is not None:
                    owner_claims.append(proven_710_statement(cn, replace(matches[0], qid=value)))
                return True

            controls = _controls_for_statement(st, item)
            if controls and all(supports_role(cn) for cn in controls):
                if not owner_claims:
                    retained.append(st)
                elif len(controls) == 1:
                    verified, = owner_claims
                    verified.rank = st.rank
                    if verified not in retained:
                        retained.append(verified)
            elif st.property_id == "P50":
                lost_author_link = True
        if lost_author_link and item.entity_type == "work" and not any(
            st.property_id in {"P50", "P2093"} for st in retained
        ):
            _retain_attested_author_name(item, retained, author_context)
        item.statements = retained


def _retain_attested_author_name(item, statements, context):
    from app.pipeline.hmo_canonical_wikidata import _context_work_author_evidence
    from converter.wikidata.property_mapping import nli_reference

    names, _ = _context_work_author_evidence(item, context)
    if len(names) != 1:
        return
    name, controls = next(iter(names.items()))
    if not controls:
        return
    refs = [WikidataStatement("P2093", name, "string", references=nli_reference(cn)) for cn in sorted(controls)]
    first, *rest = refs
    for statement in rest:
        merge_statement_references(first, statement)
    statements.append(first)
