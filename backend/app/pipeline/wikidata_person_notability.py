"""Decide whether a new person meets Wikidata notability before CREATE (Rule W-405).

The 2026-12-02 talk-page review (Geagea) showed that a person who is only named
in NLI manuscript records gives an item with a name, P31 and nothing else. Such
an item does not meet notability, and the community deletes it. This gate gives
each person CREATE one of three results:

* ``CREATE`` — (a) a proved NLI J9U authority ID; (b) a proved ID in another
  authority database (VIAF, LCNAF, GND, ISNI, BnF) or a reviewed person entry
  (W-383 / W-395); or (c) a reviewed independent published source that names
  the person.
* ``HOLD_FOR_REVIEW`` — the person is only mentioned in manuscript records. The
  manuscript keeps the name as "unknown value" with P1932 (Rule W-400). A person
  with two or more distinct NLI records, identifying data and a link from a
  manuscript on Wikidata is a review candidate, but stays held until a reviewed
  scholarly entry exists (curator decision, 2026-12-02).
* ``SKIP`` — no name or no source record; there is nothing to review.

The gate reads identifiers after the W-393 proof gate. It still drops an NLI
number in the wrong property (Rule W-404) and the known rejected pairs (W-397).
"""

from __future__ import annotations

import json
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Literal

from converter.authority.evidence import authority_value_fits
from converter.wikidata.item_models import WikidataItem
from converter.wikidata.reviewed_owner_authority import reviewed_owner_authority_urls
from converter.wikidata.reviewed_scribe_authority import reviewed_scribe_authority_urls

NotabilityResult = Literal["CREATE", "HOLD_FOR_REVIEW", "SKIP"]

_SOURCES_PATH = Path(__file__).with_name("wikidata_reviewed_person_sources.json")
_INDEPENDENT_KINDS = frozenset({"biography", "scholarly_work"})
_OTHER_AUTHORITY_PIDS = ("P214", "P244", "P227", "P213", "P268")
_DATE_PIDS = frozenset({"P569", "P570", "P1317", "P2031", "P2032"})
_PLACE_PIDS = frozenset({"P19", "P20", "P551", "P937"})
#: Manuscript properties that link a person in a role.
ROLE_PIDS = frozenset({"P50", "P88", "P127", "P170", "P767", "P1891", "P3342", "P11603"})
_LOCAL = "__LOCAL:"
MENTION_ONLY = "manuscript mention only"
SCHOLARLY_ENTRY_NEEDED = "candidate: two or more NLI records, but no reviewed scholarly entry"


@dataclass(frozen=True)
class ManuscriptLink:
    """One manuscript statement that names the person in a role."""

    manuscript_local_id: str
    manuscript_qid: str | None
    property_id: str


@dataclass(frozen=True)
class NotabilityDecision:
    result: NotabilityResult
    reason: str
    evidence: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()

    def render(self) -> str:
        parts = [f"NOTABILITY_{self.result}: {self.reason}"]
        if self.evidence:
            parts.append("evidence: " + ", ".join(self.evidence))
        if self.missing:
            parts.append("missing: " + ", ".join(self.missing))
        return "; ".join(parts)

    def to_dict(self) -> dict[str, object]:
        return {
            "result": self.result,
            "reason": self.reason,
            "evidence": list(self.evidence),
            "missing": list(self.missing),
        }


@dataclass(frozen=True)
class ReviewedPersonSource:
    """A curator-reviewed published source that names one person."""

    name: str
    control_numbers: frozenset[str]
    kind: str
    url: str
    title: str
    reviewed_by: str
    note: str = ""
    names: frozenset[str] = field(default_factory=frozenset)


def _norm(value: object) -> str:
    return " ".join(unicodedata.normalize("NFC", str(value or "")).split())


def _parse_source(row: Mapping[str, object]) -> ReviewedPersonSource:
    name = _norm(row.get("name"))
    kind = str(row.get("kind") or "")
    url = str(row.get("url") or "").strip()
    controls = frozenset(str(cn).strip() for cn in row.get("control_numbers") or () if str(cn).strip())
    reviewed_by = str(row.get("reviewed_by") or "").strip()
    if not name or kind not in _INDEPENDENT_KINDS or not url.startswith("https://") or not controls:
        raise ValueError(f"Reviewed person source is incomplete or has an unknown kind: {row!r}")
    if not reviewed_by or row.get("names_person") is not True:
        raise ValueError(f"Reviewed person source needs a reviewer and must name the person: {row!r}")
    aliases = frozenset(_norm(alias) for alias in row.get("aliases") or () if _norm(alias))
    return ReviewedPersonSource(
        name=name, control_numbers=controls, kind=kind, url=url,
        title=str(row.get("title") or "").strip(), reviewed_by=reviewed_by,
        note=str(row.get("note") or "").strip(), names=frozenset({name}) | aliases,
    )


@lru_cache(maxsize=1)
def reviewed_person_sources() -> tuple[ReviewedPersonSource, ...]:
    rows = json.loads(_SOURCES_PATH.read_text(encoding="utf-8"))
    return tuple(_parse_source(row) for row in rows.get("sources", ()))


def _item_names(item: WikidataItem) -> set[str]:
    values = [*item.labels.values(), *(alias for aliases in item.aliases.values() for alias in aliases)]
    return {_norm(value) for value in values if _norm(value)}


def _records(item: WikidataItem) -> set[str]:
    from app.pipeline.marc_verify_context import canonical_control_number  # noqa: PLC0415

    return {canonical_control_number(cn) for cn in item.records if str(cn or "").strip()}


def _active(item: WikidataItem, pid: str) -> set[str]:
    return {
        str(st.value).strip() for st in item.statements
        if st.property_id == pid and st.rank != "deprecated" and st.value not in (None, "")
    }


def _rejected_ids(item: WikidataItem) -> set[str]:
    from app.pipeline.wikidata_person_authority_proof import (
        _rejected_person_authorities,  # noqa: PLC0415
    )

    return _rejected_person_authorities(item)


def _local_ref(value: object) -> str | None:
    if isinstance(value, Mapping):
        value = value.get("id") or value.get("value")
    text = str(value or "")
    return text.removeprefix(_LOCAL) if text.startswith(_LOCAL) else None


def manuscript_links_for(items: Iterable[WikidataItem]) -> dict[str, tuple[ManuscriptLink, ...]]:
    """Map each person local_id to the manuscript statements that link it in a role."""
    links: dict[str, list[ManuscriptLink]] = defaultdict(list)
    for item in items:
        if item.entity_type != "manuscript":
            continue
        for statement in item.statements:
            if statement.property_id not in ROLE_PIDS or statement.rank == "deprecated":
                continue
            if target := _local_ref(statement.value):
                links[target].append(ManuscriptLink(item.local_id, item.existing_qid, statement.property_id))
    return {local_id: tuple(rows) for local_id, rows in links.items()}


def person_notability(
    item: WikidataItem,
    *,
    manuscript_links: Iterable[ManuscriptLink] | None = None,
    sources: Iterable[ReviewedPersonSource] | None = None,
) -> NotabilityDecision:
    """Return the notability decision for a person CREATE.

    ``manuscript_links`` is None when the caller has no corpus context; then
    rule (c2) cannot pass, and the gate fails closed to HOLD_FOR_REVIEW.
    """
    names = _item_names(item)
    records = _records(item)
    if not names:
        return NotabilityDecision("SKIP", "the person has no name", missing=("label",))

    rejected = _rejected_ids(item)
    j9u = {value for value in _active(item, "P8189") if authority_value_fits("P8189", value) and value not in rejected}
    if j9u:
        return NotabilityDecision("CREATE", "(a) proved NLI authority record",
                                  evidence=tuple(f"P8189={value}" for value in sorted(j9u)))
    other = sorted(
        f"{pid}={value}" for pid in _OTHER_AUTHORITY_PIDS
        for value in _active(item, pid) if authority_value_fits(pid, value)
    )
    if other:
        return NotabilityDecision("CREATE", "(b) proved ID in another authority database", evidence=tuple(other))
    # W-383 / W-395: a curator-reviewed person entry in an external database, bound to exact records.
    reviewed_entries = sorted(set(reviewed_scribe_authority_urls(item)) | set(reviewed_owner_authority_urls(item)))
    if reviewed_entries:
        return NotabilityDecision("CREATE", "(b) reviewed person entry in another database",
                                  evidence=tuple(reviewed_entries))
    if not records:
        return NotabilityDecision("SKIP", "the person has no authority and no source record",
                                  missing=("authority record", "NLI record"))

    for source in sources if sources is not None else reviewed_person_sources():
        if source.names & names and source.control_numbers & records:
            return NotabilityDecision(
                "CREATE", f"(c) reviewed independent source ({source.kind})",
                evidence=(source.url, f"reviewed by {source.reviewed_by}"),
            )

    links = tuple(manuscript_links or ())
    on_wikidata = sorted({link.manuscript_qid for link in links if link.manuscript_qid})
    identifying = sorted(
        pid for pid in _DATE_PIDS | _PLACE_PIDS if _active(item, pid)
    ) + sorted({f"role {link.property_id}" for link in links})
    evidence = [f"NLI records: {len(records)}"]
    evidence += [f"identifying: {value}" for value in identifying]
    evidence += [f"manuscript on Wikidata: {qid}" for qid in on_wikidata]
    if len(records) >= 2 and identifying and on_wikidata:
        # Curator decision 2026-12-02: catalogue records alone never create a person.
        return NotabilityDecision(
            "HOLD_FOR_REVIEW", SCHOLARLY_ENTRY_NEEDED, evidence=tuple(evidence),
            missing=("reviewed scholarly entry (W-383) or reviewed independent published source",),
        )

    missing = ["proved authority record (NLI, VIAF, LCNAF ...)", "reviewed independent published source"]
    if len(records) < 2:
        missing.append("a second distinct NLI record")
    if not identifying:
        missing.append("dates, place or role")
    if manuscript_links is None:
        missing.append("corpus context for the manuscript link")
    elif not on_wikidata:
        missing.append("a linking manuscript that is on Wikidata")
    return NotabilityDecision("HOLD_FOR_REVIEW", MENTION_ONLY, evidence=tuple(evidence), missing=tuple(missing))
