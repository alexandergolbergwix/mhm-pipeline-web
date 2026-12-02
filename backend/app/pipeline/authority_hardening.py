"""Authority-matching hardening guards (pure helpers).

This module ports the seven hardening guards the desktop pipeline runs
inside ``AuthorityWorker._match_marc_person_entry`` (in
``src/mhm_pipeline/controller/workers.py``) into the web backend as a
set of small, pure functions. Each guard takes a candidate match
dict (and whatever context it needs) and returns a :class:`GuardVerdict`
describing whether it fired, what to downgrade the confidence to, and
why.

The seven guards are:

1. ``guard_short_name_homonym`` — single-token MARC names that land on
   a richly-disambiguated cluster without independent corroboration.
2. ``guard_placeholder_name`` — cataloguer abbreviations like ``א״א``,
   ``N.N.``, ``Anonymous`` are not real persons.
3. ``guard_cluster_collapse`` — two distinct names in the same record
   that resolved to the same VIAF cluster.
4. ``guard_nli_strict_skip_viaf`` — when Mazal has a hit the desktop
   skips the VIAF SRU search entirely. Web matcher already calls
   every backend, so this guard fires when both sources resolved and
   the Mazal verdict should anchor the confidence.
5. ``guard_wikidata_crosscheck`` — query Wikidata for the VIAF cluster
   and flag disagreement / confirmation / over-merge.
6. ``guard_mazal_pair_collision`` — two distinct (marc_name, mazal_id)
   tuples in the same record share a VIAF cluster.
7. ``guard_corporate_meeting`` — organisations / meetings must skip
   the person-name VIAF search (cross-type cluster contamination).

Design notes
------------

The desktop's :mod:`converter.authority.stage3_guards` module is
already byte-identical in this repo. The date-conflict guard
(``evaluate_date_conflict``) is wired into :mod:`app.pipeline.authority`
directly; we don't duplicate it here. ``is_placeholder_name`` and the
short-name detector live in ``stage3_guards``; we re-export them as
guards so the web caller sees a uniform :class:`GuardVerdict` shape.

Each guard is pure (no DB, no HTTP unless explicitly invoked through
the desktop-provided helpers, no Qt). When the data a guard needs is
not available on the existing match payload (e.g. the per-record
OverMergeTable doesn't exist in the web flow because matches are
persisted asynchronously) the guard returns ``fired=False`` with a
descriptive ``reason``.

The web orchestrator is responsible for accumulating fired guards,
downgrading the confidence to the lowest target, and stamping
``payload["guard_flags"]``. See :func:`apply_hardening_guards`.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


# ── Result type ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class GuardVerdict:
    """The result of running a single guard.

    Attributes:
        fired: True if the guard's condition matched.
        new_confidence: When ``fired`` is True, the confidence bucket
            the caller SHOULD apply if it is lower than the current
            value. ``None`` keeps the current bucket (informational
            flags use this for ``wikidata_confirms``).
        reason: Human-readable explanation. Empty when ``fired=False``.
        flag: Stable string flag name (e.g. ``"short_name_homonym"``).
            Empty when ``fired=False``.
    """

    fired: bool
    new_confidence: str | None = None
    reason: str = ""
    flag: str = ""


_CONFIDENCE_ORDER = {"low": 0, "medium": 1, "high": 2}


def _lower_confidence(current: str, target: str | None) -> str:
    """Return whichever of *current* / *target* is the lower bucket.

    ``None`` target keeps *current*. Unknown values fall back to
    *current* defensively.
    """
    if not target:
        return current
    cur = _CONFIDENCE_ORDER.get(current, _CONFIDENCE_ORDER["medium"])
    tgt = _CONFIDENCE_ORDER.get(target, _CONFIDENCE_ORDER["medium"])
    return target if tgt < cur else current


# ── Guard 1 — short-name homonym ────────────────────────────────────────


def guard_short_name_homonym(
    *,
    marc_name: str,
    preferred_name_lat: str | None,
    mazal_matched: bool,
    biographical_dates_present: bool,
    payload: dict[str, Any] | None = None,
) -> GuardVerdict:
    """Short ambiguous MARC name lands on a richly-disambiguated cluster."""
    try:
        from converter.authority.stage3_guards import (  # noqa: PLC0415
            is_short_name_homonym,
        )
    except Exception:  # noqa: BLE001 — defensive import
        logger.debug("stage3_guards.is_short_name_homonym unavailable", exc_info=True)
        return GuardVerdict(fired=False)

    pl = payload or {}
    fired = is_short_name_homonym(
        marc_name=marc_name,
        preferred_name_lat=preferred_name_lat,
        mazal_matched=mazal_matched,
        biographical_dates_present=biographical_dates_present,
        main_marc_tag=str(pl.get("main_marc_tag") or "") or None,
        personality_count=int(pl.get("personality_count") or 0),
        marc_dates_overlap=bool(pl.get("marc_dates_overlap")),
    )
    if not fired:
        return GuardVerdict(fired=False)
    return GuardVerdict(
        fired=True,
        new_confidence="low",
        reason=(
            f"Single-token MARC name {marc_name!r} matched a richly-named "
            "cluster without independent corroboration."
        ),
        flag="short_name_homonym",
    )


# ── Guard 1b — non-person / classical reference headings ───────────────


def guard_non_person_heading(*, name: str) -> GuardVerdict:
    try:
        from converter.authority.stage3_guards import (  # noqa: PLC0415
            is_non_person_marc_heading,
        )
    except Exception:  # noqa: BLE001
        logger.debug("stage3_guards.is_non_person_marc_heading unavailable", exc_info=True)
        return GuardVerdict(fired=False)
    if not is_non_person_marc_heading(name):
        return GuardVerdict(fired=False)
    return GuardVerdict(
        fired=True,
        new_confidence="low",
        reason="Classical reference heading (not a manuscript contributor person).",
        flag="non_person_heading",
    )


def guard_biographical_inconsistency(
    *,
    birth_year: int | None,
    death_year: int | None,
) -> GuardVerdict:
    try:
        from converter.authority.stage3_guards import (  # noqa: PLC0415
            evaluate_biographical_inconsistency,
        )
    except Exception:  # noqa: BLE001
        logger.debug(
            "stage3_guards.evaluate_biographical_inconsistency unavailable",
            exc_info=True,
        )
        return GuardVerdict(fired=False)
    reason = evaluate_biographical_inconsistency(birth_year, death_year)
    if not reason:
        return GuardVerdict(fired=False)
    return GuardVerdict(
        fired=True,
        new_confidence="low",
        reason=reason,
        flag="biographical_inconsistency",
    )


def guard_modern_person(
    *,
    ms_year: int | None,
    birth_year: int | None,
) -> GuardVerdict:
    try:
        from converter.authority.stage3_guards import (  # noqa: PLC0415
            evaluate_modern_person_conflict,
        )
    except Exception:  # noqa: BLE001
        logger.debug(
            "stage3_guards.evaluate_modern_person_conflict unavailable",
            exc_info=True,
        )
        return GuardVerdict(fired=False)
    reason = evaluate_modern_person_conflict(ms_year, birth_year)
    if not reason:
        return GuardVerdict(fired=False)
    return GuardVerdict(
        fired=True,
        new_confidence="low",
        reason=reason,
        flag="modern_person",
    )


def guard_date_conflict(
    *,
    role: str,
    ms_year: int | None,
    birth_year: int | None,
    death_year: int | None,
) -> GuardVerdict:
    try:
        from converter.authority.stage3_guards import (  # noqa: PLC0415
            evaluate_date_conflict,
        )
    except Exception:  # noqa: BLE001
        logger.debug("stage3_guards.evaluate_date_conflict unavailable", exc_info=True)
        return GuardVerdict(fired=False)
    reason = evaluate_date_conflict(
        role=role,
        ms_year=ms_year,
        person_birth_year=birth_year,
        person_death_year=death_year,
    )
    if not reason:
        return GuardVerdict(fired=False)
    return GuardVerdict(
        fired=True,
        new_confidence="low",
        reason=reason,
        flag="date_conflict",
    )


# ── Guard 2 — placeholder name ──────────────────────────────────────────


def guard_placeholder_name(*, name: str) -> GuardVerdict:
    """Cataloguer placeholders / abbreviations.

    Mirrors :func:`converter.authority.stage3_guards.is_placeholder_name`.
    When this fires the caller should ALSO clear ``mazal_id`` / ``viaf_id``
    / ``wikidata_qid`` on the payload — the underlying match cannot be
    real.
    """
    try:
        from converter.authority.stage3_guards import (  # noqa: PLC0415
            is_placeholder_name,
        )
    except Exception:  # noqa: BLE001
        logger.debug("stage3_guards.is_placeholder_name unavailable", exc_info=True)
        return GuardVerdict(fired=False)

    if not is_placeholder_name(name):
        return GuardVerdict(fired=False)
    return GuardVerdict(
        fired=True,
        new_confidence="low",
        reason=(
            f"Name {name!r} is a cataloguer placeholder / abbreviation, "
            "not a real authority entry."
        ),
        flag="placeholder_name",
    )


# ── Guard 3 — cluster collapse ──────────────────────────────────────────


def guard_cluster_collapse(
    *,
    candidate: dict[str, Any],
    siblings: Sequence[dict[str, Any]],
) -> GuardVerdict:
    """Two distinct MARC names in the same record share a VIAF cluster.

    *candidate* is the current row; *siblings* is every OTHER match
    for the same control number (the caller filters self out).

    The desktop's post-pass (``stage3_guards.apply_cluster_collapse``)
    inspects the full list and downgrades both ends of the collision.
    Here we run the per-candidate side: report ``fired=True`` when the
    candidate's VIAF cluster appears on at least one sibling with a
    different normalised name.
    """
    viaf_id = _viaf_id_from(candidate)
    if not viaf_id:
        return GuardVerdict(fired=False)

    my_name = _normalise_name(candidate.get("matched_name") or candidate.get("entity_text") or "")
    if not my_name:
        return GuardVerdict(fired=False)

    for sibling in siblings:
        sib_viaf = _viaf_id_from(sibling)
        if not sib_viaf or sib_viaf != viaf_id:
            continue
        sib_name = _normalise_name(
            sibling.get("matched_name") or sibling.get("entity_text") or "",
        )
        if sib_name and sib_name != my_name:
            return GuardVerdict(
                fired=True,
                new_confidence="low",
                reason=(
                    f"VIAF cluster {viaf_id} matched two distinct names in this "
                    f"record ({my_name!r} and {sib_name!r}) — cluster collapse."
                ),
                flag="cluster_collapse",
            )
    return GuardVerdict(fired=False)


# ── Guard 4 — NLI-strict mode (F4) ──────────────────────────────────────


def guard_nli_strict_skip_viaf(
    *,
    candidate: dict[str, Any],
) -> GuardVerdict:
    """When Mazal returned a hit, the desktop skips VIAF SRU search.

    The web matcher already calls every backend, so by the time we run
    this guard both VIAF and Mazal may be present. We fire when Mazal
    AND VIAF disagree about a Wikidata QID anchor — that's the signal
    that VIAF SRU drifted (the same problem F4 was designed to dodge).

    We CANNOT re-run the matcher here. The guard is a low-cost
    after-the-fact check: if the candidate's payload carries both
    ``mazal_id`` and ``viaf_id`` but the resolved ``wikidata_qid`` is
    suspiciously high (≥ Q138_000_000, pipeline-created duplicate
    range), prefer Mazal and demote.
    """
    payload = candidate.get("payload") or {}
    mazal_id = candidate.get("mazal_id") or payload.get("mazal_id")
    viaf_id = candidate.get("viaf_id") or payload.get("viaf_id")
    wikidata_qid = candidate.get("wikidata_qid") or payload.get("wikidata_qid")

    if not (mazal_id and viaf_id):
        return GuardVerdict(fired=False)
    if not wikidata_qid or not str(wikidata_qid).startswith("Q"):
        return GuardVerdict(fired=False)
    try:
        qid_num = int(str(wikidata_qid)[1:])
    except (ValueError, IndexError):
        return GuardVerdict(fired=False)

    if qid_num < 138_000_000:
        return GuardVerdict(fired=False)

    return GuardVerdict(
        fired=True,
        new_confidence="medium",
        reason=(
            f"Mazal + VIAF agreed but resolved to pipeline-range QID "
            f"{wikidata_qid} (≥ Q138_000_000) — prefer Mazal anchor."
        ),
        flag="nli_strict_skip_viaf",
    )


# ── Guard 5 — Wikidata cross-check (F2) ─────────────────────────────────


def guard_wikidata_crosscheck(
    *,
    marc_name: str,
    candidate: dict[str, Any],
    over_merge_table: Any | None = None,
) -> GuardVerdict:
    """Query Wikidata for the VIAF cluster's QIDs and Hebrew labels.

    Mirrors the inline block in
    ``AuthorityWorker._match_marc_person_entry`` (search for
    ``wikidata_crosscheck``). Disabled by default in the web flow
    unless ``MHM_DISABLE_WIKIDATA_CROSSCHECK=0`` — we ship the
    guard but the caller controls live network access.

    The guard returns ``fired=True`` for either disagreement or
    over-merge. Confirmation is also reported back (via the verdict's
    ``flag``) but kept ``fired=False`` so it does not downgrade.
    """
    viaf_id = _viaf_id_from(candidate)
    if not viaf_id:
        return GuardVerdict(fired=False)

    try:
        from converter.authority.wikidata_crosscheck import (  # noqa: PLC0415
            hebrew_label_matches,
            is_enabled,
            is_overmerged,
            lookup_viaf,
        )
    except Exception:  # noqa: BLE001
        logger.debug("wikidata_crosscheck module unavailable", exc_info=True)
        return GuardVerdict(fired=False)

    if not is_enabled():
        return GuardVerdict(fired=False)

    try:
        if over_merge_table is not None:
            wd_result = over_merge_table.get(viaf_id)
        else:
            wd_result = lookup_viaf(viaf_id)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Wikidata cross-check raised for VIAF %s: %s", viaf_id, exc)
        return GuardVerdict(fired=False)

    if wd_result is None or getattr(wd_result, "error", None) is not None:
        return GuardVerdict(fired=False)

    if is_overmerged(wd_result):
        return GuardVerdict(
            fired=True,
            new_confidence="low",
            reason=(
                f"VIAF cluster {viaf_id} is over-merged on Wikidata "
                f"({len(wd_result.qids)} distinct items with disagreeing dates "
                "or occupations)."
            ),
            flag="wikidata_crosscheck_fail",
        )

    if wd_result.qids and not hebrew_label_matches(marc_name, wd_result.hebrew_labels):
        return GuardVerdict(
            fired=True,
            new_confidence="medium",
            reason=(
                f"VIAF cluster {viaf_id} has Wikidata items but none of their "
                f"Hebrew labels match {marc_name!r} within edit distance ≤ 2."
            ),
            flag="wikidata_crosscheck_fail",
        )

    return GuardVerdict(fired=False)


# ── Guard 6 — Mazal-pair collision (F3) ─────────────────────────────────


def guard_mazal_pair_collision(
    *,
    candidate: dict[str, Any],
    siblings: Sequence[dict[str, Any]],
) -> GuardVerdict:
    """Two distinct (marc_name, mazal_id) pairs sharing one VIAF cluster.

    The desktop drives this via a per-run :class:`OverMergeTable`. The
    web flow has no such cross-record bookkeeping, so we apply it
    per-record: scan the sibling matches in the same control number
    and fire when the same VIAF id was reached from a different
    (marc_name, mazal_id) pair.
    """
    my_viaf = _viaf_id_from(candidate)
    my_mazal = (candidate.get("mazal_id") or "").strip()
    my_name = _normalise_name(candidate.get("matched_name") or candidate.get("entity_text") or "")
    if not (my_viaf and my_mazal and my_name):
        return GuardVerdict(fired=False)

    for sibling in siblings:
        sib_viaf = _viaf_id_from(sibling)
        if sib_viaf != my_viaf:
            continue
        sib_mazal = (sibling.get("mazal_id") or "").strip()
        sib_name = _normalise_name(
            sibling.get("matched_name") or sibling.get("entity_text") or "",
        )
        if not (sib_mazal and sib_name):
            continue
        if sib_mazal != my_mazal and sib_name != my_name:
            return GuardVerdict(
                fired=True,
                new_confidence="low",
                reason=(
                    f"VIAF cluster {my_viaf} was reached from two distinct "
                    f"(name, mazal_id) pairs in this record — over-merge."
                ),
                flag="mazal_pair_collision",
            )
    return GuardVerdict(fired=False)


# ── Guard 7 — corporate / meeting routing ───────────────────────────────


_CORPORATE_KIND_VALUES = frozenset({"organization", "organisation", "corporate", "meeting"})
_NON_PERSON_KIND_VALUES = frozenset(
    {"place", "work", "topic", "organization", "organisation", "corporate", "meeting"}
)


def guard_corporate_meeting(
    *,
    candidate: dict[str, Any],
    entity_kind: str | None = None,
) -> GuardVerdict:
    """Drop a *person*-typed VIAF id from corporate / meeting rows.

    Corporate VIAF clusters (``nameType=Corporate``) are allowed when
    enrichment was anchored on a Mazal hit. Only ``Personal`` clusters
    (or unverified SRU hits without a corporate name type) are stripped.
    """
    kind = (entity_kind or candidate.get("entity_kind") or "").lower()
    if kind not in _CORPORATE_KIND_VALUES:
        name = candidate.get("matched_name") or candidate.get("entity_text") or ""
        if name and _looks_institutional(str(name)):
            kind = "organization"
        else:
            return GuardVerdict(fired=False)

    if not candidate.get("viaf_id"):
        return GuardVerdict(fired=False)

    payload = candidate.get("payload") or {}
    name_type = str(payload.get("viaf_name_type") or "").strip()
    resolve_op = str(payload.get("viaf_resolve_op") or "").strip()

    if name_type == "Corporate" or resolve_op == "sru_corporate":
        return GuardVerdict(fired=False)
    if name_type and name_type != "Personal":
        return GuardVerdict(fired=False)

    return GuardVerdict(
        fired=True,
        new_confidence="low",
        reason=(
            f"Entity kind {kind!r} carries a person-style VIAF id "
            f"{candidate.get('viaf_id')!r} — stripped to avoid cross-type "
            "cluster contamination."
        ),
        flag="corporate_viaf_drop",
    )


def guard_viaf_name_type_mismatch(
    *,
    candidate: dict[str, Any],
    entity_kind: str | None = None,
) -> GuardVerdict:
    """Reject VIAF clusters whose ``nameType`` conflicts with routed kind."""
    viaf_id = _viaf_id_from(candidate)
    if not viaf_id:
        return GuardVerdict(fired=False)

    kind = (entity_kind or candidate.get("entity_kind") or "person").lower()
    payload = candidate.get("payload") or {}
    name_type = str(payload.get("viaf_name_type") or "").strip()
    resolve_op = str(payload.get("viaf_resolve_op") or "").strip()

    if not name_type:
        if kind in _NON_PERSON_KIND_VALUES and resolve_op.startswith("sru_"):
            if not payload.get("mazal_id") and kind != "place":
                return GuardVerdict(
                    fired=True,
                    new_confidence="low",
                    reason=(
                        f"VIAF SRU hit ({viaf_id}) lacks nameType verification "
                        f"and has no Mazal anchor for kind {kind!r}."
                    ),
                    flag="viaf_untyped_no_anchor",
                )
        return GuardVerdict(fired=False)

    if kind == "person":
        if name_type != "Personal":
            return GuardVerdict(
                fired=True,
                new_confidence="low",
                reason=(
                    f"Person entity carries VIAF {viaf_id} with "
                    f"nameType={name_type!r}."
                ),
                flag="viaf_name_type_mismatch",
            )
        return GuardVerdict(fired=False)

    if name_type == "Personal":
        return GuardVerdict(
            fired=True,
            new_confidence="low",
            reason=(
                f"Non-person entity ({kind}) carries personal VIAF "
                f"{viaf_id}."
            ),
            flag="viaf_person_on_non_person",
        )

    if kind == "place" and name_type not in ("Geographic",):
        return GuardVerdict(
            fired=True,
            new_confidence="low",
            reason=(
                f"Place entity carries VIAF {viaf_id} with "
                f"nameType={name_type!r}."
            ),
            flag="viaf_name_type_mismatch",
        )

    if kind == "work" and name_type not in ("UniformTitleWork", "Title", ""):
        if name_type in ("Personal", "Corporate", "Geographic"):
            return GuardVerdict(
                fired=True,
                new_confidence="low",
                reason=(
                    f"Work entity carries VIAF {viaf_id} with "
                    f"nameType={name_type!r}."
                ),
                flag="viaf_name_type_mismatch",
            )

    return GuardVerdict(fired=False)


def guard_wikidata_orphan_label(
    *,
    candidate: dict[str, Any],
    entity_kind: str | None = None,
) -> GuardVerdict:
    """Label-search Wikidata hits without a Mazal/VIAF anchor are stripped."""
    qid = (candidate.get("wikidata_qid") or "").strip()
    if not qid:
        return GuardVerdict(fired=False)

    kind = (entity_kind or candidate.get("entity_kind") or "").lower()
    if kind not in ("work", "corporate", "organization", "meeting", "topic"):
        return GuardVerdict(fired=False)

    payload = candidate.get("payload") or {}
    if str(payload.get("wikidata_resolve_op") or "") != "label":
        return GuardVerdict(fired=False)

    if candidate.get("mazal_id") or candidate.get("viaf_id"):
        return GuardVerdict(fired=False)

    return GuardVerdict(
        fired=True,
        new_confidence="low",
        reason=(
            f"Wikidata label hit {qid} on {kind!r} without Mazal/VIAF "
            "anchor — abstaining."
        ),
        flag="wikidata_orphan_label",
    )


def guard_wikidata_label_on_place(
    *,
    candidate: dict[str, Any],
    entity_kind: str | None = None,
) -> GuardVerdict:
    """Places must not accept Wikidata label overrides over KIMA coords."""
    kind = (entity_kind or candidate.get("entity_kind") or "").lower()
    if kind != "place":
        return GuardVerdict(fired=False)

    payload = candidate.get("payload") or {}
    if str(payload.get("wikidata_resolve_op") or "") != "label":
        return GuardVerdict(fired=False)

    return GuardVerdict(
        fired=True,
        new_confidence="low",
        reason="Place Wikidata label search is disabled — KIMA/gazetteer only.",
        flag="wikidata_label_on_place",
    )


def guard_wikidata_human_on_non_person(
    *,
    candidate: dict[str, Any],
    entity_kind: str | None = None,
) -> GuardVerdict:
    """Strip Q5 (human) Wikidata hits from non-person entity rows."""
    qid = (candidate.get("wikidata_qid") or "").strip()
    if not qid:
        return GuardVerdict(fired=False)
    kind = (entity_kind or candidate.get("entity_kind") or "person").lower()
    if kind == "person":
        return GuardVerdict(fired=False)
    if qid not in ("Q5", "Q15632617"):
        return GuardVerdict(fired=False)
    return GuardVerdict(
        fired=True,
        new_confidence="low",
        reason=f"Non-person entity carries human Wikidata QID {qid}.",
        flag="wikidata_human_on_non_person",
    )


def _looks_institutional(name: str) -> bool:
    """Cheap keyword check shared with the desktop item_builder."""
    try:
        from converter.wikidata.item_builder import (  # noqa: PLC0415
            is_institutional_name,
        )
    except Exception:  # noqa: BLE001
        return False
    try:
        return bool(is_institutional_name(name))
    except Exception:  # noqa: BLE001
        return False


# ── Shared helpers ──────────────────────────────────────────────────────


_VIAF_ID_RE = re.compile(r"/viaf/(\d+)")


def _viaf_id_from(candidate: dict[str, Any]) -> str:
    """Pull the numeric VIAF id off a candidate row.

    Accepts either ``viaf_id`` (bare digits, web shape) or a payload
    URI like ``"https://viaf.org/viaf/12345"`` (desktop shape).
    An NLI J9U or catalogue record number is never a VIAF id.
    """
    from converter.authority.evidence import is_nli_number  # noqa: PLC0415

    found = _raw_viaf_id_from(candidate)
    return "" if is_nli_number(found) else found


def _raw_viaf_id_from(candidate: dict[str, Any]) -> str:
    direct = (candidate.get("viaf_id") or "").strip()
    if direct.isdigit():
        return direct
    if direct:
        match = _VIAF_ID_RE.search(direct)
        if match:
            return match.group(1)
    payload = candidate.get("payload") or {}
    uri = (payload.get("viaf_uri") or payload.get("viaf_id") or "").strip()
    if uri.isdigit():
        return uri
    if uri:
        match = _VIAF_ID_RE.search(uri)
        if match:
            return match.group(1)
    return ""


def _normalise_name(name: str) -> str:
    """Strip MARC trailing punctuation + collapse whitespace."""
    return " ".join(name.strip().rstrip(",;:.").split()).casefold()


# ── Orchestrator ────────────────────────────────────────────────────────


@dataclass
class HardeningContext:
    """Per-record state passed to the orchestrator.

    Attributes:
        siblings: Every OTHER candidate match in the same MARC record.
            Used by the cross-row guards (cluster collapse, mazal-pair
            collision). Pass ``[]`` when running on a single isolated
            candidate.
        preferred_name_lat: Latin preferred-name form from the cluster.
            Used by short-name homonym.
        biographical_dates_in_marc: True iff MARC 100$d / 700$d carried
            a dates subfield. Short-name homonym suppresses when True.
        entity_kind: ``"person"`` / ``"organization"`` / ``"meeting"``.
        role: MARC role of the entity (``"author"``, ``"subject"``, …).
            Used by guard_mazal_subject_heading.
        over_merge_table: Optional caller-owned cache for repeated
            VIAF→Wikidata SPARQL hits. Web pipeline doesn't keep one
            per run; passing ``None`` causes a direct ``lookup_viaf``.
        enable_wikidata_crosscheck: When False, the Wikidata cross-check
            guard is skipped (default — web flow defers network calls).
    """

    siblings: Sequence[dict[str, Any]] = field(default_factory=list)
    preferred_name_lat: str | None = None
    biographical_dates_in_marc: bool = False
    entity_kind: str = "person"
    role: str = ""
    ms_year: int | None = None
    birth_year: int | None = None
    death_year: int | None = None
    marc_dates: str | None = None
    over_merge_table: Any | None = None
    enable_wikidata_crosscheck: bool = False


def apply_hardening_guards(
    candidate: dict[str, Any],
    *,
    context: HardeningContext | None = None,
) -> dict[str, Any]:
    """Run every guard on a candidate and return the updated row.

    The function:

    * runs the seven hardening guards (date-conflict is wired into
      :mod:`app.pipeline.authority` directly and not re-run here),
    * accumulates fired guard flags into ``payload["guard_flags"]``,
    * downgrades ``candidate["confidence"]`` to the lowest target
      bucket among the fired guards, and
    * appends one-line reasons to ``payload["reasoning"]``.

    The candidate dict is COPIED before mutation; the caller swaps in
    the returned dict. ``payload["guard_flags"]`` is preserved across
    calls — re-running the orchestrator is idempotent (duplicates are
    deduped).
    """
    ctx = context or HardeningContext()
    out = dict(candidate)
    payload = dict(out.get("payload") or {})
    existing_flags = list(payload.get("guard_flags") or [])

    matched_name = (
        out.get("matched_name") or out.get("entity_text") or ""
    )

    verdicts: list[GuardVerdict] = [
        guard_non_person_heading(name=str(matched_name)),
        guard_placeholder_name(name=str(matched_name)),
        guard_biographical_inconsistency(
            birth_year=ctx.birth_year,
            death_year=ctx.death_year,
        ),
        guard_modern_person(
            ms_year=ctx.ms_year,
            birth_year=ctx.birth_year,
        ),
        guard_date_conflict(
            role=ctx.role,
            ms_year=ctx.ms_year,
            birth_year=ctx.birth_year,
            death_year=ctx.death_year,
        ),
        guard_short_name_homonym(
            marc_name=str(matched_name),
            preferred_name_lat=ctx.preferred_name_lat,
            mazal_matched=bool(out.get("mazal_id")),
            biographical_dates_present=ctx.biographical_dates_in_marc,
            payload=payload,
        ),
        guard_cluster_collapse(candidate=out, siblings=ctx.siblings),
        guard_nli_strict_skip_viaf(candidate=out),
        guard_mazal_pair_collision(candidate=out, siblings=ctx.siblings),
        guard_corporate_meeting(candidate=out, entity_kind=ctx.entity_kind),
        guard_viaf_name_type_mismatch(candidate=out, entity_kind=ctx.entity_kind),
        guard_viaf_date_mismatch(
            marc_dates=ctx.marc_dates,
            birth_year=ctx.birth_year,
            death_year=ctx.death_year,
            viaf_id=str(out.get("viaf_id") or ""),
        ),
        guard_cross_source_conflict(
            candidate=out,
            marc_dates=ctx.marc_dates,
            birth_year=ctx.birth_year,
            death_year=ctx.death_year,
        ),
        guard_wikidata_orphan_label(candidate=out, entity_kind=ctx.entity_kind),
        guard_wikidata_label_on_place(candidate=out, entity_kind=ctx.entity_kind),
        guard_wikidata_human_on_non_person(candidate=out, entity_kind=ctx.entity_kind),
        guard_mazal_subject_heading(
            main_marc_tag=(out.get("payload") or {}).get("main_marc_tag"),
            entity_kind=ctx.entity_kind,
            role=ctx.role,
            payload=out.get("payload"),
        ),
        guard_mazal_entity_type_mismatch(payload=out.get("payload")),
        guard_homonym_unresolved(payload=payload, mazal_id=str(out.get("mazal_id") or "")),
    ]
    if ctx.enable_wikidata_crosscheck:
        verdicts.append(
            guard_wikidata_crosscheck(
                marc_name=str(matched_name),
                candidate=out,
                over_merge_table=ctx.over_merge_table,
            ),
        )

    fired = [v for v in verdicts if v.fired]
    confidence = str(out.get("confidence") or "low")
    reasons: list[str] = []
    new_flags: list[str] = list(existing_flags)
    for v in fired:
        confidence = _lower_confidence(confidence, v.new_confidence)
        if v.flag and v.flag not in new_flags:
            new_flags.append(v.flag)
        if v.reason:
            reasons.append(f"⚠ {v.reason}")

    # Hard-rejects: clear resolved IDs and biographical enrichment.
    hard_reject_flags = {
        "placeholder_name",
        "non_person_heading",
        "date_conflict",
        "biographical_inconsistency",
        "modern_person",
        "mazal_entity_type_mismatch",
    }
    if any(v.flag in hard_reject_flags for v in fired):
        out["mazal_id"] = ""
        out["viaf_id"] = ""
        out["wikidata_qid"] = ""
        payload.pop("mazal_id", None)
        payload.pop("viaf_id", None)
        payload.pop("wikidata_qid", None)
        for stale in (
            "gnd_id",
            "lc_id",
            "isni",
            "bnf_id",
            "birth_year",
            "death_year",
            "preferred_name_lat",
            "preferred_name_heb",
            "dates",
        ):
            payload.pop(stale, None)

    # Corporate routing: drop the person-style VIAF id when the guard
    # fired, mirroring desktop's _match_against_authorities short-circuit.
    _viaf_strip_flags = {
        "corporate_viaf_drop",
        "viaf_name_type_mismatch",
        "viaf_person_on_non_person",
        "viaf_untyped_no_anchor",
        "viaf_date_mismatch",
        "cross_source_conflict",
    }
    if any(v.flag in _viaf_strip_flags for v in fired):
        out["viaf_id"] = ""
        payload.pop("viaf_uri", None)
        payload.pop("viaf_name_type", None)
        payload.pop("viaf_resolve_op", None)
        for stale in ("gnd_id", "lc_id", "isni", "bnf_id"):
            payload.pop(stale, None)

    _wikidata_strip_flags = {
        "wikidata_orphan_label",
        "wikidata_label_on_place",
        "wikidata_human_on_non_person",
    }
    if any(v.flag in _wikidata_strip_flags for v in fired):
        out["wikidata_qid"] = ""
        payload.pop("wikidata_uri", None)
        payload.pop("wikidata_resolve_op", None)
        payload.pop("wikidata_he_label", None)
        payload.pop("wikidata_en_description", None)

    # Wikidata crosscheck failure: drop WD + VIAF cluster ids but keep Mazal.
    if any(v.flag == "wikidata_crosscheck_fail" for v in fired):
        out["wikidata_qid"] = ""
        out["viaf_id"] = ""
        payload.pop("wikidata_uri", None)
        payload.pop("viaf_uri", None)
        for stale in ("gnd_id", "lc_id", "isni", "bnf_id"):
            payload.pop(stale, None)

    out["confidence"] = confidence
    payload["guard_flags"] = new_flags
    if reasons:
        prior = payload.get("reasoning") or ""
        payload["reasoning"] = (prior + " " + " ".join(reasons)).strip()
    out["payload"] = payload
    return out


def guard_viaf_date_mismatch(
    *,
    marc_dates: str | None,
    birth_year: int | None,
    death_year: int | None,
    viaf_id: str,
) -> GuardVerdict:
    """Strip VIAF when cluster years conflict with MARC $d."""
    if not viaf_id or not marc_dates:
        return GuardVerdict(fired=False)
    from app.pipeline.homonym_scoring import parse_authority_dates  # noqa: PLC0415
    from converter.transformer.date_resolver import DateRange, dates_overlap  # noqa: PLC0415

    marc_range = parse_authority_dates(marc_dates)
    if marc_range.year_start is None and marc_range.year_end is None:
        return GuardVerdict(fired=False)
    viaf_range = DateRange(birth_year, death_year, False, "viaf")
    if dates_overlap(marc_range, viaf_range):
        return GuardVerdict(fired=False)
    return GuardVerdict(
        fired=True,
        new_confidence="low",
        reason=(
            f"VIAF {viaf_id} biographical dates conflict with MARC $d {marc_dates!r}."
        ),
        flag="viaf_date_mismatch",
    )


def guard_cross_source_conflict(
    *,
    candidate: dict[str, Any],
    marc_dates: str | None,
    birth_year: int | None = None,
    death_year: int | None = None,
) -> GuardVerdict:
    """Flag when Mazal personality and VIAF disagree on dates."""
    mazal_id = str(candidate.get("mazal_id") or "")
    viaf_id = str(candidate.get("viaf_id") or "")
    if not mazal_id or not viaf_id:
        return GuardVerdict(fired=False)
    payload = candidate.get("payload") or {}
    if str(payload.get("main_marc_tag") or "") != "100":
        return GuardVerdict(fired=False)
    mismatch = guard_viaf_date_mismatch(
        marc_dates=marc_dates,
        birth_year=birth_year,
        death_year=death_year,
        viaf_id=viaf_id,
    )
    if not mismatch.fired:
        return GuardVerdict(fired=False)
    return GuardVerdict(
        fired=True,
        new_confidence="low",
        reason="Mazal and VIAF disagree — retaining Mazal anchor only.",
        flag="cross_source_conflict",
    )


def guard_homonym_unresolved(
    *,
    payload: dict[str, Any],
    mazal_id: str,
) -> GuardVerdict:
    """Fire when Mazal homonym scoring abstained — curator must pick a personality."""
    if mazal_id:
        return GuardVerdict(fired=False)
    if payload.get("homonym_abstain") or payload.get("homonym_abstain_reason"):
        return GuardVerdict(
            fired=True,
            new_confidence="low",
            reason="Multiple Mazal personalities match; abstained pending curator pick.",
            flag="homonym_unresolved",
        )
    candidates = payload.get("homonym_candidates")
    if isinstance(candidates, list) and len(candidates) >= 2:
        return GuardVerdict(
            fired=True,
            new_confidence="low",
            reason="Ambiguous homonym — multiple Mazal candidates without a clear winner.",
            flag="homonym_unresolved",
        )
    return GuardVerdict(fired=False)


def guard_mazal_subject_heading(
    *,
    main_marc_tag: str | None,
    entity_kind: str,
    role: str,
    payload: dict[str, Any] | None = None,
) -> GuardVerdict:
    """Fire when a Mazal match resolves to a subject/work heading but the
    entity is a person author or contributor.

    Root cause: authority records with entity_type='person' exist for both the
    אישיות heading (main_marc_tag='100') and the נושא heading (main_marc_tag='150')
    of the same real-world person.  Before migration 0020 the bare LIMIT 1
    query returned an arbitrary row.  After migration the ORDER BY prefers tag
    '100', but this guard acts as an auditable safety net: if a non-'100' tag
    still won (e.g. the SQLite SQLite re-import hasn't run yet), the guard
    downgrades confidence and stamps a flag so the curator sees it.

    The guard only fires for person roles that expect אישיות — subject-role
    entities may legitimately resolve to a subject heading.
    """
    if not main_marc_tag:
        return GuardVerdict(fired=False)

    pl = payload or {}
    if pl.get("personality_rematch_from"):
        return GuardVerdict(fired=False)

    from app.pipeline.entity_normalize import normalize_role_key, prefers_mazal_personality  # noqa: PLC0415

    is_person_author = (
        entity_kind.lower().strip() == "person"
        and (
            prefers_mazal_personality(role)
            or (not normalize_role_key(role) and main_marc_tag != "100")
        )
    )
    if not is_person_author:
        return GuardVerdict(fired=False)

    # tag '100' is the correct personality heading — no problem.
    if main_marc_tag == "100":
        return GuardVerdict(fired=False)

    return GuardVerdict(
        fired=True,
        new_confidence="medium",
        reason=(
            f"Mazal resolved via heading tag {main_marc_tag!r} instead of '100' "
            f"(אישיות). The match may be a subject (נושא) or work (כותר) entry for "
            f"the same person rather than the preferred personality record. "
            f"No tag-100 personality row was found for this name."
        ),
        flag="mazal_subject_not_personality",
    )


def guard_mazal_entity_type_mismatch(
    *,
    payload: dict[str, Any] | None,
) -> GuardVerdict:
    """Hard-reject when Mazal entity_type disagrees with the routed entity kind."""
    pl = payload or {}
    if not pl.get("mazal_entity_type_mismatch"):
        return GuardVerdict(fired=False)
    expected = pl.get("mazal_expected_entity_type") or "?"
    got = pl.get("mazal_got_entity_type") or "?"
    return GuardVerdict(
        fired=True,
        new_confidence="low",
        reason=(
            f"Mazal returned entity_type={got!r} but this row is routed as "
            f"{expected!r} — ID cleared."
        ),
        flag="mazal_entity_type_mismatch",
    )


__all__ = [
    "GuardVerdict",
    "HardeningContext",
    "apply_hardening_guards",
    "guard_cluster_collapse",
    "guard_corporate_meeting",
    "guard_viaf_name_type_mismatch",
    "guard_wikidata_orphan_label",
    "guard_wikidata_label_on_place",
    "guard_wikidata_human_on_non_person",
    "guard_mazal_pair_collision",
    "guard_mazal_subject_heading",
    "guard_mazal_entity_type_mismatch",
    "guard_nli_strict_skip_viaf",
    "guard_placeholder_name",
    "guard_short_name_homonym",
    "guard_wikidata_crosscheck",
]
