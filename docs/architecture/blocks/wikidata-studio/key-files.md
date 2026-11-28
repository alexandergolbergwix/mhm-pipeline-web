# Wikidata Studio — Key files

> Up: [Wikidata Studio](README.md)

| File | Purpose |
|---|---|
| `backend/app/publication/reference_repair_queue.py`, `backend/scripts/run_gila_reference_queue.py` | Sequential reference repairs, exact plans, one-process lock, explicit service delays, and normal durable retries (R195–R196) |
| `backend/tests/unit/test_wikidata_creator_only.py` | Mandatory creator proof, stale approvals, invalid caches, and safe QID references (W-324) |
| `backend/converter/wikidata/reference_retrieval.py` | Current reference selection; preserves distinct sources and ambiguous dates (W-323) |
| `backend/converter/wikidata/work_candidates.py` | Source eligibility, citation word boundaries, and explicit policy reasons |
| `backend/app/pipeline/wikidata_person_authority_proof.py` | Checks the exact MARC person, role, and authority in sequential and sharded builds |
| `backend/converter/wikidata/reviewed_owner_authority.py` | Binds published former-owner identities to their exact names and manuscript scope |
| `backend/app/pipeline/wikidata_reviewed_710_owners.json` | Records exact reviewed MARC 710 owner cases and independent person authorities |
| `backend/app/pipeline/wikidata_gila_completion.py`, `backend/scripts/export_gila_completion.py` | Complete source-case inventory, nine-point report, and current receipt checks |
| `backend/app/pipeline/wikidata_local_refs.py` | Local target resolution and explicit evidence for deferred unknown-text occurrences |
| `backend/app/pipeline/wikidata_studio.py` | Glue: DB rows → desktop builder input; fingerprint; override application; item serialisation + label enrichment; `local_id_for_item` |
| `backend/app/pipeline/hmo_canonical_wikidata.py` | HMO Wikibase read-back → native Wikidata item adapter; CN-indexed summarized-node rollup onto manuscript/person/work (Rule W-117); `PUBLIC_WIKIDATA_ENTITY_TYPES` gate; `filter_public_wikidata_items` / stale-cache detection (W-118); label hygiene + work evidence (W-120); MARC 245 / known-QID work recovery (W-121); approved author recovery for canonical works (W-201); safe single-representation work author normalization (W-204); role-specific work-author sanitation with approved NER context (W-206 / W-209); browseable P2888/P973 Item:Q bridge (W-122); recover trusted person IDs before W-154 omit (W-188); coalesce same-identity persons before export (W-213) |
| `backend/converter/wikidata/property_mapping.py` | HMO link helpers (W-122), known-work aliases, time formatting, and `FreshSourceReference` constructors with live namespace evidence (W-304) |
| `backend/converter/wikidata/item_models.py` | Native statements, explicit source reference blocks, semantic snak identity, and block merge validation (W-304) |
| `backend/converter/wikidata/quickstatements.py` | Reference validation and QuickStatements block serialization; comments identify omitted unsafe statements (W-304) |
| `backend/converter/wikidata/catalog_notes.py` | Shared filter for NLI workflow + scholarly catalog notes that must never become P1684 / P1922 (W-72 / W-122 / W-171 / W-172) |
| `backend/converter/wikidata/catalog_references.py` | Separate explicit catalogue codes from bibliography text and validate catalogue QIDs (W-305) |
| `backend/converter/wikidata/isbd_title.py` | ISBD `245` title/subtitle split (Rule W-171) |
| `backend/converter/wikidata/work_link_specificity.py` | P1574 specificity ladder — megillah vs Bible/Tanakh; RELATED_WORKS alias must not defeat piyyut block (W-171 / W-173) |
| `backend/converter/wikidata/hmo_wikidata_pq_mapper.py` | Project Wikibase / ontology → public Wikidata P/Q allowlist (Rule W-100); P1476/P1680/P1684 as monolingualtext (W-196) |
| `backend/app/pipeline/hmo_wikidata_projection.py` | Fail-closed adapter accepting only exact HMO manuscript URIs and unambiguous local QIDs for Wikidata projection |
| `backend/app/pipeline/wikidata_item_views.py` | Merged read model: cache + overrides + ledger QID + upload audit + cached QID adoption + live value-label gloss + stale-sanitized AI verdict; only probe-adopted QIDs enter the stable verdict projection (W-131 / W-169 / W-205) |
| `backend/app/pipeline/marc_verify_context.py` | `load_run_control_numbers`, scoped MARC reads, and immutable source context (W-132/W-308) |
| `backend/app/pipeline/wikidata_verify_fixture.py` | Lean eval-agent fixture + `release_wikidata_verify_heap` (W-131/W-132); ships `local_reference_targets` so the judge can resolve `__LOCAL:` targets (2026-10-04) |
| `backend/app/pipeline/wikidata_item_merge.py` | Apply curator overrides onto serialised item dicts (carries `ai_verdict` for sticky-full, W-171) |
| `backend/app/pipeline/wikidata_item_verify.py` | Persist AI verdicts to `WikidataItemOverride` after verify streams |
| `backend/app/pipeline/wikidata_duplicate_probe.py` | Batched Action-API duplicate check; linked-QID classification; work `inlabel`+P31 allowlist probe (W-139 / W-190 / W-196 / W-199) |
| `backend/app/pipeline/wikidata_duplicate_confirm.py` | Fail-closed DeepSeek confirm (W-195); work allowlisted P31 may keep `same_item` for skip+`link_qid` (W-196) |
| `backend/app/pipeline/wikidata_local_refs.py` | Resolves `__LOCAL:` targets; drops orphan bare-QID P3342; drops redundant Q234460 (Rules W-138 / W-170 / W-171) |
| `backend/app/pipeline/wikidata_live_native_hygiene.py` | W-194 / W-196: clear false live QIDs; coerce monolingualtext; omit implausible P2048/P2049; rewrite `__LOCAL:` |
| `backend/app/pipeline/wikidata_verify_evidence.py` | Multi-source evidence packs: MARC slice, per-claim `claim_sources` provenance, offline `value_labels`, VIAF/Mazal/HMO channels |
| `backend/app/pipeline/wikidata_verdict_cache.py` | Verdict fingerprints, claims-fingerprint sticky-full helpers, volatile-metadata stripping, legacy judge-failure normalization, schema `w182_v1` (W-171…W-175 / W-207 / W-208) |
| `backend/app/migrations/versions/0038_unknown_judge_failures.py` | Historical migration that converted provider-failure verdicts to `unknown` rows (superseded by W-211) |
| `backend/app/migrations/versions/0039_public_abstain_provider_errors.py` | Convert legacy `unknown` / `verification_failed` rows to `abstain` with provider-error status and a marked, reversible migration (W-211) |
| `backend/app/pipeline/wikidata_verify_scope.py` | Shared verify cache partitioner + sticky-full (W-167 / W-171) |
| `backend/app/pipeline/wikidata_canonical_enrichment.py` | Merge legacy MARC/authority claims onto canonical Studio items (Rule W-125); recover trusted person IDs before the W-154 omit gate (W-188); coalesce connected same-identity person drafts and rewrite local references (W-213); normalize duplicate work author claims (W-204) |
| `backend/app/pipeline/wikidata_qid_ledger.py` | Global `wikibase_entity_mappings` ledger (`wikidata:` keys) — adopt + idempotent upload |
| `backend/app/pipeline/wikidata_export_quality_gate.py` | Build-time ERROR-only export quality gate before cache upsert; source-backed works must retain one safe P50 or P2093 representation |
| `backend/app/publication/core.py` | Deep module with `prepare`, `advance`, and `read`; seals Release, Approval Set, Plan, Receipt, Execution, and write journal without a transaction across remote I/O |
| `backend/app/publication/sql_repository.py` | Normalized persistence, keyset reads, collision Findings, and leased Execution Actions for Publication state |
| `backend/app/publication/runtime.py` | Studio source adapter; resolves known local targets, retains explicit deferred claims, and reports `source_current` |
| `backend/app/publication/gateway.py` | The only Publication seam for reconciliation, mutation compilation, write, and ambiguous-result recovery |
| `backend/app/publication/wikidata_gateway.py`, `credentials.py` | Production Action API gateway and the target-bound server credential factory. No HTTP route or job payload receives a plaintext token. |
| `backend/app/publication/repository.py`, `types.py`, `digests.py`, `testing.py` | Publication repository protocol, immutable domain types, canonical digest helpers, and deterministic test seams |
| `backend/app/models/publication.py` | ORM rows for immutable Releases, approvals, Plans, Execution Actions, Write Intents, Receipts, and audit journal |
| `backend/app/migrations/versions/0040_publication_core.py` | Creates normalized durable Publication state; identity assertions remain non-unique so collisions become Findings |
| `backend/app/schemas/publication.py`, `backend/app/routers/publication.py` | Typed run-scoped Publication HTTP commands and cursor reads; editor writes and viewer reads use run access checks |
| `backend/converter/transformer/extent.py` | Single MARC 300$a extent parser — sums leaf sequences, reads page/gematria units, fails closed (Rule W-140) |
| `backend/app/pipeline/marc_llm_extract.py` | Span-grounded tier-1 extraction of owner/place/material from MARC provenance prose; proposals only (Rule W-140) |
| `backend/scripts/check_wikidata_export_quality.py` | Read-only compact audit of work identity, author, language, quote, validation, linked-QID handling, and export-field failures (W-199) |
| `backend/app/pipeline/wikidata_gila_audit.py` | Source comparison, three review classes, catalog-status evidence, and revision/claim-scoped work review proposals (W-296) |
| `backend/app/pipeline/wikidata_gila_facts.py` | Source fact comparison against final native and live claims, with distinct local and live review outcomes (W-305) |
| `backend/app/pipeline/wikidata_gila_repairs.py` | Non-executable historical reference and colophon proposals with revision, digest, rank, language, scope, and source-exact wrapper checks (W-305, W-310) |
| `backend/scripts/local_measure_verify.py` | Read-only local build/verify; `--gila-audit` writes the full-run local proposal report without an AI judge (W-296) |
| `backend/converter/wikidata/marc_field_map.py` | The MARC field → Wikidata target table (W-275): one deliberate fate per field — `map` / `evidence` / `out_of_model` — plus per-field and per-property coverage targets; source of the WP8 ledger |
| `backend/scripts/marc_wikidata_coverage.py` | Coverage harness (W-275): parses a MARC TSV, joins claims by P3959 (`--projected` / `--claims` / `--live`), prints the per-field table against the targets, exits non-zero on regression or `--fail-below-target` |
| `backend/app/pipeline/marc_ingest.py` | MARC ingest/normalisation — `035$a` falls back into the P3959 identity channel when `001` is absent (W-276); MARC 880 resolves as its linked tag (W-276) |
| `backend/scripts/audit_test_wikidata_upload.py` | Test upload live-readiness audit; reference blocks remain unverified for live readiness (W-304); identifierless persons `skip_for_live` (W-195) |
| `backend/scripts/judge_test_wikidata_live_ready.py` | LLM live-readiness judge: deterministic audit + eval-agent `wikidata_test_live_ready` on natives (never copy test Q/P); `skip_for_live` excluded from written denominator (W-195) |
| `backend/app/pipeline/wikidata_studio_build_job.py` | Background build job (`wikidata_studio_build` kind) — `reconcile=False`, threadpool canonical build (W-119); catches `JobCancelledError` and finalizes `cancelled` at phase/record boundaries (W-236), never overrides a mid-mining cancel with `succeeded` |
| `backend/app/pipeline/wikidata_studio_batches.py` | Sharded-build loaders: CN keyset listing, streamed byte-identical fingerprint, per-slice `IN`-query inputs, `shard_slices` chunking |
| `backend/app/pipeline/wikidata_studio_build_shard.py` | Modal shard runner, native payload transport, conflict-checked evidence merge, and orchestrator tail (W-236 / W-304) |
| `backend/app/pipeline/wikidata_item_row_views.py` | `wikidata_studio_item_rows` views: build-time replace, lazy backfill from the cache blob, SQL keyset `page_wikidata_items`, streamed row iterator for exports (W-247 pattern) |
| `backend/app/models/wikidata_studio_item_row.py` | Per-item review read-model row per `(run_id, approved_only, source)` — indexed columns + full payload JSONB |
| `backend/app/migrations/versions/0047_wikidata_item_rows.py` | Creates `wikidata_studio_item_rows` |
| `backend/app/pipeline/wikidata_deferred_payload.py` | Complete source payload for pass two; preserves resolved facts and complete references (W-315) |
| `frontend/src/utils/wikidataItemDataStatus.ts` | Shared receipt states and exact upload counts (W-316) |
| `frontend/src/utils/wikidataReviewRefresh.ts` | Run/source-bound terminal job tracker for silent review refresh (W-316) |
| `backend/app/pipeline/wikidata_upload.py` | `resolve_upload_mode` / `upload_target`, `_prepare_for_upload`, person identity gate (W-190), work skip+`link_qid` (W-196), fail-closed work identity and QID-bound pass 2 (W-302), `UploadOutcome` |
| `backend/converter/wikidata/uploader.py` | Real `WikidataUploader` — mandatory creator proof without a foreign exception (W-324); Rule-38 guards + `allow_live` / moratorium; `is_bot` via `mark_as_bot` (default false, W-181); test-wiki remap; leftover snaks refuse the write; `partition_unresolved_local` / session `created_qids` (W-191 / W-192); quantity/time exists-match (W-193); adopt-on-conflict + datatype-keyed maps + MHM stub reuse + holder/live gloss stubs + item-write adopt (W-182 / W-183 / W-186 / W-187 / W-189); existing owned labels survive label/description conflicts (R152) |
| `backend/converter/wikidata/test_wiki_compat.py` | Remap live P/Q to test entities by label+datatype; `(live_pid, value_type)` map keys; conflict-id parse; holder/live gloss; leftover list for W-186 refuse (W-189) |
| `backend/app/routers/wikidata_studio.py` (`_build_native_items`, `studio_dict_to_native_item`) | Upload natives from Studio cache (W-181); cache-miss rebuild fallback |
| `backend/app/pipeline/wikidata_existence.py` | Action API `wbgetentities` alive check + labels + ownership classify + QID-bound foreign accept |
| `docs/wikidata-data-access.md` | Wikidata:Data_access API map + MHM write-policy matrix (Rule W-99) |
| `backend/app/pipeline/wikidata_upload_job.py` | Two-pass upload job; owner-only binds exact ledger targets to selected-run manuscripts and runs serially without partitioning local references (W-303); test-wiki writes tag plain live item values as explicit wikidata.org URLs (`_tag_explicit_live_items`) |
| `backend/app/pipeline/wikidata_actions.py` | Prefab AI-agent actions (`audit_wikidata_item`, `autofix_from_wikidata`) for the eval-agent verify modal |
| `backend/app/pipeline/wikidata_autofix_apply.py` | Merge high-confidence AI fixes into override PATCH fragments |
| `backend/app/pipeline/wikidata_entity_compare.py` | Fetch live Wikidata entity + build Studio-vs-live diff rows |
| `backend/app/pipeline/wikidata_live_enrich.py` | Attach `wikidata_live` compare snapshots to items that carry a QID (autofix input) |
| `backend/app/pipeline/work_title_match.py` | Work-title normalization / variants for Mazal work matching |
| `backend/converter/wikidata/item_builder.py` | Public compatibility facade: orchestration, reconciliation, and legacy exports only; shared work-title attribution parsing (W-206) |
| `backend/converter/wikidata/item_models.py` | Shared `WikidataItem` / `WikidataStatement` data structures |
| `backend/converter/wikidata/manuscript_projection.py` | Manuscript identity, catalog, digital-access, note, and evidence-gated related_works → P1574 (Rule W-114) |
| `backend/converter/wikidata/manuscript_metadata.py` | Labels, instance types, language, physical description, and provenance projection |
| `backend/converter/wikidata/content_projection.py` | Contents, genre, canonical-subject projection, exact work-QID relinking, approved author recovery from MARC matches, and primary-author precedence (W-198 / W-200 / W-202 / W-206) |
| `backend/converter/wikidata/semantic_policy.py`, `work_author_claims.py` | Generic source-evidence policy and safe work-author claim selection before the export gate |
| `backend/converter/wikidata/person_linking.py`, `person_projection.py`, `role_normalize.py` | Role-safe manuscript links (paren/quote MARC relators), authority-backed person construction, and explicit person-language claims (W-206) |
| `backend/converter/wikidata/work_projection.py` | Work creation, author-aware deduplication, labels, and source-backed author links (W-198 / W-200) |
| `backend/converter/wikidata/work_candidates.py` | Source-aware MARC 500/505/NER eligibility decisions and compact evidence |
| `backend/converter/wikidata/property_mapping.py` | P/Q constants, WPM role map, discouraged P31 set, condition/fragment vocabulary, verified KNOWN_WORK_QIDS (Rules W-26/W-71/W-98/W-114) |
| `docs/wikidata-manuscripts-data-model.md` | Code contract from WikiProject Manuscripts + DS paper |
| `backend/converter/wikidata/property_labels.py` | Verified human labels for static QIDs and projected PIDs (review/evaluator gloss + test remap search/CREATE, including P1680 subtitle) |
| `backend/converter/wikidata/item_validator.py` | The moat layer: ~20 checks, ERROR-severity issues block approval and writes |
| `backend/converter/wikidata/reconciler.py` | SPARQL dedup lookups; `ReconciliationUnavailableError` fail-closed contract |
| `backend/converter/wikidata/quickstatements.py` | QuickStatements v2 exporter (gated download runs `_prepare_for_upload` first — R10) |
| `backend/app/routers/wikidata_studio.py` | All endpoints: build, gated QS, reconcile, upload, push, export/import, diagnostic CSV, overrides, compare, AI-verify; isolated bulk transliteration cache prewarm (W-197); `_apply_cached_qid_adoption_to_native` (W-177) |
| `backend/app/routers/wikidata_labels.py` | Batch `GET /wikidata/labels` — lazy live label lookup, 3-tier cached (process dict → `inference_cache` kind `wikidata.label`) |
| `backend/app/models/wikidata_studio_cache.py` | `WikidataStudioCache` — one row per `(run_id, approved_only)`, fingerprint-keyed build result |
| `backend/app/models/item_override.py` | `WikidataItemOverride` — curator diff + `approved` + `ai_verdict`/`ai_verdict_at` |
| `frontend/src/routes/WikidataStudio.tsx` | Studio page: modern review table (default) + legacy sidebar/table toggle; `useProjectEvents` → job-tray live progress |
| `frontend/src/components/wikidata/WikidataItemsPanel.tsx` | Orchestrator: Review zone (status line, scope pill, Rebuild, AI verify/autofix/approve toolbar, always-visible review table), Publication panel, compatibility upload hub after API unavailability, collapsed Advanced area (skip-cache, upload scope, exports/import, data-source switch), drawer, verify + upload progress modals; **Approve all visible** → `wikidata_item_bulk_approve` job |
| `backend/app/pipeline/studio_item_bulk_approve.py` | Shared HMO/Wikidata bulk-approve core (versioned overrides) |
| `backend/app/pipeline/studio_item_bulk_approve_job.py` | Background worker for Studio bulk approve |
| `frontend/src/components/wikidata/WikidataItemTable.tsx` | HMO-parity review table with a labelled search field, filters, badges, pagination, and direct record editing |
| `frontend/src/components/wikidata/WikidataItemDetailDrawer.tsx` | Per-item drawer with labelled multilingual overrides, one-row Hebrew aliases, compare, reconcile, verify/autofix, and push |
| `frontend/src/components/wikidata/WikidataUploadPanel.tsx` | Compatibility upload hub: lists `dry_run`, `test`, and `live`, but enables submission only for `dry_run`; pre/post AI verify controls and upload progress (W-291) |
| `frontend/src/components/wikidata/WikidataOwnerPreview.tsx` | Owner-only dry-run controls, job attachment, item and deferred-connection outcomes (W-303) |
| `frontend/src/components/wikidata/WikidataUploadProgressModal.tsx` | Upload progress modal (tray View / Rule W-141): two-step bars + Now/ETA (W-192), target-aware title + sticky badge, counts strip, per-item table, cancel |
| `frontend/src/utils/wikidataUploadOutcomes.tsx` | Shared upload outcome tally/table helpers (panel summary + progress modal) |
| `frontend/src/components/shared/UploadOutcomeBadge.tsx` | Shared upload-outcome pill (HMO + Wikidata) |
| `frontend/src/components/wikidata/` | Also: `ItemValidatorBadge`, `ItemApprovalBadge`, `WikidataComparePanel`, `WikidataVerificationModal`, data-status + AI verdict badges |
| `frontend/src/api/wikidataStudio.ts` | Typed API client; `STUDIO_MAX_PAGE_SIZE` (500); `fetchAllStudioItems` walks opaque keyset cursors over `GET /wikidata-studio/items/page` (per-item rows read model) |
| `frontend/src/api/publication.ts` | Typed client for Release prepare, commands, cursor reads, and audit |
| `frontend/src/components/wikidata/WikidataPublicationPanel.tsx` | Default test/live Release target selector (test by default; live requires canonical source), result actions, direct record editing, and a 50-row Publication entity page; enables the compatibility panel after a prepare request returns 404/405/410 |
| `frontend/src/components/wikidata/WikidataPublicationControls.tsx` | Hard UI gates for Review, pre-publication checks, Publish, Resume, and Cancel, with included and omitted result counts |
| `frontend/src/routes/WikidataPublicationAudit.tsx` | Cursor audit route for immutable Publication evidence |
| `frontend/src/utils/wikidataItemDataStatus.ts` | `new` / `will_update` / `updated` posture helper |

`WikidataItemsPanel.tsx` loads all compact API pages through `fetchAllStudioItems` (W-215).
`frontend/e2e/wikidata-complete-scope.spec.ts` tests complete filter and action scopes.

`backend/tests/test_publication_postgres_order.py` checks PostgreSQL source order and duplicate rejection (W-216).

[Existing items without updates](../wikidata-studio/reference-only.md) lists the prepare contract, projection, executor, UI, and tests.

[Automatic resolution](../wikidata-studio/automatic-resolution.md) lists the worker, evidence cache, structured verdict, subset, and tests.

| `frontend/src/components/wikidata/WikidataBlockedActionDrawer.tsx` | Blocked-item accept drawer (W-270): remote item + claims diff, reuse without updates / accept & update (sealed consent) / leave out |
| `backend/app/migrations/versions/0051_plan_reconcile_method.py` | `publication_plan_actions.reconcile_method` — how the target was found (W-270) |

| `backend/app/pipeline/wikidata_colophon_cleanup.py` | Source-exact colophon cleanup after overrides; complete reference blocks and unique scope (W-312) |

- `backend/app/pipeline/wikidata_person_identity_choice.py` validates source-scoped public person proofs. Migration `0054_person_identity_choice` stores each reviewed proof.

See [Gila implementation files](gila-key-files.md) for the source-choice, coverage, MARC, bibliography, and exact-repair extensions.

The [repair plan](repair-plan.md) lists its backend router, typed client, separate page, and tests.

The [local reference-repair UI](local-reference-repair-ui.md) lists its separate operator server, browser controls, and tests.

The [administrator backend repairs](admin-reference-repairs.md) page lists the protected router, worker, lease, seed, role gate, UI, and tests.

The [live progress view](live-reference-progress.md) lists the typed client, status hook, progress component, and tests.
