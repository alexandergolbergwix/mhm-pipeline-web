"""Wikidata Studio router — builds items + QuickStatements for a run.

The endpoint reads the run's MARC records and approved authority
matches, drives the *real* desktop ``WikidataItemBuilder`` +
``QuickStatementsExporter`` in a threadpool, and returns the structured
items (every label / description / claim / qualifier / reference) plus
the QuickStatements TSV blob ready for download.

Only the **approved** matches feed the builder — this is the curator
workflow's unit of truth (see Rule 54 in the desktop CLAUDE.md).
"""

from __future__ import annotations

from app.pipeline.judge_models import default_tier1_model  # noqa: PLC0415

import asyncio
import hashlib
import json
import logging
import threading
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import LargeBinary, String, cast, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.session import AuthContext, current_auth
from app.auth.admin import require_admin
from app.db import get_session, session_scope
from app.export.formatters import json_array_stream
from app.models.event import (
    ENTITY_TYPE_WIKIDATA_OVERRIDE,
    OP_CREATE,
    OP_PATCH,
    ProjectEvent,
)
from app.models.extraction_approval import ExtractionApproval
from app.models.hmo_canonical_entity import HmoCanonicalEntity
from app.models.item_override import WikidataItemOverride
from app.models.run import AuthorityMatch, RunRecord
from app.models.run_job import (
    JOB_KIND_HMO_ITEM_UPLOAD,
    JOB_KIND_WIKIDATA_UPLOAD,
    JOB_KIND_WIKIDATA_VERIFY,
    JOB_STATUS_SUCCEEDED,
    RunJob,
)
from app.models.wikibase_cloud_write import CHANNEL_WIKIDATA_UPLOAD, TARGET_ITEM
from app.models.wikidata_studio_cache import WikidataStudioCache
from app.pipeline import agent_actions, wikidata_actions, wikidata_studio, wikidata_upload
from app.pipeline.agent_runner import (
    AgentEvent,
    list_verify_sessions,
    locate_eval_agent,
    new_session_id,
    persist_session_event,
    read_run_verdicts,
    read_verify_session,
    resolve_verify_session_dir,
    resolve_verify_state_dir,
    spawn_eval_agent_run,
    sse_stream,
)
from app.pipeline.hmo_canonical import normalize_live_entity
from app.pipeline.hmo_canonical_wikidata import (
    CURRENT_942_VALIDATION_CODES,
    build_canonical_studio_result,
    canonical_studio_context,
    canonical_wikidata_fingerprint,
    filter_public_wikidata_items,
    native_items_from_hmo,
    studio_cache_has_non_public_items,
)
from app.pipeline.inference_cache import (
    canonical_hash,
    read_from_inference_cache,
    read_many_from_inference_cache,
    write_many_to_inference_cache,
    write_to_inference_cache,
)
from app.pipeline.verify_session_store import load_verify_session
from app.pipeline.wikidata_export_quality_gate import assert_wikidata_export_quality
from app.pipeline.wikidata_item_merge import (
    apply_wikidata_item_override,
    override_row_to_dict,
)
from app.pipeline.wikidata_item_views import (
    StudioBuildMissingError,
    fetch_merged_wikidata_item,
    fetch_merged_wikidata_items,
    fetch_validation_error_items,
    trim_studio_list_item,
)
from app.pipeline.wikidata_verdict_cache import (
    attach_local_reference_targets,
    attach_wikidata_marc_context,
    marc_context_for_wikidata_item,
    sanitise_stale_wikidata_verdict,
    verify_record_ids,
    wikidata_verdict_input_fingerprint,
    wikidata_verdict_query_summary,
)
from app.pipeline.wikidata_verify_fixture import (
    compact_wikidata_verdict_candidate,
    write_wikidata_verify_fixture,
)
from app.pipeline.wikidata_verify_scope import partition_wikidata_verify_cache
from app.routers.runs import _lookup_run_with_access  # noqa: PLF401 — module-internal
from app.services.wikibase_audit import WikibaseAuditContext
from app.settings import get_settings
from app.versioning import apply_event

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/runs", tags=["wikidata-studio"])


_CANONICAL_LOAD_BATCH = 500
_STUDIO_FRESHNESS_TIMEOUT_SECONDS = 25.0
_STUDIO_WEB_CACHE_MAX_BYTES = 16 * 1024 * 1024
# Background upload jobs have no HTTP limit. The full freshness check took
# 73.6 seconds on a Heroku dyno for run 47e03437, so the job path gets 300 seconds.
STUDIO_JOB_FRESHNESS_TIMEOUT_SECONDS = 300.0


def _without_statement_cap(driver: object) -> None:
    """Clear asyncpg's per-statement cap on one connection.

    The engine sets ``command_timeout=300`` so a dropped web request cannot
    sit for the OS TCP timeout. A Studio build batch may need longer. The
    namedtuple config is replaced; the engine default stays in place for
    every other connection.
    """
    config = getattr(driver, "_config", None)
    replace = getattr(config, "_replace", None)
    if not callable(replace):
        return
    try:
        driver._config = replace(command_timeout=None)  # type: ignore[attr-defined]
    except TypeError:
        return


async def _allow_long_statements(db: AsyncSession) -> None:
    """Let this session's statements run without the 5-minute client cap."""
    try:
        conn = await db.connection()
        raw = await conn.get_raw_connection()
    except Exception:  # noqa: BLE001 — a missing raw connection keeps the cap
        logger.warning("studio build could not lift the statement cap", exc_info=True)
        return
    driver = getattr(raw, "driver_connection", raw)
    _without_statement_cap(driver)


async def _release_read_transaction(db: AsyncSession) -> None:
    """End the build's read transaction before a long phase.

    Postgres kills a transaction that stays idle for 120 s. The canonical
    entity read and the later CPU work both outlast that limit. A commit
    here returns the connection. ``expire_on_commit`` is false, so the
    loaded rows stay usable. A dead connection must not fail the build:
    the inputs are already in memory.
    """
    try:
        opened = db.in_transaction()
        # A test double may return a coroutine. Production returns a bool.
        if asyncio.iscoroutine(opened):
            opened.close()
            opened = True
        if opened:
            await db.commit()
    except Exception:  # noqa: BLE001 — the next phase opens its own sessions
        logger.warning("studio build could not release its read transaction", exc_info=True)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001 — the connection is already gone
            logger.warning("studio build rollback after a dead connection failed", exc_info=True)


async def _canonical_entities_for_run(
    db: AsyncSession, run_id: uuid.UUID,
    *, on_progress: Callable[[int, int], None] | None = None,
    resume: dict[str, Any] | None = None,
) -> list[Any]:
    """All durable canonical entities for the run, normalized.

    Keyset-paginated reads, one disposable session per batch: a checkout
    through pool_pre_ping always starts from a proven-live connection, and a
    mid-batch drop retries that batch instead of killing the build. The
    essential-tier Postgres kills any transaction idle past 120 s and
    silently drops others mid-stream, so nothing here holds a session longer
    than one batch (run 3494ebf5 lost five builds to this).

    ``db`` is the parent build session. This function does not use it.
    Each batch opens and closes its own session. ``resume`` keeps the
    entities already read, so a later attempt continues after ``last_id``.
    """
    del db
    from sqlalchemy import func  # noqa: PLC0415

    from app.db import session_scope  # noqa: PLC0415

    if resume is not None and resume.get("entities_complete"):
        stored = resume.get("entities")
        entities = list(stored) if isinstance(stored, list) else []
        total = int(resume.get("entity_total") or len(entities))
        if on_progress is not None and entities:
            on_progress(len(entities), total)
        return entities

    async with session_scope() as count_db:
        await _allow_long_statements(count_db)
        total = int(await count_db.scalar(
            select(func.count()).select_from(HmoCanonicalEntity).where(
                HmoCanonicalEntity.run_id == run_id,
            ),
        ) or 0)
    if resume is not None and isinstance(resume.get("entities"), list):
        entities = resume["entities"]
    else:
        entities = []
        if resume is not None:
            resume["entities"] = entities
    stored_id = resume.get("last_id") if resume is not None else None
    # Zero UUID sorts before every real id — the keyset start sentinel.
    last_id: uuid.UUID = stored_id if isinstance(stored_id, uuid.UUID) else uuid.UUID(int=0)
    if on_progress is not None and entities:
        on_progress(len(entities), total)
    while True:
        rows: list[Any] = []
        for attempt in range(3):
            try:
                async with session_scope() as batch_db:
                    await _allow_long_statements(batch_db)
                    rows = (
                        await batch_db.execute(
                            select(HmoCanonicalEntity.snapshot, HmoCanonicalEntity.id)
                            .where(
                                HmoCanonicalEntity.run_id == run_id,
                                HmoCanonicalEntity.id > last_id,
                            )
                            .order_by(HmoCanonicalEntity.id)
                            .limit(_CANONICAL_LOAD_BATCH),
                        )
                    ).all()
                break
            except Exception:  # noqa: BLE001 — read-only batch, retry on drop
                if attempt == 2:
                    raise
                await asyncio.sleep(2)
        if not rows:
            break
        from starlette.concurrency import run_in_threadpool  # noqa: PLC0415

        batch_rows = rows

        def _normalize_batch() -> list[Any]:
            return [normalize_live_entity(row[0]) for row in batch_rows]

        normalized = await run_in_threadpool(_normalize_batch)
        last_id = rows[-1][1]
        entities.extend(normalized)
        if resume is not None:
            resume["entities"] = entities
            resume["last_id"] = last_id
            resume["entity_total"] = total
            resume["phase"] = "loading canonical entities"
            resume["done"] = len(entities)
            resume["records"] = total
        if on_progress is not None:
            on_progress(len(entities), total)
        if len(rows) < _CANONICAL_LOAD_BATCH:
            break
    if resume is not None and entities:
        resume["entities_complete"] = True
    return entities


# Stable prefixes the frontend matches on — never reword them casually.
_CANONICAL_MISSING_PREFIX = "no durable HMO canonical entities"
_BUILT_NOT_UPLOADED_MARK = "built but not yet uploaded to HMO Wikibase"
_NO_HMO_BUILD_MARK = "no HMO Studio item build exists"


async def _canonical_missing_detail(db: AsyncSession, run_id: uuid.UUID) -> str:
    """Diagnose WHY the canonical source is empty, for the curator-facing
    error panel (built-but-not-uploaded vs no build vs partial read-back)."""
    from sqlalchemy import func  # noqa: PLC0415

    from app.models.hmo_studio_item_row import HmoStudioItemRow  # noqa: PLC0415
    from app.models.wikibase_entity_mapping import (  # noqa: PLC0415
        ENTITY_KIND_INSTANCE,
        WikibaseEntityMapping,
    )

    hmo_rows = int(await db.scalar(
        select(func.count()).select_from(HmoStudioItemRow).where(
            HmoStudioItemRow.run_id == run_id,
        )
    ) or 0)
    uploaded = int(await db.scalar(
        select(func.count()).select_from(WikibaseEntityMapping).where(
            WikibaseEntityMapping.run_id == run_id,
            WikibaseEntityMapping.entity_kind == ENTITY_KIND_INSTANCE,
        )
    ) or 0)
    if uploaded == 0 and hmo_rows == 0:
        return (
            f"{_CANONICAL_MISSING_PREFIX} for run {run_id}: "
            f"{_NO_HMO_BUILD_MARK} — run Build items in HMO Studio first"
        )
    if uploaded == 0:
        return (
            f"{_CANONICAL_MISSING_PREFIX} for run {run_id}: "
            f"{hmo_rows} HMO items are {_BUILT_NOT_UPLOADED_MARK} "
            f"(0 live QIDs) — upload them in HMO Studio; the read-back "
            f"stores the canonical entities"
        )
    # Explain why the read-back is missing: the canonical gate persists only
    # after a fully clean two-pass upload, so the last FULL upload's outcome
    # tells the curator exactly what still blocks it. A scoped retry's tail
    # numbers would understate the corpus gap.
    last_upload = (
        (
            await db.execute(
                select(RunJob)
                .where(
                    RunJob.run_id == run_id,
                    RunJob.kind == JOB_KIND_HMO_ITEM_UPLOAD,
                    RunJob.status == JOB_STATUS_SUCCEEDED,
                    RunJob.result.is_not(None),
                    RunJob.params["local_ids"].as_string().is_(None),
                )
                .order_by(RunJob.created_at.desc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    outcome = (last_upload.result if last_upload else None) or {}
    failed = int(outcome.get("failed") or 0)
    unresolved = int(outcome.get("unresolved_links") or 0)
    gate_note = ""
    advice = "re-upload in HMO Studio to refresh the canonical entities"
    if failed or unresolved:
        gate_note = (
            f" — the last upload finished with {failed} failed item(s) and "
            f"{unresolved} unresolved link(s), and the canonical read-back "
            f"persists only after a fully clean upload"
        )
        advice = "fix those in HMO Studio (Retry failed / resolve links), then re-upload"
    return (
        f"{_CANONICAL_MISSING_PREFIX} for run {run_id}: the HMO read-back is "
        f"incomplete or stale ({uploaded} live instances){gate_note} — {advice}"
    )


async def _canonical_cache_fingerprint(
    db: AsyncSession, run_id: uuid.UUID, enrichment_fingerprint: str,
    *, release_read_transaction: bool = False,
) -> str:
    from starlette.concurrency import run_in_threadpool  # noqa: PLC0415

    snapshots = await db.stream(
        select(HmoCanonicalEntity.snapshot)
        .where(HmoCanonicalEntity.run_id == run_id)
        .order_by(HmoCanonicalEntity.id),
        execution_options={"yield_per": _CANONICAL_LOAD_BATCH},
    )
    canonical = []
    async for batch in snapshots.partitions():
        canonical.extend(await run_in_threadpool(
            lambda: [normalize_live_entity(row[0]) for row in batch],
        ))
    if not canonical:
        return ""
    if release_read_transaction:
        await _release_read_transaction(db)

    return await run_in_threadpool(
        lambda: canonical_wikidata_fingerprint(
            canonical, enrichment_fingerprint=enrichment_fingerprint,
        ),
    )


async def _canonical_stamp(db: AsyncSession, run_id: uuid.UUID) -> str:
    """Return a cheap change marker for the canonical rows of one run.

    The ORM bumps ``updated_at`` on every row update. Count and max id catch
    inserts and deletes. ``max`` runs on the id cast to text, because Postgres
    has no ``max(uuid)`` aggregate.
    """
    count, max_id, max_updated_at = (await db.execute(
        select(
            func.count(),
            func.max(cast(HmoCanonicalEntity.id, String)),
            func.max(HmoCanonicalEntity.updated_at),
        ).where(HmoCanonicalEntity.run_id == run_id),
    )).one()
    updated = max_updated_at.isoformat() if max_updated_at is not None else ""
    return f"{count}|{max_id or ''}|{updated}"


async def _canonical_fingerprint_for_check(
    db: AsyncSession, run_id: uuid.UUID, enrichment_fingerprint: str, summary: dict[str, Any],
) -> str:
    """Return the canonical fingerprint for the freshness check.

    The stored fingerprint is reused only when the stored reuse key matches the
    current stamp and enrichment fingerprint. A cache without the keys takes the
    full recompute.
    """
    stamp_now = await _canonical_stamp(db, run_id)
    stored_fingerprint = summary.get("canonical_reuse_fingerprint")
    if (
        summary.get("canonical_reuse_key") == f"{stamp_now}|{enrichment_fingerprint}"
        and isinstance(stored_fingerprint, str)
        and stored_fingerprint
    ):
        return stored_fingerprint
    return await _canonical_cache_fingerprint(db, run_id, enrichment_fingerprint)


def _canonical_cache_enrichment_changed(
    cached: WikidataStudioCache, enrichment_fingerprint: str,
) -> bool:
    summary = cached.summary
    if not isinstance(summary, dict) or summary.get("canonical_reuse_fingerprint") != cached.input_fingerprint:
        return False
    key = summary.get("canonical_reuse_key")
    if not isinstance(key, str) or key.count("|") != 3:
        return False
    saved_enrichment = key.rsplit("|", 1)[-1]
    return len(saved_enrichment) == 64 and saved_enrichment != enrichment_fingerprint


def _update_studio_items_digest(digest: Any, item: dict[str, Any]) -> None:
    # The mining job may add advisory proposals after the build is stored.
    payload = json.dumps(
        {key: value for key, value in item.items() if key != "_llm_proposals"},
        sort_keys=True, ensure_ascii=True, separators=(",", ":"),
    ).encode()
    digest.update(len(payload).to_bytes(8, "big"))
    digest.update(payload)


def _studio_items_digest(items: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for item in items:
        _update_studio_items_digest(digest, item)
    return digest.hexdigest()


async def _studio_cache_is_current(
    db: AsyncSession, run_id: uuid.UUID, *, source: str, approved_only: bool,
    fingerprint: str, summary: dict[str, Any] | None,
    timeout_seconds: float | None = None,
) -> bool:
    try:
        return await asyncio.wait_for(
            _check_studio_cache_current(
                db, run_id, source=source, approved_only=approved_only,
                fingerprint=fingerprint, summary=summary,
            ),
            timeout=timeout_seconds or _STUDIO_FRESHNESS_TIMEOUT_SECONDS,
        )
    except TimeoutError as exc:
        raise HTTPException(
            status_code=409,
            detail="Cannot verify Studio source freshness within the time limit; no upload or Publication write is permitted.",
        ) from exc


async def _check_studio_cache_current(
    db: AsyncSession, run_id: uuid.UUID, *, source: str, approved_only: bool,
    fingerprint: str, summary: dict[str, Any] | None,
) -> bool:
    if (source not in {"legacy", "canonical"} or not isinstance(summary, dict)
            or "selected_rebuild" in summary or summary.get("overrides_applied") is not True):
        return False
    expected_digest = summary.get("source_items_sha256")
    if not isinstance(expected_digest, str) or len(expected_digest) != 64:
        return False
    from app.pipeline.wikidata_studio_batches import compute_build_fingerprint_streamed  # noqa: PLC0415

    current = await compute_build_fingerprint_streamed(db, run_id, approved_only=approved_only)
    if source == "canonical":
        current = await _canonical_fingerprint_for_check(db, run_id, current, summary)
    if not current or fingerprint != current:
        return False
    postgres = db.bind is not None and db.bind.dialect.name == "postgresql"
    statement = text(
        "SELECT expanded.item FROM wikidata_studio_cache "
        "CROSS JOIN LATERAL jsonb_array_elements(result_items) WITH ORDINALITY AS expanded(item, n) "
        "WHERE run_id = :run_id AND source = :source AND approved_only = :approved_only "
        "AND input_fingerprint = :fingerprint ORDER BY expanded.n"
        if postgres else
        "SELECT value AS item FROM wikidata_studio_cache, json_each(result_items) "
        "WHERE run_id = :run_id AND source = :source AND approved_only = :approved_only "
        "AND input_fingerprint = :fingerprint ORDER BY CAST(json_each.key AS INTEGER)"
    )
    rows = await db.stream(statement, {
        "run_id": run_id if postgres else run_id.hex, "source": source,
        "approved_only": approved_only, "fingerprint": fingerprint,
    })
    digest = hashlib.sha256()
    async for row in rows:
        item = row[0]
        if isinstance(item, str):
            item = json.loads(item)
        if not isinstance(item, dict):
            return False
        _update_studio_items_digest(digest, item)
    return digest.hexdigest() == expected_digest


async def studio_items_for_project(
    run_ids: list[str], db: AsyncSession, *, approved_only: bool = True,
    source: str = "legacy",
) -> list[dict[str, Any]]:
    """All built Wikidata Studio item dicts cached across a project's runs.

    Reads the ``WikidataStudioCache`` rows only — it never triggers a
    (slow, network-bound) rebuild. Hydrates ``existing_qid`` from the global
    Wikidata QID ledger (``load_global_ledger``) so items created or adopted
    during upload after the build are reflected in research summaries and
    dataset tools.
    """
    if not run_ids:
        return []
    from app.pipeline.wikidata_qid_ledger import (  # noqa: PLC0415
        ledger_key_for_item,
        load_global_ledger,
        lookup_ledger_qid,
    )

    run_uuids = [uuid.UUID(str(r)) for r in run_ids]
    all_rows = (
        await db.execute(
            select(WikidataStudioCache).where(
                WikidataStudioCache.run_id.in_(run_uuids),
                WikidataStudioCache.source == source,
            )
        )
    ).scalars().all()
    by_run: dict[uuid.UUID, WikidataStudioCache] = {}
    for row in all_rows:
        if approved_only and not row.approved_only:
            continue
        prev = by_run.get(row.run_id)
        if prev is None or row.approved_only == approved_only:
            by_run[row.run_id] = row

    try:
        ledger = await load_global_ledger(db, is_test=False)
    except Exception as exc:
        logger.warning("Wikidata ledger unavailable for research items: %s", exc)
        ledger = {}

    items: list[dict[str, Any]] = []
    for row in by_run.values():
        for raw_item in row.result_items or []:
            if not isinstance(raw_item, dict):
                continue
            existing = str(raw_item.get("existing_qid") or "").strip()
            if not existing and ledger:
                lkey = ledger_key_for_item(raw_item, ns="wikidata")
                q = lookup_ledger_qid(ledger, lkey)
                if not q:
                    lid = str(raw_item.get("local_id") or "").strip()
                    etype = str(raw_item.get("entity_type") or "").strip()
                    if etype == "manuscript" and lid:
                        clean_cn = lid.removeprefix("QDraft_MS_").removeprefix("marc:")
                        q = (
                            ledger.get(f"wikidata:marc:{lid}")
                            or ledger.get(f"wikidata:marc:{clean_cn}")
                            or ledger.get(f"wikidata:marc:QDraft_MS_{clean_cn}")
                        )
                if q:
                    raw_item = {**raw_item, "existing_qid": q}
            items.append(raw_item)
    return items


async def studio_fingerprints_for_project(
    run_ids: list[str], db: AsyncSession, *, approved_only: bool = True,
) -> dict[str, str]:
    """Per-run Wikidata Studio cache fingerprint, for summary cache-keying.

    Includes both sources and approval modes. The summary adds its own
    ledger digest to detect uploads after a build.
    """
    if not run_ids:
        return {}
    rows = (
        await db.execute(
            select(
                WikidataStudioCache.run_id,
                WikidataStudioCache.source,
                WikidataStudioCache.approved_only,
                WikidataStudioCache.input_fingerprint,
            ).where(
                WikidataStudioCache.run_id.in_([uuid.UUID(str(r)) for r in run_ids]),
            )
        )
    ).all()
    out: dict[str, list[str]] = {}
    for row in sorted(rows, key=lambda r: (str(r.source or ""), int(bool(r.approved_only)))):
        out.setdefault(str(row.run_id), []).append(
            f"{row.source}:{row.approved_only}:{row.input_fingerprint}"
        )
    return {k: "+".join(v) for k, v in out.items()}


class StudioSummary(BaseModel):
    total_items: int
    manuscripts: int
    persons: int
    works: int
    statements: int


class PropertyInfo(BaseModel):
    id: str
    label: str


class RebuildSelectedRequest(BaseModel):
    local_ids: list[str] = Field(min_length=1)
    source: str = "canonical"


_REBUILD_SELECTED_CAP = 200


def _merge_rebuilt_items(
    cached_items: list[dict[str, Any]],
    selected_old_ids: set[str],
    new_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge rebuilt rows into the cached corpus.

    Selected local_ids are replaced; a rebuilt record may also mint a
    person/work local_id that other rows share — those are replaced too.
    Any ``__LOCAL:`` reference in untouched ``kept`` rows whose target ID
    changed during the partial rebuild is rewritten to the matching new
    work by title so the cached corpus never gains dangling local refs.
    """
    new_by_id = {
        str(it.get("local_id") or ""): it
        for it in new_items
        if str(it.get("local_id") or "")
    }
    new_work_id_by_title: dict[str, str] = {}
    for lid, it in new_by_id.items():
        if str(it.get("entity_type") or "") != "work":
            continue
        labels = it.get("labels") or {}
        for t in labels.values():
            if t:
                new_work_id_by_title.setdefault(str(t).strip(), lid)
        for st in it.get("statements") or []:
            if str(st.get("property") or st.get("property_id") or "") == "P1476" and st.get("value"):
                new_work_id_by_title.setdefault(str(st["value"]).strip(), lid)

    replaced = selected_old_ids | set(new_by_id.keys())
    kept = [
        it for it in cached_items
        if str(it.get("local_id") or "") not in replaced
    ]
    merged_ids = {str(it.get("local_id") or "") for it in kept} | set(new_by_id.keys())
    relinked_kept: list[dict[str, Any]] = []
    for it in kept:
        stmts = it.get("statements")
        if not isinstance(stmts, list):
            relinked_kept.append(it)
            continue
        changed_it = False
        new_stmts: list[dict[str, Any]] = []
        for st in stmts:
            val = str(st.get("value") or "")
            if not val.startswith("__LOCAL:"):
                new_stmts.append(st)
                continue
            target = val.removeprefix("__LOCAL:")
            if target in merged_ids:
                new_stmts.append(st)
                continue
            title_guess = target.split(":", 1)[-1].split(":author:", 1)[0].replace("_", " ").strip()
            for q in st.get("qualifiers") or []:
                if isinstance(q, dict) and str(q.get("property") or q.get("property_id") or "") == "P1932" and q.get("value"):
                    title_guess = str(q["value"]).strip()
                    break
            replacement_id = new_work_id_by_title.get(title_guess)
            if replacement_id:
                patched_st = {**st, "value": f"__LOCAL:{replacement_id}"}
                if "value_id" in patched_st:
                    patched_st["value_id"] = f"__LOCAL:{replacement_id}"
                new_stmts.append(patched_st)
                changed_it = True
            else:
                new_stmts.append(st)
        relinked_kept.append({**it, "statements": new_stmts} if changed_it else it)
    return relinked_kept + list(new_items)


class StudioBuildResponse(BaseModel):
    items: list[dict[str, Any]]
    quickstatements: str
    summary: StudioSummary
    approved_match_count: int     # how many of the feed are approved
    pending_match_count: int      # how many are still pending review
    used_match_count: int         # what we actually fed the builder
    approved_only: bool           # which mode was used
    source: str                   # legacy or canonical HMO source
    record_count: int
    # Server-side slicing metadata
    total: int                    # total items matching current slice params
    page: int
    page_size: int
    # Precomputed aggregates to replace client-side scans
    approved_item_count: int      # items with approved==True in the full build
    properties: list[PropertyInfo]        # distinct P-ids in the full build
    property_labels: dict[str, str]       # P/Q id → label map for label-store seeding
    cache_stale: bool = False     # true when cached items predate current inputs


class VerifyStartRequest(BaseModel):
    action_id: str = Field(..., min_length=1, max_length=64)
    item_ids: list[str] | None = None
    approved_only: bool = False  # AI verification audits all items, not just approved-match ones
    # Must match the Studio projection toggle (canonical vs legacy). Hardcoding
    # legacy while the UI defaults to canonical yields "no items in scope"
    # because local_ids never intersect (Rule W-115).
    source: Literal["legacy", "canonical"] = "canonical"
    override_cache: bool = False
    tier_model: str | None = Field(default=None, max_length=64)
    escalate: bool = False
    escalate_on: str | None = Field(default=None, max_length=64)
    parallel: int | None = None


@router.get("/{run_id}/wikidata-studio/ai-verify/actions")
async def list_verify_actions(
    run_id: uuid.UUID,
    scope_kind: str = Query("selection", pattern=r"^(single|selection|all)$"),
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> list[dict[str, Any]]:
    await _lookup_run_with_access(db, run_id, auth, write=False)
    return [
        wikidata_actions.to_dict(a)
        for a in wikidata_actions.list_actions(scope_kind=scope_kind)  # type: ignore[arg-type]
    ]


@router.post("/{run_id}/wikidata-studio/ai-verify/start-stream")
async def start_verify_stream(
    run_id: uuid.UUID,
    payload: VerifyStartRequest,
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> StreamingResponse:
    await _lookup_run_with_access(db, run_id, auth, write=False)

    action = wikidata_actions.get_action(payload.action_id)
    if action is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"unknown action_id {payload.action_id!r}",
        )

    items, marc_records = await _fetch_wikidata_verify_items(
        db, run_id, auth,
        item_ids=payload.item_ids,
        approved_only=payload.approved_only,
        source=payload.source,
    )
    items = await _prepare_wikidata_verify_scope(action, items)
    if not items:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "no Wikidata Studio items with an existing QID in scope"
                if action.id == "autofix_from_wikidata"
                else "no Wikidata Studio items in scope"
            ),
        )
    if len(items) < action.min_candidates:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"action {action.id!r} requires at least "
                f"{action.min_candidates} candidates; got {len(items)}"
            ),
        )

    from app.pipeline.judge_models import default_tier1_model  # noqa: PLC0415

    judge_model = payload.tier_model or default_tier1_model()
    evaluator_id = action.evaluators[0] if action.evaluators else "wikidata_item"
    attach_wikidata_marc_context(items, marc_records)
    pre_cached, uncached, _cache_stats = await partition_wikidata_verify_cache(
        db, items,
        judge_model=judge_model,
        evaluator_id=evaluator_id,
        override_cache=payload.override_cache,
    )

    api_key = await _resolve_gemini_key(db, auth)
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "No Gemini API key configured. Open Settings -> "
                "Credentials and add one from "
                "https://aistudio.google.com/app/apikey."
            ),
        )

    session_id = new_session_id()
    return StreamingResponse(
        sse_stream(_wikidata_verify_event_stream(
            run_id=str(run_id),
            session_id=session_id,
            action=action,
            items=items,
            uncached_items=uncached,
            pre_cached=pre_cached,
            marc_records=marc_records,
            api_key=api_key,
            override_cache=payload.override_cache,
            tier_model=payload.tier_model,
            escalate=bool(payload.escalate),
            escalate_on=str(payload.escalate_on or ""),
        )),
        media_type="text/event-stream",
        headers={
            "Cache-Control":     "no-cache",
            "X-Accel-Buffering": "no",
            "X-Session-Id":      session_id,
        },
    )


@router.get("/{run_id}/wikidata-studio/ai-verify/sessions")
async def list_wikidata_verify_sessions(
    run_id: uuid.UUID,
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> list[dict[str, Any]]:
    await _lookup_run_with_access(db, run_id, auth, write=False)
    return _list_wikidata_sessions(str(run_id))


@router.get("/{run_id}/wikidata-studio/ai-verify/sessions/{session_id}")
async def get_wikidata_verify_session(
    run_id: uuid.UUID,
    session_id: str,
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    await _lookup_run_with_access(db, run_id, auth, write=False)
    data = await load_verify_session(
        db,
        run_id=run_id,
        session_id=session_id,
        channel=_WIKIDATA_VERIFY_CHANNEL,
        job_kind=JOB_KIND_WIKIDATA_VERIFY,
    )
    if data is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="session not found",
        )
    return data


def _collect_hebrew_label_candidates(
    marc_records: list[dict[str, Any]],
) -> list[str]:
    """Collect every Hebrew string the synchronous item builder will hand to
    ``english_label_for_hebrew`` (work titles + person P2093 names).

    Over-collecting is harmless: the pre-warm cache is keyed by the same
    normalised Hebrew key the waterfall uses, so extra entries only add cache
    warmth. We mirror the builder's title cleaning so the keys match.
    """
    from app.pipeline.marc_ingest import prepare_record_for_pipeline  # noqa: PLC0415
    from converter.wikidata.hebrew_translit import _has_hebrew  # noqa: PLC0415
    from converter.wikidata.item_builder import (  # noqa: PLC0415
        _clean_work_title,
        _is_noise_work_title,
    )

    out: set[str] = set()

    def _add(value: Any) -> None:
        s = str(value or "").strip()
        if s and _has_hebrew(s):
            out.add(s)

    for rec in marc_records:
        prepared = prepare_record_for_pipeline(dict(rec))
        _add(prepared.get("title"))
        for slot in ("authors", "contributors", "subjects"):
            for entry in prepared.get(slot) or []:
                if isinstance(entry, dict):
                    _add(entry.get("name"))
                elif isinstance(entry, str):
                    _add(entry)
        for entry in prepared.get("contents") or []:
            raw_title = ""
            if isinstance(entry, dict):
                raw_title = str(entry.get("title") or "").strip()
            elif isinstance(entry, str):
                raw_title = entry.strip()
            if not raw_title:
                continue
            _add(raw_title)
            cleaned = _clean_work_title(raw_title)
            if cleaned and not _is_noise_work_title(cleaned):
                _add(cleaned)
        for ent in prepared.get("entities") or []:
            if isinstance(ent, dict):
                _add(ent.get("text"))

    return [s for s in out if s]


async def _prewarm_transliterations(
    *,
    marc_records: list[dict[str, Any]],
    user_id: uuid.UUID | None,
    concurrency: int = 12,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, str | None]:
    """Concurrently compute every Hebrew→Latin label the build needs.

    The cache reads and writes use separate sessions from the build session.
    The external waterfall calls run without an open database transaction.
    Bulk cache operations prevent concurrent tasks from sharing one session.

    Returns a ``{raw_hebrew: latin_or_None}`` mapping.
    """
    import asyncio  # noqa: PLC0415

    from converter.wikidata.hebrew_translit import (  # noqa: PLC0415
        english_label_for_hebrew,
    )

    candidates = _collect_hebrew_label_candidates(marc_records)
    if not candidates:
        return {}

    summaries = [
        {"backend": "waterfall", "text": raw}
        for raw in candidates
    ]
    cached_by_hash: dict[str, Any] = {}
    try:
        async with session_scope() as cache_db:
            cached_by_hash = await read_many_from_inference_cache(
                cache_db,
                kind="translit.label",
                query_summaries=summaries,
            )
    except Exception as exc:  # noqa: BLE001 — cache failure must not break a build
        logger.warning("transliteration cache read failed: %s", exc)

    labels: dict[str, str | None] = {}
    missing: list[str] = []
    total = len(candidates)
    for raw, summary in zip(candidates, summaries, strict=True):
        query_hash = canonical_hash(summary)
        if query_hash in cached_by_hash:
            cached_label = cached_by_hash[query_hash]
            if isinstance(cached_label, str):
                labels[raw] = cached_label
                continue
        missing.append(raw)
    done = len(labels)
    if on_progress is not None and total:
        on_progress(done, total)

    if not missing:
        return labels

    sem = asyncio.Semaphore(concurrency)

    async def _one(raw: str) -> tuple[str, str | None]:
        async with sem:
            try:
                label = await asyncio.to_thread(
                    english_label_for_hebrew, raw, None, allow_algorithmic=False,
                )
            except Exception:  # noqa: BLE001 — never let one string break the build
                label = None
        return raw, label

    fresh: set[str] = set()
    for finished in asyncio.as_completed([_one(raw) for raw in missing]):
        raw, label = await finished
        labels[raw] = label
        fresh.add(raw)
        done += 1
        if on_progress is not None:
            on_progress(done, total)

    entries = [
        (summary, labels[raw])
        for raw, summary in zip(candidates, summaries, strict=True)
        if raw in fresh and labels[raw] is not None
    ]
    if entries:
        try:
            async with session_scope() as cache_db:
                await write_many_to_inference_cache(
                    cache_db,
                    kind="translit.label",
                    entries=entries,
                    user_id=user_id,
                )
        except Exception as exc:  # noqa: BLE001 — cache failure must not break a build
            logger.warning("transliteration cache write failed: %s", exc)
    return labels


async def _load_studio_build_rows(
    db: AsyncSession,
    run_id: uuid.UUID,
) -> tuple[
    list[RunRecord],
    list[AuthorityMatch],
    list[ExtractionApproval],
    list[WikidataItemOverride],
]:
    records = (
        await db.execute(
            select(RunRecord).where(RunRecord.run_id == run_id)
            .order_by(RunRecord.control_number.asc())
        )
    ).scalars().all()
    all_matches = (
        await db.execute(
            select(AuthorityMatch).where(AuthorityMatch.run_id == run_id)
        )
    ).scalars().all()
    entity_rows = (
        await db.execute(
            select(ExtractionApproval).where(ExtractionApproval.run_id == run_id)
        )
    ).scalars().all()
    override_rows = (
        await db.execute(
            select(WikidataItemOverride).where(WikidataItemOverride.run_id == run_id)
        )
    ).scalars().all()
    return records, list(all_matches), list(entity_rows), list(override_rows)


def _studio_cache_scope(run_id: uuid.UUID, approved_only: bool, source: str):
    return (
        WikidataStudioCache.run_id == run_id,
        WikidataStudioCache.approved_only == approved_only,
        WikidataStudioCache.source == source,
    )


async def _get_studio_cache_row(
    db: AsyncSession,
    run_id: uuid.UUID,
    approved_only: bool,
    source: str = "legacy",
    *,
    max_payload_bytes: int | None = None,
) -> WikidataStudioCache | None:
    query = select(WikidataStudioCache).where(*_studio_cache_scope(run_id, approved_only, source))
    if max_payload_bytes is not None:
        items = WikidataStudioCache.result_items
        commands = WikidataStudioCache.quickstatements
        if db.get_bind().dialect.name == "postgresql":
            payload_bytes = func.octet_length(cast(items, String)) + func.octet_length(commands)
        else:
            payload_bytes = func.length(cast(items, LargeBinary)) + func.length(cast(commands, LargeBinary))
        query = query.where(payload_bytes <= max_payload_bytes)
    return (await db.execute(query)).scalar_one_or_none()


def match_to_build_payload(m: AuthorityMatch) -> dict[str, Any]:
    """Shape one ``authority_matches`` row into the dict the desktop
    item builder reads. Shared by the sequential and sharded builds."""
    return {
        "id": str(m.id),
        "control_number": m.control_number,
        "entity_text": m.entity_text,
        "entity_kind": m.entity_kind,
        "role": m.role,
        "field": (m.payload or {}).get("field") or "",
        "matched_name": m.matched_name,
        "mazal_id": m.mazal_id,
        "viaf_id": m.viaf_id,
        "wikidata_qid": m.wikidata_qid,
        "confidence": m.confidence,
        "source": m.source,
        "approved": bool(m.approved),
        "payload": m.payload or {},
    }


async def _replace_item_rows(
    db: AsyncSession,
    run_id: uuid.UUID,
    *,
    approved_only: bool,
    source: str,
    items: list[dict[str, Any]],
) -> int:
    """Write the per-item review read-model rows for a fresh build."""
    from app.pipeline.wikidata_item_row_views import (  # noqa: PLC0415
        replace_wikidata_item_rows,
    )

    return await replace_wikidata_item_rows(
        db, run_id, approved_only=approved_only, source=source, items=items,
    )


async def execute_studio_build(
    db: AsyncSession,
    *,
    run_id: uuid.UUID,
    approved_only: bool,
    source: str,
    force_rebuild: bool,
    run_user_id: uuid.UUID | None,
    reconcile: bool = True,
    progress_cb: Callable[[int, int], None] | None = None,
    phase_cb: Callable[[str], None] | None = None,
    should_cancel: Callable[[], Awaitable[None]] | None = None,
    resume: dict[str, Any] | None = None,
) -> WikidataStudioCache:
    """Run the full item builder and upsert the Postgres cache.

    Background jobs call this directly so the work never runs inside a
    Heroku HTTP request (30 s router timeout).

    ``reconcile=False`` skips live WDQS lookups (verify scope materialisation).

    ``should_cancel`` is an awaitable that raises ``JobCancelledError`` when the
    curator pressed Cancel (Rule R28). It is polled at every phase boundary
    and — via a threading.Event bridge — inside the per-record build loop,
    so a cancel stops the build at the next record instead of after the
    whole build.
    """
    from app.pipeline.run_job_service import JobCancelledError  # noqa: PLC0415

    async def check_cancel() -> None:
        if should_cancel is not None:
            await should_cancel()

    # The desktop builder runs in a worker thread and cannot await — a
    # watcher task maps the async check onto a threading.Event that the
    # sync build loop tests per record.
    cancel_seen = threading.Event()
    watcher: asyncio.Task[None] | None = None

    async def _watch_cancel() -> None:
        assert should_cancel is not None
        try:
            while not cancel_seen.is_set():
                try:
                    await should_cancel()
                except JobCancelledError:
                    cancel_seen.set()
                    return
                except Exception:  # noqa: BLE001 — a poll error must not fail the build
                    return
                await asyncio.sleep(1.0)
        except asyncio.CancelledError:
            return

    def sync_cancel() -> None:
        if cancel_seen.is_set():
            raise JobCancelledError("cancelled during item build")

    if should_cancel is not None:
        watcher = asyncio.create_task(_watch_cancel())
    try:
        return await _execute_studio_build(
            db,
            run_id=run_id,
            approved_only=approved_only,
            source=source,
            force_rebuild=force_rebuild,
            run_user_id=run_user_id,
            reconcile=reconcile,
            progress_cb=progress_cb,
            phase_cb=phase_cb,
            check_cancel=check_cancel,
            sync_cancel=sync_cancel if should_cancel is not None else None,
            resume=resume,
        )
    finally:
        if watcher is not None:
            watcher.cancel()


async def _canonical_build_stamp(
    db: AsyncSession, run_id: uuid.UUID, resume: dict[str, Any] | None,
) -> str | None:
    """Return the canonical stamp for this build attempt, or None.

    The stamp must be read before the first canonical load of the attempt. A
    stamp read after the load could hide a change made in between. A resumed
    attempt that already loaded rows takes no stamp, so its cache uses the
    full check.
    """
    if resume is not None and resume.get("canonical_fp"):
        saved = resume.get("canonical_stamp")
        return saved if isinstance(saved, str) and saved else None
    if resume is not None and resume.get("entities"):
        return None
    stamp = await _canonical_stamp(db, run_id)
    await _release_read_transaction(db)
    return stamp


async def _execute_studio_build(
    db: AsyncSession,
    *,
    run_id: uuid.UUID,
    approved_only: bool,
    source: str,
    force_rebuild: bool,
    run_user_id: uuid.UUID | None,
    reconcile: bool,
    progress_cb: Callable[[int, int], None] | None,
    phase_cb: Callable[[str], None] | None,
    check_cancel: Callable[[], Awaitable[None]],
    sync_cancel: Callable[[], None] | None,
    resume: dict[str, Any] | None = None,
) -> WikidataStudioCache:
    def phase(label: str) -> None:
        if phase_cb is not None:
            phase_cb(label)

    await check_cancel()
    phase("loading records")
    records, all_matches, entity_rows, override_rows = await _load_studio_build_rows(
        db, run_id,
    )
    marc_records = [dict(r.marc) for r in records]
    hmo_instance_qids = await wikidata_studio.hmo_instance_qids_for_run(
        db, run_id, [r.control_number for r in records],
    )
    cached = await _get_studio_cache_row(db, run_id, approved_only, source)
    await check_cancel()
    # The entity read and the fingerprint both outlast the 120 s idle
    # transaction limit. End the read transaction before either one.
    await _release_read_transaction(db)
    from starlette.concurrency import run_in_threadpool  # noqa: PLC0415

    fingerprint = await run_in_threadpool(
        lambda: wikidata_studio.compute_build_fingerprint(
            records, all_matches, entity_rows, override_rows, approved_only,
            hmo_instance_qids, on_progress=progress_cb,
        ),
    )

    if source == "canonical":
        canonical_stamp = await _canonical_build_stamp(db, run_id, resume)
        if resume is not None and resume.get("entities_complete"):
            stored_entities = resume.get("entities")
            canonical = list(stored_entities) if isinstance(stored_entities, list) else []
            if progress_cb is not None and canonical:
                progress_cb(len(canonical), int(resume.get("entity_total") or len(canonical)))
        else:
            phase("loading canonical entities")
            canonical = await _canonical_entities_for_run(
                db, run_id, on_progress=progress_cb, resume=resume,
            )
        if not canonical:
            raise ValueError(await _canonical_missing_detail(db, run_id))
        await check_cancel()
        enrichment_fp = fingerprint
        if resume is not None and resume.get("canonical_fp"):
            canonical_fp = str(resume["canonical_fp"])
        else:
            from starlette.concurrency import run_in_threadpool  # noqa: PLC0415

            phase("fingerprinting canonical entities")

            def _fingerprint() -> str:
                return canonical_wikidata_fingerprint(
                    canonical,
                    enrichment_fingerprint=enrichment_fp,
                    on_progress=progress_cb,
                )

            canonical_fp = await run_in_threadpool(_fingerprint)
            if resume is not None:
                resume["canonical_fp"] = canonical_fp
                if canonical_stamp is not None:
                    resume["canonical_stamp"] = canonical_stamp
        if (
            not force_rebuild
            and cached is not None
            and cached.input_fingerprint == canonical_fp
            and isinstance(cached.summary, dict)
            and "selected_rebuild" not in cached.summary
            and cached.summary.get("overrides_applied") is True
            and cached.summary.get("source_items_sha256") == _studio_items_digest(cached.result_items or [])
            and not studio_cache_has_non_public_items(
                cached.result_items, source="canonical",
            )
            and not wikidata_studio.studio_cache_has_stale_validation(
                cached.result_items,
            )
        ):
            return cached
    elif (
        not force_rebuild
        and cached is not None
        and cached.input_fingerprint == fingerprint
        and isinstance(cached.summary, dict)
        and "selected_rebuild" not in cached.summary
        and cached.summary.get("overrides_applied") is True
        and cached.summary.get("source_items_sha256") == _studio_items_digest(cached.result_items or [])
        and not wikidata_studio.studio_cache_has_stale_validation(
            cached.result_items,
        )
    ):
        return cached

    from app.pipeline.wikidata_person_authority_proof import read_person_proofs

    if source == "canonical":
        entities_by_cn = _group_entity_rows(entity_rows, approved_only=True)
        overrides = {
            r.local_id: {
                "labels":            r.labels,
                "descriptions":      r.descriptions,
                "aliases":           r.aliases,
                "add_statements":    r.add_statements,
                "remove_statements": r.remove_statements,
                "statement_edits":   r.statement_edits,
                "person_identity_choice": getattr(r, "person_identity_choice", None),
                "source_review_choices": getattr(r, "source_review_choices", None),
                "approved": r.approved,
            }
            for r in override_rows
        }
        approved_matches = [
            match_to_build_payload(m) for m in (m for m in all_matches if m.approved)
        ]
        person_proofs = await read_person_proofs(db, run_id, marc_records, approved_matches)
        context = canonical_studio_context(
            marc_records=marc_records,
            approved_matches=approved_matches,
            entities_by_cn=entities_by_cn,
            person_proofs=person_proofs,
        )
        from starlette.concurrency import run_in_threadpool  # noqa: PLC0415

        from converter.wikidata import hebrew_translit  # noqa: PLC0415

        # The read transaction is already closed. Release again in case a
        # later read reopened one, then keep the session usable for the
        # cache upsert. db.close() would expunge the cached row.
        await _release_read_transaction(db)

        saved_legacy = resume.get("legacy_result") if resume is not None else None
        if isinstance(saved_legacy, dict):
            legacy_result = saved_legacy
        else:
            phase("preparing transliterations")
            if resume is not None and resume.get("prewarm_complete"):
                prewarmed = resume.get("prewarmed") or {}
            else:
                prewarmed = await _prewarm_transliterations(
                    marc_records=marc_records, user_id=run_user_id,
                    on_progress=progress_cb,
                )
                if resume is not None:
                    resume["prewarmed"] = prewarmed
                    resume["prewarm_complete"] = True
            await check_cancel()
            phase("building items")
            hebrew_translit.set_prewarmed_labels(prewarmed)
            hebrew_translit.set_sync_network_disabled(True)
            try:
                legacy_result = await wikidata_studio.build_items_for_run(
                    marc_records=marc_records,
                    approved_matches=approved_matches,
                    entities_by_cn=entities_by_cn,
                    overrides={},
                    return_native=True,
                    hmo_instance_qids=hmo_instance_qids,
                    progress_cb=progress_cb,
                    should_cancel=sync_cancel,
                )
            finally:
                hebrew_translit.set_sync_network_disabled(False)
                hebrew_translit.clear_prewarmed_labels()
            if resume is not None:
                resume["legacy_result"] = legacy_result
        await check_cancel()

        phase("assembling canonical projection")
        result = await run_in_threadpool(
            build_canonical_studio_result,
            canonical,
            overrides=overrides,
            context=context,
            reconcile=reconcile,
            legacy_native_items=legacy_result.get("native_items") or [],
            return_native=True,
            on_progress=progress_cb,
        )
        await check_cancel()
        items = result["items"]
        summary = result["summary"]
        # Adopt any QID the duplicate probe already resolved by identifier, so the
        # Studio table, the verdict and the upload path all see an UPDATE rather
        # than a CREATE we would have to refuse later (Rule W-168). Cache-only —
        # a build never probes (Rule W-119) — so this picks up whatever the last
        # verify run learned.
        item_total = max(len(items), 1)
        if progress_cb is not None:
            progress_cb(0, item_total, "adopting known duplicates")
        summary["duplicates_adopted"] = await _adopt_probed_duplicate_qids(
            items, result["native_items"] or [],
        )
        if progress_cb is not None:
            progress_cb(item_total, item_total, "adopting known duplicates")
        # The canonical projection is gated exactly like the legacy one: a build
        # bug must not reach the Studio cache or the curator (Rule W-163).
        await run_in_threadpool(
            assert_wikidata_export_quality,
            result["native_items"] or [],
            serialised_items=items,
            marc_records=marc_records,
            on_progress=progress_cb,
        )
        if progress_cb is not None:
            progress_cb(0, item_total, "saving items")
        if canonical_stamp is not None:
            summary["canonical_reuse_key"] = f"{canonical_stamp}|{enrichment_fp}"
            summary["canonical_reuse_fingerprint"] = canonical_fp
        await _upsert_studio_cache(db, run_id=run_id, approved_only=approved_only, source=source, fingerprint=canonical_fp, items=items, quickstatements=result["quickstatements"], summary=summary, approved_match_count=0, pending_match_count=0, used_match_count=0, record_count=len(items), existing=cached)
        await _replace_item_rows(db, run_id, approved_only=approved_only, source=source, items=items)
        if progress_cb is not None:
            progress_cb(item_total, item_total, "saving items")
        row = await _get_studio_cache_row(db, run_id, approved_only, source)
        if row is None:
            raise RuntimeError(f"canonical Studio cache missing after build for run {run_id}")
        return row

    approved_count = sum(1 for m in all_matches if m.approved)
    pending_count = len(all_matches) - approved_count
    matches = [m for m in all_matches if m.approved] if approved_only else list(all_matches)

    approved_matches = [match_to_build_payload(m) for m in matches]
    person_proofs = await read_person_proofs(db, run_id, marc_records, approved_matches)

    overrides = {
        r.local_id: {
            "labels":            r.labels,
            "descriptions":      r.descriptions,
            "aliases":           r.aliases,
            "add_statements":    r.add_statements,
            "remove_statements": r.remove_statements,
            "statement_edits":   r.statement_edits,
            "person_identity_choice": getattr(r, "person_identity_choice", None),
                "source_review_choices": getattr(r, "source_review_choices", None),
                "approved": r.approved,
        }
        for r in override_rows
    }
    entities_by_cn = _group_entity_rows(entity_rows, approved_only)
    overrides_approved = {r.local_id: r.approved for r in override_rows}

    from converter.wikidata import hebrew_translit  # noqa: PLC0415

    phase("preparing transliterations")
    prewarmed = await _prewarm_transliterations(
        marc_records=marc_records, user_id=run_user_id,
        on_progress=progress_cb,
    )
    await check_cancel()
    phase("building items")
    hebrew_translit.set_prewarmed_labels(prewarmed)
    hebrew_translit.set_sync_network_disabled(True)
    try:
        result = await wikidata_studio.build_items_for_run(
            marc_records=marc_records, approved_matches=approved_matches,
            entities_by_cn=entities_by_cn,
            overrides=overrides, return_native=True,
            hmo_instance_qids=hmo_instance_qids,
            progress_cb=progress_cb,
            should_cancel=sync_cancel,
            person_proofs=person_proofs,
        )
    finally:
        hebrew_translit.set_sync_network_disabled(False)
        hebrew_translit.clear_prewarmed_labels()
    await check_cancel()

    if result.get("native_items"):
        legacy_total = max(len(result["native_items"]), 1)
        if progress_cb is not None:
            progress_cb(0, legacy_total, "checking export quality")
        await run_in_threadpool(
            assert_wikidata_export_quality,
            result["native_items"],
            serialised_items=result["items"],
            marc_records=marc_records,
            on_progress=progress_cb,
        )
        for it_dict, it_native in zip(
            result["items"], result["native_items"], strict=True,
        ):
            lid = wikidata_studio.local_id_for_item(it_native)
            it_dict["local_id"] = lid
            it_dict["approved"] = overrides_approved.get(lid)

    summary_dict = result["summary"]
    await _upsert_studio_cache(
        db, run_id=run_id, approved_only=approved_only, source=source,
        fingerprint=fingerprint,
        items=result["items"],
        quickstatements=result["quickstatements"],
        summary=summary_dict,
        approved_match_count=approved_count,
        pending_match_count=pending_count,
        used_match_count=len(approved_matches),
        record_count=len(marc_records),
        existing=cached,
    )
    await db.commit()
    await _replace_item_rows(
        db, run_id, approved_only=approved_only, source=source, items=result["items"],
    )
    row = await _get_studio_cache_row(db, run_id, approved_only, source)
    if row is None:
        raise RuntimeError(f"studio cache missing after build for run {run_id}")
    return row


def _with_reference_provenance_finding(
    item: dict[str, Any], *, reference_source: dict[str, Any] | None = None,
) -> dict[str, Any]:
    source = item if reference_source is None else reference_source
    if isinstance(source, dict) and not wikidata_studio.reference_provenance_error(source):
        return item
    issues = item.get("validation_issues")
    issues = list(issues) if isinstance(issues, list) else []
    if not any(isinstance(issue, dict) and issue.get("code") == "REFERENCE_PROVENANCE_UNVERIFIED"
               for issue in issues):
        issues.append({
            "code": "REFERENCE_PROVENANCE_UNVERIFIED",
            "severity": "error",
            "message": "Reference groups are invalid or ambiguous. Explicit source blocks are required.",
        })
    return {**item, "validation_issues": issues, "has_blocking_validation": True}


def _statement_edit_index(key: Any) -> int | None:
    try:
        return int(key)
    except (TypeError, ValueError):
        return None


def _reference_source_with_override(raw: dict[str, Any], override: Any) -> dict[str, Any]:
    statements = raw.get("statements")
    if not isinstance(statements, list) or override is None:
        return raw
    additions = override.add_statements or []
    edits = override.statement_edits or {}
    if not isinstance(additions, list) or not isinstance(edits, dict):
        return {"statements": None}
    bound = list(statements)
    unbound: list[dict[str, Any]] = []
    for key, patch in edits.items():
        if not isinstance(patch, dict):
            continue
        if "references" not in patch and "reference_blocks" not in patch:
            continue
        idx = _statement_edit_index(key)
        if idx is None or not 0 <= idx < len(bound) or not isinstance(bound[idx], dict):
            unbound.append(patch)
            continue
        bound[idx] = {**bound[idx], **patch}
    return {"statements": [*bound, *additions, *unbound]}


def _studio_response_from_cache(
    cached: WikidataStudioCache,
    merged_items: list[dict[str, Any]],
    *,
    approved_only: bool,
    entity_type: str | None,
    q: str | None,
    upload_outcome: str | None,
    sort: str,
    sort_dir: str,
    page: int,
    page_size: int,
    cache_stale: bool = False,
    list_view: bool = False,
) -> StudioBuildResponse:
    sliced, total, props, plabels, approved_item_count = _slice_items(
        merged_items,
        entity_type=entity_type,
        q=q,
        upload_outcome=upload_outcome,
        sort=sort,
        sort_dir=sort_dir,
        page=page,
        page_size=page_size,
    )
    sliced = [_with_reference_provenance_finding(item) for item in sliced]
    if list_view:
        sliced = [trim_studio_list_item(item) for item in sliced]
    return StudioBuildResponse(
        items=sliced,
        quickstatements="" if list_view or cache_stale else cached.quickstatements,
        summary=StudioSummary(**cached.summary),
        approved_match_count=cached.approved_match_count,
        pending_match_count=cached.pending_match_count,
        used_match_count=cached.used_match_count,
        approved_only=approved_only,
        source=cached.source or "legacy",
        record_count=cached.record_count,
        total=total,
        page=page,
        page_size=page_size,
        approved_item_count=approved_item_count,
        properties=props,
        property_labels=plabels,
        cache_stale=cache_stale,
    )


@router.get("/{run_id}/wikidata-studio/status")
async def studio_status(
    run_id: uuid.UUID,
    source: str = Query(default="canonical", pattern="^(legacy|canonical)$"),
    approved_only: bool = Query(default=True),
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Read saved counts without loading Studio items or checking freshness."""
    await _lookup_run_with_access(db, run_id, auth)
    metadata = await db.scalar(
        select(WikidataStudioCache.summary).where(*_studio_cache_scope(run_id, approved_only, source))
    )
    total = metadata.get("total_items") if isinstance(metadata, dict) else None
    summary = None
    if isinstance(total, int):
        try:
            summary = StudioSummary.model_validate(metadata).model_dump()
        except ValidationError:
            # Older caches may contain only the total.
            summary = None
    return {
        "ready": isinstance(total, int),
        "total_items": total if isinstance(total, int) else None,
        "summary": summary,
    }


@router.get("/{run_id}/wikidata-studio", response_model=StudioBuildResponse)
async def build_studio(
    run_id: uuid.UUID,
    source: str = Query(default="canonical", pattern="^(legacy|canonical)$"),
    approved_only: bool = Query(
        default=True,
        description="When true (default), only approved authority matches "
                    "and NER entities feed the item builder, matching the "
                    "'ship this in the final output' semantics of the "
                    "approval stores. Pass false to preview all candidates.",
    ),
    force_rebuild: bool = Query(
        default=False,
        description="GET cannot start a rebuild. Submit a Studio build job instead.",
    ),
    # ── server-side slicing params (applied AFTER cache load) ──────────
    entity_type: str | None = Query(
        default=None,
        description="Filter by entity_type (manuscript / person / work). "
                    "Omit or pass null for all types.",
    ),
    q: str | None = Query(
        default=None,
        description="Substring search across labels, descriptions, aliases, "
                    "existing_qid, and entity_type.",
    ),
    sort: str = Query(
        default="label",
        description="Sort key: label | statements | entity_type | wikidata.",
    ),
    sort_dir: str = Query(
        default="asc",
        description="Sort direction: asc | desc.",
    ),
    page: int = Query(default=1, ge=1, description="1-based page number."),
    page_size: int = Query(
        default=50, ge=1, le=500,
        description="Items per page. Max 500.",
    ),
    upload_outcome: str | None = Query(
        default=None,
        description="Filter by last upload outcome (create/adopt/update/blocked/…).",
    ),
    list_view: bool = Query(
        default=False,
        description="When true, omit bulky per-item fields (statements, evidence, "
                    "quickstatements corpus) for paginated review tables.",
    ),
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> StudioBuildResponse:
    await _lookup_run_with_access(db, run_id, auth)
    if source == "legacy" and get_settings().canonical_first_for_run(run_id):
        source = "canonical"

    cached = None
    if not force_rebuild:
        cached = await _get_studio_cache_row(
            db, run_id, approved_only, source, max_payload_bytes=_STUDIO_WEB_CACHE_MAX_BYTES,
        )
        if cached is None and await db.scalar(
            select(WikidataStudioCache.id).where(*_studio_cache_scope(run_id, approved_only, source)),
        ) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "studio_paged_view_required",
                    "message": "This build exceeds the sidebar size limit. Use the Studio review table.",
                },
            )
    if cached is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "studio_rebuild_required", "message": "Rebuild the Studio source from source data with skip cache."},
        )

    await _release_read_transaction(db)
    from app.pipeline.wikidata_studio_batches import compute_build_fingerprint_streamed  # noqa: PLC0415

    try:
        async with asyncio.timeout(_STUDIO_FRESHNESS_TIMEOUT_SECONDS):
            fingerprint = await compute_build_fingerprint_streamed(
                db, run_id, approved_only=approved_only,
            )
            cache_fingerprint = fingerprint
            if source == "canonical":
                # A different enrichment salt already invalidates this build.
                if _canonical_cache_enrichment_changed(cached, fingerprint):
                    cache_fingerprint = None
                else:
                    cache_fingerprint = await _canonical_fingerprint_for_check(
                        db, run_id, fingerprint,
                        cached.summary if isinstance(cached.summary, dict) else {},
                    )
    except TimeoutError as exc:
        raise HTTPException(
            status_code=409, detail="Cannot verify Studio source freshness within the time limit.",
        ) from exc

    if cached.input_fingerprint == cache_fingerprint:
        logger.debug("wikidata-studio cache hit for run %s (fp=%s)", run_id, fingerprint[:8])
        merged = await fetch_merged_wikidata_items(
            db, run_id, approved_only=approved_only, source=source,
        )
        cache_shape_stale = (
            not isinstance(cached.summary, dict)
            or "selected_rebuild" in cached.summary
            or cached.summary.get("overrides_applied") is not True
            or studio_cache_has_non_public_items(cached.result_items, source=source)
            or wikidata_studio.studio_cache_has_stale_validation(
                cached.result_items,
            )
        )
        if not cache_shape_stale:
            from starlette.concurrency import run_in_threadpool  # noqa: PLC0415

            cache_shape_stale = cached.summary.get("source_items_sha256") != await run_in_threadpool(
                _studio_items_digest, cached.result_items or [],
            )
        return _studio_response_from_cache(
            cached,
            merged,
            approved_only=approved_only,
            entity_type=entity_type,
            q=q,
            upload_outcome=upload_outcome,
            sort=sort,
            sort_dir=sort_dir,
            page=page,
            page_size=page_size,
            cache_stale=cache_shape_stale,
            list_view=list_view,
        )
    # Stale cache: serve the last good build immediately. Do not auto-start
    # a background job — passive page loads should not surface a job-tray
    # banner while the curator is already reviewing cached items.
    logger.debug(
        "wikidata-studio stale cache for run %s (cached=%s current=%s)",
        run_id,
        (cached.input_fingerprint or "")[:8],
        cache_fingerprint[:8] if cache_fingerprint is not None else "enrichment changed",
    )
    return _studio_response_from_cache(
        cached,
        await fetch_merged_wikidata_items(
            db, run_id, approved_only=approved_only, source=source,
        ),
        approved_only=approved_only,
        entity_type=entity_type,
        q=q,
        upload_outcome=upload_outcome,
        sort=sort,
        sort_dir=sort_dir,
        page=page,
        page_size=page_size,
        cache_stale=True,
        list_view=list_view,
    )


@router.get("/{run_id}/wikidata-studio/quickstatements.txt", response_class=PlainTextResponse)
async def download_quickstatements(
    run_id: uuid.UUID,
    source: str = Query(default="legacy", pattern="^(legacy|canonical)$"),
    approved_only: bool = Query(default=True),
    item_approved_only: bool = Query(
        default=False,
        description="When true, only include items where the curator has "
                    "explicitly ticked 'Approved' in the Studio item overlay. "
                    "Independent of approved_only (which filters authority matches).",
    ),
    gated: bool = Query(
        default=True,
        description="When true (default), run reconcile+validator and exclude blocked items.",
    ),
    ack: str | None = Query(default=None, description="Set to 'raw' with gated=false for ungated export."),
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> PlainTextResponse:
    """Plain-text QuickStatements TSV — paste into
    https://quickstatements.toolforge.org."""
    if not gated:
        if ack != "raw":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Ungated QuickStatements export requires gated=false and ack=raw.",
            )
        logger.warning("wikidata QS ungated export for run %s by user %s", run_id, auth.user.id)

    native = await _build_native_items(
        db, run_id, auth, approved_only=approved_only, source=source,
    )
    if item_approved_only:
        override_rows = (
            await db.execute(
                select(WikidataItemOverride).where(WikidataItemOverride.run_id == run_id)
            )
        ).scalars().all()
        approved_ids = {r.local_id for r in override_rows if r.approved}
        native = [it for it in native if wikidata_studio.local_id_for_item(it) in approved_ids]

    if gated:
        ledger = await wikidata_upload.load_ledger_for_prepare(db)
        eligible, blocked = wikidata_upload.prepare_items_for_export(
            native, ledger=ledger,
        )
        for p in blocked:
            if p.method == "error" and "Reconciliation lookup" in p.block_message:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=p.block_message,
                )
        native = [p.item for p in eligible]
        qs_text = await wikidata_studio.quickstatements_for_items(native)
        header_lines = []
        if blocked:
            header_lines.append(f"# excluded {len(blocked)} items:")
            for p in blocked[:50]:
                local_id = " ".join(str(p.local_id).split())
                message = " ".join(str(p.block_message).split())
                header_lines.append(f"# {local_id} — {message}")
            if len(blocked) > 50:
                header_lines.append(f"# … and {len(blocked) - 50} more")
            qs_text = "\n".join(header_lines) + "\n" + qs_text
    else:
        qs_text = await wikidata_studio.quickstatements_for_items(native)

    suffix = "approved" if item_approved_only else ("match-approved" if approved_only else "all")
    return PlainTextResponse(
        qs_text,
        headers={
            "Content-Disposition": (
                f'attachment; filename="run-{run_id}-{suffix}-quickstatements.txt"'
            ),
        },
    )


# ── Reconcile (SPARQL against Wikidata, no writes) ──────────────────────


class ReconcileOutcomeDto(BaseModel):
    local_id: str
    label: str
    entity_type: str
    existing_qid: str | None
    method: str
    message: str


class ReconcileResponse(BaseModel):
    reconciled: int
    matched: int
    outcomes: list[ReconcileOutcomeDto]


@router.post(
    "/{run_id}/wikidata-studio/reconcile", response_model=ReconcileResponse,
)
async def reconcile_against_wikidata(
    run_id: uuid.UUID,
    source: str = Query(default="legacy", pattern="^(legacy|canonical)$"),
    approved_only: bool = Query(default=True),
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> ReconcileResponse:
    """PREVIEW ONLY. For every built item, SPARQL-query Wikidata to find an
    existing QID (manuscripts by P3959, persons by the conflict-checked
    identifier path). **Never** writes to Wikidata.

    This is a curator-facing preview: it does NOT change what a subsequent
    upload does. The authoritative reconcile runs again *inside*
    ``POST /upload`` (see ``wikidata_upload.upload_items``) so the upload
    decision can never drift from a stale preview, and so a lookup that fails
    here cannot leave a half-reconciled item eligible for accidental
    creation."""
    if source == "canonical":
        canonical_rows = (await db.execute(select(HmoCanonicalEntity).where(HmoCanonicalEntity.run_id == run_id))).scalars().all()
        canonical = [normalize_live_entity(row.snapshot) for row in canonical_rows]
        if not canonical:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="no canonical HMO entities for run")
        if get_settings().canonical_first_for_run(run_id) and not canonical_rows:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="canonical-first rollout requires durable HMO rows; run the backfill gate")
        native = native_items_from_hmo(canonical)
        outcomes = await wikidata_upload.reconcile_items(native)
        return ReconcileResponse(
            reconciled=len(outcomes),
            matched=sum(1 for o in outcomes if o.existing_qid),
            outcomes=[ReconcileOutcomeDto(**o.__dict__) for o in outcomes],
        )

    native = await _build_native_items(db, run_id, auth, approved_only=approved_only)
    outcomes = await wikidata_upload.reconcile_items(native)
    return ReconcileResponse(
        reconciled=len(outcomes),
        matched=sum(1 for o in outcomes if o.existing_qid),
        outcomes=[ReconcileOutcomeDto(**o.__dict__) for o in outcomes],
    )


# ── Upload (dry-run or live, all 4 guards intact) ──────────────────────


class UploadOutcomeDto(BaseModel):
    local_id: str
    label: str
    entity_type: str
    qid: str | None
    status: str
    message: str
    added_properties: list[str]
    #: Claims not written because another editor removed them (Rule W-402).
    ledger_skips: list[dict[str, str]] = Field(default_factory=list)


class UploadResponse(BaseModel):
    dry_run: bool
    upload_target: str = "dry_run"
    moratorium_lifted: bool
    test_mode: bool
    outcomes: list[UploadOutcomeDto]


@router.post("/{run_id}/wikidata-studio/rebuild-selected")
async def rebuild_selected_wikidata_items(
    run_id: uuid.UUID,
    body: RebuildSelectedRequest,
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Rebuild only the records behind the selected items and merge the
    fresh rows into the Studio cache + review read model.

    Always recomputes (skip-cache by design): the point is to pick up a
    builder fix without a full-corpus build. A full rebuild supersedes
    this patch — corpus-wide passes (person coalescing, label
    disambiguation) only ran over the selected subset here.
    """
    await _lookup_run_with_access(db, run_id, auth, write=True)
    wanted = {str(x).strip() for x in body.local_ids if str(x).strip()}
    if not wanted:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "select at least one item")
    if len(wanted) > _REBUILD_SELECTED_CAP:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"rebuild-selected is capped at {_REBUILD_SELECTED_CAP} items per call",
        )
    source = body.source if body.source in ("legacy", "canonical") else "canonical"
    cached = await _get_studio_cache_row(db, run_id, True, source)
    if cached is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"no {source} Studio build for this run",
        )
    selected = [
        it for it in (cached.result_items or [])
        if str(it.get("local_id") or "") in wanted
    ]
    if not selected:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "selected items are not in the cached build",
        )
    manuscript_rids = {
        str(rid).strip()
        for it in selected
        if str(it.get("entity_type") or "") == "manuscript"
        for rid in (it.get("records") or [])
        if str(rid).strip()
    }
    record_ids: list[str] = sorted(manuscript_rids)
    for it in selected:
        it_rids = [str(rid).strip() for rid in (it.get("records") or []) if str(rid).strip()]
        if manuscript_rids and (set(it_rids) & manuscript_rids):
            continue
        for cn in it_rids:
            if cn not in record_ids:
                record_ids.append(cn)

    from starlette.concurrency import run_in_threadpool  # noqa: PLC0415

    from app.pipeline.wikidata_studio_batches import (  # noqa: PLC0415
        _cn_keys,
        load_wikidata_build_slice,
    )

    slice_inputs = await load_wikidata_build_slice(
        db, run_id, record_ids, approved_only=True,
    )
    hmo_instance_qids = await wikidata_studio.hmo_instance_qids_for_run(
        db, run_id, record_ids,
    )
    override_rows = (
        await db.execute(
            select(WikidataItemOverride).where(WikidataItemOverride.run_id == run_id)
        )
    ).scalars().all()
    overrides = {
        r.local_id: {
            "labels": r.labels,
            "descriptions": r.descriptions,
            "aliases": r.aliases,
            "add_statements": r.add_statements,
            "remove_statements": r.remove_statements,
            "statement_edits": r.statement_edits,
            "person_identity_choice": getattr(r, "person_identity_choice", None),
                "source_review_choices": getattr(r, "source_review_choices", None),
                "approved": r.approved,
        }
        for r in override_rows
    }

    from app.pipeline.wikidata_person_authority_proof import read_person_proofs

    person_proofs = await read_person_proofs(
        db, run_id, slice_inputs["marc_records"], slice_inputs["approved_matches"],
    )

    if source == "canonical":
        from sqlalchemy import or_  # noqa: PLC0415

        wanted_cn_keys = set(_cn_keys(record_ids))
        linked_local_ids = set(wanted)
        for it in selected:
            for st in it.get("statements") or []:
                val = str(st.get("value") or "")
                if val.startswith("__LOCAL:"):
                    linked_local_ids.add(val.removeprefix("__LOCAL:"))
        cn_clauses = [
            HmoCanonicalEntity.local_id.in_(sorted(linked_local_ids)),
            *[HmoCanonicalEntity.source_uri.contains(cn) for cn in sorted(wanted_cn_keys)],
            *[HmoCanonicalEntity.local_id.contains(cn) for cn in sorted(wanted_cn_keys)],
        ]
        subset_rows = (
            await db.execute(
                select(HmoCanonicalEntity).where(
                    HmoCanonicalEntity.run_id == run_id,
                    or_(*cn_clauses),
                )
            )
        ).scalars().all()
        subset_entities = [normalize_live_entity(r.snapshot) for r in subset_rows]
        if not subset_entities:
            all_entities = await _canonical_entities_for_run(db, run_id)
            subset_entities = [
                entity for entity in all_entities
                if wanted_cn_keys & set(_cn_keys(entity.control_numbers or []))
            ]
        if not subset_entities:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                "no canonical entities behind the selected items",
            )
        context = canonical_studio_context(
            marc_records=slice_inputs["marc_records"],
            approved_matches=slice_inputs["approved_matches"],
            entities_by_cn=slice_inputs["entities_by_cn"],
            person_proofs=person_proofs,
        )
        # Overrides apply once, in build_canonical_studio_result. Index-based
        # edits applied to the legacy stage would repeat in the canonical stage.
        legacy_native = await wikidata_studio.build_items_for_run(
            marc_records=slice_inputs["marc_records"],
            approved_matches=slice_inputs["approved_matches"],
            entities_by_cn=slice_inputs["entities_by_cn"],
            return_native=True,
            hmo_instance_qids=hmo_instance_qids,
        )

        from app.pipeline.hmo_canonical_wikidata import (  # noqa: PLC0415
            build_canonical_studio_result,
        )

        result = await run_in_threadpool(
            build_canonical_studio_result,
            subset_entities,
            overrides=overrides,
            context=context,
            reconcile=False,
            legacy_native_items=legacy_native.get("native_items") or [],
            return_native=True,
        )
        new_items = [
            it for it in result["items"]
            if str(it.get("local_id") or "") in wanted
            or (
                bool(it.get("records"))
                and set(_cn_keys(it.get("records") or [])) <= wanted_cn_keys
            )
        ]
    else:
        legacy_result = await wikidata_studio.build_items_for_run(
            marc_records=slice_inputs["marc_records"],
            approved_matches=slice_inputs["approved_matches"],
            entities_by_cn=slice_inputs["entities_by_cn"],
            person_proofs=person_proofs,
            overrides=overrides,
            return_native=True,
            hmo_instance_qids=hmo_instance_qids,
        )
        finished = await run_in_threadpool(
            wikidata_studio.finish_native_items,
            legacy_result.get("native_items") or [],
        )
        new_items = finished["items"]

    from sqlalchemy.orm.attributes import flag_modified  # noqa: PLC0415

    rebuilt_old_ids = {str(it.get("local_id") or "") for it in selected}
    new_ids = {str(it.get("local_id") or "") for it in new_items}
    merged = _merge_rebuilt_items(cached.result_items or [], rebuilt_old_ids, new_items)
    cached.result_items = merged
    flag_modified(cached, "result_items")
    cached.record_count = len(merged)
    cached.summary = {
        **(cached.summary or {}),
        "total_items": len(merged),
        "manuscripts": sum(1 for i in merged if i.get("entity_type") == "manuscript"),
        "persons": sum(1 for i in merged if i.get("entity_type") == "person"),
        "works": sum(1 for i in merged if i.get("entity_type") == "work"),
        "selected_rebuild": {
            "selected": len(rebuilt_old_ids),
            "rebuilt": len(new_items),
            "at": datetime.now(UTC).isoformat(),
        },
    }
    from app.pipeline.wikidata_item_row_views import patch_wikidata_item_rows  # noqa: PLC0415

    await patch_wikidata_item_rows(
        db,
        run_id,
        approved_only=True,
        source=source,
        replaced_local_ids=rebuilt_old_ids | new_ids,
        new_items=new_items,
    )
    await db.flush()
    return {
        "selected": len(rebuilt_old_ids),
        "rebuilt": len(new_items),
        "total": len(merged),
        "source": source,
    }


@router.post("/{run_id}/wikidata-studio/upload")
async def upload_to_wikidata(
    run_id: uuid.UUID,
    response: Response,
    request: Request,
    source: str = Query(default="canonical", pattern="^(legacy|canonical)$"),
    upload_target: str = Query(
        default="dry_run",
        pattern="^(dry_run|test|live)$",
        description=(
            "Curator upload target: dry_run (default, no writes), "
            "test (test.wikidata.org), or live (wikidata.org)."
        ),
    ),
    dry_run: bool | None = Query(
        default=None,
        description="Deprecated — prefer upload_target. Kept for compatibility.",
    ),
    approved_only: bool = Query(default=True),
    item_approved_only: bool = Query(
        default=False,
        description="When true, only upload items where the curator has "
                    "explicitly ticked 'Approved' in the Studio item overlay.",
    ),
    owner_only: Literal["true", "false"] = Query(default="false"),
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Enqueue Wikidata upload / dry-run as ``wikidata_upload`` (Rule W-107).

    Prefer ``POST /runs/{id}/jobs`` with the same kind; this route remains
    as a convenience alias so older clients do not run the upload inline
    (Heroku H12 landmine). Live writes still require the curator's
    Settings Wikidata token (validated in ``prepare_job_params``).
    """
    from app.pipeline.run_job_params import prepare_job_params  # noqa: PLC0415
    from app.pipeline.run_job_service import (  # noqa: PLC0415
        ActiveJobError,
        create_job,
        serialise_job,
    )

    if len(request.query_params.getlist("owner_only")) > 1:
        raise HTTPException(status_code=400, detail="owner_only must be supplied at most once")
    if owner_only == "true":
        for key in ("owner_only", "dry_run", "approved_only", "item_approved_only"):
            values = request.query_params.getlist(key)
            if values and (len(values) != 1 or values[0] not in {"true", "false"}):
                raise HTTPException(status_code=400, detail=f"{key} must be true or false")
    mode = wikidata_upload.resolve_upload_mode(upload_target, dry_run=dry_run)
    run = await _lookup_run_with_access(db, run_id, auth, write=not mode.dry_run)
    cached = await _get_studio_cache_row(db, run_id, approved_only, source)
    if cached is None or not await _studio_cache_is_current(
        db, run_id, source=source, approved_only=approved_only,
        fingerprint=cached.input_fingerprint, summary=cached.summary,
    ):
        raise HTTPException(status_code=409, detail="Rebuild the Studio source from source data with skip cache before upload.")
    params = await prepare_job_params(
        db, auth, run_id=run_id, kind=JOB_KIND_WIKIDATA_UPLOAD,
        params={
            "upload_target": mode.target,
            "dry_run": mode.dry_run,
            "approved_only": approved_only,
            "item_approved_only": item_approved_only,
            "owner_only": owner_only == "true",
            "source": source,
        },
    )
    try:
        job = await create_job(
            db,
            project_id=run.project_id,
            run_id=run_id,
            kind=JOB_KIND_WIKIDATA_UPLOAD,
            params=params,
            created_by=auth.user.id,
        )
    except ActiveJobError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "a Wikidata upload job is already running",
                "job_id": str(exc.job_id),
            },
        ) from exc
    response.status_code = status.HTTP_201_CREATED
    return serialise_job(job)


class WikidataItemPushResponse(BaseModel):
    local_id: str
    label: str
    entity_type: str
    qid: str | None
    status: str
    message: str


@router.get("/{run_id}/wikidata-studio/items/ai-verify/cached-verdicts")
async def get_cached_wikidata_item_verdicts(
    run_id: uuid.UUID,
    tier_model: str | None = Query(default=None),
    approved_only: bool = Query(default=True),
    source: str = Query(default="canonical", pattern="^(legacy|canonical)$"),
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> dict[str, dict[str, Any]]:
    await _lookup_run_with_access(db, run_id, auth, write=False)
    from app.pipeline.judge_models import default_tier1_model  # noqa: PLC0415

    judge_model = tier_model or default_tier1_model()
    try:
        items = await fetch_merged_wikidata_items(
            db, run_id, approved_only=approved_only, source=source,
        )
    except StudioBuildMissingError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    attach_wikidata_marc_context(items, await _load_marc_records_for_run(db, run_id))
    out: dict[str, dict[str, Any]] = {}
    for item in items:
        local_id = str(item.get("local_id") or "")
        fresh = sanitise_stale_wikidata_verdict(
            item,
            item.get("ai_verdict") if isinstance(item.get("ai_verdict"), dict) else None,
            judge_model=judge_model,
            marc_context=item.get("_marc_context") if isinstance(item.get("_marc_context"), dict) else None,
        )
        if fresh:
            out[local_id] = fresh
            continue
        hit = await read_from_inference_cache(
            db,
            kind="ai_verdict",
            query_summary=wikidata_verdict_query_summary(item, judge_model),
        )
        if hit is None:
            continue
        verdict = hit.get("verdict") or {} if isinstance(hit, dict) else {}
        from app.pipeline.ai_verdict_cache_common import normalise_public_verdict  # noqa: PLC0415
        verdict = normalise_public_verdict(verdict)
        out[local_id] = {
            "overall": verdict.get("overall") or "abstain",
            "reasoning": verdict.get("reasoning"),
            "model": hit.get("judge_id") if isinstance(hit, dict) else None,
            "evaluator": (hit.get("evaluator") if isinstance(hit, dict) else None) or "wikidata_item",
        }
    return out


@router.get("/{run_id}/wikidata-studio/items/validation-errors")
async def list_validation_errors(
    run_id: uuid.UUID,
    approved_only: bool = Query(default=True),
    source: str = Query(default="canonical", pattern="^(legacy|canonical)$"),
    on_wikidata_only: bool = Query(default=False),
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> list[dict[str, Any]]:
    await _lookup_run_with_access(db, run_id, auth, write=False)
    try:
        return await fetch_validation_error_items(
            db, run_id, approved_only=approved_only, source=source,
            on_wikidata_only=on_wikidata_only,
        )
    except StudioBuildMissingError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get("/{run_id}/wikidata-studio/items/page")
async def list_wikidata_items_page(
    run_id: uuid.UUID,
    cursor: str = Query(default="", description="Opaque keyset cursor"),
    limit: int = Query(default=25, ge=1, le=500),
    q: str = Query(default=""),
    entity_type: str = Query(default=""),
    sort: Literal["label", "local_id"] = Query(default="label"),
    dir: Literal["asc", "desc"] = Query(default="asc"),
    approved_only: bool = Query(default=True),
    source: str = Query(default="legacy", pattern="^(legacy|canonical)$"),
    include_total: bool = Query(default=True),
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Cursor-paginated review table, entirely in SQL over per-item rows.

    Keyset pagination on ``(sort_value, local_id)`` — no offsets, stable
    under concurrent edits, and the payload never scales with the corpus.
    Rows are written at build time and lazily backfilled from the cache
    blob for older runs.
    """
    from app.pipeline.wikidata_item_row_views import (
        ensure_rows_backfilled,
        page_wikidata_items,
    )

    await _lookup_run_with_access(db, run_id, auth)
    try:
        await ensure_rows_backfilled(db, run_id, approved_only=approved_only, source=source)
    except LookupError as exc:
        # No build exists. Say which prerequisite is actually missing: the
        # empty-state used to always blame the HMO read-back even when the
        # canonical persist had long completed (run 47e03437), sending the
        # curator to redo work that was done instead of to Rebuild.
        canonical_count = int(await db.scalar(
            select(func.count()).select_from(HmoCanonicalEntity).where(
                HmoCanonicalEntity.run_id == run_id,
            )
        ) or 0)
        if canonical_count:
            detail = (
                f"No Wikidata Studio build exists for run {run_id}. "
                f"The HMO canonical read-back is complete ({canonical_count:,} "
                f"records) — select Rebuild to build the Wikidata Studio items."
            )
        else:
            detail = (
                f"No Wikidata Studio build exists for run {run_id}. "
                f"No HMO canonical records yet — complete the HMO upload "
                f"read-back first."
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=detail,
        ) from exc
    page = await page_wikidata_items(
        db, run_id,
        cursor=cursor, limit=limit, q=q, entity_type=entity_type,
        sort=sort, dir=dir, approved_only=approved_only, source=source,
        include_total=include_total,
    )
    items = page.get("items") or []
    ids = [str(item.get("local_id") or "") for item in items]
    if ids:
        from app.models.wikidata_studio_item_row import WikidataStudioItemRow  # noqa: PLC0415

        rows = (await db.execute(
            select(
                WikidataStudioItemRow.local_id, WikidataStudioItemRow.payload, WikidataItemOverride,
            ).join(
                WikidataItemOverride,
                (WikidataItemOverride.run_id == WikidataStudioItemRow.run_id)
                & (WikidataItemOverride.local_id == WikidataStudioItemRow.local_id),
                isouter=True,
            ).where(
                WikidataStudioItemRow.run_id == run_id,
                WikidataStudioItemRow.approved_only.is_(approved_only),
                WikidataStudioItemRow.source == source,
                WikidataStudioItemRow.local_id.in_(ids),
            )
        )).all()
        sources = {
            str(local_id): _reference_source_with_override(payload, override)
            if isinstance(payload, dict) else payload
            for local_id, payload, override in rows
        }
        page["items"] = [
            _with_reference_provenance_finding(
                item, reference_source=sources.get(str(item.get("local_id") or ""))
                or {"statements": None},
            ) for item in items
        ]
    return page


@router.get("/{run_id}/wikidata-studio/items/export")
async def export_wikidata_items(
    run_id: uuid.UUID,
    format: Literal["json", "csv"] = Query(default="json"),
    approved_only: bool = Query(default=True),
    source: str = Query(default="canonical", pattern="^(legacy|canonical)$"),
    auth: AuthContext = Depends(current_auth),
) -> StreamingResponse:
    """Studio items export, streamed SQL-side (Rule W-247).

    Rows stream off ``wikidata_studio_item_rows`` in build order; each
    partition merges with overrides/verdicts + duplicate-probe and
    verify evidence exactly like the legacy in-memory export. The
    endpoint deliberately does NOT take a request-scoped session: a
    large download can hold one for minutes and exhaust the pool
    (2026-07-04 outage). Auth + build pre-check run in their own
    short-lived session window, before the stream starts.
    """
    from app.db import session_scope  # noqa: PLC0415
    from app.pipeline.wikidata_item_row_views import ensure_rows_backfilled

    async with session_scope() as db:
        await _lookup_run_with_access(db, run_id, auth)
        # A missing build must still answer 409 — impossible once the body
        # has started — so the rows are pre-checked (and lazily backfilled
        # from the cache blob) with this cheap indexed lookup first.
        try:
            await ensure_rows_backfilled(db, run_id, approved_only=approved_only, source=source)
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(exc),
            ) from exc

    async def _entity_rows() -> AsyncIterator[dict[str, Any]]:
        from app.pipeline.marc_verify_context import (  # noqa: PLC0415
            load_run_marc_records_scoped,
        )
        from app.pipeline.wikidata_duplicate_probe import (  # noqa: PLC0415
            adopt_identifier_matched_duplicates,
            attach_cached_duplicate_evidence,
            stamp_duplicate_check,
        )
        from app.pipeline.wikidata_item_row_views import (  # noqa: PLC0415
            iter_wikidata_row_payloads,
        )
        from app.pipeline.wikidata_item_views import (  # noqa: PLC0415
            _merge_one_wikidata_item,
            attach_local_reference_targets,
        )
        from app.pipeline.wikidata_qid_ledger import load_global_ledger  # noqa: PLC0415
        from app.pipeline.wikidata_verdict_cache import (  # noqa: PLC0415
            annotate_duplicate_rejudge,
        )
        from app.pipeline.wikidata_verify_evidence import (  # noqa: PLC0415
            attach_live_value_labels,
            enrich_items_with_verify_evidence,
        )
        from app.services.wikibase_audit import fetch_latest_wikibase_writes  # noqa: PLC0415

        # Build-stable context: ledger + upload writes + override rows are
        # small (curator-scoped) and shared by every partition.
        async with session_scope() as db:
            ledger = await load_global_ledger(db)
            latest_writes = await fetch_latest_wikibase_writes(
                db, run_id, channel=CHANNEL_WIKIDATA_UPLOAD, target_kind=TARGET_ITEM,
            )
            override_rows = (
                await db.execute(
                    select(WikidataItemOverride).where(WikidataItemOverride.run_id == run_id)
                )
            ).scalars().all()
            cache_summary = await db.scalar(select(WikidataStudioCache.summary).where(
                WikidataStudioCache.run_id == run_id,
                WikidataStudioCache.approved_only == approved_only,
                WikidataStudioCache.source == source,
            ))
        overrides_by_id = {r.local_id: r for r in override_rows}
        overrides_applied = isinstance(cache_summary, dict) and cache_summary.get("overrides_applied") is True

        async for partition in iter_wikidata_row_payloads(
            run_id, approved_only=approved_only, source=source,
        ):
            raw_by_id = {str(row.get("local_id") or ""): row for row in partition}
            # Build the evidence pack BEFORE the probe answer is stamped, then
            # let `stamp_duplicate_check` publish that answer into it. Doing it
            # the other way round is what left
            # `verify_evidence.wikidata_existing.duplicate_check` reading
            # `not_run` on all 343 items of export (23) (Rule W-159).
            merged: list[dict[str, Any]] = []
            for raw in partition:
                local_id = str(raw.get("local_id") or "")
                ov_row = overrides_by_id.get(local_id)
                merged.append(_merge_one_wikidata_item(
                    raw, ov_row=ov_row, ledger=ledger, latest_writes=latest_writes,
                    overrides_applied=overrides_applied,
                ))
            attach_local_reference_targets(merged)

            # Show the duplicate answer the probe already has. Cache-only —
            # an export must never turn into external I/O (Rule W-144).
            await attach_cached_duplicate_evidence(session_scope, merged)
            # An item whose own identifier is already on Wikidata is an UPDATE,
            # not a CREATE (Rule W-168). Adoption does not authorise the write —
            # the upload path still checks ownership.
            adopt_identifier_matched_duplicates(merged)

            # MARC context is scoped to the partition's records — the full
            # corpus pack is far too heavy to hold per export (Rule W-132).
            wanted: set[str] = set()
            for item in merged:
                records = item.get("record_ids") or item.get("records") or []
                wanted.update(str(r) for r in records if r)
            async with session_scope() as db:
                marc_records = await load_run_marc_records_scoped(db, run_id, wanted)
                await attach_live_value_labels(db, merged)
            enrich_items_with_verify_evidence(merged, marc_records)

            for item in merged:
                item["duplicate_check"] = stamp_duplicate_check(item)
                item.pop("_wikidata_existence", None)
                # A verdict judged before the probe answered is kept, and
                # flagged — the curator should re-run verify on it (W-157).
                annotated = annotate_duplicate_rejudge(item.get("ai_verdict"), item)
                if annotated is not None:
                    item["ai_verdict"] = annotated
                raw = raw_by_id.get(str(item.get("local_id") or ""), item)
                yield _with_reference_provenance_finding(
                    item, reference_source=_reference_source_with_override(
                        raw, overrides_by_id.get(str(item.get("local_id") or "")),
                    ),
                )

    filename = f"run-{run_id}-wikidata-studio-items.{format}"
    if format == "json":
        return StreamingResponse(
            json_array_stream(
                {
                    "run_id": str(run_id),
                    "approved_only": approved_only,
                    "source": source,
                },
                "items",
                _entity_rows(),
            ),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    async def _csv_stream():
        import csv  # noqa: PLC0415
        import io  # noqa: PLC0415

        buf = io.StringIO()
        fields = [
            "local_id", "entity_type", "existing_qid", "approved", "source_uri",
            "record_ids_json", "label_en", "label_he", "description_en", "description_he",
            "aliases_json", "statement_count", "statements_json", "validation_issues_json",
            "authority_evidence_json", "local_reference_targets_json", "source_review_choices_json",
            "has_blocking_validation", "marc_context_json", "upload_outcome", "upload_message",
            "upload_at", "ai_verdict_overall", "ai_verdict_name_ok", "ai_verdict_type_ok",
            "ai_verdict_role_ok", "ai_verdict_reasoning", "ai_verdict_model",
            "ai_verdict_judged_at", "ai_verdict_json",
        ]
        writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        yield buf.getvalue().encode("utf-8-sig")
        buf.seek(0)
        buf.truncate(0)

        def _json_cell(value: Any) -> str:
            if value in (None, "", {}, []):
                return ""
            return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

        async for it in _entity_rows():
            labels = it.get("labels") if isinstance(it.get("labels"), dict) else {}
            descriptions = it.get("descriptions") if isinstance(it.get("descriptions"), dict) else {}
            av = it.get("ai_verdict") if isinstance(it.get("ai_verdict"), dict) else {}
            marc_context = (it["_marc_context"] if isinstance(it.get("_marc_context"), dict)
                            else marc_context_for_wikidata_item(it, []))
            records = it.get("record_ids") or it.get("records") or []
            statements = it.get("statements") if isinstance(it.get("statements"), list) else []
            writer.writerow({
                "local_id": it.get("local_id"),
                "entity_type": it.get("entity_type"),
                "existing_qid": it.get("existing_qid"),
                "approved": it.get("approved"),
                "source_uri": it.get("source_uri"),
                "record_ids_json": _json_cell(records),
                "label_en": labels.get("en"),
                "label_he": labels.get("he"),
                "description_en": descriptions.get("en"),
                "description_he": descriptions.get("he"),
                "aliases_json": _json_cell(it.get("aliases")),
                "authority_evidence_json": _json_cell(it.get("authority_evidence")),
                "source_review_choices_json": _json_cell(it.get("source_review_choices")),
                "local_reference_targets_json": _json_cell(it.get("local_reference_targets")),
                "statement_count": len(statements),
                "statements_json": _json_cell(statements),
                "validation_issues_json": _json_cell(it.get("validation_issues")),
                "has_blocking_validation": it.get("has_blocking_validation"),
                "marc_context_json": _json_cell(marc_context),
                "upload_outcome": it.get("upload_outcome"),
                "upload_message": it.get("upload_message"),
                "upload_at": it.get("upload_at"),
                "ai_verdict_overall": av.get("overall"),
                "ai_verdict_name_ok": av.get("name_ok"),
                "ai_verdict_type_ok": av.get("type_ok"),
                "ai_verdict_role_ok": av.get("role_ok"),
                "ai_verdict_reasoning": av.get("reasoning"),
                "ai_verdict_model": av.get("model"),
                "ai_verdict_judged_at": it.get("ai_verdict_at") or av.get("judged_at"),
                "ai_verdict_json": _json_cell(av),
            })
            yield buf.getvalue().encode("utf-8-sig")
            buf.seek(0)
            buf.truncate(0)

    return StreamingResponse(
        _csv_stream(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=\"{filename}\""},
    )






@router.post("/{run_id}/wikidata-studio/items/import")
async def import_wikidata_items(
    run_id: uuid.UUID,
    file: UploadFile = File(...),
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    await _lookup_run_with_access(db, run_id, auth, write=True)
    try:
        known = {
            str(i.get("local_id") or "")
            for i in await fetch_merged_wikidata_items(db, run_id, source="canonical")
        }
    except StudioBuildMissingError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    raw = await file.read()
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="import file must be UTF-8 JSON") from exc

    rows = payload.get("items") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise HTTPException(status_code=400, detail="import JSON must contain an items array")

    imported = skipped = 0
    errors: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            skipped += 1
            continue
        local_id = str(row.get("local_id") or "")
        if not local_id or local_id not in known:
            skipped += 1
            errors.append(f"unknown local_id {local_id!r}")
            continue
        source_choices = None
        if row.get("source_review_choices") is not None:
            from app.pipeline.wikidata_source_choices import reprove_choices
            from app.routers.wikidata_source_review import _records

            try:
                source_choices = await reprove_choices(row["source_review_choices"], await _records(db, run_id, local_id))
            except (ValueError, HTTPException) as exc:
                errors.append(str(exc))
                skipped += 1
                continue
        await patch_item_override(
            run_id,
            local_id,
            ItemOverridePayload(
                labels=row.get("labels"),
                descriptions=row.get("descriptions"),
                aliases=row.get("aliases"),
                add_statements=row.get("add_statements"),
                remove_statements=row.get("remove_statements"),
                statement_edits=row.get("statement_edits"),
                approved=row.get("approved"),
            ),
            auth,
            db,
        )
        if source_choices is not None:
            from app.routers.wikidata_source_review import persist_source_choices

            run = await _lookup_run_with_access(db, run_id, auth, write=True)
            await persist_source_choices(db, run, local_id, auth, source_choices)
        imported += 1

    return {"imported": imported, "skipped": skipped, "errors": errors}


@router.post("/{run_id}/wikidata-studio/items/{local_id}/push", response_model=WikidataItemPushResponse)
async def push_wikidata_item(
    run_id: uuid.UUID,
    local_id: str,
    upload_target: str = Query(
        default="test",
        pattern="^(test|live)$",
        description="Single-item push target: test (default) or live.",
    ),
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> WikidataItemPushResponse:
    if upload_target == wikidata_upload.UPLOAD_TARGET_LIVE:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail=(
                "The legacy live push route is retired. Use a versioned "
                "Wikidata Publication Release instead."
            ),
        )
    run = await _lookup_run_with_access(db, run_id, auth, write=True)
    try:
        await fetch_merged_wikidata_items(db, run_id, source="canonical")
    except StudioBuildMissingError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    native = await _build_native_items(db, run_id, auth, approved_only=True)
    item = next(
        (it for it in native if wikidata_studio.local_id_for_item(it) == local_id),
        None,
    )
    if item is None:
        raise HTTPException(status_code=404, detail=f"unknown local_id {local_id!r}")

    token = await _unwrap_user_secret(
        db, auth, wikidata_upload.wikidata_secret_key_for_target(upload_target),
    )
    if not token:
        if upload_target == wikidata_upload.UPLOAD_TARGET_TEST:
            detail = (
                "Test push requires a Wikidata *test* bot password in Settings "
                "(test.wikidata.org)."
            )
        else:
            detail = "Live push requires a Wikidata (live) bot password in Settings."
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=detail,
        )

    await db.commit()

    outcome = await wikidata_upload.push_single_item(
        db, item,
        token=token,
        audit_ctx=WikibaseAuditContext(
            actor_user_id=auth.user.id,
            channel=CHANNEL_WIKIDATA_UPLOAD,
            project_id=run.project_id,
            run_id=run_id,
        ),
        run_id=run_id,
        upload_target=upload_target,
    )
    return WikidataItemPushResponse(
        local_id=outcome.local_id,
        label=outcome.label,
        entity_type=outcome.entity_type,
        qid=outcome.qid,
        status=outcome.status,
        message=outcome.message,
    )


class WikidataReconcileItemResponse(BaseModel):
    local_id: str
    label: str
    entity_type: str
    existing_qid: str | None
    method: str
    message: str
    status: str


@router.post("/{run_id}/wikidata-studio/items/{local_id}/reconcile", response_model=WikidataReconcileItemResponse)
async def reconcile_wikidata_item(
    run_id: uuid.UUID,
    local_id: str,
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> WikidataReconcileItemResponse:
    await _lookup_run_with_access(db, run_id, auth, write=True)
    native = await _build_native_items(db, run_id, auth, approved_only=True)
    item = next(
        (it for it in native if wikidata_studio.local_id_for_item(it) == local_id),
        None,
    )
    if item is None:
        raise HTTPException(status_code=404, detail=f"unknown local_id {local_id!r}")

    from converter.wikidata.reconciler import ReconciliationUnavailableError  # noqa: PLC0415

    await db.commit()
    try:
        outcome = await wikidata_upload.reconcile_single_item(db, item, record_ledger=True)
    except ReconciliationUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    status_label = "adopted" if outcome.existing_qid else "not_found"
    return WikidataReconcileItemResponse(
        local_id=outcome.local_id,
        label=outcome.label,
        entity_type=outcome.entity_type,
        existing_qid=outcome.existing_qid,
        method=outcome.method,
        message=outcome.message,
        status=status_label,
    )


# ── Per-item editing (curator overrides) ───────────────────────────────


class ItemOverridePayload(BaseModel):
    """Partial update — every field optional. The persisted row is
    merged with the existing override, so the UI can PATCH one tab
    at a time."""
    model_config = {"extra": "forbid"}

    labels:            dict[str, str | None] | None = None
    descriptions:      dict[str, str | None] | None = None
    aliases:           dict[str, list[str] | None] | None = None
    add_statements:    list[dict[str, Any]] | None = None
    remove_statements: list[int] | None = None
    statement_edits:   dict[str, dict[str, Any]] | None = None
    approved:          bool | None = None
    # Explicit accept to UPDATE a foreign Wikidata QID (must match reconcile).
    accept_foreign_modify: bool | None = None
    accepted_foreign_qid: str | None = None


class ItemOverrideResponse(BaseModel):
    run_id: uuid.UUID
    local_id: str
    labels: dict[str, Any]
    descriptions: dict[str, Any]
    aliases: dict[str, Any]
    add_statements: list[dict[str, Any]]
    remove_statements: list[int]
    statement_edits: dict[str, Any]
    person_identity_choice: dict[str, Any] | None = None
    source_review_choices: list[dict[str, Any]] | None = None
    approved: bool | None = None
    accept_foreign_modify: bool | None = None
    accepted_foreign_qid: str | None = None


@router.get("/{run_id}/wikidata-studio/items/{local_id:path}")
async def get_studio_item(
    run_id: uuid.UUID,
    local_id: str,
    source: str = Query(default="canonical", pattern="^(legacy|canonical)$"),
    approved_only: bool = Query(default=True),
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    await _lookup_run_with_access(db, run_id, auth, write=False)
    if source == "legacy" and get_settings().canonical_first_for_run(run_id):
        source = "canonical"
    try:
        item = await fetch_merged_wikidata_item(
            db,
            run_id,
            local_id,
            approved_only=approved_only,
            source=source,
        )
    except StudioBuildMissingError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"unknown local_id {local_id!r}",
        )
    return _with_reference_provenance_finding(item)


@router.patch(
    "/{run_id}/wikidata-studio/items/{local_id:path}",
    response_model=ItemOverrideResponse,
)
async def patch_item_override(
    run_id: uuid.UUID, local_id: str,
    payload: ItemOverridePayload,
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> ItemOverrideResponse:
    """Persist a curator override for one Studio item.

    All fields optional. Sending ``labels: {"he": null}`` clears the
    Hebrew label override (reverts to whatever the builder produced).
    Statement edits use ``{"<index>": {"value": "Q5"}}`` — index is
    relative to the builder output AFTER removals are applied.
    """
    if payload.accept_foreign_modify or payload.accepted_foreign_qid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "Foreign edits are disabled. Only the creator account can update an existing item."
            ),
        )
    run = await _lookup_run_with_access(db, run_id, auth, write=True)

    row = (
        await db.execute(
            select(WikidataItemOverride).where(
                WikidataItemOverride.run_id == run_id,
                WikidataItemOverride.local_id == local_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = WikidataItemOverride(
            run_id=run_id, local_id=local_id, updated_by=auth.user.id,
        )
        db.add(row)
        # Flush so the python-side UUID default is materialised before
        # we use ``row.id`` as the versioning entity id.
        await db.flush()

    if payload.labels is not None:
        # Merge non-null, drop keys set to null. Force a new dict so
        # SQLAlchemy notices the change.
        new = dict(row.labels or {})
        for k, v in payload.labels.items():
            if v is None: new.pop(k, None)
            else:         new[k] = v
        row.labels = new
    if payload.descriptions is not None:
        new = dict(row.descriptions or {})
        for k, v in payload.descriptions.items():
            if v is None: new.pop(k, None)
            else:         new[k] = v
        row.descriptions = new
    if payload.aliases is not None:
        new = dict(row.aliases or {})
        for lang, vals in payload.aliases.items():
            if vals is None: new.pop(lang, None)
            else:            new[lang] = list(vals)
        row.aliases = new
    if payload.add_statements is not None:
        row.add_statements = list(payload.add_statements)
    if payload.remove_statements is not None:
        row.remove_statements = list(payload.remove_statements)
    if payload.statement_edits is not None:
        new_edits = dict(row.statement_edits or {})
        for k, v in payload.statement_edits.items():
            if v is None: new_edits.pop(k, None)
            else:         new_edits[k] = v
        row.statement_edits = new_edits
    if payload.approved is not None:
        row.approved = payload.approved
    if payload.accept_foreign_modify is not None:
        row.accept_foreign_modify = payload.accept_foreign_modify
        if not payload.accept_foreign_modify:
            row.accepted_foreign_qid = None
    if payload.accepted_foreign_qid is not None:
        q = str(payload.accepted_foreign_qid).strip()
        row.accepted_foreign_qid = q or None
        if row.accepted_foreign_qid and row.accept_foreign_modify is None:
            row.accept_foreign_modify = True

    row.updated_by = auth.user.id

    # Versioning event — audit the override edit on the same transaction
    # as the row write. Failure must NEVER 500 the request.
    entity_id_str = str(row.id)
    try:
        has_history = (
            await db.execute(
                select(ProjectEvent.id)
                .where(
                    ProjectEvent.entity_type == ENTITY_TYPE_WIKIDATA_OVERRIDE,
                    ProjectEvent.entity_id == entity_id_str,
                )
                .limit(1)
            )
        ).scalar_one_or_none() is not None
        op_kind = OP_PATCH if has_history else OP_CREATE
        new_state = {
            "labels":            dict(row.labels or {}),
            "descriptions":      dict(row.descriptions or {}),
            "aliases":           dict(row.aliases or {}),
            "add_statements":    list(row.add_statements or []),
            "remove_statements": list(row.remove_statements or []),
            "statement_edits":   dict(row.statement_edits or {}),
            "approved":          row.approved,
            "accept_foreign_modify": row.accept_foreign_modify,
            "accepted_foreign_qid": row.accepted_foreign_qid,
            "person_identity_choice": row.person_identity_choice,
            "source_review_choices": row.source_review_choices,
        }
        await apply_event(
            db,
            project_id=run.project_id,
            entity_type=ENTITY_TYPE_WIKIDATA_OVERRIDE,
            entity_id=entity_id_str,
            op=op_kind,
            new_state=new_state,
            actor_id=auth.user.id,
            message=f"wikidata override edit ({local_id})",
        )
    except Exception as exc:  # noqa: BLE001 — versioning must never 500
        logger.warning(
            "apply_event failed for wikidata_override %s: %s", entity_id_str, exc,
        )

    await db.commit()
    return ItemOverrideResponse(
        run_id=run_id, local_id=local_id,
        labels=row.labels or {}, descriptions=row.descriptions or {},
        aliases=row.aliases or {}, add_statements=row.add_statements or [],
        remove_statements=row.remove_statements or [],
        statement_edits=row.statement_edits or {},
        approved=row.approved,
        person_identity_choice=row.person_identity_choice,
        source_review_choices=row.source_review_choices,
        accept_foreign_modify=row.accept_foreign_modify,
        accepted_foreign_qid=row.accepted_foreign_qid,
    )


class PersonIdentityChoicePayload(BaseModel):
    expected_source_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    expected_current_qid: str | None = Field(default=None, pattern=r"^Q[1-9][0-9]*$")
    target_qid: str = Field(pattern=r"^Q[1-9][0-9]*$")
    control_numbers: list[str] = Field(min_length=1, max_length=100)


@router.post("/{run_id}/wikidata-studio/items/{local_id:path}/identity-choice")
async def choose_person_identity(
    run_id: uuid.UUID, local_id: str, payload: PersonIdentityChoicePayload,
    auth: AuthContext = Depends(current_auth), db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Save a reviewed reference-only identity without a global ledger change."""
    from app.pipeline.marc_verify_context import load_run_marc_records_scoped  # noqa: PLC0415
    from app.pipeline.wikidata_person_identity_choice import (  # noqa: PLC0415
        PublicPersonTarget, authority_id, load_public_proofs, make_choice,
    )

    run = await _lookup_run_with_access(db, run_id, auth, write=True)
    cached_item = await _studio_item_from_cache(
        db, run_id, local_id, approved_only=True, source="canonical",
    )
    item = await fetch_merged_wikidata_item(
        db, run_id, local_id, approved_only=True, source="canonical",
    ) if cached_item is not None else None
    if item is not None:
        item = {**item, "projection_existing_qid": cached_item.get("existing_qid")}
    canonical = (await db.execute(select(HmoCanonicalEntity).where(
        HmoCanonicalEntity.run_id == run_id, HmoCanonicalEntity.local_id == local_id,
    ))).scalar_one_or_none()
    row = (await db.execute(select(WikidataItemOverride).where(
        WikidataItemOverride.run_id == run_id, WikidataItemOverride.local_id == local_id,
    ).with_for_update())).scalar_one_or_none()
    if item is None or canonical is None or row is None or row.approved is not True:
        raise HTTPException(status_code=409, detail="The current canonical person needs item approval.")
    if row.person_identity_choice:
        raise HTTPException(status_code=409, detail="This person already has a source identity choice. Rebuild and review it first.")
    try:
        source = normalize_live_entity(canonical.snapshot).to_dict()
        records = canonical_studio_context(marc_records=await load_run_marc_records_scoped(
            db, run_id, set(payload.control_numbers),
        )).marc_by_cn
        public = await load_public_proofs([PublicPersonTarget(payload.target_qid, authority_id(item))])
        choice = make_choice(
            item, source, records, public[payload.target_qid],
            control_numbers=payload.control_numbers, expected_qid=payload.expected_current_qid,
            expected_fingerprint=payload.expected_source_fingerprint, approved=row.approved,
        )
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # Re-read the canonical row after the network proof. Fail if a source upload changed it.
    current = (await db.execute(select(HmoCanonicalEntity.snapshot).where(
        HmoCanonicalEntity.run_id == run_id, HmoCanonicalEntity.local_id == local_id,
    ).with_for_update())).scalar_one()
    if normalize_live_entity(current).source_fingerprint != choice["source_fingerprint"]:
        raise HTTPException(status_code=409, detail="The canonical person changed during the public proof.")
    state = {key: value for key, value in override_row_to_dict(row).items()
             if key not in {"ai_verdict", "ai_verdict_at"}}
    state["person_identity_choice"] = choice
    has_history = (await db.execute(select(ProjectEvent.id).where(
        ProjectEvent.entity_type == ENTITY_TYPE_WIKIDATA_OVERRIDE,
        ProjectEvent.entity_id == str(row.id),
    ).limit(1))).scalar_one_or_none() is not None
    await apply_event(
        db, project_id=run.project_id, entity_type=ENTITY_TYPE_WIKIDATA_OVERRIDE,
        entity_id=str(row.id), op=OP_PATCH if has_history else OP_CREATE,
        new_state=state, actor_id=auth.user.id,
        message=f"choose source-scoped person identity ({local_id})",
    )
    row.person_identity_choice = choice
    row.updated_by = auth.user.id
    await db.commit()
    return {"local_id": local_id, "person_identity_choice": choice, "rebuild_required": True}


async def _studio_item_from_cache(
    db: AsyncSession,
    run_id: uuid.UUID,
    local_id: str,
    *,
    approved_only: bool,
    source: str = "canonical",
) -> dict[str, Any] | None:
    from app.models.wikidata_studio_item_row import WikidataStudioItemRow  # noqa: PLC0415
    from app.pipeline.wikidata_item_row_views import ensure_rows_backfilled  # noqa: PLC0415

    try:
        await ensure_rows_backfilled(db, run_id, approved_only=approved_only, source=source)
    except LookupError:
        return None
    return (await db.execute(select(WikidataStudioItemRow.payload).where(
        WikidataStudioItemRow.run_id == run_id,
        WikidataStudioItemRow.approved_only == approved_only,
        WikidataStudioItemRow.source == source,
        WikidataStudioItemRow.local_id == local_id,
    ))).scalar_one_or_none()


@router.get(
    "/{run_id}/wikidata-studio/items/{local_id:path}/wikidata-compare",
)
async def compare_studio_item_with_wikidata(
    run_id: uuid.UUID,
    local_id: str,
    qid: str | None = Query(
        default=None,
        description="Wikidata QID to compare against. Defaults to the item's "
                    "existing_qid or a reconcile hit supplied separately.",
    ),
    approved_only: bool = Query(default=True),
    source: str = Query(default="canonical", pattern="^(legacy|canonical)$"),
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Side-by-side diff: live Wikidata entity vs the cached Studio item."""
    from app.pipeline.wikidata_entity_compare import (  # noqa: PLC0415
        build_compare,
        fetch_wikidata_entity,
    )

    await _lookup_run_with_access(db, run_id, auth, write=False)
    studio_item = await _studio_item_from_cache(
        db, run_id, local_id, approved_only=approved_only, source=source,
    )
    if studio_item is None:
        raise HTTPException(status_code=404, detail="Studio item not found in cache")

    target_qid = (qid or studio_item.get("existing_qid") or "").strip()
    if not target_qid:
        raise HTTPException(
            status_code=400,
            detail="No Wikidata QID — reconcile first or pass ?qid=Q…",
        )
    try:
        live = await fetch_wikidata_entity(target_qid)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    result = build_compare(studio_item, live, target_qid)
    return result.model_dump()


class WikidataCompareApplyRequest(BaseModel):
    policy: str = Field(default="custom", pattern=r"^(wikidata|studio|custom)$")
    choices: list[dict[str, Any]] = Field(default_factory=list)
    qid: str | None = None
    approved_only: bool = True
    source: str = "canonical"


@router.post(
    "/{run_id}/wikidata-studio/items/{local_id:path}/wikidata-compare/apply",
    response_model=ItemOverrideResponse,
)
async def apply_wikidata_compare(
    run_id: uuid.UUID,
    local_id: str,
    body: WikidataCompareApplyRequest,
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> ItemOverrideResponse:
    """Apply merge resolutions as curator overrides (labels / statements)."""
    from app.pipeline.wikidata_entity_compare import (  # noqa: PLC0415
        apply_compare_choices,
        build_compare,
        fetch_wikidata_entity,
    )

    await _lookup_run_with_access(db, run_id, auth, write=True)
    studio_item = await _studio_item_from_cache(
        db, run_id, local_id, approved_only=body.approved_only, source=body.source,
    )
    if studio_item is None:
        raise HTTPException(status_code=404, detail="Studio item not found in cache")

    target_qid = (body.qid or studio_item.get("existing_qid") or "").strip()
    if not target_qid:
        raise HTTPException(status_code=400, detail="No Wikidata QID to apply")

    live = await fetch_wikidata_entity(target_qid)
    compare = build_compare(studio_item, live, target_qid)
    fragment = apply_compare_choices(
        compare,
        policy=body.policy,
        choices=body.choices,
        studio_statements=list(studio_item.get("statements") or []),
    )

    row = (
        await db.execute(
            select(WikidataItemOverride).where(
                WikidataItemOverride.run_id == run_id,
                WikidataItemOverride.local_id == local_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = WikidataItemOverride(
            run_id=run_id, local_id=local_id, updated_by=auth.user.id,
        )
        db.add(row)
        await db.flush()

    if fragment.labels:
        new = dict(row.labels or {})
        for k, v in fragment.labels.items():
            if v is None:
                new.pop(k, None)
            else:
                new[k] = v
        row.labels = new
    if fragment.descriptions:
        new = dict(row.descriptions or {})
        for k, v in fragment.descriptions.items():
            if v is None:
                new.pop(k, None)
            else:
                new[k] = v
        row.descriptions = new
    if fragment.remove_statements:
        merged_rm = set(row.remove_statements or [])
        merged_rm.update(fragment.remove_statements)
        row.remove_statements = sorted(merged_rm)
    if fragment.add_statements:
        row.add_statements = list(row.add_statements or []) + list(fragment.add_statements)
    if fragment.statement_edits:
        new_edits = dict(row.statement_edits or {})
        new_edits.update(fragment.statement_edits)
        row.statement_edits = new_edits

    row.updated_by = auth.user.id
    await db.commit()
    await db.refresh(row)

    return ItemOverrideResponse(
        run_id=run_id,
        local_id=local_id,
        labels=row.labels or {},
        descriptions=row.descriptions or {},
        aliases=row.aliases or {},
        add_statements=row.add_statements or [],
        remove_statements=row.remove_statements or [],
        statement_edits=row.statement_edits or {},
        approved=row.approved,
    )


class WikidataAiFixApplyRequest(BaseModel):
    fixes: list[dict[str, Any]] = Field(default_factory=list)


@router.post(
    "/{run_id}/wikidata-studio/items/{local_id:path}/ai-fixes/apply",
    response_model=ItemOverrideResponse,
)
async def apply_wikidata_ai_fixes(
    run_id: uuid.UUID,
    local_id: str,
    body: WikidataAiFixApplyRequest,
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> ItemOverrideResponse:
    """Merge high-confidence AI autofixes into curator overrides."""
    from app.pipeline.wikidata_autofix_apply import merge_ai_fixes  # noqa: PLC0415

    run = await _lookup_run_with_access(db, run_id, auth, write=True)
    if not body.fixes:
        raise HTTPException(status_code=400, detail="no fixes to apply")

    row = (
        await db.execute(
            select(WikidataItemOverride).where(
                WikidataItemOverride.run_id == run_id,
                WikidataItemOverride.local_id == local_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = WikidataItemOverride(
            run_id=run_id, local_id=local_id, updated_by=auth.user.id,
        )
        db.add(row)
        await db.flush()

    fragment = merge_ai_fixes(
        body.fixes,
        labels=dict(row.labels or {}),
        descriptions=dict(row.descriptions or {}),
        add_statements=list(row.add_statements or []),
        remove_statements=list(row.remove_statements or []),
    )
    if fragment.get("labels") is not None:
        new = dict(row.labels or {})
        for k, v in fragment["labels"].items():
            if v is None:
                new.pop(k, None)
            else:
                new[k] = v
        row.labels = new
    if fragment.get("descriptions") is not None:
        new = dict(row.descriptions or {})
        for k, v in fragment["descriptions"].items():
            if v is None:
                new.pop(k, None)
            else:
                new[k] = v
        row.descriptions = new
    if fragment.get("add_statements"):
        row.add_statements = list(fragment["add_statements"])
    if fragment.get("remove_statements"):
        merged_rm = set(row.remove_statements or [])
        merged_rm.update(fragment["remove_statements"])
        row.remove_statements = sorted(merged_rm)

    row.updated_by = auth.user.id

    entity_id_str = str(row.id)
    try:
        has_history = (
            await db.execute(
                select(ProjectEvent.id)
                .where(
                    ProjectEvent.entity_type == ENTITY_TYPE_WIKIDATA_OVERRIDE,
                    ProjectEvent.entity_id == entity_id_str,
                )
                .limit(1)
            )
        ).scalar_one_or_none() is not None
        op_kind = OP_PATCH if has_history else OP_CREATE
        new_state = {
            "labels": dict(row.labels or {}),
            "descriptions": dict(row.descriptions or {}),
            "aliases": dict(row.aliases or {}),
            "add_statements": list(row.add_statements or []),
            "remove_statements": list(row.remove_statements or []),
            "statement_edits": dict(row.statement_edits or {}),
            "approved": row.approved,
        }
        await apply_event(
            db,
            project_id=run.project_id,
            entity_type=ENTITY_TYPE_WIKIDATA_OVERRIDE,
            entity_id=entity_id_str,
            op=op_kind,
            new_state=new_state,
            actor_id=auth.user.id,
            message=f"wikidata AI autofix ({local_id})",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "apply_event failed for wikidata AI autofix %s: %s", entity_id_str, exc,
        )

    await db.commit()
    return ItemOverrideResponse(
        run_id=run_id,
        local_id=local_id,
        labels=row.labels or {},
        descriptions=row.descriptions or {},
        aliases=row.aliases or {},
        add_statements=row.add_statements or [],
        remove_statements=row.remove_statements or [],
        statement_edits=row.statement_edits or {},
        approved=row.approved,
    )


@router.delete(
    "/{run_id}/wikidata-studio/items/{local_id:path}/overrides",
    status_code=204,
)
async def clear_item_override(
    run_id: uuid.UUID, local_id: str,
    auth: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> None:
    """Drop every curator edit for this item — next rebuild returns to
    what the builder + matchers produced."""
    run = await _lookup_run_with_access(db, run_id, auth, write=True)

    # Fetch the row first so we can record the tombstone against its
    # stable UUID — the bulk DELETE below loses the id otherwise.
    row = (
        await db.execute(
            select(WikidataItemOverride).where(
                WikidataItemOverride.run_id == run_id,
                WikidataItemOverride.local_id == local_id,
            )
        )
    ).scalar_one_or_none()

    if row is not None:
        entity_id_str = str(row.id)
        try:
            has_history = (
                await db.execute(
                    select(ProjectEvent.id)
                    .where(
                        ProjectEvent.entity_type == ENTITY_TYPE_WIKIDATA_OVERRIDE,
                        ProjectEvent.entity_id == entity_id_str,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none() is not None
            op_kind = OP_PATCH if has_history else OP_CREATE
            await apply_event(
                db,
                project_id=run.project_id,
                entity_type=ENTITY_TYPE_WIKIDATA_OVERRIDE,
                entity_id=entity_id_str,
                op=op_kind,
                new_state={"_deleted": True},
                actor_id=auth.user.id,
                message=f"wikidata override cleared ({local_id})",
            )
        except Exception as exc:  # noqa: BLE001 — versioning must never 500
            logger.warning(
                "apply_event failed for wikidata_override tombstone %s: %s",
                entity_id_str, exc,
            )

    await db.execute(
        WikidataItemOverride.__table__.delete().where(
            (WikidataItemOverride.run_id == run_id)
            & (WikidataItemOverride.local_id == local_id)
        )
    )
    await db.commit()


# ── helpers ─────────────────────────────────────────────────────────────


def _slice_items(
    all_items: list[dict[str, Any]],
    *,
    entity_type: str | None,
    q: str | None,
    upload_outcome: str | None = None,
    sort: str,
    sort_dir: str,
    page: int,
    page_size: int,
) -> tuple[list[dict[str, Any]], int, list[PropertyInfo], dict[str, str], int]:
    """Filter, sort, and paginate a flat list of serialised StudioItem dicts.

    Returns ``(page_items, total_matching, properties, property_labels, approved_item_count)``
    where:
    - ``page_items``          — the slice for the requested page
    - ``total_matching``      — count AFTER filter, BEFORE pagination
    - ``properties``          — distinct P-ids in the *full* build (unfiltered)
    - ``property_labels``     — P/Q id → label map for the *full* build
    - ``approved_item_count`` — items with approved==True in the *full* build

    Slicing never re-builds — it operates purely on the in-memory dicts
    returned from cache or from a fresh build. The cache invariant
    (Rule W-26) is untouched.
    """
    from converter.wikidata.property_labels import PROPERTY_LABELS  # noqa: PLC0415

    # ── precomputed aggregates (full unfiltered build) ──────────────────
    approved_item_count = sum(1 for it in all_items if it.get("approved") is True)

    prop_seen: dict[str, str] = {}   # p_id → label
    for it in all_items:
        for stmt in it.get("statements") or []:
            p = stmt.get("property") or stmt.get("property_id")
            if p and p not in prop_seen:
                plabel = (
                    stmt.get("property_label")
                    or PROPERTY_LABELS.get(p, "")
                )
                prop_seen[p] = plabel

    properties: list[PropertyInfo] = sorted(
        [PropertyInfo(id=pid, label=lbl) for pid, lbl in prop_seen.items()],
        key=lambda x: (x.label or x.id).lower(),
    )

    # Build property_labels: covers all P-ids + all Q-ids appearing as
    # statement values so the frontend label store can be seeded in one shot.
    property_labels: dict[str, str] = {}
    for it in all_items:
        for stmt in it.get("statements") or []:
            p = stmt.get("property") or stmt.get("property_id")
            if p:
                lbl = stmt.get("property_label") or PROPERTY_LABELS.get(p)
                if lbl:
                    property_labels[p] = lbl
            vid = stmt.get("value_id")
            val = stmt.get("value")
            qid = (
                vid if isinstance(vid, str) and vid.startswith("Q")
                else (val if isinstance(val, str) and val.startswith("Q") and val[1:].isdigit() else None)
            )
            if qid:
                from converter.wikidata.property_labels import qid_label  # noqa: PLC0415
                vlbl = stmt.get("value_label") or ""
                if not vlbl:
                    gloss = qid_label(qid)
                    if gloss and gloss != qid:
                        vlbl = gloss
                if vlbl:
                    property_labels[qid] = vlbl

    # ── filter ──────────────────────────────────────────────────────────
    filtered = all_items
    if entity_type and entity_type != "all":
        filtered = [it for it in filtered if it.get("entity_type") == entity_type]
    if upload_outcome:
        filtered = [
            it for it in filtered
            if (it.get("upload_outcome") or "") == upload_outcome
        ]
    if q:
        q_lower = q.strip().lower()
        def _matches(it: dict[str, Any]) -> bool:
            parts: list[str] = [
                *it.get("labels", {}).values(),
                *it.get("descriptions", {}).values(),
                it.get("existing_qid") or "",
                it.get("entity_type") or "",
            ]
            for alias_list in (it.get("aliases") or {}).values():
                if isinstance(alias_list, list):
                    parts.extend(alias_list)
                elif isinstance(alias_list, str):
                    parts.append(alias_list)
            return q_lower in " ".join(parts).lower()
        filtered = [it for it in filtered if _matches(it)]

    # ── sort ─────────────────────────────────────────────────────────────
    reverse = sort_dir == "desc"

    def _label(it: dict[str, Any]) -> str:
        lbs = it.get("labels") or {}
        return (lbs.get("en") or lbs.get("he") or next(iter(lbs.values()), "")).lower()

    if sort == "statements":
        filtered.sort(key=lambda it: len(it.get("statements") or []), reverse=reverse)
    elif sort == "entity_type":
        filtered.sort(key=lambda it: it.get("entity_type") or "", reverse=reverse)
    elif sort == "wikidata":
        # items with a QID first (ascending), or last (descending)
        filtered.sort(
            key=lambda it: (0 if it.get("existing_qid") else 1),
            reverse=reverse,
        )
    else:  # "label" default
        try:
            filtered.sort(key=_label, reverse=reverse)
        except Exception:
            filtered.sort(key=_label, reverse=reverse)

    total = len(filtered)

    # ── paginate ─────────────────────────────────────────────────────────
    start = (page - 1) * page_size
    page_items = filtered[start: start + page_size]

    return page_items, total, properties, property_labels, approved_item_count


async def _build_native_items(
    db: AsyncSession, run_id: uuid.UUID, auth: AuthContext,
    *, approved_only: bool, source: str = "canonical", adopt_probe: bool = True,
    freshness_timeout_seconds: float | None = None,
) -> list[Any]:
    """Return native WikidataItem objects for upload — same set as the Studio table.

    Prefer the curator-visible Studio cache (Rule W-181). Rebuilding from HMO
    alone dropped MARC-merged works/persons and left them as Last-upload
    ``never`` while manuscripts/persons from HMO were attempted (export-40).
    """
    await _lookup_run_with_access(db, run_id, auth)
    if source not in ("legacy", "canonical"):
        raise HTTPException(status_code=409, detail="Select a valid Studio source and rebuild it first.")

    override_rows = (
        await db.execute(
            select(WikidataItemOverride).where(WikidataItemOverride.run_id == run_id)
        )
    ).scalars().all()
    overrides_by_id = {row.local_id: row for row in override_rows}

    cached = await _get_studio_cache_row(db, run_id, approved_only, source)
    if cached is None or not await _studio_cache_is_current(
        db, run_id, source=source, approved_only=approved_only,
        fingerprint=cached.input_fingerprint, summary=cached.summary,
        timeout_seconds=freshness_timeout_seconds,
    ):
        raise HTTPException(status_code=409, detail="Rebuild the Studio source from source data with skip cache before upload.")

    if cached is not None and (cached.result_items or []):
        scoped = filter_public_wikidata_items(
            cached.result_items or [],
            source=source,
        )
        native: list[Any] = []
        for raw in scoped:
            if source == "canonical" and any(
                issue.get("code") in CURRENT_942_VALIDATION_CODES
                for issue in raw.get("validation_issues") or []
            ):
                raise HTTPException(
                    status_code=409,
                    detail=f"Review the current MARC 942 before publication: {raw['local_id']}.",
                )
            override = overrides_by_id.get(str(raw.get("local_id") or ""))
            override_data = override_row_to_dict(override) if override is not None else None
            if override_data is not None:
                override_data = {key: value for key, value in override_data.items()
                                 if key in {"accepted_foreign_qid", "ai_verdict", "ai_verdict_at"}}
            if override_data is not None and not adopt_probe:
                override_data.pop("accepted_foreign_qid", None)
            item_dict = (
                apply_wikidata_item_override(raw, override_data)
                if override_data is not None
                else raw
            )
            native.append(studio_dict_to_native_item(
                item_dict, strict_p3959_rank=not adopt_probe, strict_quantity_unit=not adopt_probe,
            ))
        _require_upload_reference_blocks(native)
        _require_upload_local_targets(native)
        await _apply_cached_qid_adoption_to_native(
            db, run_id, approved_only=approved_only, source=source, native=native,
            adopt_probe=adopt_probe,
        )
        if not adopt_probe:
            return native
        from app.pipeline.wikidata_canonical_enrichment import (  # noqa: PLC0415
            prepare_wikidata_upload_native_items,
        )

        prepared = prepare_wikidata_upload_native_items(native)
        _require_upload_reference_blocks(prepared)
        _require_upload_local_targets(prepared)
        return prepared

    return []


def _require_upload_reference_blocks(native: list[Any]) -> None:
    try:
        wikidata_studio.validate_upload_reference_blocks(native)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Reference provenance is invalid or ambiguous: {exc}",
        ) from exc


def _require_upload_local_targets(native: list[Any]) -> None:
    from app.pipeline.wikidata_local_refs import ensure_sourced_authors_resolvable  # noqa: PLC0415

    try:
        ensure_sourced_authors_resolvable(native)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def studio_dict_to_native_item(
    raw: dict[str, Any], *, strict_p3959_rank: bool = False, strict_quantity_unit: bool = False,
) -> Any:
    """Rebuild a ``WikidataItem`` from a Studio-cache / list-API dict."""
    from converter.wikidata.item_models import (  # noqa: PLC0415
        WikidataItem,
        WikidataStatement,
    )
    from converter.wikidata.property_mapping import PRECISION_YEAR  # noqa: PLC0415
    from converter.wikidata.quickstatements import statement_reference_kwargs  # noqa: PLC0415

    stmts: list[WikidataStatement] = []
    raw_statements = raw.get("statements", [])
    if not isinstance(raw_statements, list):
        raise ValueError("statements must be a list of objects")
    for s in raw_statements:
        if not isinstance(s, dict):
            raise ValueError("statements must be a list of objects")
        pid = str(s.get("property_id") or s.get("property") or "").strip()
        if not pid:
            raise ValueError("A Wikidata statement requires a property ID")
        vtype = str(s.get("value_type") or "string")
        precision = s.get("precision")
        try:
            precision_i = int(precision) if precision is not None else PRECISION_YEAR
        except (TypeError, ValueError):
            precision_i = PRECISION_YEAR
        stmts.append(
            WikidataStatement(
                property_id=pid,
                value=s.get("value"),
                value_type=vtype,
                qualifiers=list(s.get("qualifiers") or []),
                **statement_reference_kwargs(s, WikidataStatement),
                precision=precision_i,
                language=str(s.get("language") or "he"),
                unit=("__INVALID_QUANTITY_UNIT__" if strict_quantity_unit
                      and s.get("unit") is not None and not isinstance(s.get("unit"), str)
                      else str(s.get("unit") or "")),
                rank=("" if strict_p3959_rank and pid == "P3959"
                      and s.get("rank") not in ("normal", "preferred")
                      else str(s.get("rank") or "normal")),
            )
        )

    qid = raw.get("existing_qid")
    qid_s = str(qid).strip() if qid else None
    if qid_s and not qid_s.startswith("Q"):
        qid_s = None

    aliases_raw = raw.get("aliases") or {}
    aliases: dict[str, list[str]] = {}
    if isinstance(aliases_raw, dict):
        for lang, vals in aliases_raw.items():
            if isinstance(vals, list):
                aliases[str(lang)] = [str(v) for v in vals if str(v).strip()]
            elif vals:
                aliases[str(lang)] = [str(vals)]

    return WikidataItem(
        labels={str(k): str(v) for k, v in (raw.get("labels") or {}).items()},
        descriptions={
            str(k): str(v) for k, v in (raw.get("descriptions") or {}).items()
        },
        aliases=aliases,
        statements=stmts,
        existing_qid=qid_s,
        entity_type=str(raw.get("entity_type") or ""),
        semantic_type=str(raw.get("semantic_type") or ""),
        local_id=str(raw.get("local_id") or ""),
        records=[str(r) for r in (raw.get("records") or raw.get("record_ids") or [])],
        authority_evidence=list(raw.get("authority_evidence") or []),
        work_candidate_evidence=list(raw.get("work_candidate_evidence") or []),
        heading_mismatch=raw.get("heading_mismatch"),
    )



async def _load_marc_records_for_run(db: AsyncSession, run_id: uuid.UUID) -> list[dict[str, Any]]:
    from app.pipeline.marc_verify_context import load_run_marc_records  # noqa: PLC0415

    return await load_run_marc_records(db, run_id)


# The steps between "start verify" and the judge's first verdict. Published as
# 1-based steps with nested counts (Rules W-112 / W-113) because a single static
# "Loading Studio scope…" made two minutes of honest work indistinguishable from
# a hang — which is exactly how the 429 stall was first reported.
VERIFY_SCOPE_PHASES: tuple[str, ...] = (
    "assembling Studio scope",
    "loading MARC records",
    "checking Wikidata for duplicates",
    "building verification evidence",
    "checking verdict cache",
)
VERIFY_SCOPE_GUIDE: dict[str, tuple[str, str]] = {
    "assembling Studio scope": (
        "items",
        "Read the saved Studio items for this verify",
    ),
    "loading MARC records": (
        "records",
        "Load the MARC records for those items",
    ),
    "checking Wikidata for duplicates": (
        "lookups",
        "Ask Wikidata whether each item already exists",
    ),
    "building verification evidence": (
        "items",
        "Attach the MARC evidence to each item",
    ),
    "checking verdict cache": (
        "items",
        "Reuse a saved verdict when the item is unchanged",
    ),
}


async def _fetch_wikidata_verify_items(
    db: AsyncSession,
    run_id: uuid.UUID,
    auth: AuthContext,
    *,
    item_ids: list[str] | None,
    approved_only: bool,
    source: str = "canonical",
    phase_cb: Any = None,
    progress_cb: Any = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load Studio items for verify — prefer the curator-visible cache.

    Never SPARQL-reconcile ~N items on the verify path: a cache miss that
    rebuilt with ``reconcile=True`` hammered WDQS (429 / timeouts) and left
    the job looking stuck on QUEUED/running with no progress (Rule W-116).
    """
    if source not in ("legacy", "canonical"):
        source = "canonical"
    from app.pipeline.marc_verify_context import (  # noqa: PLC0415
        canonical_control_number,
        load_run_control_numbers,
        load_run_marc_records_scoped,
    )

    def phase(label: str) -> None:
        if phase_cb is not None:
            phase_cb(label)

    phase(VERIFY_SCOPE_PHASES[0])
    run_record_ids = await load_run_control_numbers(db, run_id)
    cached = await _get_studio_cache_row(db, run_id, approved_only, source)
    if cached is None or not (cached.result_items or []):
        # Fall back to the other approved_only cache for the same source when
        # the exact mode is empty — verify must still see the table the curator
        # already loaded (canonical pages often use approved_only=true).
        alt = await _get_studio_cache_row(db, run_id, not approved_only, source)
        if alt is not None and (alt.result_items or []):
            cached = alt
        else:
            cached = await execute_studio_build(
                db,
                run_id=run_id,
                approved_only=approved_only,
                force_rebuild=False,
                run_user_id=auth.user.id,
                source=source,
                reconcile=False,
            )
    scoped_items = filter_public_wikidata_items(
        cached.result_items or [],
        source=source,
    )

    override_rows = (
        await db.execute(
            select(WikidataItemOverride).where(
                WikidataItemOverride.run_id == run_id,
            )
        )
    ).scalars().all()
    overrides_by_id = {row.local_id: row for row in override_rows}

    wanted = {str(i).strip() for i in (item_ids or []) if str(i).strip()}
    catalog: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    wanted_cns: set[str] = set()
    scope_total = max(len(scoped_items), 1)
    if progress_cb is not None:
        progress_cb(0, scope_total)
    for index, raw in enumerate(scoped_items, start=1):
        override = overrides_by_id.get(str(raw.get("local_id") or ""))
        item = (
            apply_wikidata_item_override(raw, override_row_to_dict(override))
            if override is not None
            else raw
        )
        local_id = str(item.get("local_id") or "")
        item["_local_id"] = local_id
        record_ids = [
            cn
            for cn in (
                canonical_control_number(value)
                for value in verify_record_ids(item, cap=1)
            )
            if cn and cn in run_record_ids
        ]
        item["record_ids"] = record_ids
        catalog.append(item)
        if wanted and local_id not in wanted:
            if index == scope_total or index % 25 == 0:
                if progress_cb is not None:
                    progress_cb(index, scope_total)
                await asyncio.sleep(0)
            continue
        wanted_cns.update(record_ids)
        items.append(item)
        if progress_cb is not None and (
            index == 1 or index == scope_total or index % 25 == 0
        ):
            progress_cb(index, scope_total)
        if index % 25 == 0:
            await asyncio.sleep(0)
    # Subset verify still needs work/person targets for P1574/P3342 evidence
    # (Rule W-170) — look them up in the full Studio catalog, do not judge them.
    attach_local_reference_targets(items, catalog=catalog)
    phase(VERIFY_SCOPE_PHASES[1])
    marc_records = await load_run_marc_records_scoped(
        db, run_id, wanted_cns, on_progress=progress_cb,
    )
    from app.db import session_scope  # noqa: PLC0415
    from app.pipeline.wikidata_duplicate_probe import (  # noqa: PLC0415
        adopt_identifier_matched_duplicates,
        attach_duplicate_evidence,
    )
    from app.pipeline.wikidata_verify_evidence import (  # noqa: PLC0415
        attach_live_value_labels,
        enrich_items_with_verify_evidence,
    )

    # Every DB read for the scope is done. End the transaction BEFORE the
    # external I/O below: Postgres closes a connection that sits idle in a
    # transaction past `idle_in_transaction_session_timeout` (2 min, see
    # app/db.py), and the duplicate probe plus LLM extraction together take
    # minutes. Leaving it open killed the connection and the next statement
    # raised `InterfaceError: connection is closed` (Rule W-40).
    await db.rollback()

    # Ask Wikidata whether each CREATE candidate already exists, before the judge
    # sees it (Rule W-139). Action API only — never WDQS on this path (W-116).
    phase(VERIFY_SCOPE_PHASES[2])
    await attach_duplicate_evidence(session_scope, items, on_progress=progress_cb)
    # Judge it as what it is: an item whose identifier already exists on Wikidata
    # is an UPDATE, so the duplicate axis is settled and the judge assesses the
    # claims instead of failing the item on a risk we have just resolved
    # (Rule W-168).
    adopt_identifier_matched_duplicates(items)
    # Newly adopted items (identifier or exact-label match) must show the
    # live labels to the judge — without them an UPDATE whose labels match
    # the live item still read as "label needs attention" (2026-10-06).
    newly_adopted = [
        item for item in items
        if str(item.get("existing_qid") or "").strip()
        and isinstance(item.get("_wikidata_existence"), dict)
        and ((item["_wikidata_existence"].get("adoption") or {}).get("adopted") is True)
    ]
    if newly_adopted:
        from app.pipeline.wikidata_live_enrich import (  # noqa: PLC0415
            enrich_items_with_wikidata_live,
        )
        enriched_live = await enrich_items_with_wikidata_live(newly_adopted)
        by_id = {
            str(i.get("_local_id") or i.get("local_id") or ""): i
            for i in enriched_live
        }
        items = [
            by_id.get(
                str(i.get("_local_id") or i.get("local_id") or ""), i,
            )
            for i in items
        ]
    # LLM provenance proposals (Rule W-140) are attached during the BUILD, not
    # here: one model call per manuscript kept "Loading Studio scope…" spinning
    # for minutes. Verify reads whatever the build already stamped, and
    # `llm_proposals` simply reports `not_run` when the build had none.
    phase(VERIFY_SCOPE_PHASES[3])
    # Gloss the QIDs no static table covers, before the pack is built — a KIMA
    # place or a matched person otherwise reaches the judge as a bare Q-number
    # while the frontend lazy-fetches a label for the same value (Rule W-80).
    # Cached three tiers deep and never raises, so this cannot slow or break the
    # scope; the DB transaction is already closed above (Rule W-40).
    await attach_live_value_labels(session_scope, items)
    enrich_items_with_verify_evidence(items, marc_records, on_progress=progress_cb)
    return items, marc_records

_WIKIDATA_VERIFY_CHANNEL = "wikidata-verify-sessions"


async def _wikidata_verify_event_stream(
    *,
    run_id: str,
    session_id: str,
    action: agent_actions.AgentAction,
    items: list[dict[str, Any]],
    uncached_items: list[dict[str, Any]],
    pre_cached: list[tuple[dict[str, Any], dict[str, Any]]],
    marc_records: list[dict[str, Any]],
    api_key: str,
    override_cache: bool,
    tier_model: str | None,
    escalate: bool = False,
    escalate_on: str | None = None,
    parallel: int | None = None,
):
    state_dir = resolve_verify_state_dir(_WIKIDATA_VERIFY_CHANNEL, run_id)
    session_dir = resolve_verify_session_dir(_WIKIDATA_VERIFY_CHANNEL, run_id, session_id)
    pipeline_output = session_dir / "pipeline-output"
    session_dir.mkdir(parents=True, exist_ok=True)
    eval_agent_error: str | None = None
    streamed_fresh_verdict_keys: set[str] = set()
    runner_error: str | None = None
    runner_exit_code: int | None = None
    saw_runner_exit = False
    # Built early so each TRACE verdict can write-through to overrides +
    # inference cache before a dyno crash (Rule W-130).
    items_by_id = {
        str(i.get("_local_id") or i.get("local_id") or ""): i
        for i in items
    }
    persist_batch = None
    if uncached_items and not eval_agent_error:
        from app.pipeline.wikidata_item_verify import WikidataVerdictPersistBatch  # noqa: PLC0415

        persist_batch = WikidataVerdictPersistBatch(
            run_id=UUID(run_id),
            items_by_id=items_by_id,
            judge_model=tier_model or default_tier1_model(),
            marc_records=marc_records,
        )

    if uncached_items:
        try:
            locate_eval_agent()
        except (FileNotFoundError, OSError, PermissionError) as exc:
            eval_agent_error = str(exc)
    start_ev = AgentEvent(
        type="session.start",
        payload={
            "session_id": session_id,
            "run_id": run_id,
            "action_id": action.id,
            "scope_size": len(items),
            "scope_item_ids": sorted(str(i.get("_local_id") or "") for i in items),
            "goal": agent_actions.render_goal(action, n_candidates=len(items)),
            "cache_hits": len(pre_cached),
        },
    )
    persist_session_event(session_dir, start_ev)
    yield start_ev

    for item, cached_payload in pre_cached:
        ev = AgentEvent(
            type="agent.verdict",
            payload=_cached_wikidata_verdict_event(item, cached_payload),
        )
        persist_session_event(session_dir, ev)
        yield ev

    try:
        if eval_agent_error:
            warn_ev = AgentEvent(
                type="runner.warning",
                payload={
                    "message": (
                        f"{len(uncached_items)} Wikidata Studio items cannot be verified here "
                        "because the eval-agent is not available on this server."
                    ),
                    "uncached_count": len(uncached_items),
                    "eval_agent_error": eval_agent_error,
                },
            )
            persist_session_event(session_dir, warn_ev)
            yield warn_ev
        else:
            assert pipeline_output is not None and state_dir is not None
            _write_wikidata_verify_fixture(
                dest_dir=pipeline_output,
                marc_records=marc_records,
                items=uncached_items,
            )
            from app.pipeline.wikidata_verify_fixture import (  # noqa: PLC0415
                release_wikidata_verify_heap,
            )

            release_wikidata_verify_heap(
                items=items,
                items_by_id=items_by_id,
                marc_records=marc_records,
            )
            async for ev in spawn_eval_agent_run(
                pipeline_output=pipeline_output,
                evaluators=action.evaluators,
                api_key=api_key,
                state_dir=state_dir,
                tier_model=tier_model,
                override_cache=override_cache,
                rpm=action.rate_limit_rpm,
                escalate_policy=bool(escalate),
                escalate_on=str(escalate_on or ""),
                parallel=int(parallel or 0) or None,
            ):
                from app.pipeline.agent_runner import emit_session_event  # noqa: PLC0415

                await emit_session_event(session_dir, ev)
                yield ev
                if ev.type == "agent.verdict":
                    payload = dict(ev.payload or {})
                    from app.pipeline.verify_outcome import (  # noqa: PLC0415
                        verdict_candidate_local_id,
                    )

                    local_id = verdict_candidate_local_id(payload)
                    if local_id:
                        streamed_fresh_verdict_keys.add(local_id)
                        if persist_batch is not None:
                            persist_batch.enqueue(payload)
                elif ev.type == "runner.error":
                    runner_error = str((ev.payload or {}).get("message") or "verify failed")
                elif ev.type == "runner.exit":
                    saw_runner_exit = True
                    raw_rc = (ev.payload or {}).get("return_code")
                    try:
                        runner_exit_code = int(raw_rc) if raw_rc is not None else None
                    except (TypeError, ValueError):
                        runner_exit_code = None
    finally:
        from app.pipeline.agent_runner import generator_is_closing

        closing = generator_is_closing()
        if persist_batch is not None:
            try:
                await persist_batch.finish()
            except Exception:  # noqa: BLE001
                logger.exception("final Wikidata verdict persist batch failed")

        from app.pipeline.verify_outcome import (  # noqa: PLC0415
            count_judge_failures,
            merge_fresh_verdicts,
            resolve_verify_session_outcome,
            synthesize_missing_runner_error,
            verdict_candidate_local_id,
        )

        on_disk_verdicts = read_run_verdicts(state_dir) if (uncached_items and not eval_agent_error) else []
        fresh_verdicts = merge_fresh_verdicts(
            streamed=[],
            on_disk=on_disk_verdicts,
        )
        runner_error = synthesize_missing_runner_error(
            fresh_verdict_count=len(fresh_verdicts),
            scope_size=len(items),
            cache_hits=len(pre_cached),
            saw_runner_exit=saw_runner_exit or bool(eval_agent_error) or not uncached_items,
            runner_error=runner_error,
        )
        verdicts_to_persist: list[dict[str, Any]] = [
            _cached_wikidata_verdict_event(item, cached_payload)
            for item, cached_payload in pre_cached
        ]
        for v in fresh_verdicts:
            cand = v.get("candidate") if isinstance(v.get("candidate"), dict) else None
            local_id = verdict_candidate_local_id(v)
            if isinstance(cand, dict):
                item = items_by_id.get(local_id)
                if item is not None and not cand.get("label"):
                    cand["label"] = _item_label(item)
            if local_id not in streamed_fresh_verdict_keys:
                ev = AgentEvent(type="agent.verdict", payload=v)
                persist_session_event(session_dir, ev)
                if not closing:
                    yield ev
            verdicts_to_persist.append(v)

        if verdicts_to_persist:
            try:
                from app.pipeline.wikidata_item_verify import (  # noqa: PLC0415
                    _persist_wikidata_verdicts_to_overrides,
                )

                await _persist_wikidata_verdicts_to_overrides(
                    run_id=UUID(run_id),
                    items_by_id=items_by_id,
                    verdicts=verdicts_to_persist,
                    judge_model=tier_model or default_tier1_model(),
                    marc_records=marc_records,
                )
            except Exception:  # noqa: BLE001
                logger.exception("failed to persist Wikidata item verdicts to overrides")

            try:
                await _write_wikidata_verdicts_to_cache(
                    items_by_id={
                        str(i.get("_local_id") or i.get("local_id") or ""): i
                        for i in uncached_items
                    },
                    verdicts=fresh_verdicts,
                    marc_records=marc_records,
                )
            except Exception:  # noqa: BLE001
                logger.exception("failed to write Wikidata item verdicts to inference cache")

        judge_failures = count_judge_failures(fresh_verdicts)
        outcome = resolve_verify_session_outcome(
            eval_agent_unavailable=bool(eval_agent_error),
            uncached_count=len(uncached_items),
            fresh_verdict_count=len(fresh_verdicts),
            scope_size=len(items),
            cache_hits=len(pre_cached),
            runner_error=runner_error,
            runner_exit_code=runner_exit_code,
            saw_runner_exit=saw_runner_exit or bool(eval_agent_error) or not uncached_items,
            judge_failure_count=judge_failures,
        )
        end_ev = AgentEvent(
            type="session.end",
            payload={
                "session_id": session_id,
                "scope_size": len(items),
                "cache_hits": len(pre_cached),
                "fresh_verdicts": len(fresh_verdicts),
                "judge_failures": judge_failures,
                "uncached_skipped": len(uncached_items) if eval_agent_error else 0,
                "outcome": outcome,
                "runner_error": runner_error,
            },
        )
        persist_session_event(session_dir, end_ev)
        if not closing:
            yield end_ev


def _write_wikidata_verify_fixture(
    *,
    dest_dir: Path,
    marc_records: list[dict[str, Any]],
    items: list[dict[str, Any]],
) -> None:
    write_wikidata_verify_fixture(
        dest_dir=dest_dir,
        marc_records=marc_records,
        items=items,
    )


def _wikidata_verdict_query_summary(
    item: dict[str, Any],
    judge_model: str = default_tier1_model(),
    *,
    evaluator: str = "wikidata_item",
) -> dict[str, Any]:
    """Backward-compatible wrapper — prefer ``wikidata_verdict_cache``."""
    return wikidata_verdict_query_summary(item, judge_model, evaluator=evaluator)


async def _prepare_wikidata_verify_scope(
    action: agent_actions.AgentAction,
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Filter/enrich verify scope for action-specific evaluators.

    UPDATE items carry ``wikidata_live`` for every action now (2026-10-06):
    the audit judge must see the live label of the QID it is asked about —
    without it, an update whose labels match the live item read as
    "label needs attention" and hedged the verdict to partial (11 persons
    in run 3494ebf5).
    """
    scoped = [i for i in items if str(i.get("existing_qid") or "").strip()]
    if not scoped:
        return items
    from app.pipeline.wikidata_live_enrich import enrich_items_with_wikidata_live  # noqa: PLC0415

    enriched = await enrich_items_with_wikidata_live(scoped)
    by_qid = {
        str(i.get("existing_qid") or ""): i for i in enriched
    }
    return [
        by_qid.get(str(i.get("existing_qid") or ""), i) for i in items
    ]


def _cached_wikidata_verdict_event(
    item: dict[str, Any],
    cached_payload: dict[str, Any],
) -> dict[str, Any]:
    local_id = str(item.get("_local_id") or item.get("local_id") or "")
    record_ids = item.get("record_ids") if isinstance(item.get("record_ids"), list) else []
    return {
        "candidate": compact_wikidata_verdict_candidate(
            item,
            label=_item_label(item),
        ),
        "verdict": cached_payload.get("verdict") or {},
        "judge_id": cached_payload.get("judge_id"),
        "judged_at": cached_payload.get("judged_at"),
        "cache_key": cached_payload.get("cache_key"),
        "evaluator_id": cached_payload.get("evaluator") or "wikidata_item",
        "confidence": cached_payload.get("confidence"),
        "record_id": cached_payload.get("record_id") or (str(record_ids[0]) if record_ids else local_id),
        "sub_type": cached_payload.get("sub_type") or item.get("entity_type") or "item",
        "from_inference_cache": True,
    }


async def _write_wikidata_verdicts_to_cache(
    *,
    items_by_id: dict[str, dict[str, Any]],
    verdicts: list[dict[str, Any]],
    marc_records: list[dict[str, Any]] | None = None,
) -> None:
    from app.db import session_scope  # noqa: PLC0415

    async with session_scope() as db:
        for v in verdicts:
            cand = v.get("candidate") if isinstance(v, dict) else None
            local_id = ""
            if isinstance(cand, dict):
                local_id = str(
                    cand.get("_local_id") or cand.get("_item_id")
                    or cand.get("local_id") or "",
                )
            item = items_by_id.get(local_id)
            if item is None:
                continue
            judge_model = str(v.get("judge_id") or v.get("model") or "gemini-3.5-flash")
            evaluator_id = str(
                v.get("evaluator_id") or v.get("evaluator") or "wikidata_item",
            )
            marc_ctx = item.get("_marc_context")
            if not isinstance(marc_ctx, dict):
                marc_ctx = marc_context_for_wikidata_item(item, marc_records or [])
            fingerprint = wikidata_verdict_input_fingerprint(
                item,
                judge_model,
                evaluator=evaluator_id,
                marc_context=marc_ctx if isinstance(marc_ctx, dict) else None,
            )
            from app.pipeline.wikidata_verdict_cache import (  # noqa: PLC0415
                wikidata_claims_fingerprint,
            )

            claims_fp = wikidata_claims_fingerprint(
                item,
                judge_model,
                evaluator=evaluator_id,
                marc_context=marc_ctx if isinstance(marc_ctx, dict) else None,
            )
            verdict_body = dict(v.get("verdict") or {})
            verdict_body["claims_fingerprint"] = claims_fp
            cached_result = {
                "verdict": verdict_body,
                "judge_id": v.get("judge_id") or v.get("model"),
                "judged_at": v.get("judged_at"),
                "cache_key": fingerprint,
                "evaluator": v.get("evaluator_id") or v.get("evaluator") or "wikidata_item",
                "confidence": v.get("confidence"),
                "sub_type": v.get("sub_type"),
                "record_id": v.get("record_id"),
            }
            await write_to_inference_cache(
                db,
                kind="ai_verdict",
                query_summary=wikidata_verdict_query_summary(
                    item, judge_model, evaluator=evaluator_id,
                    marc_context=marc_ctx if isinstance(marc_ctx, dict) else None,
                ),
                result=cached_result,
            )


def _item_label(item: dict[str, Any]) -> str:
    labels = item.get("labels")
    if isinstance(labels, dict):
        for key in ("en", "he"):
            value = labels.get(key)
            if value:
                return str(value)
        for value in labels.values():
            if value:
                return str(value)
    return str(item.get("_local_id") or item.get("local_id") or "")


def _list_wikidata_sessions(run_id: str) -> list[dict[str, Any]]:
    return list_verify_sessions(_WIKIDATA_VERIFY_CHANNEL, run_id)


def _read_wikidata_session(run_id: str, session_id: str) -> dict[str, Any] | None:
    return read_verify_session(_WIKIDATA_VERIFY_CHANNEL, run_id, session_id)


def _wikidata_session_meta(session_dir: Path) -> dict[str, Any]:
    trace = session_dir / "trace.jsonl"
    if not trace.exists():
        return {"started_at": None, "ended_at": None,
                "action_id": None, "scope_size": 0, "outcome": None}
    start: dict[str, Any] = {}
    end: dict[str, Any] = {}
    try:
        for line in trace.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            ev = json.loads(line)
            if ev.get("type") == "session.start":
                start = ev
            elif ev.get("type") == "session.end":
                end = ev
    except (OSError, json.JSONDecodeError):
        pass
    return {
        "started_at": start.get("ts"),
        "ended_at": end.get("ts"),
        "action_id": start.get("action_id"),
        "scope_size": start.get("scope_size", 0),
        "outcome": end.get("outcome"),
    }


async def _resolve_gemini_key(
    db: AsyncSession,
    auth: AuthContext,
) -> str | None:
    import os  # noqa: PLC0415

    try:
        from app.pipeline.ai_verifier import unwrap_user_gemini_key  # noqa: PLC0415

        key = await unwrap_user_gemini_key(
            db, user_id=auth.user.id, kek=auth.kek,
        )
        if key:
            return key
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not unwrap stored Gemini key: %s", exc)
    return os.environ.get("GEMINI_API_KEY")


# Hebrew common-noun strings that the NER sometimes extracts as person names.
# These are definitely not names and must be filtered out before building Wikidata items.
_NON_PERSON_STRINGS: frozenset[str] = frozenset({
    "הסוחר",    # the merchant
    "נפש",      # soul
    "גוי",      # gentile
    "כותי",     # Samaritan
    "ישמעאל",   # Ishmael (used generically for Muslim/Arab, not as a person name)
    "עמוד",     # page/column
    "דף",       # folio
    "פרשה",     # Torah portion
    "פסוק",     # verse
})


def _group_entity_rows(
    rows: list[Any], approved_only: bool,
) -> dict[str, list[dict[str, Any]]]:
    """Group ExtractionApproval rows into the per-control-number dict the
    desktop WikidataItemBuilder expects on ``record["entities"]``.

    Curator ``override_type`` / ``override_role`` / ``override_text``
    take precedence over the model's prediction (Rule W-24).
    """
    grouped: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        if approved_only and not r.approved:
            continue
        ent_dict = {
            "text":             str(r.override_text or r.text or ""),
            "type":             (r.override_type or r.type or "").upper(),
            "role":             (r.override_role or r.role or "").upper(),
            "source":           r.source,
            "start":            int(r.start or 0),
            "end":              int(r.end or 0),
            "confidence":       r.confidence,
            "model_confidence": r.model_confidence,
            "approved":         bool(r.approved),
        }
        if ent_dict["type"] == "PERSON":
            text_lo = ent_dict["text"].strip().lower()
            if text_lo in _NON_PERSON_STRINGS:
                continue
            if (
                len(ent_dict["text"].split()) == 1
                and (r.confidence or 1.0) < 0.40
            ):
                continue
        grouped.setdefault(r.control_number, []).append(ent_dict)

    for cn, ents in grouped.items():
        seen_keys: set[tuple[str, str, str]] = set()
        deduped: list[dict[str, Any]] = []
        for ent in ents:
            key = (
                ent["text"].strip().lower(),
                ent["type"],
                ent["role"] or "",
            )
            if key not in seen_keys:
                seen_keys.add(key)
                deduped.append(ent)
        grouped[cn] = deduped
    return grouped


async def _adopt_probed_duplicate_qids(
    serialised: list[dict[str, Any]],
    native: list[Any],
) -> int:
    """Adopt QIDs the probe already resolved, onto both item shapes (Rule W-168).

    Reads the cached probe answers only — a build must never make external calls
    (Rule W-119) — so this reflects whatever the most recent verify run learned. The
    serialised dicts drive the curator table and the export; the native items drive
    validation, QuickStatements and upload, so both have to be told.
    """
    from app.db import session_scope  # noqa: PLC0415
    from app.pipeline.wikidata_duplicate_probe import (  # noqa: PLC0415
        adopt_identifier_matched_duplicates,
        attach_cached_duplicate_evidence,
    )

    if not serialised:
        return 0
    try:
        await attach_cached_duplicate_evidence(session_scope, serialised)
        adopted = adopt_identifier_matched_duplicates(serialised)
    except Exception:  # noqa: BLE001 — never fail a build over an optimisation
        logger.exception("duplicate-QID adoption failed; leaving items as CREATE")
        return 0
    finally:
        for item in serialised:
            item.pop("_wikidata_existence", None)
    if not adopted:
        return 0
    by_local_id = {r["local_id"]: r["qid"] for r in adopted}
    for item in native:
        qid = by_local_id.get(str(getattr(item, "local_id", "") or ""))
        if qid and not str(getattr(item, "existing_qid", "") or "").strip():
            item.existing_qid = qid
    return len(adopted)


async def _apply_cached_qid_adoption_to_native(
    db: AsyncSession,
    run_id: uuid.UUID,
    *,
    approved_only: bool,
    source: str,
    native: list[Any],
    adopt_probe: bool = True,
) -> int:
    """Stamp build/verify-adopted QIDs onto re-projected upload natives (Rule W-177).

    Build persists W-168 adoption into ``WikidataStudioCache.result_items``, but
    upload rebuilds natives from HMO/legacy without reading that cache — so the
    13 identifier-matched UPDATEs looked correct on export while upload SPARQL-
    reconciled them as CREATE and fail-closed on WDQS. Overlay the Studio cache
    first, then re-apply probe-cache adoption for anything still CREATE.
    """
    if not native:
        return 0
    stamped = 0
    cached = await _get_studio_cache_row(db, run_id, approved_only, source)
    by_id: dict[str, str] = {}
    if cached is not None and isinstance(cached.result_items, list):
        for raw in cached.result_items:
            if not isinstance(raw, dict):
                continue
            lid = str(raw.get("local_id") or "").strip()
            qid = str(raw.get("existing_qid") or "").strip()
            if lid and qid:
                by_id[lid] = qid
    for item in native:
        if str(getattr(item, "existing_qid", "") or "").strip():
            continue
        lid = str(getattr(item, "local_id", "") or "").strip()
        qid = by_id.get(lid)
        if qid:
            item.existing_qid = qid
            stamped += 1

    if not adopt_probe:
        return stamped
    serialised: list[dict[str, Any]] = []
    for item in native:
        row = wikidata_studio._serialise_item(item)
        lid = str(getattr(item, "local_id", "") or row.get("local_id") or "").strip()
        row["local_id"] = lid
        row["_local_id"] = lid
        if not str(row.get("existing_qid") or "").strip():
            row["existing_qid"] = getattr(item, "existing_qid", None)
        serialised.append(row)
    adopted = await _adopt_probed_duplicate_qids(serialised, native)
    return stamped + adopted


async def _upsert_studio_cache(
    db: AsyncSession,
    *,
    run_id: uuid.UUID,
    approved_only: bool,
    source: str = "legacy",
    fingerprint: str,
    items: list[dict[str, Any]],
    quickstatements: str,
    summary: dict[str, Any],
    approved_match_count: int,
    pending_match_count: int,
    used_match_count: int,
    record_count: int,
    existing: WikidataStudioCache | None,
) -> None:
    """Write (insert or update) the build cache row.  Errors are swallowed
    so a cache write failure never degrades the user-facing response."""
    try:
        from datetime import datetime  # noqa: PLC0415
        from starlette.concurrency import run_in_threadpool  # noqa: PLC0415

        summary = {**summary, "overrides_applied": True,
                   "source_items_sha256": await run_in_threadpool(_studio_items_digest, items)}
        if existing is None:
            row = WikidataStudioCache(
                run_id=run_id,
                approved_only=approved_only,
                source=source,
                input_fingerprint=fingerprint,
                result_items=items,
                quickstatements=quickstatements,
                summary=summary,
                approved_match_count=approved_match_count,
                pending_match_count=pending_match_count,
                used_match_count=used_match_count,
                record_count=record_count,
            )
            db.add(row)
        else:
            existing.input_fingerprint = fingerprint
            existing.result_items = items
            existing.quickstatements = quickstatements
            existing.summary = summary
            existing.approved_match_count = approved_match_count
            existing.pending_match_count = pending_match_count
            existing.used_match_count = used_match_count
            existing.record_count = record_count
            existing.built_at = datetime.now(UTC)
        await db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("wikidata-studio cache write failed for run %s: %s", run_id, exc)
        await db.rollback()


async def _unwrap_user_secret(db: AsyncSession, auth: AuthContext, key_name: str) -> str | None:
    """Unwrap the user's stored Wikidata token (or any named secret)
    using the request's KEK. Returns None when the user hasn't saved one."""
    from cryptography.exceptions import InvalidTag  # noqa: PLC0415

    from app.crypto import secrets as secrets_mod  # noqa: PLC0415
    from app.models.api_key import ApiKey  # noqa: PLC0415

    row = (
        await db.execute(
            select(ApiKey).where(ApiKey.user_id == auth.user.id, ApiKey.key_name == key_name)
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    try:
        return secrets_mod.unwrap_secret(
            secrets_mod.WrappedSecret(
                ciphertext=row.ciphertext,
                ciphertext_nonce=row.ciphertext_nonce,
                dek_wrapped=row.dek_wrapped,
                dek_wrap_nonce=row.dek_wrap_nonce,
            ),
            kek=auth.kek,
        )
    except InvalidTag:
        return None


class AdminItemApprovalPayload(BaseModel):
    """Admin-only batch approval for a few Studio items (at most 10)."""
    model_config = {"extra": "forbid"}

    local_ids: list[str] = Field(min_length=1, max_length=10)
    approved: bool


class AdminItemApprovalResponse(BaseModel):
    run_id: uuid.UUID
    approved: bool
    local_ids: list[str]


@router.post(
    "/{run_id}/wikidata-studio/admin/item-approval",
    response_model=AdminItemApprovalResponse,
)
async def admin_set_item_approval(
    run_id: uuid.UUID,
    payload: AdminItemApprovalPayload,
    auth: AuthContext = Depends(require_admin),
    db: AsyncSession = Depends(get_session),
) -> AdminItemApprovalResponse:
    """Set the Approved flag on up to 10 items, the same as ticking Approved.

    Every change is written to the event log in the same transaction. A log
    failure raises and rolls back the batch; it never fails silently.
    """
    run = await _lookup_run_with_access(db, run_id, auth, write=True)
    for local_id in payload.local_ids:
        row = (await db.execute(select(WikidataItemOverride).where(
            WikidataItemOverride.run_id == run_id,
            WikidataItemOverride.local_id == local_id,
        ))).scalar_one_or_none()
        created = row is None
        if row is None:
            row = WikidataItemOverride(
                run_id=run_id, local_id=local_id, updated_by=auth.user.id,
            )
            db.add(row)
        row.approved = payload.approved
        row.updated_by = auth.user.id
        await db.flush()
        await apply_event(
            db,
            project_id=run.project_id,
            entity_type=ENTITY_TYPE_WIKIDATA_OVERRIDE,
            entity_id=str(row.id),
            op=OP_CREATE if created else OP_PATCH,
            new_state={"local_id": local_id, "approved": payload.approved},
            actor_id=auth.user.id,
            message=f"admin item approval ({local_id})",
        )
    await db.commit()
    return AdminItemApprovalResponse(
        run_id=run_id, approved=payload.approved, local_ids=list(payload.local_ids),
    )
