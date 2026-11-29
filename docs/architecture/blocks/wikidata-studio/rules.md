# Wikidata Studio — Rules

> Current policy: [creator-only writes](creator-only-writes.md) supersedes every foreign-edit exception below.

> Up: [Wikidata Studio](README.md)
1. **R1 — Item construction stays behind the shared builder facade.** All
   projection logic lives in focused modules under `backend/converter/wikidata/`;
   routers and pipeline glue only shape inputs and persist outputs. Shared
   converter changes must be ported upstream before a full desktop sync; the
   source-aware work and quality modules are explicit web-side divergences (Rules W-68/W-69/W-70).
   *Why:* one projection boundary prevents router drift while keeping the
   modular web implementation safe from destructive syncs.
2. **R2 — The reconcile that matters runs INSIDE `upload_items`.** The
   `/reconcile` endpoint is preview-only and MUST never be relied on to change
   upload behaviour. *Why:* a stale preview mutating in-memory items was the decorative-guard bug of the 2026-06-08 audit.
3. **R3 — Fail closed on lookup errors.** A `ReconciliationUnavailableError`
   MUST block the item (`status="blocked"`), never fall through to CREATE.
   *Why:* a transient WDQS outage read as "no existing item" mints duplicates at scale.
4. **R4 — Every creatable entity type MUST have a dedup path**: manuscripts by
   P3959→shelfmark, persons by conflict-checked identifiers, works by
   label+author (rejecting differing P50). *Why:* the raw first-match path caused the ~5,948-item bulk-deletion request.
5. **R5 — `validate_item` is a hard gate in the write path**, not just a build
   badge. Any ERROR-severity issue blocks create AND update, regardless of
   curator approval. *Why:* the moat closest to the write is the one that must never miss.
6. **R6 — Bulk and single-item upload targets have different policies (W-291).**
   The bulk `wikidata_upload` job and `POST .../upload` accept `dry_run`
   (default), `test`, and `live`. A live job requires the curator's live
   Settings credential. The single-item push route accepts `test`, but returns
   `410 Gone` for `live`. The compatibility panel lists all three targets,
   but currently enables submission only for `dry_run`.
   *Why:* the bulk API is not subject to the single-item retirement guard.
7. **R7 — Guard updates to existing items (W-99 / W-302).** The uploader
   checks creator ownership and modification conflicts. A live foreign update
   needs a curator accept for the exact QID. P3959 is identity evidence only.
   Test uploads do not accept foreign updates. *Why:* community items were
   mass-damaged once; identity does not grant permission to modify them.
8. **R8 — Every P/Q constant in `property_mapping.py` MUST be verified against
   the live Wikidata page before landing**; wrong constants removed get a
   `_KNOWN_BAD_*` entry + unit test. *Why:* Q179808 (Palme d'Or as "palimpsest") and P7416-as-count shipped silently from memory-derived constants.
9. **R9 — Curator edits persist ONLY as `WikidataItemOverride` diffs**, applied
   at rebuild time before validation; never mutate cached `result_items` or
   builder output directly. *Why:* items are rebuilt from source on every fingerprint change — un-persisted edits evaporate.
10. **R10 — QuickStatements export is gated by default.** `GET …/quickstatements.txt`
    runs `_prepare_for_upload` when `gated=true` (default): blocked items are
    excluded with comment headers; WDQS outage returns 503. Ungated export
    requires `gated=false&ack=raw` and is logged. *Why:* raw QS CREATE lines
    bypass reconcile, validator, moratorium, and Rule-38 guards (Rule W-30 residual).
11. **R11 — The build never runs inside an HTTP request when there is no cache
    row, and force-rebuild always starts `wikidata_studio_build`** — cache miss
    → 409 + attach; Rebuild with skip-cache → `ensureRunJob` + `JobProgressInline`
    (Rule W-106). The in-progress 409 MUST NOT render as a page-killing error
    card: both the route (legacy view) and the modern panel skip it and show
    the attached job's step progress instead; Rebuild stays disabled while the
    job runs.
    A stale cache is served with `cache_stale=true`, not silently rebuilt.
    *Why:* Heroku's 30 s router timeout, and passive page loads must not spawn surprise job-tray banners; the raw 409 detail painted an ugly red "running in the background" card over an empty page while the tray showed the build at step 1.
12. **R12 — Live/test uploads use the curator's own encrypted Wikidata token**
    (Settings → `_unwrap_user_secret`), never a shared credential. Target
    `test` unwraps `wikidata_test` (test.wikidata.org bot); `live` unwraps
    `wikidata`. Both `POST /jobs` (`wikidata_upload`) and
    `POST …/wikidata-studio/upload` enqueue only — never run `upload_items`
    on the request path (Rule W-107 / W-178).
    *Why:* attribution / authorship plus Heroku H12 on sequential writes;
    production bot passwords do not authenticate on test.wikidata.org.
13. **R13 — Wikidata Studio parity with HMO review surface (Rule W-57).**
    Merged read model (`fetch_merged_wikidata_items`), durable
    `wikidata_upload` audit rows, global QID ledger + adopt semantics,
    AI-verdict persistence on overrides, single-item push, gated QS, and the
    table/drawer/upload-hub UI are the canonical curator paths. *Why:* the
    2026-04 duplicate-creation failure mode needed audit + ledger + surface
    parity, not guards alone.
14. **R14 — `page_size` on `GET /wikidata-studio` is capped at 500.** Bulk
    loads (modern items panel, pre-upload verify scope) MUST paginate via
    `fetchAllStudioItems` / `STUDIO_MAX_PAGE_SIZE` for browser loads; the worker reads the full cached corpus directly — never pass a larger
    `page_size` in one request. *Why:* a single `page_size=5000` request 422s
    and the UI shows 0 items.
15. **R15 — Background jobs surface in the global job tray.** `WikidataStudio.tsx`
    MUST subscribe to `run_job_update` WebSocket events and call
    `useRunJobs.upsertJob` (parity with HMO Studio). Verify modals use
    `useVerifyJob`, which also upserts on start and on every poll tick so the
    tray appears immediately — not only after the 2 s `listMine` poll. If the
    start request rejects before a job exists, it MUST roll back the modal to
    idle rather than display a cancellable phantom job.
    *Why:* without push + upsert, the verify modal shows Stop while the
    bottom-right tray stays empty; an H12 enqueue failure must not reproduce
    that same misleading state (Rule W-61).
16. **R16 — AI-verdict fingerprints MUST use the same canonical record IDs and
    MARC slice when verifying, persisting, cache-reading, and rendering.**
    Wikidata build artifacts use `records`; worker fixtures use `record_ids`;
    both resolve through `wikidata_verdict_cache` before stale-verdict
    sanitisation. Unmarked pre-fix keys are compatible only when their legacy
    fingerprint still matches. *Why:* a mismatched fingerprint hides a valid
    persisted verdict as stale, leaving the review table blank.
17. **R17 — The diagnostic Wikidata CSV MUST include the item fields, linked MARC context, validation issues, and complete persisted AI-verdict JSON.** It may add flattened columns for common verdict fields, but MUST NOT replace the complete JSON column. *Why:* a 294-item export with `ai_verdict` omitted or flattened to one reason field cannot identify recurring builder defects or map them back to the evaluator prompt.

18. **R18 — Every built item MUST retain the MARC control numbers that supplied it.** Manuscripts carry their own control number; deduplicated person/work items carry the sorted union. Verification reads this metadata (or only a legacy P3959 reference recovery) and MUST NEVER substitute the first record in a run. *Why:* a 294-item production verify grounded unrelated people and works in the first MARC record, creating systematic false fails (Rule W-63).

19. **R19 — Built labels and verifier evidence are separated and complete (Rule W-65).** Catalog IDs stay in P3959/source metadata, unsupported roles do not become authors, authority-derived person claims carry compact authority evidence, and the verify fixture annotates valid `__LOCAL:` targets. The CSV/export/cache/prompt preserve these fields. *Why:* production partial/fail verdicts were dominated by label pollution, role drift, and missing authority context.
20. **R20 — Studio build inputs MUST join on canonical MARC control numbers (Rule W-66).** `build_items_for_run` canonicalises record, approved-authority, and approved-NER keys before grouping. *Why:* quoted authority keys did not join clean record IDs, so production silently omitted every authority-backed person item.
21. **R21 — Studio projections MUST fail closed on unsupported semantic claims.**
    Untrusted transliteration is not promoted to an English label; unresolved
    corporate authorities are not humans; person dates require an exact
    authority-ID match; manuscripts omit unsupported P7535/P5008/P17/P131 and
    use P195 only when source holder evidence supports it.
22. **R22 — Work creation is source-aware, not authority-only (Rule W-68).**
    Clean Hebrew MARC 505 titles are structural contents evidence; MARC 500
    titles must come from the anchored named-work parser; NER respects
    rejection; Latin-only 505 headings require authority/QID evidence. Every
    decision retains source field/text, folio, sequence, reason, and acceptance.
    Rebuilds recompute persisted 500 derivations, work labels exclude embedded
    authors, and works never inherit manuscript P407. Candidates that are
    folio-range strings (fewer than 3 letters plus a digit →
    `folio_range_title`) or person genealogy chains (≥2 standalone
    `בן`/`בר`/`ב"ר` connectors, no work-noun head, 500 branch only →
    `person_name_not_work`) are rejected (Rule W-264). *Why:* the authority-only
    gate cut 228 items to 131, while the real defects were catalogue prose
    emitted by the old broad 500 regex; on run 3494ebf5 a folio parenthetical
    and a translator's name reached AI verify as work rows (1 partial + 1 fail).
23. **R23 — Work identity, author evidence, and export review fields MUST be explicit.**
    Exact aliases preserve QIDs; authors become P50/local/P2093; Hebrew names stay out of English descriptions; gershayim/P1476 survive. Exports distinguish `approved_only` from item approval and retain verdict JSON. *Why:* the export showed 52 null QIDs, 20 Hebrew descriptions, 8 lost marks, and no review fields.*
24. **R24 — Content-level work metadata MUST be consumed.** Projection reads approved content QIDs and contents-NER author fields, validates QIDs, and carries unresolved authors as P50/local/P2093. *Why:* enrichment already persisted these fields, but ignoring them produced authorless duplicate work items.
25. **R25 — Static QIDs and verdict evidence fail closed (Rule W-71).** Every static genre/subject QID has a live-verified label; uncertain mappings and broad P921 headings are omitted. Verify/read paths attach identical local targets, and cache keys include every prompt-relevant evidence field. *Why:* unrelated QIDs caused false claims while fingerprint drift hid 33 valid verdicts.

26. **R26 — Public semantic claims are evidence-gated.** P921, P136, P127, P1684, and P195 are emitted only when their MARC/authority evidence supports the exact Wikidata meaning; rejected candidates remain review evidence. *Why:* Phase 1 audit rows were dominated by secondary subjects, over-specific genres, historical-role misuse, catalog notes, and defaulted institutions. See [projection-quality.md](projection-quality.md).

27. **R27 — Illustrated genre and illuminated instance claims are separate.**
`Illustrated works (Manuscript)` MUST NOT resolve through a static crosswalk to
`Q48498` or imply P31=Q48498 from free-text notes/`has_decoration`; the specific
instance requires an authority-stamped QID or structured confirmed decoration
evidence. *Why:* 44 production manuscripts were judged partial because catalog
illustration wording was promoted to an unsupported illuminated-manuscript
claim.

28. **R28 — Date parsing is record-isolated and punctuation-aware.** Hebrew
geresh/gershayim in MARC 260/264 dates MUST be treated as punctuation, and a
malformed century token MUST fall through to year parsing rather than aborting
the record or batch. *Why:* the full 123,621-record corpus exposed 5,129
normalization crashes from tokens such as `כ'` being parsed as 20,000.

29. **R29 — P195 requires verified current-holder evidence.** A manuscript MUST
NOT receive the NLI collection QID merely because no other holder was resolved;
P195 requires a current-owner/holding-institution match with a verified
organization QID. *Why:* 43 production partials carried an unsupported default
collection claim.

30. **R30 — Hebrew gershayim are label content, not wrapper noise.** Validation
MUST ignore a quote between Hebrew letters when checking ISBD wrapper balance,
while continuing to flag surrounding/doubled wrapper quotes. *Why:* five work
partials were caused by legitimate abbreviation marks such as `פע"ח`.

31. **R31 — Explicit catalog semantics must be retained without broad inference.**
Verified canonical holders/subjects may project directly; an explicit MARC 100
author plus real 245 title may create a P1574 work chain; explicit printed
facsimile wording may use the printed-book P31. Provenance/photo-credit text
and ambiguous roles remain evidence only. *Why:* the fifth export exposed both
lossy omission and one manuscript/facsimile type failure.

32. **R32 — Placeholder institutions and authority forms MUST remain explicit.**
Unknown-library catalog placeholders are omitted from public descriptions,
authority names retain inverted and Latin forms as aliases, and partial or
chapter-qualified work titles never inherit a canonical QID unless the exact
title is verified. A `Family, Given` holder name abstains as a private
collector. A library name stays unknown until a live Wikidata item is
confirmed, or it has an explicit abstention. *Why:* the sixth verdict export still contained placeholder
institution text, incomplete person names, and an unsafe Mishneh Torah match.
Run 3494ebf5 then failed the export gate on 86 unaudited holder names.

33. **R33 — Verification exports MUST expose semantic refinements and local-target context.**
Printed facsimiles retain the stable manuscript entity type for upload but
expose a `printed_facsimile` semantic subtype; verified institution mappings
may emit P195; and `__LOCAL` targets include descriptions, aliases, records,
and authority evidence. *Why:* the seventh verdict export still reported a
facsimile type contradiction, an unresolved Israel Museum holder, and an
under-specified local author target.

34. **R34 — Diagnostic statements MUST carry display labels.** Static labels
cover every emitted property and verified institution QID, and local target
values receive a deterministic `value_label`; unsupported correspondence and
catalog-provenance holder claims remain omitted without explicit evidence.
*Why:* post-deploy verdicts were semantically correct but still partial because
null P195/P3959 labels, unresolved local display values, and a provenance
placeholder were visible to the judge.

26. **R26 — Manuscript shelfmark labels use the current holder when known.**
   Ktiv/NLI catalog provenance is distinct from MARC 710 current ownership;
   quote wrappers are removed before both labels and P217.


35. **R35 — Legacy and canonical Studio caches are disjoint.** Cache reads,
fingerprints, and writes MUST include the projection source (`legacy` or
`canonical`). A canonical shadow build must never reuse a legacy row, and
QuickStatements must be compared as part of the rollout audit. *Why:* a
source-blind lookup could make a supposedly canonical comparison display the
legacy payload and hide projection drift.

36. **R36 — Projection follows the WikiProject Manuscripts data model fail-closed (Rule W-98).**
No manuscript-side P50 (including somevalue); no discouraged P31 (e.g. codex);
required P3959; no invented P17/P131; P1574 carries P1932 catalog title form;
annotator/commissioner use P11105/P88; export quality gate runs full
`validate_item` ERRORS. Contract: `docs/wikidata-manuscripts-data-model.md`.
*Why:* DS/WPM modelling gaps and prior MS-side author claims produced
non-conformant entities that the upload moat had to catch late.

37. **R37 — Smart existence + own-or-accept modify (Rule W-99).** Upload
prepare confirms reconciled QIDs via Action API `wbgetentities`, classifies
ownership with the curator token, and by default only CREATE or UPDATE own
items. Foreign QIDs require per-item `accept_foreign_modify` bound to
`accepted_foreign_qid`. Contract: `docs/wikidata-data-access.md`.
*Why:* silent community UPDATE and duplicate CREATE are the two April failure
modes; Rule-38 alone does not surface an explicit curator accept for rare
legitimate foreign edits.

38. **R38 — Project Wikibase P/Q map through ontology, never by numeric identity (Rule W-100).**
`hmo_wikidata_pq_mapper` is the only bridge from HMO Cloud / ontology claims
to public Wikidata PIDs/QIDs. Local `P…`/`Q…` without an ontology URI or
explicit Wikidata evidence are dropped. *Why:* conflating namespaces minted
false public identities (Rule W-83 class).

39. **R39 — AI verify injects WikiProject Manuscripts skill context (Rule W-104 / W-124).**
Wikidata item/autofix judges receive the curated
`eval-agent/config/skills/wikidata_manuscripts/` pack (entity + claim-aware;
Data Model material/creation/content/housing slices).
Verdict salt `WIKIDATA_VERDICT_SCHEMA=w124_v1`. *Why:* builders already
followed WPM; judges must evaluate toward the same public-item contract,
especially for HMO→Wikidata readiness.

40. **R40 — Review tables MUST update mid-run without full-table flicker.**
Live Wikidata upload streams `item_outcome` / `recent_item_outcomes` (with
`label`, `entity_type`, and rolling `outcome_counts` for the progress modal);
the panel patches matching rows via `studioUploadProgress` (parity with HMO R51 /
frontend R14 / Rule W-110). Job-tray **View** on `wikidata_upload` reopens
`WikidataUploadProgressModal` via `?job=` (Rule W-141). Bulk-approve and verify
may silent-reload (throttled) but MUST keep the table mounted when items are
already loaded. Studio **build** still refreshes only at finish (cache written
at end). *Why:* mid-run `setLoading(true)` unmounted the table and flickered
Publication status during publish.

41. **R41 — Related works are evidence-gated (Rule W-114).** Manuscript
`related_works` MUST run `assess_work_candidate`, retain rejected evidence, and
emit P1574 to a verified known QID (or a curator-approved local work with
stamped evidence). Bare titles MUST NOT mint `__LOCAL:work:…` CREATE items.
*Why:* Bible/Tanakh/Haggadah/Tikkun Chatzot related-works rows blocked Studio
rebuild and AI verify via `WORK_WITHOUT_SOURCE_EVIDENCE`.

42. **R42 — AI verify MUST load the same Studio `source` as the table (Rule W-115).**
Verify jobs pass `source` (`legacy`|`canonical`) and `approved_only` with
`item_ids`; the worker MUST NOT hard-code legacy while the UI shows canonical.
*Why:* mismatched local IDs produced “no Wikidata Studio items in scope” for
1608 visible rows.

43. **R43 — Verify scope MUST use the Studio cache and skip WDQS reconcile (Rule W-116).**
    `_fetch_wikidata_verify_items` prefers the cached Studio corpus and rebuilds
    with `reconcile=False` on miss. *Why:* 1608-item verify hammered WDQS and
    looked stuck with zero verdicts.

44. **R44 — Canonical Studio emits only WPM public item types; summarized HMO
    nodes roll up (Rule W-117).** `uploadable_entities_from_hmo` keeps
    `manuscript` / `person` / `work` only. `summarized_in_wikidata` classes
    (Production, CU, Expression, …) contribute claims onto the parent item by
    shared control number via `hmo_wikidata_pq_mapper` + strategy allowlists.
    Verify/export MUST skip non-public `entity_type` rows. Build summary exposes
    `rolled_up_entities` and `summarized_hmo_nodes`. *Why:* a 1608-item verify
    export judged HMO ontology classes (`Codicological_Unit`, views, …) with the
    Wikidata rubric — 93% fail from channel mismatch, not projection defects.

45. **R45 — Merged Studio read paths MUST filter public items; stale canonical
    caches rebuild (Rule W-118).** `filter_public_wikidata_items` /
    `is_public_wikidata_studio_item` in `hmo_canonical_wikidata.py` is the
    single gate for `fetch_merged_wikidata_items`, verify scope, and export.
    Pre-W-117 canonical cache rows whose `entity_type` is an HMO class name
    (`Codicological_Unit`, `E21_Person`, …) are dropped at read time;
    `execute_studio_build` refuses a canonical cache hit when
    `studio_cache_has_non_public_items` is true. GET marks `cache_stale` so
    curators force-rebuild. *Why:* verify alone was not enough — export and the
    review table still served 1204+ HMO rows from stale Postgres cache.

46. **R46 — Studio build jobs skip WDQS reconcile (Rule W-119).**
    `wikidata_studio_build` always calls `execute_studio_build(...,
    reconcile=False)`; canonical assembly runs in `run_in_threadpool`. Live
    reconcile stays on upload / gated QS / preview only. *Why:* force-rebuild
    hammered WDQS, blocked the web dyno (H12 job polls), and tripped asyncpg
    while holding an open DB session.

47. **R47 — Canonical labels + work evidence match legacy hygiene (Rule W-120).**
    `_wikidata_labels_and_aliases` uninverts person names, shelves Hebrew out of
    `en`, and stamps `work_candidate_evidence` for CREATE works (or drops them).
    Fingerprint salt `hmo-wikidata-v5`. *Why:* export (11) had 237/258 blocking
    validator errors after public-type filtering alone.

48. **R48 — Recover MARC 245 / known-QID work evidence (Rule W-121).**
    Canonical CREATE works join prepared MARC 245 titles and exact known-work
    QIDs so main HMO `F1_Work` nodes are not dropped. Fingerprint `hmo-wikidata-v6`.
    *Why:* W-120 fail-closed ~68 valid main works that only had 245 grounding.

49. **R49 — P2888/P973 are browseable Item:Q only (Rule W-122).**
    Drop/rewrite ontology IRIs and dead `/wiki/MS_` slugs; emit only
    `mhm-hmo.wikibase.cloud/wiki/Item:Q…`. Catalog placeholders
    (`רשומה זמנית`) never become P1684; inscription is manuscript-only.
    Fingerprint `hmo-wikidata-v8`.
    *Why:* Wikidata→Wikibase clicks hit w3id LFS pointers / 404 MS_ pages;
    NLI temporary-record markers were projected as inscriptions.

50. **R50 — AI verify receives all evidence channels (Rule W-124).**
    `_fetch_wikidata_verify_items` canonicalises CNs; attaches
    `verify_evidence` (MARC + VIAF + Mazal + Wikidata + HMO Wikibase);
    eval-agent merges multi-CN MARC; skill/rubric `w124_v1` treat every
    pack as first-class and accept browseable HMO Item:Q bridges.
    *Why:* export (12) failed with “No MARC context” while authority/HMO
    evidence was present but invisible to the judge.

51. **R51 — Canonical Studio merges full MARC/authority enrichment (Rule W-125).**
    `execute_studio_build(source=canonical)` merges legacy
    `build_items_for_run` claims onto HMO-rooted items via
    `wikidata_canonical_enrichment.merge_legacy_into_canonical`. Fingerprint
    `hmo-wikidata-v9`. Provenance events, P106, and P1680 participate.
    *Why:* PhD RQ2/RQ4 need research-grade claims; canonical-only emit was
    an identity shell.

52. **R52 — Incomplete Wikidata AI verify is partial, not complete (Rule W-126).**
    `_wikidata_verify_event_stream` merges TRACE + checkpoint verdicts, sets
    `outcome` via `verify_outcome.resolve_verify_session_outcome`, and
    write-throughs fresh TRACE rows when `results.jsonl` is missing.
    *Why:* a hung DeepSeek run reported 54/313 as a successful complete pass.

53. **R53 — Large-scope Wikidata verify MUST stay alive under dyno pressure (Rule W-127).**
    Spawn forces OpenAI-compat `--parallel 1`; synthesize `runner_error` when
    `runner.exit` never arrives; rely on throttled job snapshots + mid-HTTP
    `[STEP]` heartbeats + incremental `results.jsonl`.
    *Why:* job 06b44db0 stopped at 52/313 with no exit/checkpoint.

54. **R54 — Wikidata verify job polls MUST stay light (Rule W-128).**
    Mid-run counters only; slim terminal `session_snapshot`; UI hydrates the
    VerdictsTable from the job result when polls starved mid-run.
    *Why:* job ecfdcf29 looked stuck at 53/313 with VERDICTS (0) after R14/H12.

55. **R55 — Studio list payloads and verify heaps MUST stay Basic-dyno-safe (Rule W-131).**
    `list_view=true` on `GET /wikidata-studio`; full item via
    `GET …/items/{local_id}`; no mid-verify `fetchAllStudioItems` reload;
    lean cached-verdict candidates, compact fixtures, batched incremental
    persist. *Why:* Studio 500-page GET + verify worker + mid-reload R14'd
    the 512 MB dyno during production verify.

56. **R56 — Wikidata verify MUST scope MARC and release in-memory payloads (Rule W-132).**
    `load_run_marc_records_scoped` for verify scope only;
    `release_wikidata_verify_heap` after fixture write; no duplicate verdict
    lists in the worker; `GET …/jobs/{id}?include_session_snapshot=` defaults
    false; verify modal polls every 5 s. *Why:* post-W-131 runs still died at
    ~131/313 with R14 while holding the full run MARC + 313 full items.

57. **R57 — Wikidata verify persist MUST NOT block eval-agent stdout (Rule W-133).**
    `WikidataVerdictPersistBatch.enqueue()` background flush; trace append via
    `asyncio.to_thread`; slim/throttled session GET; UI session reload ≤1/8 s
    mid-run. *Why:* awaited incremental persist caused pipe backpressure →
    ~1 entity/minute judge throughput on Basic.
58. **R58 — Verdict fingerprints MUST be invariant under verify-heap slimming (Rule W-136).**
    `fingerprint_statements` / `fingerprint_verify_evidence` in
    `wikidata_verdict_cache.py` are the single statement/evidence projection used
    by keys, eval-agent fixtures, and `slim_item_for_verdict_persist`; read paths
    (`fetch_merged_wikidata_items`, and `fetch_merged_wikidata_item` which
    delegates to it) attach `local_reference_targets` + `verify_evidence` over the
    whole merged corpus *before* comparing a stored verdict; a verdict keyed
    without the derived evidence packs is still accepted and its `cache_key`
    rewritten forward. *Why:* Rule W-132 slims scope items before persisting, so
    a fingerprint that hashed the full shape produced a `cache_key` no reader
    could reproduce — a 313-item run showed 194/99/20 in the modal and `—` in
    every AI-verdict cell.

59. **R59 — Verify evidence must be complete; manuscript identity is its own (Rule W-137).**
    `marc_verify_context.RAW_TAG_FALLBACK` / `raw_tag_slice()` fill slice names
    the normalised keys cannot (collapsed-key runs store `300$a`, `852$j`,
    `540$a`, `008`); `wikidata_verify_evidence.build_claim_sources()` adds
    per-claim PID → source-field provenance and `build_statement_value_labels()`
    adds offline PID/QID glosses. Manuscript identity (labels, shelfmark,
    description, `records`, the legacy MARC join, one `P3959`) uses
    `identity_control_number()` — the CN in the entity's own source URI, never a
    propagated one. `dedupe_statements()` keeps one claim per (property, value).
    Manuscript descriptions are generated, never `rdfs:comment` catalog notes,
    and `_description_language_slot` keeps Hebrew out of `en`. Hard gates:
    `MANUSCRIPT_SHARED_IDENTITY`, `LABEL_SHELFMARK_MISMATCH`,
    `MANUSCRIPT_MULTIPLE_CATALOG_IDS`, `MANUSCRIPT_MULTIPLE_SHELFMARKS`.
    *Why:* export (13) judged 43 partial / 21 fail — all manuscripts. The judge
    saw four MARC keys, three items shared one shelfmark, all 68 emitted P3959
    4–5×, and 27 descriptions were catalog notes.

60. **R60 — MARC values reach the handlers unwrapped; every claim names its channel (Rule W-138).**
    `marc_ingest._unwrap_marc_value` strips balanced surrounding quotes per
    subfield value *before* multi-value splitting (internal gershayim survives) —
    quoted `041$a` had defeated the 3-char language-code chunker, so 48
    manuscripts carried no `P407`. `_parse_dimensions` handles decimal cm/mm
    pairs (`9.5X14.5 cm` was read as `50` mm). `build_claim_sources` is
    channel-aware (`marc.<slice>`, `authority.*`, `hmo_wikibase`,
    `work_candidate_evidence`, `structural` for P31/P3959) so no emitted PID
    reaches the judge without provenance. Person dates require
    `identifier_only=True` authority matches; works are never indexed by a
    `P1476` value and keep one canonical title; `resolve_local_references`
    degrades orphaned `__LOCAL:` work links to `Q234460` + `P1932`.
    New hard gates: `WORK_MULTIPLE_TITLES`, `DANGLING_LOCAL_REFERENCE`.
    *Why:* export (14) — 89 partial / 33 fail across 308 judged items, 121 of
    122 non-full items explained by these seven defects.

    *Export (15) follow-up:* gate went 589 → 32 → 0 blocking. Added
    `P1922`/`P655`/`P9046`/`P5816` provenance rows, labelled unmapped PIDs
    `unmapped` (not `structural`), applied the attesting-shelfmark work
    description on the legacy path too, and fixed two checker bugs
    (mm-vs-cm dimension comparison; person dates read from
    `authority_evidence`).

    *Export (16) follow-up:* `090$a`/`099$a` (not `952$a–d`) carry the NLI
    shelfmark — 952 is rights/audit text; a work's attestation cites its
    control number (verifiable via `record_ids`/P3959); `P1476` provenance is
    entity-aware (only a 100/245 work cites `marc.title`); a known-QID work is
    never minted as a local CREATE; `P1476`/`P1680`/`P1932` are sanitised like
    labels. New gate codes: `attestation_not_in_evidence`,
    `title_claim_has_quote_wrappers`.

61. **R61 — Verify probes Wikidata for an existing item before CREATE (Rule W-139).**
    `wikidata_duplicate_probe` batches `haswbstatement:` CirrusSearch queries over
    the Action API (never WDQS — Rules W-116/W-119), throttled ≥1.1 s with
    `Retry-After`/`maxlag` handling and content-addressed caching, and stamps
    `verify_evidence.wikidata_existing.duplicate_check`. Identifier matches only
    (P3959 / P214 / P8189 / P244 / P227); `unavailable`/`skipped` means unknown,
    never safe. Gate code: `create_would_duplicate_existing_item`.
    *Why:* 12 of 206 probeable CREATE candidates in run 48ba6c13 already exist on
    Wikidata (Q66439 Yom-Tov Lipmann Heller, Q467161 Samuel ibn Naghrillah, …).

62. **R62 — Recover MARC metadata deterministically; generate only for prose (Rule W-140).**
    A head-to-head against `Q134603946` (an NLI manuscript hand-created on
    Wikidata in 2025) showed 23 statements to our 15 — and measurement showed
    most of the gap was data we already had: `856$u` present on 63/68 with
    `P953` on 1, `300$a` on 62 with `P1104` on 45. `converter/transformer/extent.py`
    is now the single extent parser (sums leaf sequences, page + gematria units,
    `None` for unnameable units, folio references and bare numbers); `856$u`
    yields `P953` behind an `http(s)` gate at the emit site; `materials_in_text`
    keeps `P186` on the closed vocabulary (`בכתיבות אחדות` is hands, not
    material); and the `he` description takes its language from the record.
    `marc_llm_extract` sends 500/541/561/563/583 prose to a tier-1 model
    (DeepSeek V4 Flash on Qubrid) and keeps a proposal only when its `span` is
    verbatim in the record and its property is an audited constant
    (P127/P1071/P186). Proposals surface as `verify_evidence.llm_proposals` —
    advisory, never claims, and barred by the rubric from moving any verdict axis.
    *Why:* generation is not an evidence channel (Rules W-72/W-67/W-138), so the
    only safe LLM output is a span-grounded candidate a curator confirms.

63. **R63 — Projection must not lose what the build already knows (Rule W-142).**
    Auditing export (18) found four lost-information bugs: 32 of 42 degraded
    `P1574` claims named a work present in the same build (now relinked by title
    — `P1932` "stated as" and `P1476` the work's own title are distinct, and a
    self-relink is refused); the MARC `856$u` catalogue URL was suppressed
    because `P973` was already occupied by the HMO bridge (only an identical
    *value* is a duplicate now, and `P31` stays strict per W-98); a printed
    facsimile kept `P31=Q87167` because only the legacy path reads `דפוס צלום`;
    and the `he` label hardcoded `ספרייה לאומית`. LLM proposals were mined after
    the cache row was written and so never persisted.
    *Also:* a judge verdict is a hypothesis — it claimed `tat` maps to `Q4927`,
    which is live-verified as *"Category:History of Dominica"*, not Tatar.
64. **R64 — Subset AI verification MUST retain freshly persisted verdicts.**
    Verdict persistence stores a stable item-state fingerprint alongside the
    strict prompt/evidence fingerprint. The merged review path may use the
    stable key when only scope-dependent MARC/evidence enrichment differs;
    semantic item edits still invalidate the verdict.
    *Why:* re-verifying the `unknown` rows persisted known verdicts, but the
    read-time full evidence pack changed the strict fingerprint and hid them
    from the main table.

65. **R65 — Verify fingerprints MUST use override-merged Studio items.**
    The verify scope loader applies the same curator label, description,
    alias, and statement overrides as the merged review view before building
    verdict fingerprints. Raw cache payloads and the visible table must never
    represent different judged item states.
    *Why:* 56 freshly judged rows remained `unknown` because the verifier keyed
    raw cache items while the table keyed their override-merged counterparts.

66. **R66 — Verdict reads MUST validate against the pre-derived item projection.**
    The merged review view retains the override-merged cache projection used
    by verification and uses it for stable-key validation; ledger QIDs and
    local-reference display labels are derived presentation data.
    *Why:* the verifier and table agreed on semantic input, but post-verify
    enrichment hid 55 freshly persisted verdicts.

67. **R67 — Read validation MUST reuse the persist-slim projection.**
    Stable-key validation uses `slim_item_for_verdict_persist` on the retained
    cache-plus-override projection, exactly as write-through persistence does.
    *Why:* 27 latest verdicts still had valid stored bodies but were keyed
    after heap slimming, while the read path compared the unslimmed item.

68. **R68 — Stable verdict keys MUST ignore subset-derived local labels.**
    The durable fingerprint omits `value_label` generated for `__LOCAL:` targets;
    those labels depend on which rows were selected for a subset verification.
    *Why:* verifying only the 27 unknown rows produced different labels than
    the full 364-row table and hid every persisted verdict.

69. **R69 — Identifierless person cache rows MUST be stale.** A Studio cache
    containing a person with an ERROR-level `NO_IDENTIFIER` validation issue
    MUST fail the cache-hit guard and be returned with `cache_stale=true` until
    a rebuild writes the current projection. Build schema `v5` invalidates
    pre-gate rows across legacy and canonical sources.
    *Why:* run 48ba6c13 displayed an old `mazal:987007257211705171` person row
    with a notability error even though the current builder emits P214/P8189;
    the unchanged cache fingerprint kept the bad row reviewable.*

70. **R70 — Canonical merges MUST not emit identifierless persons.** After
    canonical HMO items and the fresh legacy enrichment are matched, recover
    trusted VIAF/NLI/QID from HMO and legacy evidence shapes (Rule W-188),
    then every person retained MUST have an existing QID or a non-empty
    P214/P8189/P244/P227/P213/P268 statement. Identifierless canonical or
    unmatched legacy persons are omitted by the merge and by the final
    canonical assembly after overrides/reconciliation, before cache
    persistence and validation. Never CREATE a name-only person.
    *Why:* the rebuild job still persisted an old `mazal:*` person after
    the legacy notability gate had skipped it; its only P8189 was buried
    in a reference snak.*

71. **R71 — Canonical public claims MUST be finalized after filtering and remain source-scoped.**
    Apply overrides, remove identifierless or authority-date-conflicted people,
    sanitize broad subjects/current-holder claims, and only then resolve every
    `__LOCAL:` target. Person authority hard-reject flags suppress both
    biographical dates and the public person projection; work evidence records
    the MARC control number that accepted it. *Why:* the first post-W-154
    rebuild still left unsupported local edges, broad `P921`, stale `P195`,
    chronologically impossible people, and work evidence whose source record
    was invisible to the judge.

72. **R72 — Review-table verdict reads MUST replay verify's adoption and live labels (Rule W-169).**
    `fetch_merged_wikidata_items` runs cached duplicate-QID adoption (Rule W-168)
    and, when any stored verdict exists, `attach_live_value_labels` on both the
    display rows and the pre-derived stable rows *before* slim + stale
    sanitisation. *Why:* verifying only the 19 unknowns on run 48ba6c13 persisted
    correct verdicts, but the table still showed unknown — CREATE-shaped cache
    rows and unglossed statement QIDs hashed differently than the verify scope.

73. **R73 — Non-passing projection buckets MUST stay fail-closed (Rule W-170).**
    Canonical soft-reject strips identity PIDs on crosscheck / heading_mismatch /
    same-family·different-given conflation (including `אל חמדי`↔`אלחמדי`) and on
    date-gated patronymic father-ID (Person_91); clears bad `existing_qid`;
    adoption blocks on heading or same-script conflict; cross-script adopts with a
    trusted Latin form **or** a fail-closed HE→Latin given/surname map
    (hyphen-aware; secondary tokens); on refuse, strip the matched identifier and
    rewrite duplicate status to `absent`; manuscripts skip the label gate; P1559
    re-aligns to `labels.he` after merge and is label-backed in claim_sources;
    subset verify attaches `__LOCAL:` targets from the full Studio catalog;
    person subjects do not ground bible-book P921; catalog-note P1684 is dropped;
    weak editor/commentator descriptions without dates stay generic;
    `manuscript_record_label` names the holder or says `catalog record`, never
    invents `NLI record`; MARC role wrappers normalise before ROLE_TO_PID so
    `(מעתיק)` emits P11603; P1071 is production-place only (bare 751 and
    `$e=related place` stay on P7153; Amran city = Q172597, never Kufra
    Q48200); manuscript P1476 stays MARC 245 (no shelfmark swap); orphan
    bare-QID P3342 drops; quantity `unit` reaches the judge fixture (mm);
    `(מוזכר)` strips from aliases.
    Regression tests live in `test_wikidata_nonpassing_buckets.py`.
    *Why:* a blanket preferred strip would have dropped 16 full-passing persons;
    bare HE↔EN adopt would have linked Maurizio→Kagel and Philippson;
    refuse-without-strip left CREATE+live P8189 as W-139 fails; subset verify
    emptied `local_reference_targets` and partialled true work links; export-29
    P1476→shelfmark without rewriting claim_sources cost 19 full manuscripts;
    export-31 Amran→Kufra and mm-without-unit were judge-visible projection
    defects.*

74. **R74 — Corpus-scale Mode-α predicates + Mode-β sticky-full (Rule W-171).**
    Projection fixes are MARC/role/heading predicates (`isbd_title`,
    `work_link_specificity`, `identity_compatible` at person-link emit,
    leaf-unit extent, incipit gate, work-title alias subtraction, century
    year vs embedded CE). Verify: rubric/skill `w171_v1` Mode-β hygiene;
    `partition_wikidata_verify_cache` sticky-full on matching
    `claims_fingerprint`; override merge carries `ai_verdict`. No CN
    allowlists. Regression:
    `test_wikidata_corpus_scale_w171.py`.
    *Why:* export-32 mixed real projection defects with schema-bump
    re-judge noise; hardcoding the 18 canary IDs would not hold on ~123k
    filtered MARC rows.*

75. **R75 — Judge fixture keeps quantity `unit` + export-33 hygiene (Rule W-172).**
    `eval-agent` `compact_statements` MUST pass through `unit`/`value_type`.
    Hebrew MS descriptions omit shelfmark; P1684 rejects scholarly catalog
    attribution; person aliases require `heading_matches`; facsimile works
    get facsimile descriptions; schema/skill `w172_v1`. Regression:
    `test_wikidata_export33_w172.py`.
    *Why:* export-33 false-partialled nine manuscripts whose P1104 already
    had leaf unit, because the judge never saw `unit`.*

76. **R76 — RELATED_WORKS P1574 ladder + Hebrew preferred identity (Rule W-173).**
    `related_works` emit path runs `refine_exemplar_work_qid`; record-side
    piyyut evidence blocks bare Bible/Tanakh aliases; ladder QIDs including
    Esther **Q131068** stay in `QID_LABELS` (else `MISSING_VALUE_LABEL`);
    `is_incipit_text` rejects `בשנת`/`בעמוד` chronology; Hebrew preferred
    mismatch strips P8189; schema/skill `w173_v1`. Regression:
    `test_wikidata_export34_w173.py`.
    *Why:* export-34 left Bible on a piyyut MS via RELATED_WORKS and three
    persons with wrong Mazal P8189 that same-family conflict missed.*

77. **R77 — Catalogue P973 shelfmark gate + Hebrew brackets + holder gloss (Rule W-174).**
    Drop external P973 whose embedded ref ≠ P217; expand Hebrew
    `מע[וצ']ה` brackets before note-strip; `_enrich_snak` uses `qid_label`
    (audited holding table); P195 only via `institution_qid`; work-title
    alias elaborations stripped on legacy+canonical; schema/skill
    `w174_v1`. Regression: `test_wikidata_export35_w174.py`.
    *Why:* export-35 partialled a BL cross-record 856 URL, a Leeds holder
    the judge misread as Robarts, work-title aliases, and a mangled Hebrew
    personal name.*

78. **R78 — Sticky-full survives schema bumps + non-passing verify default (Rule W-175).**
    `sanitise_stale_wikidata_verdict` reuses sticky-full; cache keys omit
    presentation `value_label`/`property_label` (fixtures keep them);
    schema salt only for Mode-β rubric/skill changes; Studio primary
    button is Verify non-passing; schema `w182_v1` / skill `w175_v1`.
    *Why:* each W-171…W-174 salt bump blanked every pill and forced
    full-corpus re-verify for unchanged fulls.*

79. **R79 — Designation labels keep only the 245 as alias (Rule W-176).**
    Under holder+shelfmark / `כתב יד…` labels, drop non-245 aliases
    (variant titles, 500-note works); re-apply after merge. Regression:
    `test_wikidata_export36_w176.py`.
    *Why:* export-36 Mode-β partialled seven MSS solely for second aliases
    naming contained works.*

80. **R80 — Upload natives MUST carry build-adopted QIDs (Rule W-177).**
    `_build_native_items` ends with `_apply_cached_qid_adoption_to_native`
    (Studio-cache `existing_qid` overlay + probe-cache adoption). Regression:
    `test_wikidata_upload_qid_hydrate.py`.
    *Why:* export-37 showed 13 on-Wikidata UPDATEs while upload SPARQL-
    reconciled them as CREATE and fail-closed on WDQS.*

81. **R81 — Test vs live Wikidata Settings secrets (Rule W-178).**
    `wikidata_test` for `upload_target=test`; `wikidata` for live. Settings
    UI stores both; upload/push fail closed with a target-specific message
    when the matching secret is missing.
    *Why:* production OAuth/bot logged into test as anonymous
    (`Login failed. An anonymous token was returned`).*
82. **R82 — Upload jobs log in once; abort on auth failure (Rule W-179).**
    One shared `WikidataUploader` + `ensure_authenticated` before the loop;
    abort remaining items on login/rate-limit failures. Regression:
    `test_wikidata_upload_login_once.py`.
    *Why:* export-38 turned 3 bad logins into 113 rate-limit failures.*
83. **R83 — WBI writes use `is_bot` kwarg, default false (Rules W-180 / W-181).**
    `wbi_item.write(summary=…, is_bot=mark_as_bot)`; never bare `bot=`.
    Default `mark_as_bot=False` unless `WIKIDATA_MARK_AS_BOT=true`.
    Regression: `test_wikidata_upload_is_bot.py`.
    *Why:* export-39 TypeError on `bot=`; export-40 hard-fail without bot right.*
84. **R84 — Upload natives = Studio table; test clears missing/foreign QIDs (Rule W-181).**
    `_build_native_items` prefers Studio cache → `studio_dict_to_native_item`;
    on test, missing QIDs, foreign-but-alive Q-numbers, and WDQS outages become
    CREATE (never UPDATE community test items). Regression:
    `test_studio_dict_to_native.py`, `test_wikidata_upload_guards.py`,
    `test_wikidata_existence.py`.
    *Why:* export-40 — 100× never (HMO-only rebuild) + 14× missing-on-test;
    job 5ea88249 skipped foreign Q209579.*
85. **R85 — Test uploads remap; leftovers refuse the write (Rules W-182 / W-183 / W-186).**
    `test_wiki_compat` matches **exact** English label + datatype, keys maps by
    `(live_pid, value_type)`, `WikidataUploader._ensure_test_maps_for_item`
    searches or stub-CREATEs (adopt-on-conflict), rewrites snaks, then
    `filter_item_for_test_wiki` lists leftovers. A leftover blocks the item.
    Live keeps the full WPM set. Remaining `Bad value type` fails once.
    Regression: `test_wikidata_test_wiki_compat.py`.
    *Why:* test.wikidata.org P/Q numbers are not public Wikidata entities;
    smoke-path claim drops would fail expert review.*
86. **R86 — Ownership before UPDATE (Rule W-184).**
    `_is_our_item` triple-check on live **and** test; `register_foreign_accept`
    live-only; ownership before test adapt; SPARQL false on test falls back to
    Action API; test Q remap uses bot-owned, session-stub, or MHM-description
    targets only; skipped foreign QIDs do not enter `created_qids` on test.
    On test, foreign-alive UPDATE targets clear to CREATE instead of skip.
    Regression:
    `test_wikidata_upload_guards.py`, `test_wikidata_test_wiki_compat.py`,
    `frontend/e2e/wikidata-item-table.spec.ts`.
    *Why:* foreign-accept cache priming bypassed Rule-38; test WDQS false-negatives.*
87. **R87 — Test upload reliability (Rule W-185).**
    Batch/throttled existence prefetch; quantity unit alias → wiki-local URI
    (never dimensionless when a unit was projected — W-186); upload rehydrate
    recovers trusted IDs then omits identifierless persons (skipped, not
    blocked) with P2093 rollup (W-188);
    session-death aborts job. Regression:
    `test_wikidata_existence.py`, `test_wikidata_upload_guards.py`,
    `test_wikidata_test_wiki_compat.py`, `test_wikidata_canonical_enrichment.py`,
    `test_wikidata_upload_is_bot.py`.
    *Why:* job c51fc5e6 — 150 existence blocks, 6 mm unit failures, 3 NO_IDENTIFIER.*
88. **R88 — Test write quality matches live (Rule W-186).**
    Remap must preserve every projected claim/qualifier/reference/unit or the
    item is `blocked`. Millimetre/centimetre/metre Q-ids are in `QID_LABELS`
    for stub CREATE. Regression: `test_wikidata_test_wiki_compat.py`.
    *Why:* leftover-drop CREATE produced items that would fail expert review.*
89. **R89 — Test remap adopt-on-conflict + datatype-keyed maps (Rule W-187).**
    `_wbeditentity_new` adopts conflicting Q/P ids; `_test_pid_map` keys
    `(live_pid, value_type)` with exact-label search + datatype confirm;
    MHM stub descriptions (`MHM test stub for live {qid}`) are reusable claim
    values; foreign-but-alive test QIDs clear for CREATE (W-181). Regression:
    `test_wikidata_test_wiki_compat.py`, `test_wikidata_existence.py`,
    `test_wikidata_upload_guards.py`.
    *Why:* job 5ea88249 — 179 W-186 blocks from CREATE races and wrong-type P reuse.*
90. **R90 — Recover trusted person identifiers before the omit gate (Rule W-188).**
    Stamp P214/P8189/existing_qid from HMO and legacy evidence *before*
    W-154 drop (assembler and merge keep). `accepted is False` and W-166
    untrusted flags still forbid recovery; name-only people stay omitted.
    Regression: `test_wikidata_canonical_enrichment.py`,
    `test_hmo_canonical_wikidata.py`, `test_authority_evidence.py`.
    *Why:* test upload skipped people who already had VIAF/NLI in evidence.*
91. **R91 — Test remap stubs every live Q and typed P; item CREATE adopts (Rule W-189).**
    Holder/runtime QIDs use `institution_label` then live English labels then
    `MHM live {qid}` — never skip stub CREATE. Wrong-datatype label collisions
    CREATE `{label} (MHM {datatype})`. Item-write label conflicts UPDATE our
    test Q or uniquify the EN description. Regression:
    `test_wikidata_test_wiki_compat.py`.
    *Why:* job fbe9ad8c — 43 leftover blocks (JTS/P1680) and 2 CREATE fails.*
92. **R92 — Person live-identity is bidirectional leftover-token coverage (Rule W-190).**
    Keep a person `existing_qid` only when HE and EN cover each other.
    Clash at upload prepare: own → `blocked`; foreign/absent identity
    PIDs are stripped and the QID cleared — then **skip** if the person
    is still identifierless (W-195), never CREATE.
    Regression: `test_wikidata_person_identity_w190.py`.
    *Why:* catalog people adopted Savoy/Sultan/Ben-Shaul live QIDs.*
93. **R93 — Writes land every native statement (Rule W-191).**
    Session `created_qids`, works→persons→manuscripts, refuse unbuilt
    snaks and unresolved `__LOCAL:`; test `exists` only if claim-complete.
    `_build_claim` accepts canonical `wikibase-item`. Regression:
    `test_wikidata_upload_claim_complete_w191.py`.
    *Why:* one-item job loop dropped `__LOCAL:` and thin `exists` rows.*
94. **R94 — Deferred `__LOCAL:` connections write on pass 2 (Rule W-192).**
    Pass 1 omits unresolved local snaks; pass 2 MERGE-UPDATEs them once
    both QIDs exist. Uncreated targets stay `unresolved`. The upload modal
    shows both steps with bars, Now, and ETA. Regression:
    `test_wikidata_upload_deferred_links.py`,
    `wikidataUploadProgressModal.spec.ts`.
    *Why:* works-first order blocked every work on P50 `__LOCAL:`.*
95. **R95 — Exists-check matches Wikibase quantity amounts and repaired times (Rule W-193).**
    `11` = `+11` = `11.0`; `format_wikidata_time` / `_build_claim` never
    emit `+-199`. Regression: `test_wikidata_upload_claim_exists_w193.py`.
    *Why:* job 248a8ecf blocked 59 manuscripts that already had folios/mm.*
96. **R96 — Live natives must be identity-safe and `__LOCAL:`-resolved before judge/upload (Rule W-194).**
    `sanitize_studio_items_for_live` runs at Studio build and again in
    `audit_test_wikidata_upload` / `judge_test_wikidata_live_ready` with live
    labels. Person clashes (W-190) and forbidden work UPDATE QIDs (Tikkun
    Chatzot Q2740944) clear `existing_qid`. In-corpus `__LOCAL:` rewrites to
    the target's remaining live Q; dangling P1574 degrades to Q234460;
    in-batch CREATE leftovers stay for W-192. The live-ready rubric must not
    fail those leftovers, and the CLI judge defaults to
    `deepseek-ai/DeepSeek-V4-Flash`. Regression:
    `test_wikidata_live_native_hygiene.py`.
    *Why:* cache still stamped Savoy/Sultan/Kostlitz/Tikkun/Shor live QIDs;
    Kimi scored in-batch `__LOCAL:` as not live-ready.*
97. **R97 — Clash-cleared identifierless persons skip live writes; uncertain duplicates confirm fail-closed (W-195/W-302).**
    After a W-190 strip, identifierless persons are `skipped` (W-154 / W-185),
    not CREATE. DeepSeek confirms only non-identifier matches that survived
    identity gates; clash never reaches the LLM; unsure / fail / `same_item`
    without a shared id skip. Pass 2 binds the first-pass QID and accepts
    foreign updates only with matching approval;
    leftover P50 to a skipped person becomes P2093 on our work. Live-ready
    `skip_for_live` drops them from the written denominator. Never copy test
    Q/P; never UPDATE Savoy Q209579 / Sultan / Kostlitz / Tikkun Q2740944 /
    Shor Q6580025. Regression: `test_wikidata_duplicate_confirm.py`,
    `test_wikidata_person_identity_w190.py`,
    `test_judge_test_wikidata_live_ready.py`.
    *Why:* live-ready still treated clash-cleared name-only people as CREATE
    and pass 2 could MERGE onto foreign live QIDs.*
98. **R98 — Live, test, and dry-run upload progress share one two-step widget.**
    `WikidataUploadSteps` (Step 1 Write items / Step 2 Add connections, Now,
    ETA) MUST render in the progress modal, the upload panel, and the job
    tray for every `upload_target`, including live. Title and badge still
    follow frontend R19 (do not invent live). Per-step counters carry the
    step-local scale tooltip (same contract as the HMO strip, frontend R15).
    *Why:* live www.wikidata.org
    writes showed only the generic `JobProgressInline` bar while
    test.wikidata.org opened the two-step Now/ETA UI.
99. **R99 — Catalog work CREATE skips to a unique allowlisted live title; titles are monolingualtext; implausible millimetres are omitted (Rule W-196).**
    P1476/P1680/P1684 coerce to `monolingualtext` in the mapper and live
    hygiene. Codex P2048/P2049 above 1000 mm omit at emit and hygiene.
    After SPARQL miss, `inlabel` + P31 allowlist may yield one QID.
    Upload skips CREATE/UPDATE and stores `link_qid` for manuscript P1574.
    Persons without an identity PID stay `unsure`. Never UPDATE Q2873224 /
    Q2740944. *Why:* live job `8dbc4090` failed 23 string titles, wrote
    5180 mm, and CREATEd Av HaRachamim beside Q2873224.
100. **R100 — Canonical-source Studio builds run in the 8GB Modal container (Rule W-249 sibling).**
    The canonical assembler holds all ~18.5k durable HMO canonical entities
    plus the full projection in memory — the 512MB web dyno OOM-crashed
    (R14/R15) at "Step 5 of 6: assembling canonical projection" on run
    3494ebf5, killing the build with "Job interrupted" on every attempt.
    `run_job_service` no longer excludes canonical builds from Modal
    dispatch, and the Modal runner executes the canonical assembler
    directly (no legacy shard fan-out) when `source=canonical`.
100. **R100 — Transliteration prewarm MUST isolate cache sessions from the build session (Rule W-197).**
    `execute_studio_build` snapshots MARC dictionaries before prewarm. Prewarm
    reads and writes use short-lived bulk sessions, while external label calls
    run concurrently without a shared `AsyncSession`. *Why:* concurrent cache
    commits and rollbacks expired `RunRecord.marc`; the next ORM access raised
    `MissingGreenlet` and failed the build before item construction.

101. **R101 — Reused work items MUST retain source-backed author links (Rule W-198).**
    A work lookup can find an existing work before the builder sees its author
    evidence. The reuse path and the approved work-QID path MUST attach an exact
    approved `P50` claim, or a safe local target or `P2093` fallback, when the
    work has no author claim.
    The new claim MUST carry the source record reference. The builder MUST NOT
    add a second `P50` or `P2093` claim.

102. **R102 — Linked QIDs MUST not trigger CREATE duplicate blockers (Rule W-199).**
    An `existing_qid` marks an item as a link or update candidate. Duplicate
    evidence and the export audit MUST classify that item as `already_linked`,
    even when a stored verdict contains stale `candidates_found` data. Upload
    identity and ownership checks still apply before an update.

103. **R103 — Work candidates MUST preserve exact links and author identity (Rule W-200).**
    A structured work QID on the same record MUST satisfy related-work rows
    without a local CREATE. Equal titles with different authors MUST use
    separate local work candidates. A source-backed work MUST carry `P50` or
    `P2093`, or the build quality gate MUST reject the export.

104. **R104 — Canonical works MUST retain approved anchor-record authors (Rule W-201).**
    The canonical HMO adapter MUST copy the approved author from the work's
    anchor MARC record into `P50` or `P2093`. The claim MUST carry the NLI
    reference. A legacy merge MUST not be required for author recovery.

105. **R105 — Legacy work projection MUST use approved MARC author matches (Rule W-202).**
    When the normalized author list is empty, the legacy content projection MUST
    use an approved author match from the same MARC record. An unapproved match
    MUST not create an author claim.

106. **R106 — Canonical merges MUST rewrite local references after an ID change (Rule W-203).**
    When a canonical and legacy item merge, the canonical `local_id` wins.
    Every `__LOCAL:<legacy_id>` in statements, qualifiers, and reference
    metadata MUST point to the canonical `local_id` before final local-reference
    resolution. *Why:* Run `(52)` dropped a valid work `P50` claim after a
    legacy Mazal person merged into its canonical HMO person.
107. **R107 — Work author claims MUST use one safe representation (Rule W-204).**
    A safe `P50` target MUST replace a duplicate `P2093` fallback. The retained
    claim MUST keep the removed claim's references and qualifiers. An unresolved
    `P50` MUST yield to `P2093` so the work keeps its source-backed author signal.
    *Why:* Export `(53)` preserved canonical `P50` and legacy `P2093` together,
    which created a blocking author-claim defect.

108. **R108 — Ledger QID hydration MUST not invalidate stored verdicts (Rule W-205).**
    The merged read model MUST keep upload-ledger QIDs in display rows, but it
    MUST mirror only QIDs returned by the current cached duplicate adoption into
    the stable verdict projection. *Why:* Run `48ba6c13` stored 236 verdicts,
    but ledger QIDs changed 177 stable inputs after verification and the table
    rendered those verdicts as `unknown`.

109. **R109 — Person and work claims MUST use role-specific, heading-matched evidence (Rule W-206).**
    A person QID MUST pass the authority-heading check before local references
    resolve it. Manuscript languages MUST NOT become person P1412 claims without
    explicit person-level evidence. A contained work MUST use its own catalogue
    attribution, and a primary MARC author MUST outrank an `(מיוחס לו)` author.
    *Why:* Run `48ba6c13` created one fuzzy scribe QID, one manuscript-language
    P1412 claim, one compiler-as-author claim, and one attributed-author merge.
110. **R110 — Judge failures MUST render as abstain and retain their error (Rule W-207 / W-211).**
    The item read model MUST expose provider and parse failures as
    `ai_verdict.overall="abstain"` with
    `verification_status="provider_error"`, `judge_failure=true`, and a
    retained `verification_error`. Legacy `unknown` and `verification_failed`
    rows MUST normalize on read and in the migration. A changed per-item stable
    fingerprint MUST drop the old verdict; a whole-run build fingerprint MUST
    not invalidate unchanged items. *Why:* Run `48ba6c13` showed nine provider
    failures after a force rebuild even though the items had no validation issues.
111. **R111 — Fingerprints MUST omit volatile metadata and keep semantic dates (Rule W-208).**
    Build and verdict SHA projections MUST remove nested transport timestamps,
    fetch times, request IDs, and audit timestamps. They MUST keep manuscript
    date data and Wikidata time claims. *Why:* rebuild metadata changed SHA
    values for unchanged items and could hide valid verdicts.

112. **R112 — Work authors MUST come from structured source evidence (Rule W-209).**
    Canonical context MUST include approved contents-NER rows before work-author
    sanitation. `WORK_AUTHOR`, content-author, MARC-author, and approved authority
    evidence may create `P50` or `P2093`. A title fragment after Hebrew ל MUST NOT
    create `P2093`. A work with a matched source record and no author evidence MUST
    drop inherited `P2093` claims. Regression: `test_hmo_canonical_wikidata.py`
    and `test_wikidata_studio_works.py`.
    *Why:* run `48ba6c13` produced eight partial works because title fragments became author strings.*
113. **R113 — Wikidata verify rows MUST preserve judge metadata and retry invalid output (Rule W-210 / W-211).**
    Live job snapshots MUST retain the envelope fields required by the review
    table. The judge MUST retry empty or malformed provider responses before it
    exposes an `abstain` provider-error row. *Why:* the live modal showed blank
    metadata and transient provider failures as incomplete verdict rows.
114. **R114 — Publication writes use a sealed Release (Rule W-212, qualified by W-291).**
    The Publication flow is Release → Approval Set → Plan → Dry-run Receipt →
    queued Execution. Its worker records a Write Intent before a remote call
    and a Receipt after the result. The bulk `live` upload is a separate API
    path; it does not require this Release flow. The single-item `live` push
    still returns `410 Gone`. *Why:* the Publication records bind review to a
    snapshot and support recovery of uncertain results; bulk upload does not
    provide the same Publication contract.
115. **R115 — Same-person canonical drafts MUST coalesce before export (Rule W-213).**
    Person drafts that share a strong authority ID merge before item validation.
    The merge unions records, claims, and authority evidence. It rewrites every
    `__LOCAL:` reference to the survivor. A component with different existing
    QIDs MUST remain separate, so the hard collision gate blocks it. The
    Publication target controls are exclusive. The legacy controls appear only
    after the Publication API returns unavailable. *Why:* duplicated HMO person
    nodes with one Mazal ID blocked a build, while both target controls appeared
    in the same Studio page.

116. **R116 — Upload readiness requires identity and connection checks (W-214).**
    Shared ancestor names cannot validate a different person's identifier.
    Publication resolves known local QIDs before it seals the Release.
    Only the explicit `1-nodes` profile defers in-source connections.
    The Release retains deferred claims for review and later publication.
    See [upload readiness](upload-readiness.md).

117. **R117 — The modern review panel must load every API page before it derives counts and action scopes (W-215).**
    Use `fetchAllStudioItems` with compact list rows and the existing build-job wrapper.
    Keep client display pagination and active filters.
    *Why:* the 236-item export showed only 100 items in AI filters and bulk actions.

118. **R118 — PostgreSQL projection keys must use `COLLATE "C"` (W-216).**
    The database order must match Python string order before the release digest accumulator reads the stream.
    *Why:* locale-sensitive order made 236 unique IDs fail the canonical-key check.

119. **R119 — Publication credentials must remain account-bound and target-bound (W-217).**
    Use saved `wikidata` / `wikidata_test` credentials through the authenticated request.
    Encrypt a bounded worker grant for Publish and Resume; reject expired or mismatched grants.
    *Why:* the server-only resolver ignored existing saved bot credentials and blocked every dry-run.

120. **R120 — Publication dry-runs must use `wikidata_publication_dry_run` (W-218).** The request enqueues. The worker reads Wikidata. The UI polls through completion and reads the receipt. *Why:* synchronous dry-runs caused H12 timeouts.

121. **R121 — Restore completed Publication results after refresh (W-219).** Reuse requires current digests and an unexpired receipt. Explicit cache override queues fresh checks. Failed plans remain failed. *Why:* active-job-only restore hid completed progress and repeated slow checks.

122. **R122 — Convert review decisions to entity statuses (W-220).** The read API maps `approve` to `approved` and `reject` to `rejected`. An absent decision returns `pending`. *Why:* raw decisions caused a schema error after approval.

123. **R123 — Require explicit foreign QID consent (W-221).** Each consent binds the entity key, QID, remote revision, and entity digest. The worker checks these values again. *Why:* the HTTP command omitted the consent that the core requires.

124. **R124 — AI recommendations require explicit curator approval (W-222).** The report binds current evidence and the Plan. The worker performs no write. *Why:* an AI verdict must not become foreign QID consent without a curator decision.

125. **R125 — Reference-only items require an explicit identity choice and never become writes.** The dry-run reads the sealed QID directly. It does not run generic identity reconciliation. *Why:* a connection to an existing item does not require an update to that item (W-223).

126. **R126 — Automatic resolution separates identity from claims and excludes uncertainty from approval.** *Why:* a report with zero human-review requests must not hide unresolved identities (W-224).

127. **R127 — Publication AI calls release transactions and isolate cache failures.** *Why:* a slow model response must not invalidate the Release session (W-225).

128. **R128 — Parallel AI assessments use isolated sessions and durable completion checkpoints.** *Why:* speed must not weaken checks or leave orphan tasks (W-226).
129. **R129 — A failed Publication worker must leave a resumable execution.**
   The execution worker marks a queued or running Execution as `paused` before
   it reports a failure. The summary read reconciles an older failed worker job
   that left the Execution running. The UI shows the saved progress, error, and
   Resume action. Recovery never creates a new write intent automatically.
   *Why:* a missing production column stopped the worker before its first item,
   while the UI reported `running` forever (W-227).
130. **R130 — Automatic resolution separates checked actions from assessment.**
   In `blocked` mode, the job retains checked CREATE and reuse actions. An
   owned update is not retained automatically; it goes to assessment (W-302).
   Other non-retained actions also enter the assessment flow. A blocked-item
   sweep can defer an action before the two independent AI checks. The policy
   never supplies foreign update consent. The Studio requests `blocked` mode;
   the API defaults to `full` when the caller omits the scope.
   *Why:* an AI review of every already-safe item delayed a small blocked-item decision.

131. **R131 — A studio GET on a cache miss enqueues and answers 409 without fingerprint work.**
   The full `GET /{run_id}/wikidata-studio` endpoint checks the cache row first.
   On a miss (or force_rebuild) it enqueues the build job and raises the 409
   build-in-progress detail immediately. It never loads the 18.5k canonical
   snapshots or the MARC rows just to log a fingerprint — that ran on every
   polling page load and R14-crashed the 512MB web dyno while a Modal build
   was running (run 3494ebf5). A build that failed in the last 15 minutes
   returns `studio_build_failed` with that job id. The page keeps the
   studio view and shows the job. It must not replace the page with the
   sentence "Wikidata Studio build is running in the background."

132. **R132 — Build progress carries a per-phase `steps[]` plan with honest sub-progress.**
   `wikidata_studio_build_job._build_progress` emits one `steps` entry per
   phase (`done`/`running`/`pending`); only the running phase carries record
   counts, and a phase change resets the record counters so the next phase
   never shows a stale "record N of N".    After the entity load, "fingerprinting canonical entities" counts the
   entities while the fingerprint is built. Assembling the canonical projection
   reports one rising item count across seven passes (preparing entities,
   native items, merging
   records, claims, local references, validation, serialising). The step
   sends `0/N items` as soon as assembly starts. When that count finishes,
   the step names the next activity and starts that count at 0: writing
   QuickStatements, each export-quality check, adopting known duplicates,
   and saving items. Each activity locks a countdown from its first samples.
   The countdown can run over. The whole build counts down from the measured
   1 h 26 min of run 3494ebf5 job `536c0b8c`, scaled by the entity total.
   Every step
   carries a short description of its work. Loading records, transliteration,
   and provenance mining each report a rising count (Rule W-259). The count
   never moves backwards (Rule W-259). A phase with no callback still shows
   an indeterminate pulse.

133. **R133 — A canonical Studio build resumes a dropped connection from the last finished batch (Rule W-261).**
   The build commits its read transaction before the entity read. Each batch
   keeps `entities` and `last_id` on the job resume object. The job retries
   that cursor at most 3 times. A cancel and a missing-canonical `ValueError`
   do not retry. The record counter shows finished records. A failed progress
   write does not stop the publisher. The Modal function and the web wait
   budget are 24 hours, and CPU phases run in a worker thread so the
   heartbeat continues. *Why:* run 3494ebf5 job `5964799c`
   died at 18524/18524 while the tray stayed on 10001, and the loaded
   entities were only in process memory.

134. **R134 — The export quality gate must see audited holders and distinct records (Rule W-262).**
   A holder name is resolved, explicitly abstained, or the build fails.
   A `Family, Given` name abstains as a private collector.
   Two manuscripts that each own the same MARC shelfmark and a distinct
   catalog id keep that id on the designation label.
   A work whose title matches the record title keeps the record author as
   P2093. *Why:* run 3494ebf5 job `89a2decf` failed with 317 gate findings.

135. **R135 — P3959 identifies an item but does not establish ownership
    (W-270, superseded by W-302).** Foreign-created manuscripts need the
    same exact-QID curator approval as other foreign items.
    *Why:* 16 project manuscripts (created by a former project member) were
    planned as `block (present_foreign)` in release f0992dbf.
136. **R136 — A blocked item with no resolution path is swept
    deterministically (W-270).** Before assessment the automatic job routes
    blocked entities without `existing_qid`: a shared strong identifier,
    including P3959, goes to the AI dual judge,
    and a label-only match defers out of the Release with a reason. The sweep
    never accepts a community item implicitly. Plan actions carry
    `reconcile_method` (migration `0051`) and blocked payloads carry
    `our_statements`/`entity_label` so the accept drawer can show a claims
    diff. *Why:* the 107 unexecuted blocks had no designed path — "Resolve
    with AI" left them needing attention forever.

137. **R137 — A publication worker must survive its own infrastructure
    (W-271).** Every gateway boundary call runs under a time budget (write
    600 s, reconcile 300 s, fetch/read-back 120 s). A write timeout becomes
    `outcome_unknown`, not an automatic retry; execution workers
    re-run on a fresh session when the database connection dies (bounded
    attempts); the Modal `mhm-jobs` app exposes `GET /healthz` naming
    missing secret keys and a 401 dispatch logs the `MODAL_JOBS_TOKEN`
    remediation. *Why:* the 2026-10-17 passes wedged five times on hung
    writes and dead connections, and two secret rebuilds killed dispatch.
138. **R138 — Stale `absent` plans must not create duplicates
    (W-272/W-302).** A new Plan rechecks absence and ownership. A CREATE
    preflight that finds any existing target blocks and requires a fresh Plan;
    it never converts the action to UPDATE. *Why:* the cache planned 1,038 creates beside items the pass
    itself had created the day before (2026-10-17).
139. **R139 — Every MARC field has a deliberate Wikidata fate, recorded and
    measured (W-275).** `converter/wikidata/marc_field_map.py` is the one
    table: each field maps to named properties, or is held as evidence, or is
    declared out-of-model. No field is silently absent. The coverage harness
    (`scripts/marc_wikidata_coverage.py`) measures per-field and per-property
    coverage against that table and exits non-zero when coverage regresses;
    CI runs it on an in-repo fixture. A holding library is `710` → `P195`
    (collection), never `P50` (author) — a library is not an author.
    *Why:* the 2026-10-18 audit of 897 matched items found `710` documented as
    `P50` at 0% (it should have been `P195`), `100$a`/`700$a` authorship at 0%,
    and nine catalog-only fields carrying real data with no recorded fate.
140. **R140 — Identity and linked-tag MARC channels are complete (W-276).**
    `035$a` falls back into the same P3959 identity channel when `001` is
    absent; the agency prefix and `-Aleph` suffix are stripped, and anything
    unrecognised fails closed to no control number rather than an invented one.
    A MARC `880` is not a field of its own — `880$6` names the tag it mirrors,
    and its subfields project as that tag (the romanized form reaches
    `marc_880` / `marc_880_name`, which the label tier already reads). An
    `880$6` that cannot be parsed is left in raw columns. *Why:* records with
    no `001` were unjoinable, and all 25 `880` rows in the 17th-century corpus
    were dropped despite carrying the ALA-LC romanized title.

141. **R141 — A coverage measurement must prove its join works before it
    reports 0% (W-277).** A projected work reference is `__LOCAL:<local_id>`
    while the work is filed under `<local_id>`; the join normalises both
    sides via `work_key`. Property share counts each PID once per record, so
    a work shared by many manuscripts cannot inflate it past 100%. Tests pin
    both. *Why:* the first harness reported `100$a`/`700$a` at 0% against
    real 89.5%/45.9% (prefix mismatch), and `P1476` at 167% (per-work
    counting) — a false 0% is indistinguishable from a broken join.
142. **R142 — Read the field that holds the data; a gate must not hide a
    filled one (Rule W-281).** `958$a`/`958$b` now feed `script_type`/
    `script_mode` (P9302 5.4% → 73.7%); `957$a` feeds `colophon_text` after
    its `קולופון:` **label** is stripped at ingest (P1684 0.9% → 62.8%) —
    the Rule W-72 placeholder guard is untouched and still rejects
    `בסופו קולופון` / `קולופון המחבר` / `(קולופון 4)`; P921's gate is a
    *verified QID* rather than an explicit `primary` marker (2.3% → 50.9%),
    with `Jews`/`Judaism` and unresolvable terms still withheld; genres
    that name their Wikidata concept directly now project without a second
    assertion, while `Illustrated works` stays gated (15.1% → 27.8%).
    Unmapped traditions (`פרובנצלית`/`מערבית`/`קראית`) fail closed for lack
    of a verified QID (R8). *Why:* four properties were far below what the
    catalogue holds — an unread column or a gate rejecting evidence it
    already had, not a data gap. Five others are genuinely corpus-capped
    (`P1071` has zero source rows) and must not be chased.


- **R143 — One transcription claim per property, with the catalogue
  reference.** `_merge_transcription_statements` (`hmo_canonical_wikidata.py`)
  collapses per-fragment P1684/P1922/P3132 claims (one per colophon or scribal
  intervention from the HMO stage) into a single claim per property — joined
  with `" | "` and capped at 4000 chars, catalogue-note placeholders dropped before the
  join (Rule W-72 filter), NLI reference attached. W-296 used fingerprint salt
  `hmo-wikidata-v16`; W-300 advances it to `hmo-wikidata-v17`. *Why:* a manuscript carrying 62 inscription claims
  pushed its P31 past the judge's 40-statement projection and 111 items failed
  AI verify for "no instance of" that was present (run 47e03437, Rule W-286).

- **R144 — The English description builder romanises or omits Hebrew holder
  fragments (enforcement of Rule W-70).** `_build_manuscript_description`
  passes a Hebrew `holding_institution_name` through
  `english_label_for_hebrew(..., allow_algorithmic=False)` — a verified
  romanisation ("ורונה" → "Verona") is used, otherwise the fragment is
  omitted; the he description keeps the Hebrew form. *Why:* two run-47e03437
  items shipped English descriptions quoting Hebrew names ("…, ורונה"),
  and an ugly consonantal romanisation is worse than a clean omission.

- **R145 — The drawer accept binds the QID on the merged item (Rule W-288).**
  `apply_wikidata_item_override` maps `accepted_foreign_qid` → `existing_qid`
  when absent, so verify/export/judge paths see the curator's binding, not
  only the review view. *Why:* four adopted persons kept failing the
  duplicate axis as CREATEs after the curator had accepted their QIDs
  (run 47e03437).

- **R146 — Reconciliation is batched and step-1 is sharded (Rule W-290).**
  The upload pre-warms the reconciler cache (one `VALUES` SPARQL per 40
  identifiers, works included), shares one reconciler per process, and fans
  step-1 writes out to Modal shards (default 80 items/shard, configurable via
  `MHM_WIKIDATA_UPLOAD_SHARD_SIZE`) whose merged state feeds the step-2
  finisher; the drawer accept map
  (`accept_by_local_id`) reaches `upload_items`. *Why:* run 47e03437's
  dry-run projected 15 h at 1.3 items/min on per-item SPARQL in one process.

- **R147 — The bulk live upload API is restored (Rule W-291).** The upload
  route and job parameters accept `live` and require the curator's Settings
  credential. The single-item live push remains retired. The compatibility
  panel lists `live`, but disables submission for both `test` and `live`.
  Publication remains a separate, sealed workflow; bulk upload does not
  require its Release, Receipt, or Execution. *Why:* the former retirement
  blocked the two-pass bulk path for run 47e03437.

- **R148 — Sharded upload ownership, P2888 work identity, ledger persistence
  on reconciled skips, and new/verified scope filters (Rule W-292).**
  `run_wikidata_upload_shard` authenticates per-slot `WikidataUploader`
  instances once per shard and `_get_authenticated_user()` reads the logged-in
  WBI session. P3959 does not establish ownership (W-302);
  `prewarm_reconciler_for_items` and `_reconcile_for_upload`
  reconcile works by exact `P2888` HMO Wikibase URI first and
  `_apply_uncertain_duplicate_confirm` treats a shared live `P2888` as an
  exact identifier match while passing author + description context (with
  2-attempt retry and prompt memo) to the LLM confirm; live label+description
  collisions adopt owned QIDs or skip cleanly; `upload_items` records
  reconciled `updated`/`exists`/`skipped` QIDs into `wikidata_qid_ledger`;
  `update_existing=False` and `ai_verified_only=True` scope step-1 while
  pre-seeding `created_qids` for `__LOCAL:` resolution; and
  `trim_studio_list_item` + `resolveWikidataItemDataStatus` mark
  identifierless persons `local_only` and newly created items `updated`.
  *Why:* job `b4905cb6` (239 items) skipped 50 own persons as foreign, 72
  `P2888`-matched works as unverified, 66 works as contextless LLM `unsure`,
  32 identifierless persons in the `new` filter, and failed 1 owned work on a
  label+description collision.

- **R149 — MARC 942 shelfmark labels, manuscript codex P31, homonymous work
  separation, Ktiv P361, 100$c/700$c & role qualifiers, 500/740 folio works,
  exact-year dates without circa, place/script roles, and 581/title-page/colophon
  fidelity (Rule W-294).**
  `_extract_942_holdings` pairs `942$a/$x/$c/$z` with `710$a/$e` (`current owner`),
  setting `P217` to the current shelfmark (`Ms. 2473`, `Ms. EVR I 726`,
  `Ms. Kaufmann A 315`) rather than the `090$a` microfilm number (`F 28726`,
  `F 51052`, `F 12658`) and formatting `labels.en` as `<942$a>. <city>, <country>. <942$z>`;
  `_determine_instance_type` emits `P31 = Q123172729` (`manuscript codex`) for
  multi-leaf codices and `Q720106` (`scroll`) for scrolls; `ledger_key_for_item`
  and `reconcile_work_by_label_and_author` separate homonymous work titles by
  `P2888` and `P2093`/`P50` author while `_add_contents` retains `100/245` works
  alongside `500` works; manuscripts emit `P361 = Q118384267` (`Ktiv`) with
  `P3831 = Q60474998` (`digitized collection`); `100$c`/`700$c` join onto `$a`,
  `(ממנו)`/`(אליו)`/`former owner` map to `P3342` with `P3831` role qualifiers
  (`Q10359183`/`Q28008314`/`Q136357543`) + former `P217` shelfmark, and `?` adds
  `P1480 = Q30230067` (`possibly`); folio-prefixed `500$a` works and `740$a`
  analytical titles project to `P1574` with `P958`; `P571` omits `P1480 = Q5727902`
  (`circa`) on exact years and attaches Hebrew dates via `P1932`; `751$e = related place`
  uses `P3831 = Q127695525` (`place of attestation`); `"באיטלקית באותיות לטיניות"`
  emits `P282 = Q8229` (`Latin script`) without false `ItalianScript` `P9302`; and
  `581$a` bibliography (`P528`), `957$a` colophon folios (`P7416`), and `500$a`
  title-page inscriptions (`P1684` + `P3831 = Q1339862`) are preserved. Build
  rollups pre-index summarized nodes once per pass, and sharded uploads
  batch-prefetch full `wbgetentities` payloads (`prefetch_entities_for_upload`),
  warm creator ownership via `list=usercontribs` (`warm_ownership_cache`),
  share caches across slot uploaders (`share_caches_from`), skip `_rate_limit()`
  on unchanged `exists` items, and bypass LLM confirm on owned ledger works.
  *Why:* Prof. Gila Prebor's audit of `Q141747170`, `Q141747098`, and `Q141175895`
  against Ktiv MARC records identified conversion gaps. Her ninth point requires
  a full-corpus audit and correction report. Separate performance defects caused
  2,423-item uploads to take 7+ hours.

- **R150 — Source scope and qualified meaning survive every projection (W-296).**
  Preserve named unresolved scribes without identifierless person items.
  Keep distinct person roles and folio ranges. Keep author and genre evidence
  on the matching work. Preserve each distinct title, author, and folio occurrence
  in the final P1574 claims (W-305). Reject image-only codex inference. Preserve exact dates
  and distinct references. The user chose separate manuscript/work entities.
  *Why:* the full letter exposed losses and false claims after the first audit pass.
- **R151 — A local audit report is a proposal, with explicit review cases (W-296).**
  Export every source record/QID, catalog-status notes, recent item outcomes,
  and the three review classes. A work review proposal retains revision and claim IDs.
  Keep `corrected_qids` empty until a separate write and live read-back establish correction.
  *Why:* successful jobs and selected-field checks previously overstated completion.
  Details: [Gila audit completion](gila-audit-completion.md).
- **R152 — An owned label/description collision preserves the current language label.**
  On an owned manuscript, retry the write with its original label for the
  conflicting language and retain the proposed title as an alias. WBI must use
  `LanguageValues.set(lang, None)` to remove a conflicting description; an empty
  string does not remove it. Do not invent a suffix for live labels. A foreign
  or unidentified target is not retried. *Why:* ten project manuscripts failed
  because their Hebrew title and description duplicated a sibling item's pair.

- **R153 — The record-author fallback covers the main work or the record's sole content work (W-300).**
  A secondary 500/740/contents-NER work keeps its own responsibility evidence
  (W-296: the Etz Chayim selection must not inherit Bagi). When the record
  projects no 100/245 main work and the contents-NER work is its only content
  work, the record author attributes it, and the author-scoped work key keeps
  same-title works with different record authors separate. Colophon field
  labels (`קולופון:` on 957/590/500 pieces) are stripped at ingest before the
  W-72 apparatus filter so colophon year, Hebrew year, and scribe survive.
  *Why:* the W-296 restriction also removed the fallback from studio sole-work
  records (same-title works merged and lost their record association), and the
  labeled 500/590 colophon pieces were dropped whole (colophon-only production
  years and Hebrew years were lost).

- **R154 — Bind authorization and preserve source folio evidence (W-302).**
  Foreign live updates require exact-QID curator approval. Publication also
  binds revision and entity digest, and requires a fresh Plan when CREATE finds
  a target. Pass 2 binds the first-pass target and current foreign approval.
  Publication rechecks its execution authorization before the remote write.
  Bulk upload rechecks persisted approval for a foreign write. Neither check
  is atomic with the Wikidata write; a later revocation can race the write.
  Bulk live work P31 and applicable author/source checks fail closed. Ingest retains
  distinct repeated-title folios, but title-only projection can suppress later
  P1574 claims. *Why:* identity is not permission, and retained source evidence
  does not guarantee complete projection.

- **R155 — Publication preserves work source identity and bounds main sends.**
  Work source fields are digest-bound and cannot change in automatic projection.
  Record-scoped remote identity requires the same source record set. The gateway
  checks work author/source identity and requires verified non-deprecated
  remote written-work P31 values before UPDATE. Main WBI writes use one attempt without redirects; a confirmed CSRF
  rejection permits one separately authorized retry. Test-wiki remapping can
  write stubs during preparation or confirmation outside that send check.
  Local approval and remote writes are not atomic.
  *Why:* a source match is not interchangeable with a title match, and an
  ambiguous write or approval change must not be treated as a safe resend.

- **R156 — Owner-only updates require exact manuscript evidence (W-303).**
  Bind each target to its exact live ledger mapping and one record in the
  selected run. Require exactly one local and one remote `P3959`, each equal
  to the source control number and ranked `normal` or `preferred`. Reject
  works, persons, local references, generic `P1574=Q234460` claims,
  foreign consent, ambiguous targets, and unverifiable creators. Run serially
  without shards, and never write ledger mappings. A dry-run needs the live
  credential and reports eligibility, not permission or a guaranteed future
  write. A live audit failure stops the job after the item outcome; the remote
  write may already have succeeded and requires verification before retry.
  Do not remove claims for absent properties or use `REPLACE_ALL`. With built
  `P31`, block a proposed property when a remote claim is unmatched. Preserve
  existing labels, descriptions, ranks, and references; reject metadata
  conflicts. Local snapshots and post-write audit records are not atomic with
  the remote write.
    *Why:* a QID or catalog identity alone cannot authorize a safe update.

- **R157 — Preserve source reference blocks and reject unproven grouping (W-304).**
  Keep complete blocks through build, merge, cache, Publication, deferred links,
  and writes. Reject inconsistent views and old flat lists with multiple snaks
  at the applicable safety gates. A fresh-source marker cannot certify old data.
  Test wiki requires verified namespace and remapping evidence. See
  [reference blocks](reference-blocks.md) for lower-level and UI limitations.
  *Why:* flat snaks cannot establish which source supplied each statement.

- **R158 — Preserve source identity and expose each unverified fact (W-305).**
  Work occurrences retain author and folio scope. Approved targets cannot override
  a source author conflict. Canonical aliases cannot redirect one legacy identity
  to several targets or erase a conflicting public QID. Preserve script wording,
  separate catalogue codes from prose, and defer uncertain person/place roles.
  Historical proposals preserve rank, language, source blocks, and valid scope.
  Bind each proposal to the exact revision and digest. A local pass cannot close
  a live defect or authorize a write.
  *Why:* the 897-record audit exposed losses beyond the earlier selected checks.

- **R159 — Owner preview restores summaries before detail (W-306).**
  Request the bounded upload history without results.
  Fetch one selected job and check its owner and preview mode again.
  *Why:* complete historical results can prevent the preview from display.

- **R160 — Historical repair execution follows W-307.** Persist the exact intent
  before the POST. Recheck current MARC and the owner. Stop after uncertainty.
  *Why:* a local proposal cannot prove a remote correction or a safe resend.

- **R161 — Historical colophon wrappers require exact source equivalence (W-310).**
  Permit only normalized doubled quotes and one outer quote pair with an optional period.
  Preserve the exact retained text, source, language, rank, folio, and role checks.
  *Why:* the Sukkah duplicate retained transport wrappers after quote normalization.


- **R162 — Preserve credited names on new P50 (W-311).**
  Retain the source P2093 literal as P1932 and preserve all source evidence.
  *Why:* the Pancieri conversion lost the exact name required by the identity gate.

- **R163 — Clean exact colophon wrappers after overrides (W-312).**
  Require one unique source-exact scoped claim and combine complete reference blocks first.
  *Why:* a source upload restored old malformed duplicates.

- **R164 — Preserve approved foreign manuscript P31 ranks (W-313).**
  Use one exact existing active P31 rank without changes to its value, qualifiers, or metadata.
  *Why:* the native preferred rank blocked twelve safe additive updates.

- **R165 — Keep optional prose inside the build lifecycle (W-314).**
  Accept a strict optional boolean and retain progress and heartbeat through the complete job.
  *Why:* the source cache completed while the optional phase had no live progress.


- **R166 — Preserve the complete source in pass two (W-315).** Use
  `build_deferred_link_payload`; require P31 and retain every resolved source fact.
  *Why:* A partial P1574 payload removed another valid work relation.
- **R167 — Count receipts separately from AI review (W-316).** Count each row
  once and refresh after new terminal live uploads and AI verify jobs.
  *Why:* Adopt receipts and blocked rows produced misleading pending/new counts.
- **R168 — Bind P50 audit proof to the exact source (W-317).** Use one approved
  identity per control number and heading; preserve uncertain parts and names.
  *Why:* A name match alone cannot establish a public author identity.

- **R169 — Stop obsolete cursor walks (W-318).** Check freshness before and
  after each page. Retain complete pages for the current load.
  *Why:* Old full-table reloads consumed connections after a newer load superseded them.

170. **R170 — Source person choices remain scoped and reference only (W-320).** Require the exact canonical fingerprint, source identity hashes, and unique public identifier proof. Skip public person writes and global ledger changes. See [the choice contract](person-identity-choice.md).

171. **R171 — Single-item reads use exact SQL rows (W-321).** Keep the full detail payload for one local ID. Retain a small reference-only flag on the table. *Why:* a full-corpus detail read exceeded the web memory quota.
172. **R172 — A completion packet retains every source case and current proof.** Separate manual review, supported repair, and unchecked evidence. Require a current revision for facts and corrected-QID receipts. *Why:* a successful transfer or old receipt cannot certify all nine email requirements. See [the packet contract](gila-completion-packet.md).
173. **R173 — Normal owned updates retain one current retrieval per identical citation (W-323).** Preserve distinct source metadata and uncertain dates. Append-only paths skip another copy without a replacement. See [the retrieval contract](reference-retrievals.md).

174. **R174 — Every existing write needs creator proof (W-324).** Ignore old approvals. Reject unknown creators and foreign creators. Preserve reference-only reuse. *Why:* a curator exception violated the user's unconditional policy.
175. **R175 — Person descriptions exclude generated role lists (W-325).** Preserve source comments and specific biographies. *Why:* joined per-role comments became truncated public descriptions.

176. **R176 — Source associations need original occurrence proof (W-326).** Flat agreement does not prove an original field association. *Why:* source and public comparisons can repeat the same parser defect.
177. **R177 — Source choices require current proof and a new item review (W-327).** Keep source gaps and unchecked passages separate from verified public claims. *Why:* a public read cannot close an unconsumed note.
178. **R178 — Delayed repairs retain exact state and creator IDs (W-328).** Reuse Publication intents and `next_attempt_at`. *Why:* a lost response must not cause a blind resend.
179. **R179 — Author promotion retains distinct sources (W-329).** Compare compatible occurrences before an optional credited-name qualifier. *Why:* early promotion split one author into two claims.
180. **R180 — Source-review views bind run and item (W-330).** Reset local state when the scope changes. Ignore results after unmount. *Why:* a late save must not affect a different run with the same local ID.
181. **R181 — Source choices retain record and page scope (W-331).** Preserve unrelated claims, historical scope, rank, and complete sources. *Why:* one reviewed passage cannot authorize a change to another record.
182. **R182 — Source candidates use the public builder facade (W-332).** Verify the read in a fresh interpreter. *Why:* an earlier builder import masked a cycle.
183. **R183 — Repair audit operations must fit the existing column (W-333).** Store `repair_retry` for a deferred send. Keep the full state in JSON. *Why:* the 18-character execution state exceeded the 16-character audit column.
184. **R184 — The Studio restores only its own Publication profile (W-334).** Filter `latest` by `mhm-wikidata`. *Why:* a newer operator repair must not replace the Studio Release.

185. **R185 — New public items pass the final CREATE checks (W-335).** Apply the shared semantic gate before login. Recheck identity immediately before the write. A conflict or lookup failure requires review. *Why:* a direct uploader caller could bypass the bulk checks; person conflicts could return false absence.
186. **R186 — An unresolved current shelfmark cannot use microfilm fallback (W-336).** Withhold P217 and the shelfmark portion of the designation until source review proves the current value. Apply this rule in both projections. *Why:* ambiguous 942 values could cause field 090 microfilm data to become the current shelfmark.
187. **R187 — Catalogue codes cannot contain entity IDs (W-337).** Block P528 values that consist of a public QID. Retain the source and stale edit for review. *Why:* six old positional work edits overwrote catalogue codes after the statement order changed.
188. **R188 — Automatic repair retries retain the exact execution (W-338).** Respect saved dates and a finite wait limit. Stop on unknown outcomes or changed proof. *Why:* repeated manual starts did not complete the deferred reference repairs.
189. **R189 — Local candidates retain partial scope and require current proof (W-339).** A positive can avoid a remote probe; a miss cannot prove absence. An owned item may reference a verified foreign target. The mirror cannot authorize an edit to that target. *Why:* local data and permission have different lifetimes.
190. **R190 — Bound SQL scope reads for a capped discovery (W-340).** Batch saved scopes in groups of 500 and retain fresh candidates from completed queries beyond the cap. *Why:* a request cap must not leave one SQL read per planned query.
191. **R191 — Canonical measurements retain all curator state (W-341).** Use the production override serializer and keep the measurement read-only. *Why:* the partial serializer omitted source choices, person choices, and accepted reference targets.
192. **R192 — Page canonical measurement inputs (W-342).** Read full snapshots in UUID pages of 50 within one read-only repeatable-read transaction. *Why:* a large result stopped the audit before the quality gate.
193. **R193 — Foreground repairs require one exact confirmation (W-343).** Bind the complete reference corrections on one item to its target, revision, payload, and short lifetime. Validate every change. Permit one attempt through a separate Publication profile. Keep the automatic retry runner closed to this mode. *Why:* the interactive API exception cannot become an unattended batch.

194. **R194 — A due saved retry remains eligible after a slow commit (W-344).** Resume the same execution within the finite budget. Retain all current proof checks. *Why:* a commit outlasted the server delay, and the automatic runner stopped before its next attempt.

195. **R195 — Automatic reference repairs remain sequential and restart from exact plans.** Bind the ordered QIDs and actor to one locked state directory. Reuse the existing Publication execution and saved retry date. Use the limit for the selected repair path. Stop before another item after changed evidence, a foreign target, or an uncertain outcome. *Why:* automatic continuation must retain the source, creator, revision, and resource guards. See [Sequential reference repairs](reference-repair-queue.md).

196. **R196 — A service delay retains exact recovery (W-345).** Preserve typed lag fields in the existing intent detail. Show the current item and saved retry date. Use a finite 24-hour default. Return a resumable pause at expiry. Keep all write guards.

    *Why:* The old queue hid the WDQS delay and stopped after one hour. See [Sequential reference repairs](reference-repair-queue.md).

197. **R197 — The repair plan does not grant repair authority.** Read bounded saved rows through project access. Require a build token for the next page. Report public proof as unchecked. Keep all mutations in the normal Studio and Publication controls. *Why:* a local inventory cannot prove source identity, creator authority, or public completion.

198. **R198 — The local queue control preserves the reviewed reference scope.** Require its exact manifest, local key, Origin, consent, and existing queue lock. Keep project access, creator proof, and maxlag in the normal queue. Reject another start after an uncertain checkpoint. *Why:* an operator control must not widen the repair scope or repeat a delayed write.

199. **R199 — Production reference controls require an administrator and a durable backend job.** Keep private exact plans in Postgres before each write. Recheck current authority and use a direct Postgres lease across hosts. Hide all controls from other users. *Why:* a local process and loopback key cannot implement a production administrator control.

200. **R200 — Live repair progress counts confirmed outcomes only.** Separate the queue, active work, and a service delay. Keep private plans out of the public summary. Clear protected state after access denial. *Why:* a live display must not imply a write or lose confirmed progress after a network error.

201. **R201 — Read-only recovery checks never grant write authority.** Honor the saved retry date and `Retry-After`. Require a successful probe before the backend retries confirmed maxlag. Keep the snapshot scan separate from confirmed repairs. *Why:* brief lag recovery does not verify a public edit or make saved evidence current.

202. **R202 — Resume a blocked item only from a verified repair (W-346).** Match the next item, the saved exact result, and the successful foreground receipt for the same run and actor. Reject an unresolved intent. Save the recovered checkpoint before the queue advances. *Why:* an old plan stopped the queue after an interactive edit completed the item.

203. **R203 — Check for brief recovery near the lag limit (W-347).** Use 30 seconds when a confirmed probe reports lag above the edit limit by at most one point. Use 60 seconds for all other results. Honor longer server delays. *Why:* a one-minute interval can miss a short recovery window.

204. **R204 — Bound the Studio views on the web dyno (W-348).** Read saved counts for the run overview. Use the paginated table above the sidebar size limit. Skip the canonical scan after a verified enrichment change. *Why:* full-view requests can exhaust memory on the web dyno.

205. **R205 — Use one lag limit for the administrator reference queue (W-349).** Apply 100 to the probe and edit. Report 100 in the status API. *Why:* a probe with a different limit can hold the queue when the edit would proceed.

206. **R206 — Estimate completion from recent confirmed results.** Use the newest quarter of the job's elapsed time. Include delays. Require a complete window and confirmed progress. *Why:* inherited results and incomplete timestamps can give a false rate.

207. **R207 — Resume a preflight stop from the same item (W-350).** Keep the completed prefix. Repeat the prior-write and fresh evidence checks. Require a later verified receipt at a newer base revision before accepting the known legacy rejection. *Why:* stale type errors can block a new exact repair.

208. **R208 — Retry a creator check after a timeout (W-351).** Save a five-minute retry time before any edit plan exists for the item. Keep the completed prefix and repeat the checks for the same item. The timeout must come from the creator check.

209. **R209 — Recover an unconfirmed reference edit by proof (W-352).** Compare the live result with the saved plan. Bind the check to the original intent. Record its receipt before the queue advances. The check has no edit capability.

210. **R210 — Preserve the original lag response for Studio edits (W-353).** Use maxlag 50 for Studio writes. Retain the server delay for a confirmed rejection. Continue the same Publication execution after the saved date.

211. **R211 — Use the Studio job limit for manuscript audit freshness (W-354).** Verify the source before live reads and before the worker saves the report. *Why:* the 25-second web limit stopped the production audit.

212. **R212 — Rebuild stale sources before an audit retry (W-355).** Show the rebuild progress and start the new audit only after the canonical build succeeds. Read the private job detail when the audit leaves the active list.

213. **R213 — Keep the source statement for known stale catalogue edits (W-356).** Withhold the six exact stored patches. Keep their review findings and the hard check for QIDs in P528.

214. **R214 — Save reviewed claim hashes in remaining reference plans (W-357).** Supply `source_sha256` before the queue saves a plan. Compare the same proof before a write.

215. **R215 — Check the audited source in the repair preparation worker (W-358).** Keep the creator check before enqueue. Verify the MARC fingerprint, target, and Studio build in the worker.

216. **R216 — Add the exact sourced Troki author link (W-359).** Verify the linked manuscript, the existing work evidence, and the author authority. Limit the release to one P50 on Q141175530.

217. **R217 — Keep an Execution active while a worker holds a lease (W-360).** A worker can finalize only after active write leases end. Limit the writer count by the current work and database pool capacity.

218. **R218 — Preserve lag delays during item preparation (W-361).** Apply the Studio limit and retain the server delay on the item read before an edit. The worker can schedule a retry for a confirmed rejection.

219. **R219 — Confirm a repair against the new revision (W-362).** Apply the original revision check before the edit. Confirm the exact claims and creator at read-back.

220. **R220 — Retain the verified case after a repair (W-363).** Keep the case in the total after the current public claim passes the source checks. Pin an automatic repair to the audit revision.

221. **R221 — A Kimi result needs independent source proof (W-364).** Bind the result to the audit, MARC hash, authority IDs, and public revisions. Repeat creator and evidence checks before Publication. *Why:* The one-click job skipped open cases that needed a source identity check.

222. **R222 — Identify the client in Wikidata candidate searches (W-365).** Send the project User-Agent with its contact URL. *Why:* Wikimedia rejected generic client headers, and the Kimi stage lost access to candidate evidence.

223. **R223 — Keep exact source proof independent of Kimi (W-366).** Retry invalid model responses within a fixed limit. Require one exact catalogue and authority match before an automatic edit. *Why:* Invalid model responses stopped evidence checks, and the place parser missed source records that name a place and one jurisdiction.

224. **R224 — Check the exact source occurrence before an automatic link (W-367).** Match a missing work link to one Ktiv-qualified public title with compatible source authorship. Use GND only when it confirms both MARC life years. Repeat the checks before publication and during audit.

225. **R225 — Pace public evidence reads (W-368).** Share the request schedule across the batch. Wait for the server retry delay before the next read.

226. **R226 — Preserve other claims during scoped manuscript publication (W-369).** Use the scoped update even when the repair includes P31 or a deferred-link property.

227. **R227 — Count each MARC role once (W-370).** Bind scribe evidence to the same full MARC fields used in both audits. Keep the release and creator checks.

228. **R228 — Verify published scribe links through independent authority evidence (W-371).** Honor the VIAF retry delay. The alternate authority requires the exact catalogue name and dates.

229. **R229 — Require exact authority evidence for dated roles (W-372).** Match the complete MARC name and both life dates. Keep the existing claims. Check the first creator of the item before each write.

230. **R230 — Use exact MAZAL personal authority evidence (W-373).** Check the person's current J9U ID, the preferred heading, and the stated life dates. For a scribe, also check the authority citation and the catalogue reference.

231. **R231 — Verify the catalogue association with MAZAL (W-374).** Require the exact control number and authority ID in NLI Alma SRU. Match one occurrence to the preferred name and the stated role. Preserve the first-creator check for writes.

232. **R232 — Continue the read-only audit when an inherited claim ID prevents a repair (W-375).** Keep the reference in the audit count. Require an exact target claim ID in each write proposal.

233. **R233 — Verify alternate MAZAL names and limit repairs to the proven role (W-376).** Require an exact catalogue association and a unique source occurrence. Use the sole exact work for an added author with no work title. Keep each distinct source-supported scribe and its sources.

234. **R234 — Keep the evidence for each verified scribe (W-377).** Check the exact MARC role, the authority, and each required citation. Bind a reviewed date case to the exact manuscript and person.

235. **R235 — Bind a reviewed colophon to the exact scribe and manuscript (W-378).** Require the exact MARC source and the cited identity. Keep the correction on a deprecated exemplar attribution.

236. **R236 — Bind an external scribe item to its reviewed authority (W-379).** Check the live person record, the name authority, and the exact MARC scribe note before a link.

237. **R237 — Check the exact scribe identity and the source note (W-380).** Match the MARC occurrence and the complete note. Reject the link when a known incorrect authority ID has an active rank.

238. **R238 — Preserve the signed name and folio scope (W-381).** For a reviewed discrepancy, require the signed name or documented folio in the exact qualifier. Check all reviewed citations before the audit verifies the case.

239. **R239 — Check person names before public CREATE (W-382).** Search each proposed label and alias in its language after the authority checks. A match or an invalid result blocks CREATE. This catches people without the proposed authority IDs.

240. **R240 — Require the exact reviewed person entry (W-383).** For the approved catalogue route, require the reviewed URL, Hebrew name, and manuscript scope. Hold CREATE when any duplicate check returns a match or fails.

241. **R241 — Check reviewed variants of a catalogue entry (W-384).** Keep the exact URL and source scope. Check aliases, query variants, and biography fragments in batches of at most 64. Stop CREATE when any check finds a candidate or fails.

242. **R242 — Retry interrupted GND reads (W-385).** Retry a transport error twice. Require valid authority evidence. Keep the same rule in the [bulk people repair](gila-people-batch.md).

243. **R243 — Compare current holding labels in Unicode NFC (W-386).** Compare the source and live labels in NFC. An equivalent label requires no edit.
244. **R244 — Keep reviewed authority proof during VIAF outages (W-387).** Require the exact MARC role, citation, and live authority IDs. A fresh VIAF response takes precedence.

245. **R245 — Require exact author scope and review for public Studio CREATE (W-388).**
     Use the MARC main author only for the matching main title. Keep unauthored works with their records. Require a reviewed Publication and repeat the CREATE checks before the write.

246. **R246 — Refresh audit counts after verified repairs (W-389).**
     The page requests a new live audit when the server finds a verified write after the last audit began. Display counts from the latest completed report.

247. **R247 — Combine duplicate drafts for a reviewed work occurrence (W-390).**
     Require the corresponding legacy and source-scoped IDs, one source record, and equal ranks and qualifiers. Keep both sets of references.

248. **R248 — Use the same reviewed MARC roles in the build and audit (W-391).**
     Match the source record and evidence before the builder adds the role.
     Require a matching letter occurrence for an ambiguous sender role.

249. **R249 — Preserve reviewed former-owner evidence and reject a known wrong identity (W-392).**
     Check the reviewed authority ID and folio on the public statement.
     Apply the same scoped exclusion in both builds, the audit, and the repair plans.

250. **R250 — Require exact person and role proof before projection (W-393).**
     Match the authority file to the exact MARC person. Check the specific copy and role before each item link.
     Apply the proof check before identity merges and after overrides.
     *Why:* valid-format identifiers attached to a different person entered the public build.

251. **R251 — Verify MARC 710 former owners with the shared proof rule (W-394).**
     Check the exact owner role, manuscript, independent person authority, and any cited owner shelfmark.
     Keep unresolved personal entries in the audit. Check institutional and current owners as holdings.

252. **R252 — Bind a reviewed MARC 710 former owner to one copy (W-395).**
     Check the reviewed MARC 710 field, the evidence for the copy, and the independent person authority.
     Require a city in `$x` when the reviewed Ktiv entry records a country in `$c`.
     *Why:* the former rule rejected the country in catalogued personal owner entries.

253. **R253 — Restore reviewed MARC 700 former-owner claims from the proof (W-396).**
     Check the exact personal heading and public provenance note for the copy.
     Use the reviewed qualifiers and citations after the builder applies overrides.
     *Why:* a valid owner can still have a false shelfmark or an unsupported citation.

254. **R254 — Reject a disproved authority match after source choices (W-397).**
     Bind the rejection to the project person and the exact MAZAL ID.
     Remove the incorrect ID and its old approval evidence before publication.

255. **R255 — Check the exact BnF identifier for a reviewed person (W-398).**
     Bind the review to the exact MARC fields, copy evidence, and authority property.
     Check the BnF identifier for duplicate items and conflicts before public creation.

256. **R256 — Reject conflicts with exact source proof (W-399).** A resolved MARC 942 controls the canonical designation. A known public contradiction keeps the fact open. *Why:* A correct value can coexist with a stale microfilm number or a conflicting claim.

257. **R257 — Keep the corpus preview read-only on Wikidata.** A preview cannot resolve a write credential, rebuild the Studio cache, send an edit, or attach to an active write job. *Why:* An administrator must be able to inspect candidates without authorizing publication.

258. **R258 — Verify complete MARC fields only with current proof (W-399).** The packet accepts an unambiguous 001 identity or an exact single-subfield 957 proof. Additional subfields or stale public revisions keep the field open. *Why:* A checked claim does not prove that the rest of a MARC field is correct.

259. **R259 — Preserve an exact person role without a name-only identity (W-400).** An original 700 occurrence can support a named unknown former owner. It cannot support a new person QID or an inferred whole-manuscript role. *Why:* An unresolved authority does not make an attested role absent.
