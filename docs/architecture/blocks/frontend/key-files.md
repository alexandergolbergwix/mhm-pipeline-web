# Frontend — Key files

> Up: [Frontend](README.md)

| File | Purpose |
|---|---|
| `frontend/src/main.tsx` | Entry: QueryClientProvider, BrowserRouter, `initTheme()`, mounts `LiquidGlassCanvas` once behind the UI |
| `frontend/src/App.tsx` | Flat route table — public routes + `<ProtectedRoute>`-wrapped authenticated routes; calls `useAuth((s) => s.bootstrap)` on mount |
| `frontend/src/routes/` | One page component per route (`RunDetail` immediate redirect to HMO Studio, `StageExtraction`, `StageRdf`, `HmoStudio`, `WikidataStudio`, `ResearchAssistant`, `admin/*`, …) |
| `frontend/src/routes/ResearchAssistant.tsx` | Chat + canvas Research Assistant at `/runs/:runId/linked-data-explorer` (Rule W-228) |
| `frontend/src/lib/canvasState.ts` | AG-UI reducer + `humanizeAgentError` (Rule W-231) |
| `frontend/src/routes/LinkedDataExplorer.tsx` | Compatibility re-export of `ResearchAssistant` |
| `frontend/src/routes/RunOverview.tsx` | Professor-facing run landing page: truthful stage status, recommended next step, workflow grouping, and separate research tools |
| `frontend/src/api/client.ts` | The only fetch wrapper: `api.get/post/put/patch/del`, `ApiError`, CSRF double-submit header, HTML-fallback → login redirect |
| `frontend/src/api/*.ts` | One typed client per backend resource, exported as a namespace object (`RunJobs`, `Extraction`, …) |
| `frontend/src/stores/auth.ts` | `useAuth` Zustand store — user, bootstrap/login/logout |
| `frontend/src/stores/runJobs.ts` | `useRunJobs` Zustand store — job map, 2 s poll loop, monotonic `refreshSeq` guard, merge-not-replace active poll (keeps terminal snapshots), `selectActiveJob` helper |
| `frontend/src/stores/theme.ts` | `useTheme` — color scheme, `initTheme()` |
| `frontend/src/hooks/useApprovalStore.ts` | Polling entity store for AI Extraction (fast/slow poll + ETag + `mhm.entities.refreshed` listener) |
| `frontend/src/hooks/useRunJobAttachment.ts` | Attach a page to an in-flight background job (attach-on-mount, fingerprint-guarded sync) |
| `frontend/src/components/jobs/JobProgressInline.tsx` | Outer + nested progress bars for build/verify/upload jobs; per-step strip + `(overall)` label + tooltips when the payload carries `steps[]` (Rules W-106 / W-113) |
| `frontend/src/components/jobs/JobStepsStrip.tsx` | Shared `steps[]` strip + tooltip texts for `JobProgressInline` and `JobTray` (frontend R15) |
| `frontend/src/components/jobs/JobTray.tsx` | Global tray; nested sub-bar when `sub_total > 0` (W-113); `wikidata_upload` uses `WikidataUploadSteps` for every target; other `steps[]` jobs get the shared strip + `(overall)` counter label |
| `frontend/src/hooks/useVerifyJob.ts` | Verify-job lifecycle: attach/poll/session hydration, global-tray upsert, rollback on enqueue reject, and Continue from resumable interrupt (W-130) |
| `frontend/src/utils/verifyResume.ts` | `resumeOfferFromJob` / Continue button label (Rule W-130) |
| `frontend/src/api/judgeModels.ts` | `GET /api/judge-models` — tier-1 judge list for verify modals |
| `frontend/src/components/Tier1ModelSelect.tsx` | Shared tier-1 judge dropdown + `useTier1Model` hook |
| `frontend/src/utils/fetchVerifySession.ts` | Job-row snapshot fallback for multi-dyno session hydration |
| `frontend/src/hooks/useReportDerivedIds.ts` | `useReportDerivedIds` / `useReportFilteredEntities` — fingerprint-guarded child→parent reporting |
| `frontend/src/utils/renderStable.ts` | `jobFingerprint`, `idsFingerprint`, `useLatestRef`, `EMPTY_SET` — the render-stability toolkit |
| `frontend/src/utils/throttledProgressRefresh.ts` | Throttle silent mid-run reloads for bulk approve / verify |
| `frontend/src/utils/studioUploadProgress.ts` | Patch review-table rows from live upload `item_outcome` / `recent_item_outcomes` (no full-table flicker) |
| `frontend/src/cache/extractionCache.ts` | User-scoped SWR entity cache + `EXTRACTION_ENTITIES_REFRESH_EVENT = "mhm.entities.refreshed"` |
| `frontend/src/components/glass/` | Design system: `Glass`, `GlassPill`, `LiquidGlassCanvas`, `LiquidGlassSurface`, `liquidGlassMath`, `glassMapCache` |
| `frontend/src/components/extraction/`, `authority/`, `wikidata/`, `hmo/`, `research/` | Feature component families (Rule W-16 / W-31 review surfaces; `research/` holds the Base44-style signal charts, live EDA dashboard, GFM table/markdown parser, maps, and networks) |
| `frontend/src/components/wikidata/WikidataItemDetailDrawer.tsx` | Studio item drawer: labelled multilingual overrides, one-row Hebrew aliases, foreign-modify accept (W-99), push/reconcile, HMO Wikibase Item:Q link (W-122) |
| `frontend/src/components/wikidata/WikidataItemTable.tsx` | Searchable result list with a labelled record search and direct item editor entry |
| `frontend/src/components/wikidata/WikidataUploadSteps.tsx` | Two-step Wikidata upload bars (Now + ETA; Rule W-192); per-step counter tooltips explain the step-local scale |
| `frontend/src/components/wikidata/WikidataOwnerPreview.tsx` | Owner-only dry-run controls, progress, scope and result tables; does not patch upload status (W-303) |
| `frontend/src/utils/formatJobEta.ts` | Shared remaining/elapsed time labels for job progress |
| `frontend/src/api/wikidataStudio.ts` | Typed Wikidata Studio client incl. `accept_foreign_modify` override fields |
| `frontend/src/api/publication.ts` | Typed Publication commands and cursor reads; a prepare response can contain a queued job before it contains a Release |
| `frontend/src/components/wikidata/WikidataPublicationPanel.tsx` | Owns the default test/live target choice, polls the prepare job, then exposes Release review and bounded Publication cursor pages; enables compatibility controls only after API unavailability |
| `frontend/src/components/hmo/HmoPublishConfirmationDialog.tsx` | Shared accessible confirmation gate before a single HMO entry is published or updated |
| `frontend/src/components/hmo/RuleVerificationPanel.tsx` + `HmoItemRuleBadge.tsx` + `HmoItemRuleVerdictCard.tsx` + `frontend/src/api/ruleVerify.ts` | Rule-based verification surface: summary/per-entity views (server-paginated drill-down; page resets on filter change), per-user blocking rules, approve-by-filter, drawer card via `results/entities/{local_id}` (hmo-wikibase-studio rule-verify.md) |
| `frontend/e2e/fixtures/*.ts` | Deterministic `page.route()` backend mocks per feature |
| `frontend/vite.config.ts` | `@` → `src/` alias; dev proxy `/api` → `localhost:8000` |
| `frontend/vitest.config.ts` | jsdom env, `tests/setup.ts` shims, excludes `e2e/**` |
| `frontend/playwright.config.ts` | Chromium-only, auto-starts Vite dev server, 3 local / 2 CI workers |
| `docs/testing.md` | Canonical three-layer test-pyramid documentation |

- [Publication dry-run jobs](../wikidata-studio/publication-dry-run-job.md) — asynchronous checks, progress, cancellation, and receipt refresh (W-218).

Publication restore (W-219) includes completed job progress and errors. The current plan can be reused; explicit cache override queues fresh checks.

[Publication consent](../wikidata-studio/production-publication.md) requires an explicit checkbox per foreign QID and fresh worker checks (W-221/W-302). The accept drawer `WikidataBlockedActionDrawer.tsx` shows the claims diff per blocked row and offers reuse / accept & update / leave out (W-270). `WikidataItemDetailDrawer.tsx` displays approval only when the saved QID matches the current target, and changes it only after a successful save.

[AI review of blocked Publication items](../wikidata-studio/publication-ai-review.md) lists the route, job, evaluator, report component, and tests (W-222).

[Existing items without updates](../wikidata-studio/reference-only.md) lists the prepare contract, projection, executor, UI, and tests.

[Automatic resolution](../wikidata-studio/automatic-resolution.md) lists the worker, evidence cache, structured verdict, subset, and tests.

The Wikidata Publication controls show the next action, included/omitted result
counts, and keep manual actions in a disclosure. The AI review panel labels
automatic and advisory results separately. The item drawer keeps source wording
separate from editable multilingual values and uses explicit field labels.

The [upload state helpers](../wikidata-studio/upload-counts-and-resolution.md) are `wikidataItemDataStatus.ts` and `wikidataReviewRefresh.ts` (W-316).

The Wikidata item drawer, Publication controls, blocked-action drawer, and AI review remove foreign-edit authority (W-324).

| File | Purpose |
|---|---|
| `frontend/src/components/wikidata/WikidataSourceReview.tsx` | Per-manuscript source choices, requirement states, citations, catalogue notes, and stale-proof controls |
| `frontend/src/api/wikidataSourceReview.ts` | Typed local source-review API |
| `frontend/src/routes/ProjectDetail.tsx` | MARCXML upload option |

`WikidataRepairInventory.tsx` and `api/wikidataRepairPlan.ts` provide the saved inventory on the audit page and the [read-only repair plan](../wikidata-studio/repair-plan.md). `frontend/src/App.tsx` registers the protected route.

`backend/scripts/gila_repair_controls.js` supplies the separate [local operator controls](../wikidata-studio/local-reference-repair-ui.md). It does not replace the authenticated React Studio page.

`AdminRoute.tsx` and `admin/AdminReferenceRepairs.tsx` provide the protected [backend repair controls](../wikidata-studio/admin-reference-repairs.md). `api/runJobs.ts` names the new job kind. The Admin sidebar opens the manuscript audit workspace. The direct route remains available.

`useReferenceRepairStatus.ts`, `api/referenceRepairs.ts`, and `ReferenceRepairProgress.tsx` supply [live administrator reference progress](../wikidata-studio/live-reference-progress.md).

`AdminGilaRepairs.tsx` and `api/gilaRepairs.ts` provide [Wikidata Manuscript Audit and Repair](../wikidata-studio/admin-gila-repairs.md). **Preview all repairs** requests the read-only corpus preflight, not public edits. The page shows the [full authority and holding preflight](../wikidata-studio/gila-authority-and-label-repair.md), the before and after counts, and the separate requirement 9 counts. The audit result offers [verified and claim error downloads](../wikidata-studio/gila-audit-exports.md). The page uses `ManuscriptRepairReleases.tsx` and `ReferenceRepairQueue.tsx` for batch outcomes, release controls, and reference queue progress in the [repair workspace](../wikidata-studio/manuscript-repair-workspace.md).
