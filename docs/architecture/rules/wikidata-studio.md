# Wikidata Studio (public projection + write path)

Architectural invariants for this area. Each rule records a real
production incident — read the whole rule before changing the code it
names. Index: [CLAUDE.md](../../../CLAUDE.md).

### Rule W-26 — Wikidata Studio build result is cached in Postgres (added 2026-06-03)

`backend/app/models/wikidata_studio_cache.py::WikidataStudioCache`
caches the last successful `build_studio` result per `(run_id,
approved_only)` keyed by `input_fingerprint` (SHA-256 over
records + matches + entities + overrides, computed by
`pipeline/wikidata_studio.py::compute_build_fingerprint`).

On every call to `POST /wikidata-studio/build`:
1. Load raw data, compute fingerprint.
2. If `WikidataStudioCache` hit with same fingerprint → return
   cached `result_items`, `quickstatements`, `summary` instantly.
3. On miss, run full `build_items_for_run`, upsert cache row.

Cache is invalidated automatically whenever any input changes
(new approvals, new matches, overrides edited). Never invalidate
manually — changing the input data is sufficient.

Migration: `0015_wikidata_studio_cache`.

### Rule W-26 — Every Wikidata P/Q constant in property_mapping.py must be verified live (added 2026-06-04)

The 2026-06-04 property audit found three silent catastrophes in
`backend/converter/wikidata/property_mapping.py`:

1. **`Q_PALIMPSEST = "Q179808"`** was the **Palme d'Or** (Cannes film
   award). Every palimpsest manuscript was tagged `P31 = Palme d'Or`.
   Correct QID: `Q274076`.
2. **`P_NUMBER_OF_FOLIOS = "P7416"`** — P7416 "folio(s)" is a STRING
   **citation qualifier** ("this statement references folio 15r of source
   X"), not a count property. Folio count must use P1104 (number of pages)
   with unit Q107256474 (leaf). P7416 as a folio-reference qualifier on
   colophon/scribal-intervention statements is correct.
3. **P50 directly on manuscript items** — Property:P50 has an explicit
   Wikidata constraint: *"use exemplar of (P1574) to connect the manuscript
   to the work(s) it contains; never connect directly the manuscript to the
   author(s)"*. The correct chain: `manuscript → P1574 → work → P50 → person`.

**Invariants enforced by the moat layer (`item_validator.py`):**

- `P50_ON_MANUSCRIPT` (error): P50 on any `entity_type="manuscript"` item.
- `P7416_AS_QUANTITY` (error): P7416 with `value_type="quantity"`.
- `P31_WRONG_QID` (error): any P31 value in `_KNOWN_BAD_P31_QIDS`
  (Q179808, Q5 on manuscripts, …).

**Regression tests** (14 cases in `backend/tests/unit/test_item_validator.py`):
`TestP50OnManuscript`, `TestP7416AsQuantity`, `TestP31WrongQid`,
`TestBuilderNeverViolatesNewChecks`.

**When adding or modifying a P/Q constant:**
1. Open `https://www.wikidata.org/wiki/Property:PXXX` (or `/QXXX`).
2. Read the **Statements** panel: confirm the label, data type, and
   any scope-note constraints match your intended use.
3. For `P_*` constants: check the *item of property constraint* notes —
   these are the community's formal "never use this on X" rules.
4. Add a `_KNOWN_BAD_P31_QIDS` entry and a unit test if you're removing
   a wrong constant so it can never silently sneak back in.
5. Never add a constant derived from memory or documentation alone —
   always fetch the live page. Constants can change (merges, redirects).

### Rule W-27 — Wikidata Studio curator controls (added 2026-06-04)

Five new controls were shipped in one session; any future Studio work must
respect these invariants:

**Force-rebuild toggle** (`?force_rebuild=true` on `GET /wikidata-studio`):
Bypasses the `WikidataStudioCache` fingerprint lookup and always runs a
full rebuild. The cache-write at the end still fires so the next normal
GET is served from cache. UI: "Skip cache (force fresh build)" checkbox
next to the Rebuild button.

**Validator badge** (`validation_issues` in build response):
`item_validator.validate_item(item)` is called for every built item inside
`_build_sync`; issues are returned as `[{code, severity, message}]` on each
serialised item. The frontend renders a red/yellow dot in the sidebar and
inline alert chips in the ItemPanel header. This surfaces the moat-layer
checks (P50_ON_MANUSCRIPT, P31_WRONG_QID, etc.) to curators before upload.

**Item-level approval** (`approved: bool | None` on `ItemOverridePayload`):
Stored in `wikidata_item_overrides.payload.approved`. The QS download
(`?approved_only=true`) and upload (`POST /upload` with
`upload_approved_only=true`) filter to approved items only when the flag is
set. UI: `ItemApprovalBadge` (○ / ✓) in sidebar and ItemPanel header.

**Inline statement exclude** (`remove_statements` via PATCH):
Each statement row in the ItemPanel gets a ✗ Exclude / Undo button.
Clicking immediately PATCHes `{remove_statements: [...current, i]}` on the
override and strikes through the row optimistically. No new DB column — this
reuses the existing `remove_statements` list in `ItemOverridePayload`.

**Approved-items-only upload/QS gate**:
"Approved items only" checkbox + live "N of M approved" count badge in the
Studio header. When active, QS download appends `&approved_only=true` and
upload POST includes `upload_approved_only: true`.

DB migration: `0016_item_override_approved` adds `approved BOOLEAN` to
`wikidata_item_overrides` (nullable; null = not reviewed).

### Rule W-30 — Wikidata upload is fail-closed: reconcile-before-create + validator gate IN the write path (added 2026-06-08)

Context: the 2026-06-07 bulk-deletion request (Epìdosis, ~5,948 items)
targets the OTHER April failure mode — mass *duplicate* creation and
non-notable items — distinct from the mass-*merge* that Rule W-4's
four-stage guard prevents. The 2026-06-08 audit found the create path
unguarded: the `/reconcile` endpoint was decorative (it mutated
in-memory items that `/upload` discarded by rebuilding fresh), manuscripts
reconciled by P8189 (which they never carry — they use **P3959**) so they
could never dedup, `reconciler._query` swallowed SPARQL errors as "absent"
→ CREATE, and `validate_item` ran only at build time as a UI badge.

Invariants now enforced in `backend/app/pipeline/wikidata_upload.py`
(NOT in the byte-identical `uploader.py` — Rule W-4):

- **Reconcile happens INSIDE `upload_items` / `_upload_sync`**, not just in
  the `/reconcile` preview. `_prepare_for_upload(items, reconciler)` is the
  single gate every item passes before any write (dry-run and live alike, so
  the dry-run preview is truthful). The `/reconcile` endpoint is PREVIEW
  ONLY and must never be relied on to change upload behaviour.
- **Each creatable entity type has a dedup path.** Manuscripts reconcile by
  P3959 (`reconcile_manuscript_by_identifiers` → P3959 then shelfmark);
  persons go through the conflict-checked `reconcile_person_by_identifiers`
  (cross-identifier verification — the anti-conflation guard from
  2026-04-13); works go through `reconcile_work_by_label_and_author` (rejects
  a candidate whose P50 author differs). The raw first-match path is gone.
- **Fail closed on lookup error.** `reconciler._query` raises
  `ReconciliationUnavailableError` (NOT `[]`) on any network/429/5xx. An item
  whose lookup can't complete is BLOCKED (`status="blocked"`), never created —
  a transient WDQS outage must never be read as "no existing item".
- **`validate_item` is a HARD GATE before write**, not advisory. Any
  ERROR-severity issue (NO_IDENTIFIER, KOVETZ_PLACEHOLDER, P50_ON_MANUSCRIPT,
  P31_WRONG_QID, …) blocks the write regardless of create-vs-update and
  regardless of UI approval state.

Tests pinning the contract: `backend/tests/unit/test_wikidata_upload_guards.py`
(15 cases). Any new external-write path or reconcile change MUST extend it.

**Residual gap (NOT yet closed):** the QuickStatements download
(`/quickstatements.txt`) emits raw CREATE lines with no reconcile/validate
gate — a curator pasting it into the QuickStatements tool bypasses these
guards. The `item_approved_only` filter is the only control there. Close
this (or document the manual-review requirement) before any bulk QS import.

### Rule W-57 — Wikidata Studio HMO-parity surface + write-path ledger (added 2026-07-10)

The Wikidata Studio had fail-closed upload guards (Rule W-30) but lacked the
review surface and durable state the HMO Wikibase Studio accumulated through
Rules W-41…W-56: no upload audit trail, no merged read model, no AI-verdict
pills outside the verify modal, no single-item push, no global QID ledger, and
an ungated QuickStatements export that bypassed every guard.

Invariants now enforced:

- **Merged read model** — `fetch_merged_wikidata_items` joins build cache +
  curator overrides + global QID ledger + latest `wikibase_cloud_writes` row
  (channel `wikidata_upload`) + stale-sanitized `ai_verdict` on the override row.
- **Durable upload audit** — `record_wikibase_write` per live outcome
  (`create`/`update`/`adopt`/`skip`/`failed`/`blocked`); dry-run writes none.
  Reuses `wikibase_cloud_writes`, not a parallel table.
- **AI verdict persistence** — `WikidataItemOverride.ai_verdict`/`ai_verdict_at`
  after verify streams (Rule W-17 pattern); content-addressed cache keys
  (`WIKIDATA_VERDICT_SCHEMA`, currently `w57_v1`).
- **Global QID ledger** — `wikibase_entity_mappings` rows with
  `wikidata:{marc|person|work}:…` keys (`run_id IS NULL`) recorded on CREATE,
  ADOPT, and per-item reconcile; consulted before WDQS on every write path.
  Test-mode keys use the `wikidata-test:` prefix.
- **Adopt semantics** — reconcile match → `adopted`/`would_adopt` outcome +
  ledger write + audit `OPERATION_ADOPT`, not silent UPDATE flip.
- **Single-item push** — `POST …/items/{local_id}/push` applies override-merged
  state, runs full `_prepare_for_upload`, commits DB tx before network (Rule
  W-40). Moratorium/test-mode honesty unchanged.
- **Gated QuickStatements** — `GET …/quickstatements.txt?gated=true` (default)
  runs `_prepare_for_upload`; blocked items excluded with comment header; 503 on
  `ReconciliationUnavailableError`. Escape hatch: `gated=false&ack=raw` (logged).
- **Frontend parity** — `WikidataItemTable` + `WikidataItemDetailDrawer` +
  `WikidataUploadPanel` (pre/post verify confirm gate, Rule W-41/W-44); legacy
  sidebar view preserved as secondary toggle. Bulk item loads use
  `fetchAllStudioItems` (`STUDIO_MAX_PAGE_SIZE=500`) — the API rejects
  `page_size>500` with a 422 that surfaces as an empty table.

Tests: `test_wikidata_item_views.py`, `test_wikidata_verdict_persistence.py`,
`test_wikidata_qid_ledger.py`, `test_wikidata_single_push.py`,
`test_wikidata_export_quality.py`, `test_wikidata_items_export_import.py`,
extended `test_wikidata_upload_guards.py`, `frontend/e2e/wikidata-item-*.spec.ts`.

Migration: `0033_wikidata_ai_verdict`.

---

### Rule W-65 — Wikidata projections MUST expose clean labels and verifier evidence (added 2026-07-11)

Production verdicts showed recurring false failures from catalog IDs embedded in work labels, unknown MARC roles defaulting to authors, and authority-derived person claims judged without the authority match that produced them. The builder now keeps IDs in P3959/source metadata, skips unsupported or non-person roles instead of inventing author claims, records compact authority evidence, and annotates resolvable `__LOCAL:` links. The verifier prompt, cache, and export preserve that evidence; coherent year-level Wikidata dates (`precision=9`) are valid.

---

### Rule W-66 — Studio build joins MUST canonicalise all MARC control-number inputs (added 2026-07-11)

After a Studio rebuild displayed 162 items rather than the prior 294, logs showed every person being skipped for lack of an external identifier. Records had clean control numbers while approved authority matches used the same IDs wrapped in quotes. `build_items_for_run` grouped matches by their raw stored key, so no authority match joined its source record; the builder correctly failed closed, but did so for the entire person corpus.

The Studio boundary now applies `canonical_control_number` to record, authority-match, and NER-entity keys before grouping. Future build inputs MUST use this canonical key at every join boundary; local measurement must mirror the production authority-row shape. Test: `test_wikidata_studio_control_number_join.py`.

### Rule W-67 — Wikidata projections MUST fail closed on unsupported semantic claims (added 2026-07-12)

The latest 228-item verdict export still contained three hard failures: a generic holiday term emitted as a work, a raw MARC 505 title (`Diodati Segre`) promoted to a work despite an unapproved NER/authority match, and the corporate institution Hekhal Shlomo emitted as a human. Partial verdicts also exposed machine-generated English labels, arbitrary P921/P136 enrichment, archival P7535 claims on ordinary manuscript notes, and a wrong Curt Paul Janz QID used as a provenance role.

The builder now requires a known or curator-approved work identity for structured contents, honors NER approval, gates English labels on trusted catalog romanization, skips unresolved corporate authorities, accepts person dates only from exact authority-ID matches, disables network subject lookup and genre inference by default, removes unsupported manuscript claims, and invalidates old verdict-cache keys. The evaluator receives contents/genre/catalog evidence and treats P5008 as administrative and P7535 as archival-only. Future projection changes MUST preserve this fail-closed boundary and add source-backed property mappings before emitting claims. Tests: `test_wikidata_studio_works.py`, `test_item_validator.py`.


### Rule W-68 — Wikidata work projection MUST be source-aware, not authority-only (added 2026-07-12)

Rule W-67 stopped catalogue fragments by requiring every structured work to have a known QID or approved authority row. That overcorrection removed all 94 works from a 228-item run and dropped Wikidata Studio to 131 items, even though most MARC 505 rows were legitimate structural contents evidence. The original false positives came instead from the MARC 500 parser: it matched כולל anywhere in prose, split every comma and Hebrew conjunction-vav, and reused persisted derived candidates after parser fixes.

The build now uses one source-aware candidate boundary. Clean Hebrew MARC 505 titles may create works; MARC 500 titles must come from a trigger anchored at the note start or a manuscript noun and from quoted spans or recognised title heads; rejected NER stays rejected; Latin-only 505 headings require authority or a known QID. Every accepted/rejected decision retains source field/text, folio, sequence, and reason in `work_candidate_evidence`. Rebuilds recompute 500 candidates from raw MARC and delete older 500-derived contents, so code changes do not need a data migration. New works without accepted evidence fail validation.

Projection quality is part of the same invariant: embedded author suffixes are removed from public work labels and used only for exact author linking; work P1476 uses the title script; works never inherit manuscript P407; English labels still require trusted catalog romanization; quoted generic manuscript titles such as `"קובץ."` fall back to the control-number signature. Build fingerprints include MARC JSON content (not only control numbers), and schema/verdict-cache salts must change whenever this evidence shape changes.

A measurement-only rebuild of run `48ba6c13-115c-4763-bff1-c08b9031b518` with this boundary produced 183 reviewable items: 68 manuscripts, 63 externally grounded people, and 52 source-backed works. The excluded set contained catalogue prose/dedications/geography plus the unverified Latin heading `Diodati Segre`. Tests: `test_notes_work_extraction.py`, `test_wikidata_work_candidates.py`, `test_wikidata_studio_works.py`, `test_rdf_build.py`, and `test_wikidata_manuscript_labels.py`.

### Rule W-69 — Work identity, author evidence, and export fields MUST remain complete (added 2026-07-12)

The approved section export for run `48ba6c13-115c-4763-bff1-c08b9031b518`
exposed four independent quality defects: all 52 work rows had no existing QID,
all extracted work authors lacked P50/P2093, 20 English descriptions copied Hebrew
author names, and 8 labels lost internal Hebrew abbreviation marks. The legacy
section export also omitted item-level `approved` and `ai_verdict`, while its
`approved_only` flag only filtered authority/NER inputs.

The web projection now uses only exact, verified work aliases; exact approved
author authority matches produce P50 before the person pass; unresolved extracted
authors are retained as a local P50 target or P2093; English descriptions remain
English; and normalization preserves Hebrew gershayim while cleaning P1476. The
section export stamps explicit item-review fields and complete source/verdict JSON,
and `backend/scripts/check_wikidata_export_quality.py` reports compact,
source-grounded failures. Do not add fuzzy QID guesses or treat `approved_only`
as item approval/AI success. Tests: `test_wikidata_studio_works.py`,
`test_wikidata_export_quality_checker.py`, `test_section_export_router.py`.

### Rule W-70 — Work projection MUST consume enriched content metadata (added 2026-07-14)

The post-W-69 audit showed that the source records already carried contents-NER
`author` values and approved work authority rows already carried Wikidata QIDs,
but `content_projection` read neither field. The result was authorless local work
items and avoidable duplicate work candidates even when an approved work match
existed. The projection now reads `author`/`author_name`/`work_author`, validates
content and approved-match QIDs as `Q\d+`, and emits direct P1574 references for
approved existing works. Unknown titles remain fail-closed and never receive fuzzy
QID guesses. Tests: `test_wikidata_studio_works.py`.

### Rule W-72 — Public Wikidata semantic claims MUST be evidence-gated (added 2026-07-15; extended 2026-10-02)

The Phase 1 audit of run `48ba6c13-115c-4763-bff1-c08b9031b518` found
false-positive P921 topics, over-specific P136 genres, historical owners and
censors projected as P127, catalog workflow text projected as P1684, and
external 710 institutions replaced by a default NLI collection. It also found
MARC wrapper cleanup deleting legitimate Hebrew gershayim. The public projection
now protects Hebrew abbreviation marks, filters explicit catalog-note markers,
requires canonical/primary subject evidence, gates unsafe genre/P31 mappings,
keeps non-current roles out of P127, and emits P195 only from a verified current
holder QID (with an evidence-based description fallback). Rejected candidates
remain in source/evidence fields for curator reconciliation. Tests:
`test_wikidata_phase1_projection.py`, `test_marc_650_655_lod.py`, and
`test_wikidata_work_candidates.py`.

Extended 2026-10-02 after the run `3494ebf5` verify: 206 of 296 partial
manuscripts carried `P1684` claims whose text was catalog prose ABOUT the
object, not the inscription — third-person colophon descriptions (the word
קולופון in prose), photocopy/access and legal-custody workflow notes
(רשות לצלם / הוצא מהספרייה / צו בית משפט), catalog pointers (קיטלוג /
באוסף הקיטלוגים), third-person cross-references (המחבר העתיק …), and
scholarly-comparison bibliography (השווה מהדורת … / וראה שם …). The
catalog-note filter now rejects all of these; genuine first-person
inscription text stays claimable. 270 manuscripts of that run lose their
false inscription claims entirely. Tests: `test_wikidata_export33_w172.py`.


### Rule W-73 — Illustrated genre MUST NOT imply illuminated manuscript (added 2026-07-15)

The second Wikidata Studio verdict audit found 44 manuscripts marked partial
because MARC 655 `Illustrated works (Manuscript)` and catalog prose mentioning
illustrations were projected as P136/P31 `Q48498` (illuminated manuscript). The
projection now separates genre support from instance typing: that MARC label is
not statically mapped to Q48498, free-text notes and `has_decoration` are not
sufficient, and P31=Q48498 requires an authority-stamped QID or structured
confirmed decoration evidence. Rejected genre evidence remains available for
review. Tests: `test_wikidata_phase1_projection.py`.


### Rule W-75 — P195 MUST NOT default to the NLI collection (added 2026-07-15)

The fourth Wikidata Studio export contained 43 partial manuscripts with
`P195=Q188915` even though no verified current-holder collection evidence was
present. The manuscript projection now emits P195 only when a current holder has
a verified organization QID; absence of an external holder no longer implies
the National Library of Israel collection. The description may still name the
source institution. Tests: `test_wikidata_phase1_projection.py`.


### Rule W-76 — Hebrew gershayim MUST NOT trigger quote-noise warnings (added 2026-07-15)

The fourth Wikidata Studio export retained five partial work items because
legitimate internal Hebrew abbreviation marks such as `פע"ח` were counted as
unbalanced ISBD wrapper quotes. The validator now removes quote characters
between Hebrew letters before checking wrapper balance, while still flagging
surrounding and doubled wrapper noise. Test: `test_item_validator.py`.

The seventeenth export showed the same defect had reappeared in the offline
gate: `check_wikidata_export_quality.py` flagged twelve clean work titles
(`פרוש רש"י`, `תשב"ץ`, `תרגום רס"ג לתורה`) as
`title_claim_has_quote_wrappers` because it tested for any `"`. Every surface
that judges quote noise — validator and offline gate alike — MUST flag only
surrounding wrappers and the doubled-quote MARC escape. Test:
`test_wikidata_export_quality_checker.py::test_gershayim_in_a_title_claim_is_not_quote_noise`.


### Rule W-77 — Explicit catalog semantics MUST survive projection (added 2026-07-15)

The fifth Wikidata Studio export showed that conservative Phase 1 guards had
become too lossy: canonical NLI current-holder evidence was omitted, exact
Masorah subjects were not projected, MARC-100 author/title records had no work
chain, and a printed facsimile was typed as a manuscript. The projection now
uses verified canonical mappings, a source-backed manuscript→P1574→work author
fallback, explicit facsimile detection, and a verified Masorah P921 mapping.
Ambiguous provenance and free-text signals remain excluded. Tests:
`test_wikidata_phase1_projection.py`.


### Rule W-78 — Exported authority and work identity MUST stay precise (added 2026-07-15)

The sixth Wikidata Studio verdict export retained placeholder `Unknown Library`
descriptions, incomplete Latin/inverted authority names, and an existing
canonical Mishneh Torah QID on a partial-books work. The projection now omits
known placeholder institutions, preserves authority forms as aliases, and
requires exact work-title matches before using hardcoded canonical QIDs. Tests:
`test_wikidata_phase1_projection.py` and `test_wikidata_studio_works.py`.


### Rule W-82 — Manuscript labels MUST reflect the physical holder (added 2026-07-16)

A Ktiv/NLI catalog record does not imply that the manuscript is physically held
by NLI. When MARC identifies a current owner, the English shelfmark label and
P195 description must not claim Jerusalem/NLI ownership. Shelfmarks and P217
values must pass the shared MARC label normalizer so catalog quote wrappers
cannot reach Wikidata.

### Rule W-98 — Wikidata projection MUST follow the WikiProject Manuscripts data model fail-closed (added 2026-07-24)

Manuscript items are physical carriers. Contained texts attach only via
`P1574` (exemplar of); **P50 never appears on a manuscript** (including
anonymous `somevalue`). Folio counts use `P1104` + leaf unit, never
`P7416` as quantity. Preferred `P31` values are `Q87167` /
`Q48498` / `Q274076` / `Q30103158` / `Q33308141`; discouraged classes such as
`Q213924` (codex) are errors. Catalog control number `P3959` is required
(ERROR). `P17`/`P131` are not inferred from holder/catalog alone. Content
links carry catalog title form as `P1932`; thin unidentified titles may use
`Q234460` (*text*) rather than a fuzzy work QID. Annotator/commissioner roles
map to `P11105`/`P88`; editorial roles stay off the manuscript. The build
export-quality gate runs the full `validate_item` ERROR set before cache
write. Contract: `docs/wikidata-manuscripts-data-model.md`. Tests:
`test_wikidata_wpm_guards.py`, `test_item_validator.py`,
`test_wikidata_export_quality.py`.

### Rule W-99 — Wikidata write path MUST smart-check existence and own-or-accept modify (added 2026-07-24)

Every CREATE/UPDATE (live and dry-run) runs the access map in
`docs/wikidata-data-access.md`: ledger → type-aware SPARQL reconcile →
Action API `wbgetentities` alive check → ownership via first-revision /
token (Rule-38 channels). Defaults: **CREATE** only when no live QID;
**UPDATE** only when the acting Wikidata token created the item. A
foreign existing QID is **skipped/blocked** (never duplicate-CREATED)
unless the curator sets per-entity `accept_foreign_modify` +
`accepted_foreign_qid` matching that QID on `WikidataItemOverride`.
Accept primes an audited Rule-38 bypass for that QID only. Upload jobs
and sync upload load accepts from overrides; the drawer exposes the
checkbox. Tests: `test_wikidata_existence.py`,
`test_wikidata_upload_guards.py`.

### Rule W-100 — Project Wikibase P/Q MUST map to public Wikidata via ontology, never by ID identity (added 2026-07-24)

Local IDs on `mhm-hmo.wikibase.cloud` are a different namespace from
wikidata.org. Canonical HMO→Wikidata projection uses
`converter/wikidata/hmo_wikidata_pq_mapper.py`: ontology local-name/URI
→ public PID/QID allowlist (WPM-aligned: script `P9302`, folios
`P1104`); project PID → public PID only through the schema ledger
ontology URI; item values accept Wikidata URIs / class URIs / explicit
`wikidata_property` claims — never a bare project QID. Manuscripts
still forbid P50. Ontology `owl:equivalentProperty` lines match the
runtime map. Tests: `test_hmo_wikidata_pq_mapper.py`,
`test_hmo_canonical_wikidata.py`.

### Rule W-103 — Bulk Wikidata upload target is curator-chosen; default dry-run (added 2026-07-25; updated by W-291)

The production moratorium is no longer only an env flag. Wikidata Studio
exposes legacy **upload targets** (job param `upload_target`):

1. **`dry_run`** (default) — moratorium active; reconcile + validator preview only.
2. **`test`** — write to `test.wikidata.org` (bypasses production moratorium).
3. **`live`** — the bulk route and job accept live writes with the curator's
   live Settings credential (W-291). The separate single-item live push returns
   `410 Gone`.

Env `MORATORIUM_LIFTED` / `WIKIDATA_TEST_MODE` remain as legacy overrides when
callers only pass `dry_run=false`. Single-item push accepts `test` only.
Tests: `test_wikidata_upload_guards.py`
(`test_resolve_upload_mode_*`, `test_ui_live_target_bypasses_env_moratorium`);
`frontend/e2e/wikidata-upload-panel.spec.ts`.

### Rule W-114 — Related works MUST NOT mint evidence-less Wikidata CREATE items (added 2026-07-26)

Wikidata Studio AI verify failed before any judge call: refreshing the Studio
build hit `WORK_WITHOUT_SOURCE_EVIDENCE` on four local works
(`work:bible`, `work:ת_נ"ך`, `work:תיקון_חצות`, `work:הגדה_של_פסח`). The
manuscript `related_works` path called `_get_or_create_work` without
`work_candidate_evidence`, violating Rule W-68's source-aware work boundary
and the hard export quality gate.

Invariant:

1. `related_works` projection runs `assess_work_candidate` and retains rejected
   evidence on the manuscript for review.
2. P1574 to an existing Wikidata work is allowed only with a verified known QID
   (or an explicit curator-approved related-work row). Live-verified additions
   include Bible (`Q1845`), Tanakh (`Q83367`), Haggadah (`Q623354`), and
   Tikkun Chatzot (`Q2740944`).
3. Local CREATE work items from related works require accepted evidence stamped
   on the work item — never a bare title → `__LOCAL:work:…` mint.

Tests: `backend/tests/unit/test_wikidata_studio_works.py`
(`test_related_works_known_qid_links_without_local_work`,
`test_related_works_curator_approved_stamps_evidence_on_local_work`,
extended `test_dict_related_works_title`).

### Rule W-117 — Wikidata Studio emits only WPM public items; summarized HMO nodes roll up (added 2026-07-26)

A 1608-item canonical verify export showed 93% `fail` because HMO ontology
classes (`Codicological_Unit`, `PhilologicalView`, `EvidenceChain`, …) were
judged as Wikidata items. Canonical Studio already gated `direct_wikidata_item`
rows to `manuscript` / `person` / `work`, but `summarized_in_wikidata`
classes were skipped entirely — manuscripts only carried claims already on the
`F4` node, not Production/CU/Expression facts stored on related HMO entities.

Invariant:

1. **Public item types only:** Studio `entity_type` MUST be
   `manuscript` | `person` | `work`. Verify scope skips any other
   `entity_type` (`PUBLIC_WIKIDATA_ENTITY_TYPES`).
2. **Rollup, not separate items:** HMO classes with
   `projection_status=summarized_in_wikidata` fold allowlisted claims onto the
   parent manuscript (or work for `F27_Work_Creation`) when they share a MARC
   control number. Mapping runs through `hmo_wikidata_pq_mapper` restricted to
   each strategy's `wikidata_properties`.
3. **Wikibase bridge:** every manuscript with a live HMO QID carries `P2888` +
   `P973` to the project wiki item URL.
4. **Never leak project QIDs** as statement values; never emit `P50` on
   manuscripts.
5. Build summary exposes `rolled_up_entities` and `summarized_hmo_nodes`.
   Fingerprint salt: `hmo-wikidata-v4`.

Tests: `backend/tests/unit/test_hmo_canonical_wikidata.py`,
`backend/tests/unit/test_wikidata_verify_scope_cache.py`.

### Rule W-118 — Wikidata Studio read paths MUST filter HMO ontology rows from stale cache (added 2026-07-26)

Rule W-117 stopped **new** canonical builds from emitting HMO-class items, but a
1608-item verify export still showed 92.9% `fail` because **stale Postgres cache
rows** (pre-W-117) and the **merged read model** continued to surface
`Codicological_Unit`, `PhilologicalView`, `E21_Person`, etc. to verify, export,
and the review table. Verify scope filtered non-public types; export and
`fetch_merged_wikidata_items` did not.

Invariant:

1. **Single read gate:** `filter_public_wikidata_items` /
   `is_public_wikidata_studio_item` in `hmo_canonical_wikidata.py` — only
   `manuscript` | `person` | `work` reach verify, export, cached-verdicts, and
   the merged UI read model. HMO class names (`E21_Person`, `F4_…`, …) are
   never public even when they look “person-like”.
2. **Stale canonical cache rejection:** `studio_cache_has_non_public_items` —
   `execute_studio_build` refuses a canonical cache hit and rebuilds when any
   cached row has a non-public `entity_type`. Passive GET marks `cache_stale`
   so curators know to **Rebuild (skip cache)**.
3. **MARC join normalization:** the filter stamps `record_ids` from `records` /
   P3959 references so export and verify share the same control-number slice.

Tests: `test_wikidata_item_views.py`,
`test_wikidata_items_export_import.py`, `test_hmo_canonical_wikidata.py`
(filter/stale-shape cases).

### Rule W-119 — Wikidata Studio build jobs MUST NOT WDQS-reconcile the corpus (added 2026-07-27)

Incident: force-rebuild on run `48ba6c13` with canonical source left the job at
**0/1** for tens of minutes while the web dyno hammered `query.wikidata.org`
(`reconcile=True` inside `execute_studio_build`). Job polls hit **H12** (30 s
router timeout); asyncpg raised *cannot switch to state 12* when polls
overlapped the build's open session during blocking SPARQL.

Invariant:

1. **`wikidata_studio_build` jobs always pass `reconcile=False`** to
   `execute_studio_build` — same policy as verify scope materialisation
   (Rule W-116). Live WDQS reconcile belongs on upload, gated QuickStatements,
   and the `/reconcile` preview endpoint only.
2. **Canonical CPU build runs in `run_in_threadpool`** so validation /
   rollup assembly does not block the asyncio event loop on Heroku's single
   web dyno.

Tests: `backend/tests/unit/test_wikidata_studio_build_job.py`.

### Rule W-120 — Canonical Wikidata labels and work evidence MUST match legacy hygiene (added 2026-07-27)

Export (11) on run `48ba6c13` after W-117–W-119 still had **237/258** blocking
validation errors: Hebrew in `en` labels, MARC-inverted person names, Latin in
`he`, and every CREATE work missing `work_candidate_evidence`. The canonical
adapter had been copying live HMO labels verbatim and never stamping W-68
evidence — legacy `WikidataItemBuilder` already fixed these.

Invariant:

1. **`_wikidata_labels_and_aliases`** in `hmo_canonical_wikidata.py` applies
   legacy rules: manuscripts get shelfmark-based `en` (`Jerusalem, NLI, …`);
   persons use `_to_natural_name_order` with inverted form kept as alias;
   works route Hebrew→`he` and Latin→`en` only.
2. **CREATE works** must stamp accepted `work_candidate_evidence` via
   `assess_work_candidate` joined from MARC 505/500/related_works or approved
   authority; unevidenced CREATE works are dropped (existing QID may remain).
3. Fingerprint salt **`hmo-wikidata-v5`** so pre-hygiene Studio caches miss.

Tests: `backend/tests/unit/test_hmo_canonical_wikidata.py` (label + evidence cases).

### Rule W-121 — Canonical CREATE works MUST recover MARC 245 / known-QID evidence (added 2026-07-27)

After W-120, Studio dropped from ~258 → ~190 items because every CREATE work
lacked `work_candidate_evidence`. HMO always mints a main `F1_Work` from MARC
**245**, but the evidence join only looked at 505/500/related_works — so the
~68 main works were fail-closed away even though they are legitimate.

Invariant:

1. `assess_work_candidate` accepts `245` / `100/245` (reasons `marc_245_title` /
   `marc_title_author`) under the same quality filters as 505.
2. `_work_candidate_evidence_for` joins HMO work titles (labels, aliases,
   `has_title`, stripped `(MS …)` suffix) to prepared MARC title/contents/
   mentions/related_works and to sanitized authority name keys.
3. Exact `known_work_qid_for_title` hits set `existing_qid` + accepted evidence.
4. Placeholders, descriptive notes, Latin-without-authority, and unevidenced
   CREATE works stay dropped. Fingerprint salt: `hmo-wikidata-v6`.

Tests: `test_hmo_canonical_wikidata.py`, `test_wikidata_work_candidates.py`.

### Rule W-122 — Wikidata→Wikibase bridges MUST be browseable Item:Q URLs (added 2026-07-27)

Curators clicking Wikidata P2888/P973 (or Studio “Open on HMO Wikibase”) hit
dead links for two independent reasons:

1. **Ontology IRI as P2888.** Live HMO `hmo_source_uri` / exact-match claims
   carry `https://w3id.org/mhm/ontology#MS_<cn>`. The PQ mapper forwarded that
   string as public P2888. Clicking it follows w3id → GitHub raw, which for
   LFS-tracked TTLs returns a **Git LFS pointer**, not Turtle and not a
   Wikibase page. Export (11) had 21 manuscripts with a dual P2888
   (ontology IRI + Item:Q).
2. **Dead `/wiki/MS_<cn>` slug.** The planned Phase-3 redirect pages were
   never created on `mhm-hmo.wikibase.cloud` (404). `hmo_wikibase_page_url`
   must not invent that URL.

Invariant:

1. P2888/P973 emit only `https://mhm-hmo.wikibase.cloud/wiki/Item:Q…`
   (`is_browseable_hmo_wikibase_url` / `resolve_hmo_bridge_url`).
2. Ontology IRIs and MS_ slugs are rewritten to Item:Q when
   `project_item_qid` / `wikibase_id` is known, otherwise dropped.
3. Bridge attach strips non-browseable P2888/P973 before adding the Item:Q
   pair. No QID → no bridge (fail closed).
4. Fingerprint salt `hmo-wikidata-v8`. w3id ontology redirect must target
   `media.githubusercontent.com/media/…` (LFS blob), not
   `raw.githubusercontent.com` (pointer) — update
   `pipeline/docs/w3id/htaccess` and re-publish to perma-id/w3id.org.
5. Catalog workflow placeholders such as ``רשומה זמנית`` never become
   P1684; P1684 is manuscript-only (legacy Rule W-72 filter on the
   canonical mapper).

Tests: `test_property_mapping_hmo_links.py`, `test_item_builder_hmo_links.py`,
`test_hmo_wikidata_pq_mapper.py`, `test_hmo_canonical_wikidata.py`.

### Rule W-125 — Canonical Wikidata Studio MUST merge full MARC/authority enrichment (added 2026-07-27)

PhD proposal RQ2/RQ4 require research-grade public items (production, place,
language, works, agents, housing, themes, provenance). Export `(12)` on the
canonical Studio path emitted only identity shells
(`P3959`/`P31`/`P2888`/`P973` on manuscripts; `P214`/`P31`/`P2888` on persons;
`P1476`/`P31`/`P2888` on works) because HMO claim→QID mapping fail-closed on
project QIDs and did not re-run the legacy MARC builder.

Invariant:

1. **Canonical build merges legacy.** `execute_studio_build(source=canonical)`
   runs `build_items_for_run` (MARC + approved authority + NER) and
   `merge_legacy_into_canonical` keeps HMO `local_id` / bridges /
   `existing_qid` while unioning research claims (P571, P1071, P407, P1574,
   P217, P195, P11603, P127, P186, P1104, P9302, P136/P921, P953/P6108,
   work P50/P2093, person P8189/dates, …).
2. **Provenance events** (`record["provenance_events"]`) feed
   `_add_provenance_claims` (owners/dates + P7153 significant places).
3. **Person P106** occupation from role; **P1680** subtitle from MARC 245$b.
4. Fingerprint salt `hmo-wikidata-v9` includes the MARC/authority enrichment
   fingerprint so cache invalidates when either HMO or MARC inputs change.

**Curator ops:** Wikidata Studio **Rebuild (skip cache)** on canonical source,
then re-verify.

Tests: `test_wikidata_canonical_enrichment.py`,
`test_hmo_canonical_wikidata.py` (merge + fingerprint).

### Rule W-137 — Verify evidence must be complete and manuscript identity must be its own (added 2026-07-29)

Audit of the 86 judged items in export (13) of run `48ba6c13` (22 full /
43 partial / 21 fail — every non-full item a manuscript, all 19 judged
persons full) traced the verdicts to four build/evidence defects, not to
judge strictness. Each was confirmed against the run's actual
`run_records.marc` in Postgres.

**1. The judge saw almost no MARC.** `_marc_context` / `verify_evidence.marc`
carried exactly `title`, `authors`, `contributors`, `subjects` on all 67
manuscripts. This run (like every TSV/collapsed-key ingest) stores raw
`NNN$x` keys — `300$a`, `852$j`, `540$a`, `008`, `500$a` — plus only five
normalised keys, and `project_marc_slice` asked for normalised names only.
The judge then correctly reported "unsupported by MARC" for exactly the
claims whose source field it was never shown: P571 ×29, P1104 ×12,
P217 ×10, P6216 ×8, P1574, P1684, P1476, P1071.

- `marc_verify_context.RAW_TAG_FALLBACK` + `raw_tag_slice()` fill any slice
  name the normalised pass could not supply; normalised values always win, so
  a modern run is byte-identical to before. Mirrored in
  `eval-agent/eval_agent/ingest/marc_extract.py` so fixture and cache key agree.
- `wikidata_verify_evidence.build_claim_sources()` adds **per-claim
  provenance** (`verify_evidence.claim_sources`): PID → the source-field text
  that supports it, plus `supported: bool`. `CLAIM_SOURCE_SLICES` is the map.
- `build_statement_value_labels()` adds `verify_evidence.value_labels` —
  PID/QID/`__LOCAL:` glosses from the static desktop dictionary and the item's
  own local targets. No WDQS on the verify path (Rule W-116).

**2. Manuscript identity was contaminated across records (the only defect
that could reach public Wikidata).** `_index_manuscripts` /
`_match_manuscript` joined the legacy MARC item on *any* linked control
number, so several canonical manuscripts matched the same legacy item:
three items shipped as `The British Library, F 8298` with `P217 = F 7956`,
7 items had a label shelfmark contradicting their own P217, and 14 carried
2–5 `records`.

- `marc_verify_context.primary_control_number_for(...)` /
  `hmo_canonical_wikidata.identity_control_number(...)` — identity is the CN
  embedded in the entity's own `source_uri` / `local_id`; propagated CNs
  (Rule W-48) are context only.
- Manuscript `records`, labels, descriptions, shelfmark and the legacy join
  all use that CN (`identity_records_for`, `_marc_record_for_entity`,
  `_merged_records`, `_with_scoped_records`). Persons/works still span
  records (Rule W-63).
- One `P3959` per manuscript — its own. The per-CN loop emitted 4–5.
- **Hard export-quality gates** (`wikidata_export_quality_gate`):
  `MANUSCRIPT_SHARED_IDENTITY`, `LABEL_SHELFMARK_MISMATCH`,
  `MANUSCRIPT_MULTIPLE_CATALOG_IDS`, `MANUSCRIPT_MULTIPLE_SHELFMARKS`.
  Identity defects are build bugs, never curator decisions.

**3. Duplicate claims.** `_statement_key` included `value_type`, so the same
fact emitted as `string` and `external-id` survived twice.
`dedupe_statements()` keeps one statement per `(property, value)`, preferring
the instance with references/qualifiers, and runs on every path (merged,
canonical-only, legacy-only).

**4. Descriptions were catalog notes.** 17 English descriptions contained the
literal `MARC 336 content type: · MARC 337 media type: …` (RDA terms written
as `rdfs:comment` at `graph_builder.py:702`), 9 Hebrew descriptions were raw
MARC 500 notes, 26 carried the `Subjects include …` clause (26/26 non-full),
and 45 work descriptions had Hebrew in the `en` slot.

- Manuscripts: the **generated** form wins — `<language> manuscript, <date>,
  <script>, <material>, <holder>` (the form that passed) — plus a generated
  Hebrew counterpart (`_hebrew_manuscript_description`). Stored descriptions
  are rejected when `_is_catalog_note_description` matches.
- `_description_language_slot` routes Hebrew→`he` / Latin→`en` and drops a
  mixed-script `en` description so the generated form takes over.
- `_build_manuscript_description` no longer appends `Subjects include …`; a
  description disambiguates, it does not summarise.

**Also:** every serialised statement now carries `property` as well as
`property_id` — all 1847 exported statements had `property: null`, which
violates Rule W-62 and made this audit far harder than it should have been.

**Rubric alignment** (`eval-agent/config/rubrics/wikidata_item.md`): a PID in
`claim_sources` with evidence *is* supported; `value_labels` gloss item
values; generated descriptions are the house style, not "thin"; a sparse
catalog record is not a defect (never demand P195/P571/P217 that no channel
supplies); duplicate catalog ids / a second manuscript's shelfmark are real
failures.

**Cache invalidation:** `WIKIDATA_VERDICT_SCHEMA` → `w137_v1`, canonical
Studio fingerprint salt → `hmo-wikidata-v10`. Old verdicts miss automatically
(Rule W-51) — a rebuild + re-verify is sufficient, no `override_cache`.

**Curator ops after deploy:** Wikidata Studio **Rebuild (skip cache)** on the
canonical source, then **Verify with AI**. Do not re-upload the 14 formerly
multi-record manuscripts until their QID ledger rows are checked — their
identity changed, and a corrected item must not re-point an existing QID
(Rule W-99).

**Measuring it without a judge run:**
`backend/scripts/check_wikidata_export_quality.py <export.json>` now reports
`manuscript_shared_identity`, `manuscript_multiple_catalog_ids`,
`manuscript_multiple_source_records`, `label_shelfmark_mismatch`,
`description_is_catalog_note`, and `export_missing_property_ids`. Baseline on
export (13): 68 / 14 / 4 / 27 respectively.

Tests: `backend/tests/unit/test_wikidata_evidence_and_identity.py` (19),
`test_wikidata_description_hygiene.py` (14),
`eval-agent/tests/test_marc_extract_merge.py` (raw-tag projection).

**Follow-up (readiness fingerprint stability).** Auditing the red tests in this
area surfaced a real fragility in `hmo_canonical.canonical_entity_fingerprint`:
an absent container and an empty one hashed differently, so fingerprinting a raw
read-back snapshot and re-fingerprinting it after `normalize_live_entity`
disagreed — the canonical readiness gate (Rule W-94) then reported a stale
fingerprint for an unchanged item. Scalars/mappings/sequences are now coerced to
their empty form before hashing. Test:
`test_hmo_canonical_readiness_contract.py::test_fingerprint_is_insensitive_to_absent_versus_empty_containers`.

### Rule W-138 — MARC values reach the handlers unwrapped; every claim names its channel (added 2026-07-29)

Export (14) — the first run with persons and works in the judged pool (308
judged, up from 86) — scored 186 full/pass, 89 partial, 33 fail. Every W-137
defect class was 0, and **121 of the 122 non-full items** traced to seven
further defects, each confirmed against the run's `run_records.marc`.

**1. MARC quote wrappers reached the desktop field handlers.**
`prepare_record_for_pipeline` unwrapped *control* fields only, so `041$a`
arrived as `'"heb"'`. The 041 handler chunks language codes in three-character
slices → `['"he', 'b"']`, no valid code, **no `P407` on 48 manuscripts** (plus
20 that dropped a secondary language, because `_split_multi` split `"heb|lad"`
into `"heb` + `lad"`). The same wrappers degraded extent, shelfmark and the
RDA 33x terms (`content_types: ['']` is what produced the `MARC 336 content
type:` description text W-137 had to filter).
`_unwrap_marc_value` now strips balanced surrounding quotes per value **before**
multi-value splitting, preserving internal gershayim (`שד"ל`). Third occurrence
of this family — see W-54, W-87, W-111.

**2. Dimensions were misparsed, not merely missing.** `300$c: "9.5X14.5 cm"`
yielded `height_mm: 50` — the single-value `cm` branch matched `"5 cm"` out of
`14.5 cm` because decimals were unhandled. `_parse_dimensions` now handles
decimal/comma pairs with cm+mm units and refuses to start mid-number.

**3. Claims outside MARC had no provenance row at all.** W-137's
`claim_sources` only mapped MARC-backed PIDs, so `P2888` (246 items), `P214`
(122), `P973` (63), `P106`/`P8189`/`P1559` (25 each) and `P569`/`P570` reached
the judge with nothing to check — hence "unsupported" on nearly every person.
`build_claim_sources` is now channel-aware: `marc.<slice>`,
`authority.{viaf,mazal,authority_dates,authority_role,authority_names}`,
`hmo_wikibase` (including identifier claims whose authority row lives on the
live wiki item, gated at HMO creation per Rule W-95), `work_candidate_evidence`
/ `local_reference_targets`, and `structural: true` for `P31`/`P3959`, which
follow from the entity type. **Every emitted PID must resolve to a channel.**

**4. Person dates came from a fuzzy name join.**
`_authority_match_for_entity` fell back to `matches_by_name[label.casefold()]`,
so a scribe in a 1642 manuscript was described `(1786-1874)` — a homonym's
lifespan (26 items). Anything asserting biographical fact now passes
`identifier_only=True`; a name-keyed match may still supply the *role*, never
the dates (Rule W-67's exact-ID requirement, now enforced on the canonical
description path too).

**5. Works merged on a title key.** `_work_keys` indexed a work by every
`P1476` value, so items carrying several title forms merged unrelated works —
the Carpentras siddur inherited `סדר אליהו זוטא` (58 items had 2–3 titles).
Identity is now the QID, the local id, or the item's own label;
`canonical_work_titles` keeps the single title form that matches the work's own
label/aliases, and `WORK_MULTIPLE_TITLES` blocks the build.

**6. 82 works shipped the bare fallback description.**
`_work_description_with_attestation` adds century, an identifier-backed author
and the attesting manuscript's shelfmark — a description disambiguates.

**7. 38 `__LOCAL:` targets named items that were never built** (31 manuscripts).
Works dropped by the thin-title (W-98) or evidence (W-68/W-121) gates left the
referring `P1574` pointing at nothing, which pass 2 of the upload would leave as
a literal placeholder. `wikidata_local_refs.resolve_local_references` degrades a
contained-text link to `P1574 → Q234460` + `P1932` catalog title and drops any
other property, reporting counts in the build summary;
`DANGLING_LOCAL_REFERENCE` is a hard gate.

**Stragglers.** `is_too_generic_subject` keeps corpus-wide ethnonyms
(`Jews`, `Judaism`, `כתבי יד`, …) out of `P921` (Rule W-72, enforced at the
resolver). `P195` now resolves two further holders — `Q23308` British Library
and `Q82133` Bodleian Library, **both read live from the Wikidata API on
2026-07-29** per Rule W-26; `The Ben Zvi Institute` resolves to two plausible
entities (a publishing organization and Yad Yitzhak Ben-Zvi) and therefore
**abstains** (Rule W-84's reasoning).

**Cache invalidation:** `WIKIDATA_VERDICT_SCHEMA` → `w138_v1`, Studio salt →
`hmo-wikidata-v11`, `WIKIDATA_STUDIO_BUILD_SCHEMA` → `source-aware-works-v8`.

**Offline gate before any judge run.**
`backend/scripts/check_wikidata_export_quality.py` now reports
`blocking_counts` (must be 0) separately from `informational_counts`
(`work_missing_existing_qid` is expected for CREATE works). Baseline on export
(14): **589 blocking** — `claim_without_provenance_row` 269,
`work_boilerplate_description` 82, `work_multiple_p1476` 58,
`missing_p407_with_language_evidence` 48, `claim_without_evidence` 48,
`dangling_local_reference` 31, `person_dates_without_authority_evidence` 28,
`p407_drops_secondary_language` 20, `dimension_contradicts_extent` 5.

**Curator ops after deploy:** Wikidata Studio **Rebuild (skip cache)** on the
canonical source → run the checker on a fresh export → only when
`blocking_total` is 0, re-run **Verify with AI**.

Mirror caveat (Rule R5 / W-43 residual): `field_handlers.py`,
`marc_subject_resolve.py`, `item_builder.py`, `manuscript_projection.py` and
`property_mapping.py` were hand-edited in the web copy. Do **not** run
`sync_converter_to_web.sh` until the desktop repo carries the same changes.

Tests: `backend/tests/unit/test_wikidata_wave2_projection.py` (39).

**Follow-up on export (15)** — the first rebuild under this rule dropped the
offline gate from **589 → 32 blocking**: `claim_without_provenance_row` (269),
`dangling_local_reference` (31), `missing_p407_with_language_evidence` (48),
`p407_drops_secondary_language` (20) and `work_multiple_p1476` (58) all reached
**0**, and verdicts improved to 223 full/pass of 308 judged (from 186). The 32
residuals were two real defects and two checker bugs:

- **Unmapped PIDs (5).** `P1922` (first line), `P655` (translator), `P9046`
  (commentary by) and `P5816` (condition) had no `CLAIM_SOURCE_SLICES` entry, so
  they arrived `supported: false`. Added. The empty-channel fallback also
  mislabelled them `structural` — it now says `unmapped`, since "structural"
  asserts a claim needs no evidence and that is only true for `P31`/`P3959`.
- **Legacy work descriptions (21).** `_work_description_with_attestation` was
  applied on the canonical path only; `work_projection._get_or_create_work`
  still emitted the bare fallback. Both paths now name the attesting shelfmark.
- **Checker: dimensions.** The projection was correct (`9.5X14.5 ס"מ` → 95 ×
  145 mm); the checker compared millimetre claims against centimetre MARC text
  and flagged all 5. It now compares in both units with a 0.5 mm tolerance.
- **Checker: person dates.** It looked for `birth_year` in
  `work_candidate_evidence` instead of `authority_evidence`, so a properly
  identifier-backed `scribe (1632-1703)` (Mazal + VIAF, both present) was
  flagged. Fixed.

**Follow-up on export (16)** — the gate reached **0 blocking** and persons
improved sharply (full 89 → 126, partial 26 → 3, fail 18 → 6), but **works
regressed** (fail 7 → 19) because two W-138 changes of mine were wrong, and the
gate could not see either:

- **`952$a–d` are not shelfmark data in this corpus.** They hold rights, audit
  and export notes (`"Public domain; Contract"`, a cataloguer's name); the NLI
  shelfmark is **`090$a`** (`"F 3238"`). Mapping 952 into the `shelfmark` slice
  meant the judge saw rights text where it expected a shelfmark, so **all 105**
  works cited an attestation it could not verify. `shelfmark` is now
  `090$a / 099$a / 852$j / 852$h / 852$c`; `952$a–b` moved to `rights`.
- **A work's attestation must be verifiable.** The description now cites the
  **control number** (`attested in NLI record 990001499320205171`), which is in
  the item's own `record_ids` and `P3959` — not a shelfmark, which is not part of
  a work's evidence. This also removes the `attested in MS Ms. Heb. …` double-MS
  (8 items).
- **`P1476` provenance is entity-aware.** A work's title is evidenced by
  `marc.title` only when the work *is* the record's main title (`100/245`); for a
  505/500/RELATED-derived work, citing `marc.title` handed the judge the
  manuscript's *different* title as "evidence" — contradiction, not support.
  Derived works now cite `marc.contents` / `marc.notes` +
  `work_candidate_evidence`.
- **A known-QID work must not be minted as a local CREATE.** `הגדה של פסח` was
  accepted with reason `known_wikidata_work` yet shipped `existing_qid: None`,
  i.e. a duplicate of an item already on Wikidata.
  `_known_qid_from_work_evidence` recovers the QID from the accepting evidence
  row when the item's own (longer ISBD) label no longer matches exactly
  (Rule W-78 / W-114).
- **Title claims are sanitised like labels.** `P1476` shipped
  `"הגדה של פסח :" "מנהג אשכנז."` while the label carried the clean form —
  `_claim_value_for` routes `P1476`/`P1680`/`P1932` through
  `sanitize_work_title` (64 items).

New checker codes so neither class can hide again: `attestation_not_in_evidence`
(a description may only cite what the item's own evidence carries) and
`title_claim_has_quote_wrappers`. Both were **invisible** to the gate that
reported 0 on export (16); re-running the extended checker on that same export
reports **169 blocking** (105 + 64), which is the honest number.

### Rule W-139 — AI verify asks Wikidata whether the item already exists (added 2026-07-30)

The upload path has been fail-closed on duplicates since Rule W-30, but nothing
earlier in the flow said so: an item could be built, judged, approved by a
curator and only *then* discovered to duplicate a live Wikidata item. Verify now
probes for an existing item and hands the answer to the judge as evidence.

Measured on run `48ba6c13` export (16): **12 of 206 probeable CREATE candidates
already exist on Wikidata** — Yom-Tov Lipmann Heller (`Q66439`), Samuel ibn
Naghrillah (`Q467161`), Abraham Firkovich (`Q2390259`), Yihye Bashiri
(`Q22935567`), … and one manuscript already imported as `Q134603946`
("KTIV990001343040205171"). Creating those would have been 12 duplicates.

**Action API, never WDQS.** Rules W-116 / W-119 forbid live SPARQL here — it
produced 429s and read timeouts that hung whole jobs. CirrusSearch answers the
same question over the light Action API:
`action=query&list=search&srsearch=haswbstatement:P8189=987007262418105171`.

- **Identity, not similarity.** Probes are by identifier only — `P3959` for
  manuscripts, `P214`/`P8189`/`P244`/`P227` for persons. Label similarity is
  never treated as duplication: homonymous scribes and works are normal
  (Rules W-37 / W-84).
- **Batched + throttled, because unthrottled probing 429s.** Measured: 50 of 60
  single probes failed. `probe_batch` pipes up to 20 `PID=value` pairs into one
  query (`haswbstatement:P214=A|P8189=B`), each hit is attributed by reading that
  item's claims, requests share a ≥1.1 s interval and honour `Retry-After` and
  `maxlag`. Full 313-item corpus: 206 probes in ~100 s, and answers are cached
  content-addressed (`kind="wikidata.duplicate_probe"`, Rule W-25) so repeats are
  free.
- **Fail closed, never fail silent.** `unavailable` / `skipped` / `not_run` mean
  *unknown*, never "safe to create". The 104 works have no identifier to probe and
  are reported `skipped` with that reason stated — a silent `absent` there would
  be a lie (Rule W-110's no-silent-caps reasoning).
- **Budget + kill switch.** `WIKIDATA_DUPLICATE_PROBE=0` disables;
  `WIKIDATA_DUPLICATE_PROBE_MAX` (400), `_INTERVAL` (1.1 s) and `_TIMEOUT` (8 s)
  bound it. Runs in the verify **worker** during scope preparation, never in a
  request handler (Rule W-59).
- **Rubric.** `candidates_found` on a CREATE item ⇒ `type_ok="no"`,
  `overall="fail"`, naming the QID and matched identifier so the curator links
  instead of creating. An identifier match is an identity match even when labels
  differ. `unavailable`/`skipped` is a caveat in `reasoning`, not a fail.
- **Offline gate.** New checker code `create_would_duplicate_existing_item`,
  which reports the matched QID in the finding row.

**Correction (2026-07-31).** `attach_duplicate_evidence` uses the *batched*
path, which never called `probe_item` and therefore never touched the cache — so
the probe re-spent ~100 s of HTTP on every verify run despite Rule W-51. It now
caches per `(pid, value)` identifier, so a lookup is shared across every item
using it and free on a re-run; **absences are cached too** (that is the common
case) under a 7-day TTL, short enough that a newly created Wikidata item is not
missed for long. Cache reads and writes each take their own short transaction —
the HTTP never runs inside one (Rule W-40).

Works remain unprobeable by identifier — an honest gap, not a solved problem.
Closing it needs a curator-reviewed label+author search, which is a weak signal
and must not auto-block (Rule W-84).

Tests: `backend/tests/unit/test_wikidata_duplicate_probe.py` (13).

### Rule W-140 — Manuscript metadata MUST be recovered from MARC before it is generated (added 2026-07-30)

Export (17) reached **0 blocking** offline findings and 240/280 clean verdicts,
so the residual quality gap was breadth, not correctness. A head-to-head
against `Q134603946` — an NLI manuscript hand-created on Wikidata in 2025 by
editor `Lapon-Kandelshein Essi` — showed the shape of it: **23 statements to
our 15**. They carried extent, material, location, subject, collection and the
NLI link; we carried shelfmark, script, copyright and channel provenance on 13
of 15 claims against 0 references on 22 of their 23.

Measured across our 68 manuscripts, most of that gap was **data we already had
and dropped**, not data needing generation:

| MARC slot | had data | emitted | cause |
|---|---|---|---|
| `856$u` → `P953` | 63 | 1 | collapsed-key ingest never derived `digital_url` |
| `300$a` → `P1104` | 62 | 45 | parser took the first number adjacent to a folio unit |
| `340$a` → `P186` | 23 | 2 | exact-match vocabulary missed materials named in prose |
| `561$a` → owner/place | 37 | 0 | genuinely unstructured Hebrew narrative |

Invariant:

1. **Recover before generating.** A field present in MARC is projected by
   deterministic code. An LLM is only for prose no parser can reach.
2. **The extent parser fails closed and sums honestly.**
   `converter/transformer/extent.py` is the single implementation (the desktop
   `FieldHandlers._parse_extent` delegates to it). It sums every leaf sequence
   (`111, [2] דף` = 113; `3 כרכים (300, 207, 110 דף)` = 617 in 3 volumes),
   reads page and Hebrew-numeral (gematria) units, ignores parenthetical
   foliation notes, and returns **None** for a unit it cannot name (`עמודות`),
   a folio *reference* (`דף 2א-2ב`) or a bare number. A unit word is never read
   as a numeral — `דף` is gematria 84. The resolved unit is stamped as
   `extent_unit` so the projection never re-sniffs the string.
3. **`url`-typed claims must be URLs.** `856$u` arrives quote-wrapped and
   sometimes holds prose, so `P953` is gated on an `http(s)` scheme at the emit
   site, not only at ingest.
4. **Material stays a closed vocabulary.** `materials_in_text` matches
   `MATERIAL_TO_QID` terms as whole words (allowing one Hebrew prefix letter,
   `ופפירוס`) and suppresses negations. 340$a in this corpus is a free-text note
   about the copy — autographs, binding, multiple hands — and
   `בכתיבות אחדות` ("in several hands") is **not** a material.
5. **A generated description may not contradict its own item.** The `he`
   manuscript description takes its language word from the record via
   `_LANG_CODE_TO_HEBREW`; a hardcoded `עברי` had 10 Arabic/Italian manuscripts
   contradicting their English description. Israeli holders render in Hebrew
   from `_HEBREW_INSTITUTION_NAMES`; foreign institutions keep their own name
   rather than have us invent a Hebrew form.
6. **LLM extraction is span-grounded, closed and advisory.**
   `marc_llm_extract.py` sends the 500/541/561/563/583 prose to a tier-1 model
   (DeepSeek V4 Flash on Qubrid by default, `MARC_LLM_EXTRACT_MODEL`) and keeps
   a proposal **only** when its quoted `span` appears verbatim in the record and
   its property is one of the already-audited constants `P127` / `P1071` /
   `P186` — the extractor never introduces a new P/Q (Rule W-26). Material
   values must resolve through `MATERIAL_TO_QID`. Results are content-addressed
   in the inference cache (Rule W-51), bounded by `MARC_LLM_EXTRACT_MAX`, and
   disabled by `MARC_LLM_EXTRACT=0`. The extractor takes a session **factory**
   and never holds a transaction across a model call (Rule W-40). It runs in the
   **build job** as the "mining provenance prose" phase — never on the verify
   scope path, where one call per manuscript hung "Loading Studio scope…" for
   minutes. The corpus cache is read in one bulk query, only misses reach the
   model, and those overlap under `MARC_LLM_EXTRACT_CONCURRENCY` (default 6).
   **The mining phase MUST load the MARC prose itself.** Built Studio items name
   their records as `record_ids`/`records` and carry no MARC — that is attached
   only on the verify path. Export (19) proved the cost of assuming otherwise:
   68 of 68 manuscripts had zero readable prose, the phase was a 0.4 s no-op,
   nothing was persisted, and every item reported `not_run`. The phase scopes
   `load_run_marc_records_scoped` to the manuscripts in the build, projects only
   the three `SOURCE_SLICES`, and pops `_marc_context` before persisting so the
   cache row keeps its Basic-dyno budget (Rule W-131).
   **The prompt MUST name what each property means.** `marc_llm_extract_v1` sent
   bare PIDs; the model then routed languages (`לאדינו`, `ערבית`, `לטיני`) and
   holding libraries into `P1071` (location of creation). `v2` renders
   `SUPPORTED_PROPERTIES` with its descriptions and states that a language,
   script or holding library is never a place of creation. A prompt-semantics
   change bumps `EXTRACT_SCHEMA` so old-semantics cache rows are not served.
7. **Proposals are never claims.** They surface as
   `verify_evidence.llm_proposals` for the curator and the judge, and nothing is
   projected into `statements`. Generation is not an evidence channel
   (Rules W-72 / W-67 / W-138), so the rubric forbids a proposal from changing
   any verdict axis, and `unavailable` / `no_source` describes the extractor,
   never the item.

**Root cause of the empty verdict column (2026-07-31).** The `llm_proposals`
follow-up below was the *second* instance of one defect; the first arrived with
Rule W-139. `verify_evidence.wikidata_existing.duplicate_check` is produced by a
live Wikidata probe that only the **verify** worker runs, so verify hashed
`absent` / `candidates_found` while the review table hashed `not_run` — every
verdict read as stale and the AI-verdict column showed `— —` for all 313 rows.

**Invariant: the verdict fingerprint may contain only state the READ path can
reproduce.** It answers "is this the same item state the judge saw?", so a
channel that exists solely because the verify worker did external I/O cannot be
part of it. `duplicate_check` is excluded via
`_EVIDENCE_SUBKEYS_OUTSIDE_FINGERPRINT` (the subkey only — `existing_qid` and the
authority rows in the same channel still key the verdict, so the exclusion stays
surgical); its own 7-day cache TTL governs freshness instead. Verdicts written
under the old key cannot be recovered by fingerprint arithmetic — the read path
has no probe result to reproduce — so they need one more verify run to be
re-keyed. Tests:
`test_wikidata_verdict_cache.py::TestPathDependentEvidenceNeverKeysAVerdict`.

**Follow-up (verdicts vanished from the table, 2026-07-31).** Adding
`llm_proposals` to the evidence pack silently put it inside the verdict cache key
(`fingerprint_verify_evidence` dropped only `marc`), so the AI-verdict column
went empty for every row: verify hashed `status: not_run` while the read path
hashed the `ok` pack the build had mined. Advisory evidence MUST NOT key a
verdict — the rubric already forbids a proposal from moving any verdict axis, so
including it in the key was wrong by construction. `llm_proposals` now joins
`marc` in `_EVIDENCE_KEYS_OUTSIDE_FINGERPRINT`, and
`sanitise_stale_wikidata_verdict` recognises the pre-fix key shape and rewrites
it forward so verdicts already written are recovered instead of lost. Whenever a
channel is added to the pack, decide explicitly whether it belongs in the key.
Tests: `test_wikidata_verdict_cache.py::TestAdvisoryEvidenceNeverKeysAVerdict`.

Tests: `backend/tests/unit/test_marc_extent_and_digital_access.py` (27),
`test_marc_llm_extract.py` (20).

### Rule W-142 — Projection must not lose what the build already knows (added 2026-07-31)

Export (18) reached 0 blocking findings and 243/280 clean verdicts, and auditing
the residue found four places where the build **had** the right answer and threw
it away. Each is a lost-information bug, not a knowledge gap:

1. **Contained works were replaced by a placeholder.** 42 `P1574` claims
   degraded to generic `Q234460` ("text") — but **32 of them named a work that
   was in the same build** under a different local id. `resolve_local_references`
   now indexes emitted works by every title they answer to (labels plus their
   `P1476` claim) and relinks the `__LOCAL:` target before degrading. Note the
   two title properties are NOT interchangeable: `P1932` ("stated as") carries
   the catalog wording on the referring claim, `P1476` is the work's own title —
   conflating them made the index empty and every relink miss. A relink to the
   referring item itself is refused, so the circular `P1574` the judge flagged
   cannot be created.
2. **The catalogue URL was dropped by the merge.** `P973` legitimately holds
   both the HMO bridge and the catalogue's own record URL (MARC `856$u`), but
   `_CANONICAL_PREFERRED_PIDS` suppressed the legacy statement because that
   *property* was already present — so 0 of 68 manuscripts carried their
   catalogue link. For `_MULTI_VALUE_CANONICAL_PIDS` only an identical **value**
   is a duplicate. `P31` must stay strict: merging legacy types back in
   reintroduces the discouraged classes Rule W-98 forbids.
3. **A printed facsimile stayed typed as a manuscript.** Only the legacy
   projection reads `500$a` `דפוס צלום`, and `P31` is canonical-preferred, so
   `Q87167` overwrote the correct `Q571`. The merge now carries
   `semantic_type="printed_facsimile"` across and swaps the type, and the `he`
   description says `מהדורת פקסימיליה מודפסת` rather than `כתב יד`.
4. **The `he` label hardcoded holder and language.** It emitted
   `כתב יד עברי, ספרייה לאומית, <shelfmark>` verbatim, so an Israel Museum
   manuscript announced the National Library as its holder (Rule W-82). It now
   takes the language from the record and the holder from
   `_HEBREW_INSTITUTION_NAMES`, keeping a foreign institution's own name rather
   than inventing a Hebrew form.
5. **LLM proposals were mined but never persisted.** `_mine_provenance_prose`
   mutated `cached.result_items` *after* `execute_studio_build` had already
   written the cache row, so all 313 items exported `llm_proposals: not_run`
   while the extractor had genuinely run. The build job now writes the enriched
   items back onto the durable cache row.

**A judge verdict is a hypothesis, not a fact.** The same audit had the judge
assert that MARC `tat` should map to `Q4927` rather than our `Q25285`. Live
lookup (Rule W-26): `Q25285` **is** Tatar; `Q4927` is
*"Category:History of Dominica"*. Acting on that verdict would have reproduced
the Palme d'Or incident. Verify any P/Q a verdict recommends before changing a
mapping.

Tests: `backend/tests/unit/test_wikidata_projection_recovery.py` (11).

### Rule W-143 — Holding institutions resolve through one audited table (added 2026-08-02)

`P195` was resolved by a hand-rolled `if`-chain covering four institutions, so 53
of 68 manuscripts carried an inventory number with no holder QID beside it — even
though their labels named a holder, across **22 distinct institutions**.

1. **One table, live-verified.** `converter/wikidata/holding_institutions.py` maps
   name variants → QID with **the English label recorded beside each QID as
   fetched** (Rule W-26). The 2026-08-02 batch resolved 18 institutions via
   `wbsearchentities` + `wbgetentities`.
2. **Abstention is explicit, not an omission.** `ABSTAINED_INSTITUTIONS` names
   each unresolvable holder *and why*: Ben Zvi resolves to two plausible entities
   (`Q3571277` Yad Yitzhak Ben-Zvi vs `Q99770351` Ben Zvi Institute), and the
   Montefiore Library and Lehmann Foundation have no Wikidata item. They emit no
   `P195` and never fall back to NLI (Rule W-75).
3. **Verified evidence beats an external payload.** When the table and an
   authority row's `wikidata_qid` disagree, the table wins — it was audited; the
   payload's provenance is unknown.

The table is not only a label: it is half of the Rule W-144 duplicate key.

### Rule W-144 — `absent` MUST mean every key was probed (added 2026-08-02)

Manuscripts were probed on `P3959` alone. Live check of all 33 Samaritan
manuscripts on Wikidata: **33 of 33 carry no `P3959`**, yet each is identifiable
by holder + shelfmark — `CAJS Rar Ms 75-117` (Penn `Q49117`), `MS. Bodley Or. 699`
(Bodleian `Q82133`). The one probe we ran could not see the imports most likely to
collide with us.

1. **Second key: `P195` + `P217`, as a conjunction.** `haswbstatement` joins with
   `|` as **OR**, so an AND is space-separated and cannot be batched — one request
   per item, inside the same probe budget.
2. **Fail closed on both sides.** No `P195` (an abstained holder) or two
   shelfmarks ⇒ no composite probe. A one-sided lookup is never substituted.
3. **`absent` requires every key to have answered.** A probe that failed or never
   ran downgrades the item to `skipped` with the reason. Reporting `absent` off a
   partial probe is the precise false negative this rule exists to prevent.
4. **Unbatchable keys MUST be bounded.** Identifier probes pack 50 to a request;
   a conjunction or a title cannot be batched at all, so on the reference corpus
   they added ~173 sequential CirrusSearch calls. Search is the expensive
   endpoint: the 2026-08-02 run earned `429 Too Many Requests` and, with four
   polite retries each, left verify on "Loading Studio scope…" for tens of
   minutes. `WIKIDATA_DUPLICATE_PROBE_UNBATCHED_MAX` (default 40) caps them and
   `..._TRIP` (default 3) consecutive failures stops probing for the rest of the
   job. Everything dropped reports `skipped` and is logged — never a silent cap
   (Rule W-110).
5. **The answer MUST be visible.** Export (19) said `duplicate_check: not_run` on
   all 313 items while **207 answers sat in the cache** — `_wikidata_existence`
   lives in the verify process's memory and is outside the verdict fingerprint
   (Rule W-136), so no read path showed it. `attach_cached_duplicate_evidence`
   stamps the cached answer on read paths, **cache-only**: opening an export must
   never become external I/O. No cache entry reads as `not_probed`, never
   `absent`.

**Amended 2026-08-05 (Rules W-159 / W-160).** Composite and title keys ARE
batchable: ``probe_titles_batch`` groups by class and ORs ``inlabel:`` clauses,
``probe_composites_batch`` ORs the selective PID and then enforces the FULL
conjunction client-side against each hit's claims — the batched query is a
deliberate superset and the AND is never substituted by a one-sided lookup. The
unbatchable budget now bounds only the residue (groups that errored), the residue
is interleaved across probe classes by ``order_unbatchable_fairly`` so the cap
cannot land on one class, and a capped key persists a ``deferred`` marker that a
later job retries. The duplicate answer has exactly one writer.

### Rule W-145 — Works MUST be probed for duplicates (added 2026-08-02)

Works had **no duplicate check at all** — `_IDENTIFIER_PIDS_BY_TYPE["work"]` was
empty, and 0 of 105 works carry any identifier. The collisions here are the most
certain in the corpus: the judge already caught us proposing a new item against
`Q623354`, the Passover Haggadah.

1. **Probe `inlabel:"<title>" haswbstatement:P31=<class>`**, one request, only
   when exactly one title and exactly one class are present.
2. **A title is a likeness, not an identity.** Hits carry
   `requires_curator_confirmation` and `matched_on: title~…`. Nothing downstream
   may auto-match, auto-adopt, or suppress a CREATE on this evidence alone.
3. **A manuscript never gets a title probe.** It has real identifiers; a
   likeness must not dilute them.

**Amended 2026-08-05 (Rule W-145 follow-up).** Works are batched by class and
interleaved with the other probe classes, so works are never the class the budget
starves. Before this, ``unbatchable`` was ``sorted(pending)`` and ``"P195+P217"``
sorts before ``"title+P31"`` — every manuscript composite key was issued before any
work title key, and 29 works reported ``not_probed`` with their keys already
computed.

### Rule W-146 — Created items MUST be reachable from one another (added 2026-08-02)

LOD is the point of the project, and the graph was one-directional: 92 internal
edges, **91 of them originating from a manuscript**, with **124 of 140 person
items having nothing pointing at them**.

The cause was not notability — **122 of 140 persons carry `P214` (VIAF)** and are
perfectly citable. `ROLE_TO_PID` simply had **no entry** for `former owner` (49
approved rows on the reference run), `mentioned` (27) or `signatory` (13). Each was
dropped with a log line, and `former owner` was additionally short-circuited
before the lookup.

1. **Every approved person role either maps to a property or is refused for a
   stated reason.** `seller` (the data model forbids modelling auction houses as
   owners) and `censor` remain refused. Silence is not a decision.
2. **A former owner is `P3342` (significant person), not `P127`.** Verified live
   2026-08-02: `P3342` is *"person linked to the item in any possible way"*, which
   is unambiguously true; `P127` is *"owner of the subject"* and, unqualified,
   asserts **current** ownership. The data model does describe `P127` as the
   ownership chain distinguished by `P580`/`P582` — upgrading to it requires date
   evidence from `561$a` prose that we do not yet parse.
3. **Never create an item for the sake of an edge.**
   `person_projection` refuses a person with no external identifier, citing
   **Wikidata:Notability**. Of 21 approved work-author headings, **0 carry a VIAF
   or Mazal id**, so those works keep `P2093` — with no item to link to, the name
   string is exactly what Wikidata's guidance prescribes. `P2093` is a defect
   **only** when a person item for that author does exist.
4. **The canonical context MUST stamp `marc_authority_matches` onto its records,
   in the desktop shape.** It indexed the matches for its own lookups and never
   wrote them back, so `_find_work_author_match` had nothing to read. The shape
   matters: a raw DB row has `entity_text`/`viaf_id`, while the builder reads
   `name`/`viaf_uri` — passing the raw row makes every person fail the notability
   check for want of an identifier that was in fact present.

### Rule W-153 — Wikidata Studio cache rows MUST not preserve identifierless persons (added 2026-08-03)

Run `48ba6c13-115c-4763-bff1-c08b9031b518` displayed an `Aaron` person with
local ID `mazal:987007257211705171` and a `NO_IDENTIFIER` ERROR. The current
legacy builder, given that identifier, emits both P214 and P8189 and validates
cleanly; the row was an older Postgres Studio cache payload, not a fresh
authority projection. The build fingerprint had no code/schema version that
invalidated this pre-notability row, so a normal page load kept it reviewable.

The Studio build schema is now `source-aware-works-v8`. In addition,
`studio_cache_has_stale_validation` rejects any cached person carrying an
ERROR-level `NO_IDENTIFIER`: cache-hit paths treat it as stale, GET exposes
`cache_stale=true`, and the curator must force-rebuild before review or upload.
The cache rule applies to both legacy and canonical source rows; the upload
validator remains the final write-path gate.

### Rule W-154 — Canonical Wikidata Studio merges MUST omit identifierless persons (added 2026-08-03)

The production rebuild of run `48ba6c13-115c-4763-bff1-c08b9031b518` ran
successfully after W-153, but the canonical result still logged
`NO_IDENTIFIER`. The legacy builder correctly skipped many identifierless
persons; canonical enrichment then allowed an identifierless canonical or
unmatched legacy person to survive the final merge and cache write.

`merge_legacy_into_canonical` and the final canonical assembler now apply the
same publishability boundary after matching, overrides, and reconciliation,
before cache persistence: a person must have an existing QID or a non-empty
P214/P8189/P244/P227/P213/P268 statement. Trusted VIAF/NLI/QID on authority
evidence MUST be stamped first (Rule W-188); otherwise the person is omitted,
so the Studio corpus cannot contain a person that the final validator marks
`NO_IDENTIFIER` (R70). Name-only people are never CREATE targets.

### Rule W-155 — Canonical Wikidata Studio finalization MUST be post-filter and source-scoped (added 2026-08-04)

The first W-154 rebuild removed the identifierless row but still exposed
non-full AI verdicts caused by claims that were finalized in the wrong order or
with the wrong evidence scope. The canonical assembler now:

1. applies curator overrides before final filtering;
2. omits people whose exact authority match is hard-rejected or chronologically
   impossible for every source record, and preserves those hard-reject flags so
   legacy enrichment cannot restore their dates;
3. removes broad `P921` subjects and `P195` values lacking a verified current
   holder in the manuscript's own MARC record;
4. resolves `__LOCAL:` references only after the public item set is final; and
5. stamps the source MARC control number into accepted work evidence.

This keeps the cached Studio corpus, the verifier evidence, and the eventual
QuickStatements export on the same fail-closed public projection. *Why:* the
production audit found unsupported local edges, broad `Jews` subject claims,
holder mismatches, authority dates from the wrong person, and work evidence
whose source record was not visible to the judge.

### Rule W-159 — The duplicate answer has exactly one writer (added 2026-08-05)

Export (23) reported `verify_evidence.wikidata_existing.duplicate_check.status`
as `not_run` on **all 343** items while 314 answers sat at the top level of the
same rows. `export_wikidata_items` built the evidence pack inside
`fetch_merged_wikidata_items` and only stamped `_wikidata_existence` afterwards,
so `build_verify_evidence_pack` always took its `not_run` fallback and nothing ever
republished it. Two surfaces, two writers, two orders — the third such incident
after export (19).

Invariant:

1. **`stamp_duplicate_check` is the only writer.** It puts the *same object* on
   `item["_wikidata_existence"]` and inside the evidence pack, so the two cannot
   drift and the order cannot matter. Called at the tail of both
   `attach_duplicate_evidence` and `attach_cached_duplicate_evidence`, and after
   every `enrich_items_with_verify_evidence` — rebuilding the pack would otherwise
   discard an answer stamped earlier.
2. **Read the answer through `duplicate_status_for_item`.** It checks the live
   result, then the pack, then `_duplicate_status` — which is all a persist-slim
   item keeps, because `fingerprint_verify_evidence` strips the pack's copy.
3. **The export derives the top-level field from the pack**, never the reverse.

### Rule W-160 — A capped probe MUST be distinguishable from an unattempted one (added 2026-08-05)

29 work items reported `duplicate_check.status = "not_probed"` with the note "no
probe has run for this item yet" — while their probe keys were sitting right there
in the same object, already computed. The keys had been dropped by the unbatchable
budget, and a dropped key left **no cache row at all**, which on the read path is
indistinguishable from a key nothing ever looked at.

Invariant:

1. **A capped key persists a `deferred` cache row** carrying the reason. The
   export reads it as `skipped` with `reason: "capped"` and a note naming the cap,
   never as `not_probed` and never as `absent`.
2. **A deferred row is a MISS for the probe.** `attach_duplicate_evidence` retries
   it, because treating it as an answer would let the 7-day cache TTL freeze the
   cap in place for a week.
3. **The offline checker separates them** — `work_create_probe_capped` (coverage
   gap the next run closes, informational) vs
   `work_create_without_duplicate_probe` (never attempted).

### Rule W-161 — A holder name is either audited or the build fails (added 2026-08-05)

Amends Rules W-75 / W-82 / W-143.

Incident: 11 of 68 manuscripts shipped labelled `Jerusalem, NLI, F …` while MARC
710 named Braginsky, a private collector, or nothing at all. Two faults compounded:
`_holding_institution_name` gated acceptance on a substring keyword list that
rejected "Braginsky Collection" — "collection" lives in
`_PERSON_NAME_QUALIFIER_WORDS`, not `_INSTITUTIONAL_KEYWORDS` — and both label
builders filled the gap with a hardcoded `holding or "Jerusalem, NLI"`.

A bare `None` from `institution_qid` conflated three different facts: verified,
reviewed-and-unlinkable, and never-audited. Three real institutions sat in that
third bucket.

Invariant:

1. **`resolve_holder` returns a status, not a `None`** — `resolved` / `abstained` /
   `unknown` / `placeholder`, each with a reason. `unknown` is a build error;
   `abstained` is a reviewed decision and only informational.
2. **Label precedence, and it NEVER ends at NLI.** Verified table label, else the
   record's own attested 710 string (attestation, not fabrication), else the
   shelfmark alone. The no-shelfmark fallback is
   `Hebrew manuscript, NLI record <cn>` — a catalogue designation, not an
   ownership claim.
3. **One extractor.** `holder_names_from_record` feeds both the label and P195, so
   the name that keys one cannot differ from the name that keys the other.
4. **The gate blocks `UNAUDITED_HOLDER`, `FABRICATED_HOLDER` and
   `HOLDER_QID_UNVERIFIED`.** None of them is a curator decision (Rule W-137);
   each clears by verifying a QID live and adding a table row, or by recording an
   abstention with its reason.
5. `scripts/audit_holding_institutions.py` reports the buckets for a run or an
   export. **`unknown` MUST be empty.**

### Rule W-162 — Every PID a projection can emit has a channel row (added 2026-08-05)

Amends Rules W-137 / W-138.

21 statements reached the judge as `channels: ["unmapped"], supported: false` —
P3342 on 16 items, P1891 on 5. Rule W-146 had added both to `ROLE_TO_PID` and to
the person linker but not to any claim-source table, and the rubric tells the judge
that a claim it cannot trace is unsupported. A missing *mapping* read as missing
*data*, for three months.

Invariant:

1. **Role-derived person links have their own channel.**
   `_PERSON_LINK_CLAIM_PIDS` + `_person_link_evidence` invert `ROLE_TO_PID` and
   quote the relator row that produced the edge — the same rows the linker read.
2. **The map is exhaustive and self-checking.** `projectable_property_ids()` is
   *computed* from the `P_*` constants and `ROLE_TO_PID`, and
   `unmapped_projectable_pids()` MUST be empty. A hand-listed set is what went
   stale.
3. **The exclusions are reviewed data, not a test literal.**
   `QUALIFIER_ONLY_PIDS` / `REFERENCE_ONLY_PIDS` in `property_mapping.py` name the
   PIDs that only ever appear inside a statement. Anything not there earns a
   channel row.
4. **`support_status` names the cause.** `no_channel_mapped` is OUR build defect
   and blocks; `channel_empty` is catalogue sparsity and is informational —
   blocking on it would make a thin but valid record unbuildable. `supported`
   stays for compatibility; read the status.

### Rule W-163 — The export-quality gate runs in the build path, on both sources (added 2026-08-05)

`assert_wikidata_export_quality` had exactly one non-test caller, inside the
**legacy** branch of `execute_studio_build`. The `source == "canonical"` branch
upserted the Studio cache and returned without ever calling it — so every defect in
this rule file's neighbours shipped through an ungated path.

Invariant:

1. **Both branches gate before `_upsert_studio_cache`**, and the canonical build
   requests `return_native=True` so the gate has something to check.
2. **Two severities, and the distinction is load-bearing.** Blocking findings are
   build bugs with no curator override (Rule W-137); informational findings are
   reviewed decisions or sparse records and MUST never block.
3. **The evidence-level checks are pure.** They rebuild the pack in-process from
   the serialised items plus MARC; `_wikidata_existence` and `_llm_proposals` are
   absent at build time, so no verify-time fact is consulted.

### Rule W-164 — A manuscript's label is a designation and its inception is the audited year (added 2026-08-05)

Amends Rules W-80 / W-140 / W-82.

Three defects in what a manuscript asserts about itself:

* **64 of 68** items carried the MARC 245 in `labels.he` — the title of a text the
  manuscript *contains*, not a designation for the physical carrier.
* A P195 on Q1256981 rendered `value_label: null` while the verified label sat in
  `holding_institutions` one module away.
* Two items asserted P571 = **1501** while their own MARC 260 $c read
  `מאה ט"ז-י"ז, לפני תל"ו (1676)`.

Invariant:

1. **With a shelfmark or control number present, `labels.he` is the designation**
   and the Hebrew 245 becomes an alias. A title becomes the label only when there
   is nothing better.
2. **Every projected QID carries a gloss** (Rule W-80). `qid_label` defers to
   `institution_label` rather than duplicating the institution table, and the gate
   blocks `MISSING_VALUE_LABEL`.
3. **`manuscript_production_year` is the only P571 source.** It lives in
   `converter/transformer/production_year.py` so the projection can reach it; a
   second copy under `app/pipeline` is the drift Rule W-142 punishes. A
   colophon-attested year NARROWS a century-precision date and never widens or
   invents one; the century stays as P1319/P1326 and the year is referenced
   through P887.
4. **A century RANGE is parsed before a single century.** `_parse_hebrew_century`
   matches the first century in a range, so `מאה ט"ז-י"ז` yielded 1501–1600 and
   silently discarded half the range.
5. **Corollary — a P/Q constant is verified live or it is not written** (Rule
   W-26). The audit behind point 2 found that **all 14** Talmud tractate QIDs and
   **10 of 13** Bible book QIDs were wrong, and both tables are emitted as P921 on
   public items: Shabbat pointed at a species of arachnid, Bava Batra at the
   central bank of Brazil, Jeremiah at "Tom and Jerry". A wrong QID looks exactly
   like a verified one, which is why the gloss must be recorded beside it — the
   wrong gloss on Q9190 ("Jews" for what is actually Exodus) had also put it in
   `_BROAD_MAIN_SUBJECT_QIDS`, dropping a specific biblical subject in the belief
   it was dropping a generic one.

### Rule W-165 — A work item is attested from exactly one record (added 2026-08-05)

The work counterpart of Rule W-137's manuscript-identity clause.

`QDraft_Work_37` shipped three answers to "which record is this work from?": a
label from the HMO snapshot (`מחזור מנהג אשכנז המערבי`), a description citing
record `990000592310205171` — whose MARC 245 is `גלא עמיקתא`, a different work —
and `work_candidate_evidence` sourced from a third record. Manuscripts have had an
identity anchor since Rule W-137; works had none, so three independent walks of
`entity.control_numbers` each stopped at whichever record they reached first.

Invariant:

1. **`_work_identity_record` is the anchor**: the identity control number when it
   indexes, else the UNIQUE record whose titles strictly match the work's own
   label, else fail closed. The description's attestation clause and the evidence
   walk both read it.
2. **`_titles_match` is strict by default.** Equality after work-title
   sanitisation, or up to an ISBD subtitle break. The old `a in b or b in a` is how
   a bare `מחזור` bound to a 42-character title. `loose` remains for discovery and
   ranking only, floored at 8 characters and 2 tokens, and may never ACCEPT
   evidence.
3. **Every evidence row carries `source_record_id` and `source_scope`, even when
   empty** — "no record backs this row" is a stated fact, not a missing key.
4. **A label-keyed merge may not union across records.** Two works that each name
   records and name disjoint ones do not merge without corroborating evidence;
   recordless works still merge, since refusing would mint a duplicate. The
   evidence union dedupes on `(title, record, field)` — deduping on the title alone
   silently kept only the first of two records attesting it — and drops rows whose
   record is not among the merged item's own.
5. **The gate blocks `WORK_EVIDENCE_RECORD_MISMATCH`** when the description cites a
   record the item neither owns nor evidences.

### Rule W-167(b) — An authority identifier must look like the register it claims (added 2026-08-06)

Run `48ba6c13` published **105** statements of `P214 = 987007…` — an 18-digit NLI
J9U number asserted as a **VIAF ID**, which violates P214's own Wikidata format
constraint. The HMO ontology's `viaf_id` property was taken at face value by
`hmo_wikidata_pq_mapper`. For 48 of those persons P214 was the *only* identifier,
so it was simultaneously what made them publishable under Rules W-153 / W-154 —
dropping it would have deleted the person.

Invariant: `route_authority_identifier` sends the value to the property whose
SHAPE it matches (an 18-digit `987…` is a J9U, a short number is a VIAF cluster),
and refuses a value that fits neither register — an identifier we cannot attribute
is worse than an absent one (Rules W-67 / W-72). The build gate blocks
`IDENTIFIER_WRONG_PROPERTY` and `IDENTIFIER_SHAPE_UNRECOGNISED`.

### Rule W-168 — An item whose identifier already exists on Wikidata is an UPDATE (added 2026-08-06)

Run `48ba6c13`'s rebuild produced 19 fails, and 14 of them said the same thing: the
duplicate probe had found a live Wikidata item carrying this item's own `P8189`,
and the judge — correctly — refused to create a second one and told the curator to
link instead. One manuscript said it about `P3959`. The finding was right and
newly visible (Rule W-156), but leaving the item as a CREATE meant the risk stayed
on the board and a human had to re-key 15 QIDs the probe had already resolved.

Invariant: `adopt_identifier_matched_duplicates` sets `existing_qid` from the
probe, turning the CREATE into an UPDATE. Deliberately narrow, and fail-closed at
every edge:

1. Only `candidates_found`, and only when the item has no `existing_qid` yet.
2. Only IDENTITY keys — an authority/catalog identifier, or a composite whose AND
   was verified client-side (Rule W-144). **A title match is a likeness and stays
   with the curator** (Rule W-145).
3. Only when exactly ONE distinct QID was found. Two is ambiguous, and ambiguity is
   a curator decision (Rule W-37's reasoning). The ambiguity is recorded on the
   item either way.
4. **Adoption does not authorise the write.** The upload path still classifies
   ownership and blocks a foreign item until the curator explicitly accepts that
   QID (Rule W-99). This only stops us *proposing* a duplicate.
5. **Adoption MUST refuse untrusted identity (Rule W-170).** When
   `heading_mismatch` is set, or the probe candidate label conflicts with the item
   label, record `adoption.adopted: false` (and clear a prior bad `existing_qid`).
   Do not blanket-block solely on `wikidata_crosscheck_fail` after identifiers were
   stripped — that left CREATE + live P8189 for the judge to fail under W-139.
6. Applied on the verify path, the export, and the build — the build reads the
   probe cache only, never the network (Rule W-119), so it reflects whatever the
   last verify run learned. Both item shapes are told: the serialised dicts drive
   the curator table, the native items drive validation and upload.

The rubric is amended to match: with `adoption.adopted: true` the duplicate axis is
settled and the judge assesses the claims instead.

### Rule W-169 — Review-table verdict reads MUST replay verify's adoption and live labels (added 2026-08-06)

After verifying only the 19 `unknown` rows on run `48ba6c13`, the modal showed
every item judged and `WikidataItemOverride.ai_verdict` held `full`/`partial`/`fail`
with matching `stable_cache_key`s — but `GET /wikidata-studio?list_view=true`
still rendered 19 unknowns. Two verify-only enrichments were missing from
`fetch_merged_wikidata_items` before stale sanitisation:

1. **Cached QID adoption (Rule W-168).** Verify sets `existing_qid` from the
   probe before fingerprinting. The Studio cache can still be a CREATE until the
   next rebuild, so the table hashed CREATE-shaped rows and dropped the verdicts.
2. **Live value-label glosses (Rule W-80).** Verify stamps `value_label` on
   statement QIDs the static tables cannot gloss. Those labels enter the stable
   fingerprint (only `__LOCAL:` labels are stripped — Rule W-152). List reads
   never glossed, so manuscript keys diverged even when adoption did not apply.

Invariant: before `_sanitise_merged_verdicts`, the merge path MUST
`attach_cached_duplicate_evidence` + `adopt_identifier_matched_duplicates` on the
display rows, mirror adopted QIDs onto the pre-derived stable rows, and
`attach_live_value_labels` on both whenever any stored verdict is present. The
state that keys a verdict is the state the table validates — one item state, not
two. A gloss or adoption failure MUST NOT fail the list read.

Tests: `test_wikidata_item_views.py`
(`test_merged_view_keeps_verdict_after_probe_qid_adoption`,
`test_merged_view_keeps_verdict_when_live_labels_match_verify`).

### Rule W-170 — Non-passing projection defects MUST be fixed fail-closed, not rubric-weakened (added 2026-08-06)

Run `48ba6c13` still had 10 `fail` and 24 `partial` Wikidata Studio verdicts after
the W-169 table fix. The judge was right on every bucket — the builder was wrong.
After the first W-170 ship the table was 18 fail + 19 partial: most person fails
were CREATE + live `P8189` while adoption was blanket-blocked on
`wikidata_crosscheck_fail`. Export (26) after the soft-reject ship still had
27 non-passing rows; these invariants close the remaining gaps without weakening
the eval-agent rubric:

1. **Person identifiers require a trusted authority row (extends W-166).**
   `P8189`, `P214`, and the other cluster-harvested external IDs MUST NOT emit when
   `heading_mismatch` is set or `wikidata_crosscheck_fail` is in the match row's
   `guard_flags`.
2. **Canonical soft-reject MUST strip identity claims, not only dates.**
   `hmo_canonical_wikidata._suppress_unconfirmed_person_identity` removes
   `P569`/`P570`, identifier PIDs, and `P1559`. Persons left identifierless are
   dropped (W-154). Legacy `person_projection` alone is not enough — Studio source
   is `hmo_wikibase+marc`. Auto-detect only the **same-family / different-given**
   conflation (Sara Molho ID on a Shabtai label) — broader preferred↔label
   disagreements (family vs personal headings, toponymic bynames) ship on many
   full-passing rows and MUST NOT strip. Clear a bad `existing_qid` when
   `heading_mismatch` is set.
3. **W-168 adoption MUST refuse wrong identity, not every crosscheck flag.**
   Block on `heading_mismatch`, or when a **same-script** probe candidate label
   conflicts with the item label (Maurizio→Kagel). Manuscripts skip the label
   gate (catalog/composite keys, not title likeness). Cross-script (HE item vs
   EN Wikidata) adopts when (a) a trusted Latin form on the item matches the
   candidate (EN label/alias, or `preferred_name_lat` whose Hebrew preferred
   also matches the HE label), or (b) a small fail-closed HE→Latin given/surname
   map agrees (hyphen-split EN tokens; secondary mapped tokens cover
   `יהודה שאול` ↔ `Yehuda Ben-Shaul`) — never by identifier alone. When adoption
   refuses on label conflict, **strip the probe-matched identifier** from the
   item and rewrite `duplicate_check` to `absent` so CREATE is not still a
   W-139 fail. Clear a prior bad `existing_qid` on heading mismatch or label
   conflict. Do **not** blanket-block adoption solely because
   `wikidata_crosscheck_fail` is present after identifiers were stripped.
4. **P1559 MUST equal the public Hebrew label** (or be omitted) — never a Mazal
   preferred_name that names someone else. Re-align after canonical↔legacy merge.
5. **Canonical-reference P921 requires a topical subject hit.** Bible-book and
   Talmud-tractate QIDs from `canonical_references` emit only when a MARC 650
   topical subject heading also names the same concept
   (`canonical_reference_grounded_in_subjects`). Person/org headings that merely
   contain a biblical name (600 `שמואל`) MUST NOT ground a Books-of-Samuel P921.
   Canonical sanitize also drops ungrounded bible-book P921 and catalog-note
   `P1684` values such as `רשומה זמנית | …`.
6. **Description years follow audited precision (W-164).** English descriptions
   never embed Hebrew century text or century midpoint years; Hebrew descriptions
   omit those midpoints too. `manuscript_record_label` MUST receive the MARC
   record so language follows 041/008, and MUST name the resolved holder (or say
   `catalog record`) — never invent `NLI record` for a Cambridge holding.
7. **Printed facsimiles label as facsimiles in Hebrew.** When
   `_is_printed_facsimile_record`, the `he` designation is facsimile wording and
   stays consistent with `P31=Q571`.
8. **Millimetre dimensions without units.** Unit-less `145X100` pairs are millimetres
   when either dimension is ≥100.
9. **Same-family surname particles.** Soft-reject same-family·different-given
   treats `אל חמדי` / `אלחמדי` as one surname so a father's Mazal ID on a son's
   label is stripped (Person_17).
10. **Date-gated patronymic father-ID.** When Mazal emits P569/P570 and the
    preferred given is embedded as a non-given token in the MARC label (or
    vice versa) while givens differ, strip identity — Person_91
    (יהויכין vs מרדכי 1290–1355). Without dates this must not strip the ~12
    full-passing father/son patterns.
11. **Subset verify MUST resolve `__LOCAL:` from the full Studio catalog.**
    `attach_local_reference_targets(items, catalog=…)` keeps P1574/P3342
    evidence when only non-passing manuscripts are judged.
12. **P1559 equal to `labels.he` is label-backed** in claim_sources when
    authority rows were slimmed; weak editor/commentator descriptions without
    dates fall back to the generic person line.
13. **MARC role wrappers MUST normalise before ROLE_TO_PID.** Forms like
    `(מעתיק)` / `"(מעתיק)"` strip to the Hebrew relator so P11603/P3342 emit
    (`role_normalize.normalize_marc_role`); `מוזכר` maps to P3342.
14. **P1071 is production place only.** MARC 751 / `related_places` /
    non-matching `kima_places` stay on P7153; bare 751$a and
    `$e=related place` MUST NOT fill production `place`. Amran city is
    **Q172597** (verified live) — never Q48200 (Kufra District) or the
    governorate Q275720 alone when a city override exists.
15. **Manuscript P1476 MUST stay MARC 245.** Auto-replacing a linked/known
    work title with the shelfmark (export-29) left `claim_sources` on
    `marc.title` while the value became P217 and regressed 19 `full`→`partial`
    manuscripts in export-30. Do not resurrect that swap without rewriting
    the evidence channel in the same change.
16. **Orphan P3342 bare QIDs drop.** After local-ref resolve, a manuscript
    P3342 naming a public QID that is not any built person's `existing_qid`
    and lacks P1932 is removed (export-29 Malkiel orphan).
17. **Quantity claims MUST carry `unit` into the judge fixture.** P2048/P2049
    are millimetres; omitting `unit` from fingerprint statements made the
    judge treat `95` as centimetres against MARC `9.5 ס"מ` (export-31).
18. **Catalog mention markers MUST NOT pollute aliases.** Trailing
    `(מוזכר)` / ownership relators strip via `_MARC_RELATOR_RE` like other
    MARC role parentheses.

Tests: `backend/tests/unit/test_wikidata_nonpassing_buckets.py`,
`test_person_heading_and_crosscheck.py`, `test_duplicate_qid_adoption.py`.

### Rule W-171 — Corpus-scale Mode-α predicates + Mode-β sticky-full (added 2026-08-08)

Export-32 on canary run `48ba6c13` still had 17 partial + 1 fail after W-170.
Fifteen of sixteen `full→partial` regressions had **identical** claim
signatures — a `w170_v1` schema bump forced DeepSeek to re-score unchanged
payloads. Fixes MUST be predicate-driven for the full filtered corpus
(~123k MARC rows in `filtered_manuscripts_after_906a.tsv`), never CN/shelfmark
allowlists.

**Projection (Mode α):**

1. **ISBD title/subtitle** — `split_isbd_title_subtitle` on 245 `$a`/`$b` so
   P1476 and P1680 never duplicate the full `a : b` string.
2. **P1574 specificity ladder** — `work_link_specificity.refine_exemplar_work_qid`
   prefers megillah/book QIDs (Esther = **Q131068**, live-verified; must stay in
   `QID_LABELS` or the export quality gate raises `MISSING_VALUE_LABEL`), blocks
   whole-Bible/Tanakh when piyyut/miscellany evidence lacks whole-collection
   attestation, and drops redundant bare `Q234460` exemplars.
3. **Agent public QIDs** — `person_linking` withholds a resolved QID when
   `heading_mismatch` or `identity_compatible(marc, label)` fails.
4. **Extent** — P1104 always carries leaf/page unit from `extent_unit` /
   `parse_extent`.
5. **P1922** — only `is_incipit_text` (catalog workflow notes excluded).
6. **Aliases** — subtract per-record contained/related work titles.
7. **Inception** — century `year_start` midpoints must not steal an exact CE
   year embedded in `dates.original_string` (e.g. 1676 inside a 16–17th-c.
   range).

**Verify (Mode β + durability):**

8. **Rubric/skill** — universal Mode-β clauses (absent claims ≠ defects;
   trust `value_label`; honour quantity `unit`; facsimile `semantic_type`;
   WPM holder+shelfmark labels; P1476 may equal linked work title). Skill
   version `w171_v1`.
9. **Sticky-full** — `partition_wikidata_verify_cache` reuses a prior
   `full`/`pass` verdict when the schema-agnostic `claims_fingerprint`
   matches (override `ai_verdict` carried through
   `apply_wikidata_item_override`). Partial/fail never stick; claim changes
   and duplicate-class transitions still re-judge. Verdict schema
   `WIKIDATA_VERDICT_SCHEMA=w171_v1`.

Tests: `backend/tests/unit/test_wikidata_corpus_scale_w171.py`.


### Rule W-172 — Judge fixture keeps quantity unit + export-33 hygiene (added 2026-08-08)

Export-33 on canary `48ba6c13` after W-171: **239 full / 12 partial / 1 fail**.
Nine manuscripts already carried `P1104` with `unit=Q107256474` (leaf), but
`eval-agent/eval_agent/ingest/wikidata_items.py::compact_statements` **dropped
`unit`** when building the judge prompt, so DeepSeek invented “missing unit
qualifier” and partialled correct claims. Backend
`wikidata_verify_fixture.fingerprint_statements` already kept `unit` — the
eval-agent re-compact was the hole.

**Invariants:**

1. **Judge statements must include `unit` / `value_type`** whenever present on
   the Studio statement. The Wikibase quantity `unit` field **is** the unit;
   never demand a separate unit qualifier.
2. **Hebrew manuscript descriptions omit shelfmark** so `descriptions.he` cannot
   equal the holder+shelfmark `labels.he` when the century fragment is absent.
3. **P1684** — scholarly catalog attribution (`לפי דעת`, `מיוסד על`, `וראה:`)
   is a catalog note, not an inscription.
4. **Person aliases** — authority preferred names and seeded aliases that fail
   `heading_matches` against the item label are omitted (no different-person
   alias pollution).
5. **Facsimile works** — descriptions use “printed facsimile edition”, not
   “preserved in a Hebrew manuscript”.
6. **Mode-β** — do not invent that `existing_qid` is a disambiguation page
   without `P31=Q4167410` in evidence (export-33 Person_71 / Q209579 is a
   human, Victor Amadeus II).
7. Schema / skill salt **`w172_v1`**.

Tests: `backend/tests/unit/test_wikidata_export33_w172.py`.

### Rule W-173 — RELATED_WORKS P1574 ladder + Hebrew preferred identity (added 2026-08-08)

Export-34 on canary `48ba6c13` after W-172: **245 full / 6 partial / 1 fail**.

**Projection:**

1. **RELATED_WORKS → P1574** must run `refine_exemplar_work_qid`. Bare
   `Bible` / `תנ״ך` aliases on piyyut manuscripts must not survive; whole-
   scripture attestation comes from the manuscript record, not from the
   candidate alias alone.
2. **P1922** — catalog chronology notes (`בשנת…`, `בעמוד N…`) are not
   incipits (`is_incipit_text`).
3. **P8189** — when a Hebrew Mazal `preferred_name_*` fails
   `heading_matches` against the person label, strip identifiers (export-34
   Person_147/95/32). Latin-only preferred rows are not used for this gate.
4. **Aliases** — post-build `_scrub_person_aliases` re-applies the
   `heading_matches` filter.
5. **P195 value_label** — `Q1028334` is Cambridge University Library in
   `QID_LABELS` (judges must not invent NLI).

Schema / skill salt **`w173_v1`**.

Tests: `backend/tests/unit/test_wikidata_export34_w173.py`.


### Rule W-174 — Catalogue P973 shelfmark gate + Hebrew brackets + holder gloss (added 2026-08-08)

Export-35 on canary `48ba6c13` after W-173: **231 full / 4 partial /
1 verification_failed**. Remaining defects:

1. **P973** — MARC 856 `digital_url` with BL `ref=Or_12354` on a manuscript
   whose P217 is `F 8298` (cross-record contamination). Gate with
   `catalogue_url_agrees_with_shelfmark` on emit + merge.
2. **Aliases** — contained-work elaborations (`פרוש התורה לרש"י` vs work
   `פרוש רש"י`) stayed as manuscript aliases; expand the work-title strip
   (WCE + P1574 local ids + acronym elaboration) on legacy **and** canonical
   paths. A Hebrew **245** as alias under a holder+shelfmark label remains
   intentional (W-164) — Mode-β must not partial solely for that.
3. **P195 gloss** — Leeds `Q24568958` is correct in the audited table, but
   `_enrich_snak` only consulted `QID_LABELS`, so exports/UI lacked
   `value_label` and the judge invented “Robarts”. Stamp via `qid_label`
   (holding table fallback) whenever the gloss ≠ the bare QID.
4. **Hebrew brackets** — `_normalise_label` treated `מע[וצ']ה` as a MARC note
   and produced `מע ה`. Expand Hebrew restoration brackets before note-strip.
5. **P195 fallback** — unaudited contributor/authority QIDs must not name
   P195; only `institution_qid` from the audited table (W-143).
6. **verification_failed** — provider content-filter HTTP 400 on a German
   Zionist-Congress title is **not** a projection verdict (W-158); re-run.

Schema / skill salt **`w174_v1`**.

Tests: `backend/tests/unit/test_wikidata_export35_w174.py`.


### Rule W-175 — Sticky-full survives schema bumps + non-passing verify default (added 2026-08-08)

After W-171…W-174, each Mode-β schema salt bump made the review table blank
every pill and pushed curators to re-verify the whole canary — even when
claims were unchanged. Sticky-full already existed in
`partition_wikidata_verify_cache`, but:

1. **`sanitise_stale_wikidata_verdict`** compared only the schema-salted
   fingerprint, so full pills vanished on list load before verify could stick.
2. **Presentation `value_label` / `property_label`** keyed the fingerprint, so
   stamping an audited holder gloss (W-174 Leeds) busted claims fingerprints
   corpus-wide.
3. The primary Studio button verified **all visible** rows, not non-passing.

**Invariants:**

1. **Review-table sanitise is sticky-full aware** — a prior `full`/`pass` whose
   schema-agnostic `claims_fingerprint` still matches (including the pre-W-175
   label-including shape) is rewritten forward, not blanked.
2. **Cache keys omit presentation glosses** — `fingerprint_statements` drops
   `value_label` / `property_label`; judge fixtures keep them via
   `fixture_statements` (W-80).
3. **Schema salt policy** — bump `WIKIDATA_VERDICT_SCHEMA` only when rubric /
   skill Mode-β changes the judge contract. Pure projection gates rely on
   claims-fingerprint sticky-full; do not salt-bump “just because we shipped”.
4. **Curator default** — Studio primary action is **Verify non-passing**;
   “Verify visible / all” remains available as a secondary control.
5. Partial / fail / verification_failed never stick.

Schema salt **`w182_v1`** (axis-native rule trim); skill pack **`w175_v1`**.

Tests: `backend/tests/unit/test_wikidata_verdict_cache.py` (sticky sanitise +
gloss-agnostic keys).


### Rule W-176 — Designation labels keep only the 245 as alias (added 2026-08-08)

Export-36 on canary `48ba6c13`: **229 full / 7 partial**. Every partial was
the same Mode-β hit: under a holder+shelfmark (or `כתב יד…`) label, a *second*
Hebrew alias named a contained work / poem opening / responsa title from MARC
500 or `variant_titles` (`זהר`, `תקון עזרא`, `שאלות ותשובות הרמב"ם`, …).
W-164 intends the **245** as the searchable alias — not every note title.

**Invariants:**

1. When labels are a manuscript **designation**, aliases may only equal the
   cleaned 245 / P1476 title (deduped).
2. Do not append `variant_titles` as aliases under a designation label.
3. Re-apply the restrict after legacy↔canonical alias union so merge cannot
   reintroduce note titles.
4. No schema-salt bump — pure projection gate; sticky-full (W-175) covers
   unchanged fulls.

Tests: `backend/tests/unit/test_wikidata_export36_w176.py`.


### Rule W-177 — Upload natives MUST carry build-adopted QIDs (added 2026-08-08)

Export-37 on canary `48ba6c13` listed **13** items with `on_wikidata` /
`existing_qid` (identifier-matched UPDATEs from Rule W-168). Upload then
blocked most of them with “Reconciliation lookup could not be completed …
refusing to CREATE” — WDQS timeouts — as if they were still CREATEs.

Root cause: build *does* adopt into `WikidataStudioCache.result_items` via
`_adopt_probed_duplicate_qids`, and export/list read that cache (plus read-path
adoption). But `wikidata_upload` rebuilds **native** items through
`_build_native_items` from HMO/legacy projection and never reapplied the
cached QIDs. `_prepare_for_upload` only skips SPARQL when `existing_qid` is
already set, so the upload path re-hit WDQS and fail-closed.

**Invariants:**

1. After `_build_native_items` projects natives, it MUST run
   `_apply_cached_qid_adoption_to_native`: overlay `existing_qid` from the
   Studio cache by `local_id`, then re-apply probe-cache adoption
   (`_adopt_probed_duplicate_qids`) for anything still CREATE.
2. No live WDQS on that hydrate (Rule W-119) — cache + probe answers only.
3. Do not overwrite a native that already carries `existing_qid`.
4. Build remains the writer of the durable adoption into
   `result_items`; upload is a reader that must not drop it.

Tests: `backend/tests/unit/test_wikidata_upload_qid_hydrate.py`.


### Rule W-178 — Test and live Wikidata credentials MUST be separate Settings secrets (added 2026-08-08)

Canary upload to `test.wikidata.org` failed with
`Login failed. An anonymous token was returned` while the curator’s production
OAuth / bot password was stored under the single Settings key `wikidata`.
MediaWiki bot passwords and OAuth consumers are **per wiki** — a
www.wikidata.org secret does not authenticate against
`https://test.wikidata.org/w/api.php`.

**Invariants:**

1. Settings stores two Wikidata secrets: `wikidata` (live) and
   `wikidata_test` (test.wikidata.org).
2. `upload_target=test` / single-item push `test` unwraps `wikidata_test`
   only — never silently falls back to the live secret.
3. The sealed Publication execution resolves its target-bound server token.
4. Missing secret → 400 with a target-specific Settings pointer.
5. Format remains `Username@BotName:password` (or OAuth/JWT as already
   supported by `WikidataUploader`).

Tests: `backend/tests/unit/test_wikidata_secret_keys.py`.


### Rule W-179 — Wikidata upload jobs MUST log in once and abort on auth failure (added 2026-08-10)

Export-38 on canary `48ba6c13`: **118 failed** logins. Three were
`Incorrect username or password`; the rest were
`too many recent login attempts` after the job built a new
`WikidataUploader` (and therefore a new MediaWiki `clientlogin`) **for every
item**.

**Invariants:**

1. `run_wikidata_upload_job` constructs one `WikidataUploader`, calls
   `ensure_authenticated()` once before the item loop, and passes that
   instance into every `upload_items(..., uploader=…)` call.
2. `_upload_sync` must not construct a second uploader when one is shared.
3. On an auth-shaped failure (`Login failed` / rate-limit / bad format), the
   job aborts remaining items immediately — it must not keep attempting
   logins.
4. Progress / finish payloads record `aborted_auth` when that path fires.

Tests: `backend/tests/unit/test_wikidata_upload_login_once.py`.


### Rule W-180 — Wikidata writes MUST pass WikibaseIntegrator's `is_bot` flag (added 2026-08-11)

Export-39 on canary `48ba6c13`: login succeeded (test bot password OK),
then **119** items failed with
`Session.request() got an unexpected keyword argument 'bot'`.
`WikidataUploader.upload_item` called `wbi_item.write(..., bot=True)`.
WikibaseIntegrator 0.12+ documents the flag as **`is_bot`**; unknown
kwargs are forwarded into `requests.Session.request`, which rejects
`bot=`.

**Invariants:**

1. Every `ItemEntity.write` / `_write` call from the upload path MUST use
   `is_bot=True` (never `bot=True`).
2. Edits remain marked as bot edits for RecentChanges filtering
   (Wikidata:Bots policy) when the account has the bot right.

Tests: `backend/tests/unit/test_wikidata_upload_is_bot.py`.


### Rule W-181 — Test upload path MUST match Studio scope and tolerate test-wiki gaps (added 2026-08-11)

Export-40 on canary `48ba6c13` after login + `is_bot` fixes:

* **115 failed** — `is_bot=True` while the account lacked the MediaWiki
  `bot` right (API hard-fails; the old "silently ignored" assumption was
  wrong).
* **100 never** — upload rebuilt natives from HMO-only
  (`native_items_from_hmo`) while the Studio table showed the
  canonical+MARC merge (works included). Those local_ids never entered
  the job.
* **14 blocked** — live QIDs adopted into Studio but missing on
  `test.wikidata.org` (`wbgetentities` → refuse CREATE).
* **4 blocked** — production WDQS 429/502 fail-closed on test uploads.

**Invariants:**

1. `WikidataUploader` defaults to `is_bot=False`. Opt in only via
   `mark_as_bot=True` or `WIKIDATA_MARK_AS_BOT=true` when the account has
   the bot right. A `"bot" right` API error must not be retried thrice.
2. `_build_native_items` for upload MUST prefer the curator-visible
   Studio cache (same public filter + overrides as verify / the table),
   converting cache dicts via `studio_dict_to_native_item`. Rebuild is
   fallback on cache miss only.
3. When `upload_target=test` / `is_test=True` and a reconciled QID is
   **missing** on test.wikidata.org, clear `existing_qid` and **CREATE**
   on test (do not block). When the QID **exists** on test but is **foreign**
   (not bot-owned), clear `existing_qid` and **CREATE** as well — never
   UPDATE a community test item by live Q-number (Rule W-183). Live uploads
   keep the fail-closed block / foreign-accept path.
4. When `is_test=True` and WDQS reconcile raises
   `ReconciliationUnavailableError`, proceed as CREATE on test. Live
   uploads keep the fail-closed block.

Tests: `test_wikidata_upload_is_bot.py`, `test_wikidata_upload_guards.py`
(test create-on-outage / missing-QID / foreign-alive clear),
`test_wikidata_existence.py`, `test_studio_dict_to_native.py`.

### Rule W-182 — Test uploads MUST remap live P/Q; leftover snaks refuse the write (added 2026-08-17; amended 2026-08-19)

After IPBE, test uploads still failed every manuscript with
`Bad value type … expected globecoordinate/monolingualtext` because
**test.wikidata.org reuses production P-ids for unrelated properties**
(`P1476` is a globe-coordinate there; `P31` is a URL). Retrying the same
write three times does not help.

**Invariants:**

1. On `is_test=True` only, `WikidataUploader` **remaps first**: for each
   live property it searches test.wikidata.org by English label +
   expected datatype (from `property_labels.PROPERTY_LABELS`), keeps
   same-id P when datatypes already match, otherwise rewrites to the
   best `wbsearchentities` hit (**exact** English label only, lowest
   P-number) or CREATEs a property when `property-create` is available.
   Session `_test_pid_map` keys are `(live_pid, value_type)` so a URL
   property cannot satisfy a string snak. After search or CREATE, confirm
   the test property datatype via `wbgetentities` before mapping. On
   `label-with-description-conflict` / property label conflict,
   `_wbeditentity_new` MUST adopt the existing id from the API error or
   an immediate exact-label re-search (Rule W-187). Item-valued snaks get
   the same treatment via `QID_LABELS` (search or one-line stub CREATE).
   Session maps `_test_pid_map` / `_test_qid_map` cache results for the
   job. Pure ranking/rewrite lives in
   `converter/wikidata/test_wiki_compat.py`.
2. After rewrite, `filter_item_for_test_wiki` **lists** leftover
   incompatible claims, qualifiers, and references. Rule **W-186** forbids
   writing the stripped item: leftovers refuse the whole row. Remap and
   stub CREATE must succeed for every projected snak. Live `wikidata.org`
   uploads MUST NOT use this remap/filter — they keep the full WikiProject
   Manuscripts claim set.
3. A remaining `Bad value type` error MUST fail once (no 3× retry).
4. Successful test writes MAY report remapped property/class counts.
   Leftover snaks MUST appear only on a refused (`blocked`) outcome
   (Rule W-186), never as a success suffix.

Tests: `backend/tests/unit/test_wikidata_test_wiki_compat.py`.

### Rule W-183 — Test uploads MUST NOT treat live Q-ids as item values by number alone (added 2026-08-18)

On test.wikidata.org, `Q9288` is not Hebrew and `Q571` is not “book” even
though those Q-numbers exist. The old W-182 filter treated “Q exists on
test” as sufficient and still dropped most item-valued claims; worse, a
naïve same-id pass would write wrong semantics.

**Invariants:**

1. On `is_test=True`, item-valued snaks MUST resolve targets by English
   gloss (`QID_LABELS`) via search or stub CREATE, never by live Q-number
   presence alone.
2. A live Q-id with no gloss in `QID_LABELS` MUST NOT be stubbed from the
   bare id — the snak is a leftover and Rule W-186 refuses the item.
3. Live uploads MUST NOT run Q remap logic.

Tests: `backend/tests/unit/test_wikidata_test_wiki_compat.py`
(`test_choose_test_item_never_uses_live_qid_without_map`).

### Rule W-184 — UPDATES MUST pass ownership verification; foreign accept is live-only (added 2026-08-18)

Rule-38 already refuses to MODIFY existing Wikidata items unless the
authenticated user authored the first revision (revisions + usercontribs +
SPARQL channels). Test uploads must follow the same bar; priming
`_is_our_item_cache` from `accept_foreign_modify` bypassed verification.

**Invariants:**

1. Any UPDATE (``item.existing_qid`` set) on **both** wikidata.org and
   test.wikidata.org MUST pass ``WikidataUploader._is_our_item`` at entry,
   in ``_build_wbi_item``, and immediately before ``write()`` — fail closed
   to ``skipped`` when foreign. Ownership runs **before** test-wiki adapt
   so a skip never stub-CREATEs properties or classes.
2. ``accept_foreign_modify`` / ``register_foreign_accept`` apply to **live**
   uploads only. Test uploads MUST ignore curator foreign-accept overrides
   and MUST NOT UPDATE community items.
3. Test Q remap search hits used as **claim values** MUST be items the bot
   created (``_is_our_item`` or a stub CREATE in the same job), **or** an
   existing test item whose English description is exactly
   ``MHM test stub for live {live_qid}`` (Rule W-187); otherwise stub
   CREATE or drop the snak — never reuse an unrelated community Q-id by
   label collision alone.
4. An unmapped live static Q-id (``QID_LABELS``) MUST NOT be written as an
   item value just because that Q-number exists on test (Rule W-183).
5. On test, skipped foreign QIDs MUST NOT enter ``created_qids`` (no
   ``__LOCAL:`` wiring onto a community test item). Live may still *link*
   to a skipped-foreign person from a manuscript CREATE.
6. On test, a SPARQL ``false`` existence check MUST fall back to Action
   API ``wbgetentities`` — test WDQS is sparse and must not block UPDATEs
   of items the bot created.

Tests: `backend/tests/unit/test_wikidata_upload_guards.py`
(`test_foreign_accept_ignored_on_test_upload`),
`backend/tests/unit/test_wikidata_test_wiki_compat.py`
(ownership-before-adapt, SPARQL fallback, skipped-foreign wiring,
unmapped live Q drop),
`frontend/e2e/wikidata-upload-panel.spec.ts`,
`frontend/e2e/wikidata-item-table.spec.ts` (remap / skip last-upload details).

### Rule W-185 — Test upload must batch existence, remap quantity units, and omit identifierless persons (added 2026-08-19)

Job `c51fc5e6` on run `48ba6c13` finished 236/236 but only 77 writes landed:
150 rows were **blocked** because per-item `wbgetentities` hit 429 and returned
`None` (fail-closed); six **failed** on height/width claims whose `unit="mm"`
became live `www.wikidata.org/entity/Q174789` URLs test.wikidata.org rejects;
three persons were **blocked** on `NO_IDENTIFIER` from stale cache rows that
should never be CREATE targets.

**Invariants:**

1. **Existence:** `confirm_qids_alive` batches Action API `wbgetentities`
   (50 ids, gzip, min interval, 429/maxlag backoff). Upload jobs prefetch
   every native `existing_qid` once; `_apply_existence_and_ownership` retries
   `None` before blocking. Live stays fail-closed; test still clears missing
   QIDs to CREATE (Rule W-181).
2. **Quantity units:** projection aliases (`mm`/`cm`/`m`/`leaf`/`page`) normalize
   to live unit Q-ids before test remap; `_build_claim` emits
   `http://{wiki_host}/entity/{qid}` on the active wiki. Unmapped test units
   refuse the item (Rule W-186) — never dimensionless `"1"` when a unit was
   projected. `Illegal value: http://www.wikidata.org/entity/` is non-retryable.
3. **Publishability:** trusted authority evidence may stamp P214/P8189/QID
   when W-166 soft/hard reject flags do not forbid it. Recovery MUST run
   before the omit gate and MUST read both HMO (`kind`+`identifier`) and
   legacy (`viaf_uri`/`mazal_id`/`wikidata_qid`) shapes (Rule W-188).
   Identifierless persons are omitted at upload rehydrate
   (`prepare_wikidata_upload_native_items`) and skipped in
   `_prepare_for_upload` — never CREATE. Remaining work `P50
   __LOCAL:` edges rollup to P2093 name strings.
4. **Session death:** `permissiondenied`, logged-out, and global-block errors
   abort the upload job remainder (Rule W-179 extension) — no per-item retries.

Tests: `backend/tests/unit/test_wikidata_existence.py`,
`backend/tests/unit/test_wikidata_upload_guards.py`,
`backend/tests/unit/test_wikidata_test_wiki_compat.py`,
`backend/tests/unit/test_wikidata_canonical_enrichment.py`,
`backend/tests/unit/test_wikidata_upload_is_bot.py`.

### Rule W-186 — Test uploads MUST write the full remapped claim set or refuse the item (added 2026-08-19)

Test.wikidata.org P/Q numbers are unrelated to live Wikidata, so remap
(Rule W-182) is still required. The old leftover-drop path let CREATE
succeed with missing titles, languages, millimetre units, and other WPM
claims — items that would fail expert review on www.wikidata.org.

**Invariants:**

1. After remap, if `filter_item_for_test_wiki` reports any leftover claim,
   qualifier, reference, or quantity unit, `WikidataUploader.upload_item`
   MUST return `blocked` and MUST NOT call `write()`. A degraded item is
   not a successful test upload.
2. Quantity units (`mm`/`cm`/`m`/`leaf`/`page` and live unit Q-ids) MUST
   resolve to a wiki-local test entity (search or stub CREATE via
   `QID_LABELS`). An unmapped unit MUST NOT become dimensionless `"1"`.
3. Millimetre / centimetre / metre live Q-ids (`Q174789`, `Q174728`,
   `Q11573`) belong in `QID_LABELS` so test stub CREATE can name them.
4. Live `wikidata.org` uploads are unchanged: full WPM claim set, no remap.

Tests: `backend/tests/unit/test_wikidata_test_wiki_compat.py`
(`test_leftover_snaks_refuse_degraded_write`,
`test_quantity_unit_unmapped_on_test_refuses_dimensionless`,
`test_unmapped_quantity_unit_is_a_leftover`).

### Rule W-187 — Test stub CREATE conflict MUST adopt; MHM stub descriptions MAY be claim-value targets (added 2026-08-19)

Canary job `5ea88249` on run `48ba6c13` blocked **179** items with W-186
leftovers because test stub CREATE raced `label-with-description-conflict`
(manuscript, circa, leaf, genre, millimetre, …) and `_wbeditentity_new`
returned `None` without adopting the existing test Q/P. A parallel failure
keyed `_test_pid_map` by live P-id only so a URL hit on test was reused for
every string snak on that P (~132× `P100218 string != url`).

**Invariants:**

1. On test only, when `wbeditentity` `new=item|property` fails with a
   label/description conflict, the uploader MUST parse the existing id from
   the API error (or exact-label re-search) and store it in the session
   map — never return `None` when a conflicting entity id is present.
2. Before committing a property map entry, `wbgetentities` MUST confirm
   the test property datatype matches the snak's expected datatype.
3. `_test_pid_map` MUST be keyed by `(live_pid, value_type)`; fuzzy
   property label matches MUST NOT be accepted.
4. A test item whose English description is exactly
   `MHM test stub for live {live_qid}` MAY be used as an item-valued claim
   target even when `_is_our_item` is inconclusive (429/SPARQL flake) —
   claim values only, never UPDATE targets (Rule W-184 unchanged).
5. Rule W-186 refuse-on-leftover is unchanged: every projected snak must
   remap or the item stays `blocked`.
6. Once per test `wikidata_upload` job, `warm_test_maps_for_items` MUST
   resolve every live P/Q used in the native batch into the session maps
   before the write loop (search → MHM-stub adopt → CREATE).

Tests: `backend/tests/unit/test_wikidata_test_wiki_compat.py`
(`test_wbeditentity_new_adopts_conflict_id`,
`test_wbeditentity_researches_when_conflict_unparsed`,
`test_pid_map_keys_separate_by_datatype`,
`test_mhm_stub_search_hit_usable_without_is_our_item`,
`test_choose_test_property_rejects_fuzzy_label`,
`test_p1680_remaps_via_subtitle_gloss`,
`test_warm_test_maps_for_items_fills_session_maps`).

### Rule W-188 — Recover trusted identifiers before the W-154 omit gate, on both evidence shapes (added 2026-08-19)

Test uploads on run `48ba6c13` skipped persons who already had VIAF/NLI in
authority evidence. Three bugs stacked: `build_canonical_studio_result`
dropped identifierless people *before* `recover_person_identifiers_from_evidence`,
so recovery was a no-op; recover required `accepted is True` and
`kind in {viaf,mazal,wikidata}`, while legacy `person_projection` evidence
uses `viaf_uri`/`mazal_id`/`wikidata_qid` without those fields; first-wins
identifier extraction could stamp the wrong PID from a combined row.

**Invariants:**

1. Canonical assembly recovers trusted identifiers after merge, overrides,
   and reconcile, and **before** the first W-154 drop. Merge
   `_keep_merged_item` recovers before the publishability test. Upload
   `prepare_wikidata_upload_native_items` already recovered-then-omitted.
2. `accepted is False` is never recovered. Missing `accepted` is usable
   only when `person_identity_untrusted_for_recovery` is false (W-166).
3. When `kind` is empty, recover infers viaf/mazal/wikidata from named
   fields and may stamp more than one identifier from one combined row.
   Name-only people are still omitted — never CREATE (W-154 / W-185).
4. After unconfirmed-identity strip, persons left identifierless are still
   dropped (W-154 / W-170). Recovery does not run after that strip.

Tests: `backend/tests/unit/test_wikidata_canonical_enrichment.py`,
`backend/tests/unit/test_hmo_canonical_wikidata.py`,
`backend/tests/unit/test_authority_evidence.py`.

### Rule W-189 — Test remap MUST stub every live Q and typed P, and adopt item-write label conflicts (added 2026-08-20)

Job `fbe9ad8c` on run `48ba6c13` (`upload_target=test`) left **43 blocked**
and **2 failed**. The blocks were W-186 leftovers: holder/place QIDs such as
`Q107722626` (JTS Library) were skipped by `warm_test_maps_for_items`
because they are not in `QID_LABELS`, and live P1680/P136/P1684 were kept by
number after exact-label CREATE collided with a test property of the wrong
datatype (Wikibase allows only one English property label). The two failures
were manuscript/person CREATE hitting
`already has label … using the same description text` on items from a prior
test upload; adopt-on-conflict lived only on `_wbeditentity_new` (stubs), not
on `Item.write()`.

**Invariants:**

1. Every live Q used as an item value or quantity unit MUST get a test stub.
   Gloss order: `QID_LABELS`, audited `institution_label`, live
   wikidata.org English label, then `MHM live {qid}`. Never skip stub CREATE
   because the static table has no row.
2. When exact-label property search/CREATE yields the wrong datatype, CREATE
   `{label} (MHM {datatype})` and map that. Never keep a live P-id whose test
   counterpart has a different datatype.
3. On test item CREATE, a label-with-description conflict MUST parse the
   existing Q. If `_is_our_item`, UPDATE it. Otherwise uniquify the English
   description with `(MHM {local_id})` and CREATE. Foreign UPDATE remains
   forbidden (W-184).
4. Rule W-186 is unchanged: leftovers still `blocked`. Name-only persons
   still omit (W-154 / W-185 / W-188).

Tests: `backend/tests/unit/test_wikidata_test_wiki_compat.py`
(`test_holder_qid_stubs_without_qid_labels`,
`test_unglossed_qid_uses_live_fetch_then_fallback`,
`test_p1680_creates_disambiguated_label_when_subtitle_wrong_type`,
`test_upload_item_adopts_own_label_conflict`,
`test_upload_item_uniquifies_foreign_label_conflict`).

### Rule W-190 — Person live-identity MUST be bidirectional leftover-token coverage (added 2026-08-21)

Test job `2b922f2c` on run `48ba6c13` wrote 233 items with 0 blocked, but
Studio `existing_qid` values were false matches: `ויטוריו אמדיאו` → Q209579
(Victor Amadeus II of Savoy; leftover `savoy`), `דוד סולל` → Q1176777
(`סולל` mapped to `sultan`), `יהודה שאול בן דוד איש קוסטליץ` → Q6645488
via `preferred_name_lat`. Authority-stamped QIDs skip the probe
(`already_linked`). On live, W-184 then skipped those foreign UPDATEs and
also refused CREATE, so the catalog person never landed.

**Invariants:**

1. `_cross_script_names_compatible` keeps the given-name map fail-closed.
   Every mapped Hebrew token MUST hit the English label. Every leftover
   English token MUST be a known given-name form (catalog omitted it).
   Toponyms such as Savoy refuse. `סולל` MUST NOT map to `sultan`.
2. `preferred_name_lat` MUST NOT bypass leftover Hebrew tokens
   (`קוסטליץ`, `דוד` vs Yehuda Ben-Shaul).
3. The same helper runs at upload prepare on a live/test person QID.
   Clash + foreign/absent → clear QID and CREATE. Clash + own → `blocked`
   (do not UPDATE a wrong item we already wrote). Manuscripts and known-work
   QIDs (Tikkun Chatzot Q2740944) stay W-184.

Tests: `backend/tests/unit/test_wikidata_person_identity_w190.py`,
`backend/tests/unit/test_wikidata_nonpassing_buckets.py`.

### Rule W-191 — Successful writes MUST land every native statement (added 2026-08-21)

The upload job called `upload_item` one native at a time and never
`upload_all`, so `__LOCAL:` never resolved; `_build_claim` returned `None`
for leftovers and exceptions; `existing_qid && new_claims==0` returned
`exists` without rewriting. W-186 leftover refuse never saw those drops.
Created/updated/adopted rows were thinner than natives (typical miss:
P1559 / P1476).

**Invariants:**

1. Sort natives works → persons → manuscripts. Pass a session
   `created_qids` map into every `upload_item`. Resolve `__LOCAL:` before
   claim build; remaining `__LOCAL:` → `blocked`.
2. `_build_claim` None / unknown type / exception / identity-conflict skip
   → `blocked`, no write. CREATE `new_claims` is the actually built count.
   Canonical `wikibase-item` / `wikibase-entityid` MUST build as WBI Item
   (job `2eb32938` blocked every work on remapped P31).
3. Test `exists` only when every remapped native statement is already on
   the wiki item. Thinner wiki → UPDATE (if ours) or `blocked`.
4. W-186 leftovers still refuse the whole item.

Tests: `backend/tests/unit/test_wikidata_upload_claim_complete_w191.py`,
`backend/tests/unit/test_audit_test_wikidata_upload.py`.

### Rule W-192 — Wikidata upload MUST defer unresolved `__LOCAL:` to a second UPDATE pass (added 2026-08-21)

Works upload before persons, so work P50 `__LOCAL:person:…` is almost
always unresolved at write time. W-191 then blocked the **whole item**
instead of creating it without the edge. HMO already two-passes deferred
links; Wikidata did not.

**Invariants:**

1. Pass 1 `partition_unresolved_local` writes items without dangling
   `__LOCAL:` snaks. Those statements are **not** dropped from the job.
2. Pass 2 MERGE-UPDATEs resolved connections onto the pass-1 QID. A
   target that never received a QID is `unresolved`, never a silent omit,
   and never deletes the pass-1 item.
3. W-186 leftover refuse still blocks the **item** on the pass that
   writes it. Test remap maps stay on the shared uploader.
4. Progress is `1/2` then `2/2` `steps` (W-112) with nested items/links
   (W-113). The upload modal always shows both steps, current work, and
   `eta_seconds` after three samples. Cancel skips remaining pass-1 items
   **and** pass 2.

Tests: `backend/tests/unit/test_wikidata_upload_deferred_links.py`,
`frontend/tests/unit/wikidataUploadProgressModal.spec.ts`.

### Rule W-193 — Exists-check MUST treat Wikibase quantity amounts and repaired times as equal to natives (added 2026-08-23)

Test job `248a8ecf` wrote 11 CREATE / 162 EXISTS / 60 blocked manuscripts.
59 were `Refusing exists: missing native claims` (W-191) for folio/height/width
already on the test item: wiki `+11` / `+95` vs native `11` / `95.0`. WBI MERGE
added 0 claims; `_claim_exists` used raw string equality. One manuscript
(Cambridge F 18702, Q248032) failed `_build_claim` on `+-199-00-00T00:00:00Z`
because `f"+{year:04d}"` concatenates `+` onto a negative year.

**Invariants:**

1. `_claim_exists` compares quantity amounts numerically (`11` = `+11` =
   `11.0`) and time values after Wikibase ±YYYY padding. `11` vs `+1` still
   misses.
2. `format_wikidata_time` emits `+YYYY` / `-YYYY` with abs-year padding.
   `date_to_wikidata` and manuscript/person date emitters use it.
   `_build_claim` repairs leftover `+-N` times.
3. W-191 still blocks when the wiki item is actually thinner.

Tests: `backend/tests/unit/test_wikidata_upload_claim_exists_w193.py`.

### Rule W-194 — Studio natives judged or uploaded MUST drop false live identities and rewrite or degrade leftover `__LOCAL:` (added 2026-08-23)

Test upload job `28bfd2be` on run `48ba6c13` wrote 233 items. The live-ready
judge still saw five W-190 person clashes (including Savoy Q209579), work
item `QDraft_Work_85` stamped on ritual Q2740944, Hayim-ben-Naphtali stamped
on Avraham Hayim Shor Q6580025, and manuscript P1574 leftovers as `__LOCAL:`.
Upload prepare already cleared foreign clashes; the judge read the raw cache.

**Invariants:**

1. `sanitize_studio_items_for_live` runs at Studio build (denylist + local
   rewrite) and again in audit/judge with live `wbgetentities` labels.
2. Person `existing_qid` that fails W-190 leftover-token coverage, in either
   English or Hebrew independently, is cleared and identity PIDs stripped.
3. Work-item UPDATE must not target `work_item_forbidden_update_qids()`
   (Tikkun Chatzot Q2740944). Manuscript P1574 may still use
   `known_work_qid_for_title`.
4. `__LOCAL:` to an in-corpus target that still has a safe live Q rewrites
   to that Q. Dangling P1574 degrades to Q234460. In-batch CREATE leftovers
   remain for W-192 and are not a live-ready fail.
5. Never copy test.wikidata.org Q/P onto live natives. The live-ready CLI
   defaults to `deepseek-ai/DeepSeek-V4-Flash`.

Tests: `backend/tests/unit/test_wikidata_live_native_hygiene.py`,
`backend/tests/unit/test_wikidata_person_identity_w190.py`.

### Rule W-195 — Clash-cleared identifierless persons MUST skip live writes; uncertain duplicates confirm fail-closed (added 2026-08-24)

Live-ready judging of test job `28bfd2be` on run `48ba6c13` still treated
identifierless W-190 clash-cleared persons (Savoy Q209579, Sultan, Kostlitz,
Shor Q6580025) as CREATE-ready, and pass 2 could MERGE onto foreign live
QIDs. A heading clash is not a CREATE license. Uncertain label+author
   matches must not UPDATE community items without consent. Test.wikidata.org Q/P must never
be copied live.

**Invariants:**

1. After W-190 identity-PID strip + QID clear, a person with no remaining
   publishable identity (no QID and no VIAF/NLI/etc. PID) is **skipped**
   (W-154 / W-185), not CREATE. Own clash stays `blocked`. Those persons
   never enter pass 1.
2. `confirm_uncertain_duplicate` (`deepseek-ai/DeepSeek-V4-Flash` via the
   Qubrid OpenAI-compat path) runs only when a live QID survived identity
   gates but the match is not identifier-certain. Heading clash never
   reaches the LLM. `same_item` without a shared trusted identifier,
   `unsure`, and HTTP failure all skip.
3. `different_item` clears the QID then applies the same unpublishable
    skip. Identifier-certain **own** matches UPDATE; **foreign** needs exact
    QID-bound curator approval (W-302).
4. Pass 1 still omits unresolved `__LOCAL:` (W-192). Pass 2 MERGE UPDATE
    only onto the first-pass QID when created, owned, or explicitly approved
    as foreign for that same QID (W-302). Leftover
   P50 to a skipped person becomes P2093 on **our** work.
5. Live-ready audit/judge: identifierless persons are `skip_for_live` and
   drop out of the written denominator. Identifierless CREATE remains a
   live fail if it were still a write candidate. Never copy test wiki ids.
   Never UPDATE Savoy Q209579, Sultan, Kostlitz, ritual Tikkun Q2740944,
   or Avraham Hayim Shor Q6580025.

Tests: `backend/tests/unit/test_wikidata_person_identity_w190.py`,
`backend/tests/unit/test_wikidata_duplicate_confirm.py`,
`backend/tests/unit/test_judge_test_wikidata_live_ready.py`.

### Rule W-196 — Catalog works MUST skip CREATE when an allowlisted live title exists; P1476/P1680/P1684 MUST be monolingualtext; implausible codex millimetres MUST be omitted (added 2026-08-26)

Live job `8dbc4090` on run `48ba6c13` created 177 items. Twenty-three works
failed because HMO-mapped P1476 was `string` while live Wikidata requires
`monolingualtext`. Three manuscripts failed the same way on P1684. The
parser treated `29 x 518 cm` as 290×5180 mm and wrote P2049=5180 on
Q141175899. SPARQL work reconcile only matches `P31/P279* wd:Q47461344`,
so prayers such as Av HaRachamim missed Q2873224; hygiene then cleared
ritual QIDs and upload CREATEd a second item (Q141175480).

**Invariants:**

1. Mapper and live hygiene coerce P1476, P1680, and P1684 from `string` to
   `monolingualtext` so a retry does not need a rebuild.
2. Height/width above 1000 mm is omitted at emit and live hygiene.
   `9.5X14.5 cm` stays 95×145. A 5180 mm width from `29 x 518 cm` does
   not land.
3. After SPARQL miss, Action API `inlabel` plus `wbgetentities` P31 may
   yield exactly one QID whose class is in `WRITTEN_WORK_P31` ∪
   `RITUAL_OR_CONCEPT_P31`. Crossword, museum, and other hits are ignored.
   Zero or two-or-more allowlisted hits do not pick a QID.
4. A catalog work MUST NOT CREATE when that unique allowlisted title match
   exists, and MUST NOT UPDATE the foreign item. Upload skips and stores
   `link_qid`. Manuscripts may P1574 that QID in pass 2.
5. `same_item` without a shared identity PID stays `unsure` for persons.
   For works with allowlisted live P31 it stays `same_item` and takes the
   skip+`link_qid` path, not UPDATE.
6. `remember_created_qid` records skipped **work** `link_qid` values.
   Skipped persons stay out of the session map.

Never merge or delete already-created MHM items such as Q141175480 from
this rule. Never copy test.wikidata.org Q/P onto www.wikidata.org.

### Rule W-197 — Wikidata Studio transliteration prewarm MUST isolate cache sessions and snapshot MARC before asynchronous work (added 2026-08-26)

The live build for run `48ba6c13-115c-4763-bff1-c08b9031b518` failed twice at
item construction with `MissingGreenlet`. The stack showed that
`RunRecord.marc` was expired after transliteration cache work. The builder then
tried to lazy-load that field from an async ORM session outside its greenlet.

**Invariants:**

1. `execute_studio_build` MUST copy every `RunRecord.marc` dictionary before
   later database queries, cache work, or threadpool work.
2. Transliteration prewarm MUST use one short-lived bulk session for cache
   reads and another short-lived bulk session for cache writes. Concurrent
   external label calls MUST NOT share the build `AsyncSession`.
3. The external label calls MUST run after the cache-read session closes, so
   prewarm MUST NOT hold a database transaction across the slow waterfall.
4. Cache read or write failures MUST log and return the available labels. A
   cache failure MUST NOT fail a Wikidata Studio build.

Tests: `backend/tests/unit/test_wikidata_studio_build_gate.py`.

Tests: `backend/tests/unit/test_wikidata_work_link_w196.py`,
`backend/tests/unit/test_hmo_wikidata_pq_mapper.py`,
`backend/tests/unit/test_wikidata_wave2_projection.py`,
`backend/tests/unit/test_wikidata_live_native_hygiene.py`,
`backend/tests/unit/test_wikidata_duplicate_confirm.py`.

### Rule W-198 — Reused work items MUST retain source-backed author links (added 2026-08-26)

The work projection keyed works by normalized title. It returned a reused work
before it attached author evidence from a later source record. Run
`48ba6c13-115c-4763-bff1-c08b9031b518` produced work `Q141175558` with author
evidence in MARC 100/245 but no `P50` or `P2093` claim.

**Invariants:**

1. When a reused work or an approved work-QID path has no `P50` or `P2093`, the
   builder MUST apply the source record's exact approved author QID as `P50`.
2. The builder MUST recover the primary MARC author when the contents entry has
   no author value.
3. The builder MUST use a safe local target or `P2093` when no safe QID exists.
4. A new author claim MUST carry the source record's NLI reference when one
   exists. The builder MUST NOT duplicate an existing author claim.

Regression: `backend/tests/unit/test_wikidata_studio_works.py`.

### Rule W-199 — Linked QIDs MUST not trigger CREATE duplicate blockers (added 2026-08-26)

Export `(45)` marked person `QDraft_Person_82` with `existing_qid=Q118186113`
but retained a stale `candidates_found` verdict with no candidates. The quality
audit reported a CREATE duplicate blocker even though the item already linked to
Wikidata. The upload still needs identity and ownership checks for any update.

**Invariants:**

1. When `existing_qid` exists, `stamp_duplicate_check` MUST publish
   `already_linked` and MUST not let a stale stored warning override it.
2. The export quality audit MUST report a CREATE duplicate only when no
   `existing_qid` exists and duplicate evidence has candidates.
3. Upload identity and ownership checks MUST remain active for linked QIDs.

Regression: `backend/tests/unit/test_wikidata_duplicate_probe.py` and
`backend/tests/test_wikidata_export_quality_checker.py`.

### Rule W-200 — Work candidates MUST preserve exact links and author identity (added 2026-08-27)

Run `48ba6c13-115c-4763-bff1-c08b9031b518` exposed two unsafe paths. A related
work row created an authorless local copy when the same record already carried
the exact work QID. The title-only registry also merged equal titles with
different authors and dropped the later author.

**Invariants:**

1. An exact structured or approved work QID MUST satisfy the related-work link
   before local work creation.
2. Work reuse MUST compare the resolved author identity when a candidate has an
   author. Different authors MUST receive separate local work candidates.
3. A source-backed work MUST contain `P50` or `P2093` before the build passes.

Regression: `backend/tests/unit/test_wikidata_studio_works.py` and
`backend/tests/test_wikidata_export_quality.py`.

### Rule W-201 — Canonical works MUST retain approved anchor-record authors (added 2026-08-27)

Export `(49)` retained approved author evidence for record
`990001238980205171`, but the canonical HMO work item lost the author claim
when the legacy work merge did not match the canonical item.

**Invariants:**

1. The canonical adapter MUST read the approved author from the work's anchor
   MARC record.
2. The adapter MUST emit `P50` for a safe author QID, or `P2093` for a safe
   author name when no QID exists.
3. The author claim MUST carry the NLI record reference.

Regression: `backend/tests/unit/test_hmo_canonical_wikidata.py`.

### Rule W-202 — Legacy work projection MUST use approved MARC author matches (added 2026-08-27)

Export `(50)` still omitted the author for record `990001238980205171` after
canonical recovery was added. The legacy record had an approved author match,
but its normalized `authors` list was empty. The content projection therefore
passed no author to the existing work path.

**Invariants:**

1. The legacy resolver MUST use an approved author match when the normalized
   author list has no usable author.
2. The resolver MUST accept only author, attributed-author, or presumed-author
   roles from the same record.
3. An unapproved match MUST not create a work author claim.

Regression: `backend/tests/unit/test_wikidata_studio_works.py`.

### Rule W-203 — Canonical merges MUST rewrite local references after an ID change (added 2026-08-27)

Export `(52)` still had one blocking missing-author finding after Rules W-201
and W-202. The legacy work carried `P50 = __LOCAL:mazal:987007595556205171`.
The canonical merge correctly kept `QDraft_Person_82`, but it did not rewrite
the work claim. The final local-reference resolver therefore dropped `P50`.

**Invariants:**

1. The canonical merge MUST record an alias when a matched legacy item has a
   different local ID.
2. The merge MUST rewrite `__LOCAL:` values in statements, qualifiers, and
   reference metadata through the alias map.
3. Final local-reference resolution MUST see canonical targets, and the export
   quality gate MUST reject any remaining dangling local reference.

Regression: `backend/tests/unit/test_wikidata_canonical_enrichment.py` and the
read-only full-run reproduction for run `48ba6c13-115c-4763-bff1-c08b9031b518`.

### Rule W-204 — Work items MUST keep one safe author representation (added 2026-08-27)

Export `(53)` exposed a merge defect on `Q141175512`. The canonical projection
provided `P50 = __LOCAL:QDraft_Person_206`, while the legacy projection provided
`P2093 = חביב, שמעון אבן`. The merge union kept both properties, although the
name string is only the fallback form for an author without a safe person item.

**Invariants:**

1. The final work projection MUST keep one safe author representation per author.
2. A `P50` QID or in-build person target MUST replace a duplicate `P2093` claim.
3. The retained claim MUST preserve references and qualifiers from the removed
   representation.
4. An unresolved `P50` MUST yield to `P2093` instead of losing the source-backed
   author signal during local-reference resolution.
5. The normalizer MUST run after canonical/legacy merge and before validation,
   QuickStatements export, and local-reference resolution.

Regression: `backend/tests/unit/test_wikidata_canonical_enrichment.py` covers
safe local `P50`, metadata preservation, and unresolved `P50` fallback. The
canonical and legacy build paths call the same normalizer. Build schema changes
force a fresh cache result.

### Rule W-205 — Ledger QID hydration MUST not invalidate stored verdicts (added 2026-08-27)

Run `48ba6c13-115c-4763-bff1-c08b9031b518` stored 236 AI verdicts after a
successful verify job. The merged read path copied 177 QIDs from the upload
ledger into the stable projection, although the verify job had not judged those
ledger QIDs. Stable-key sanitisation then rejected the valid verdicts, and the
review table displayed `177 unknown` after every refresh.

**Invariants:**

1. The merged read model MUST keep ledger QIDs in the display rows.
2. `_adopt_cached_duplicate_qids` MUST return the local IDs that
   `adopt_identifier_matched_duplicates` adopted.
3. `_mirror_adopted_qids` MUST mirror only those returned local IDs into the
   stable projection.
4. QIDs from the upload ledger or upload audit MUST not change the stable
   verdict input by themselves.

Regression: `backend/tests/test_wikidata_item_views.py` checks that a ledger QID
does not enter the stable projection, while a probe-adopted QID does.

### Rule W-206 — Wikidata person and work claims MUST use role-specific, heading-matched source evidence (added 2026-08-27)

Run `48ba6c13-115c-4763-bff1-c08b9031b518` exposed four projection defects.
A fuzzy Mazal match gave a scribe the QID of a different person. Manuscript
languages became a person's P1412 claims. A manuscript compiler became the
author of a contained work. A primary MARC author merged with an `(מיוחס לו)`
attribution on another work.

**Invariants:**

1. `person_projection` MUST assign a known Wikidata QID only after the
   authority heading matches the MARC heading and the authority row passes its
   rejection flags. Local-reference resolution MUST never turn a rejected
   fuzzy row into a public QID claim.
2. `P1412` MUST use an explicit `person_languages` field. The builder MUST NOT
   use manuscript `languages` as a person-language proxy.
3. A contained work MUST derive its author from the work attribution when the
   catalogue provides one. A manuscript compiler MUST NOT become that author.
4. A primary MARC author MUST outrank an `(מיוחס לו)` attribution when both
   names occur on the same work. Canonical and legacy merges MUST apply this
   check before validation and local-reference resolution.

Regression: `backend/tests/unit/test_wikidata_nonpassing_buckets.py`,
`backend/tests/unit/test_wikidata_studio_works.py`, and
`backend/tests/unit/test_hmo_canonical_wikidata.py`.

### Rule W-209 — Work author strings MUST use structured source evidence (added 2026-08-28)

Run `48ba6c13-115c-4763-bff1-c08b9031b518` produced eight partial work
verdicts. The legacy title parser treated Hebrew ל-preposition phrases such as
`לראש השנה` as author names. Canonical sanitation did not remove those inherited
`P2093` claims when the matched MARC record had no author evidence. Canonical
context also omitted approved contents-NER `WORK_AUTHOR` rows, so it could not
recover a supported author when one existed.

**Invariants:**

1. The title parser MUST require a genealogical marker or an explicit attribution
   verb before it splits an author from a Hebrew work title.
2. Canonical work context MUST include approved contents-NER rows for the same
   MARC control number.
3. Work author claims MUST use structured content-author, `WORK_AUTHOR`, MARC
   author, or approved authority evidence from the matched source record.
4. A matched source record with no author evidence MUST remove inherited `P2093`
   claims rather than expose a title fragment as an author.

Regression: `backend/tests/unit/test_hmo_canonical_wikidata.py` and
`backend/tests/unit/test_wikidata_studio_works.py`.

### Rule W-212 — Publication writes use a sealed Release (added 2026-09-05; bulk exclusivity superseded by W-291)

The Studio cache is a mutable projection. A direct upload could write a
different corpus from the one a curator reviewed. It also had no durable
record of a request that reached Wikidata but lost its response.

**Invariants:**

1. A Publication write MUST start from an immutable Release with a canonical digest.
2. Review, Plan, and Dry-run Receipt MUST bind that Release digest.
3. The HTTP publish command MUST create queued work and MUST NOT write remotely.
4. The worker MUST commit a Write Intent before each remote request.
5. The worker MUST store a Receipt after the remote result.
6. An uncertain result MUST remain blocked from blind retry until recovery proves it.
7. Cursor reads MUST remain bounded to 500 entities or fewer.
8. Profile `1` blocks unresolved local references; profile `1-nodes` defers
   eligible in-source statements for a later Release (W-214).
9. The single-item live push returns `410 Gone`. The bulk live upload route and
   job accept `live` without the Publication Release gates (W-291).

Regression: `backend/tests/unit/test_publication_module.py`,
`backend/tests/test_publication_repository.py`,
`backend/tests/test_publication_router.py`, and
`frontend/e2e/wikidata-publication.spec.ts`.

### Rule W-213 — Same-person canonical drafts MUST coalesce before export (added 2026-09-05)

One authority person can occur in more than one HMO canonical node. The build
must not export those nodes as separate public person drafts when they share a
strong identifier. The export quality gate must keep its hard collision rule.

**Invariants:**

1. The canonical build and cached upload preparation MUST coalesce person
   drafts that share P214, P8189, P244, P227, P213, or P268.
2. The coalescer MUST merge connected identity components. It MUST union claims,
   records, aliases, and authority evidence into one deterministic survivor.
3. The coalescer MUST rewrite `__LOCAL:` values in statements, qualifiers, and
   references before local-reference resolution.
4. A component with two different nonempty `existing_qid` values MUST remain
   separate. The hard export and Publication identity gates MUST block it.
5. The Publication panel MUST be the only default test/live target selector.
   The legacy upload panel MUST appear only after a `404`, `405`, or `410`
   response from the Publication API.

*Why:* run `48ba6c13` projected four `QDraft_Person_*` rows with the same Mazal
P8189. The hard export gate correctly stopped the build. The Studio also showed
two target groups, which made the supported production route unclear.

Regression: `backend/tests/unit/test_wikidata_canonical_enrichment.py`,
`backend/tests/unit/test_hmo_canonical_wikidata.py`,
`frontend/e2e/wikidata-publication.spec.ts`, and
`frontend/e2e/wikidata-upload-panel.spec.ts`.

### Rule W-214 — Person given names and deferred connections govern upload readiness (2026-09-05)

Export (58) attached P8189 `987007300794605171` to a person whose given name differed from the authority heading.
The token-overlap rule accepted shared ancestor names as identity evidence.
The Publication projector also left known local QIDs unresolved and missed local references inside qualifiers.

The canonical build must require compatible given names before it accepts partial name overlap.
It must omit a person when no publishable identity remains.
The export audit must distinguish data defects from missing review evidence.
Publication must resolve known source QIDs before it seals the Release.
The default profile must block all unresolved local connections.
The explicit `1-nodes` profile can defer complete statements whose targets exist in the source.
The Release digest must cover those deferred statements, and the review API must expose them.
A later Release must add the connections after the targets receive confirmed QIDs.
The SQL and in-memory repositories must apply the same default reference gate.

Tests and the operator procedure appear in [upload readiness](../blocks/wikidata-studio/upload-readiness.md).

### Rule W-215 — Review counts and action scopes must include all API pages (2026-09-06)

The modern panel requested page 1 with 100 items for a 236-item export.
The heading showed 236, but AI filters and verification used only the first 100 items.

The panel must use `fetchAllStudioItems` before it supplies rows to the review table.
Each request must retain `list_view=true` and respect `STUDIO_MAX_PAGE_SIZE`.
Search, column counts, verification, and approval must use the complete loaded set.
Active table filters still restrict action scopes.
The table keeps its display pagination.
The existing build-job wrapper still handles a cache miss.

`frontend/e2e/wikidata-complete-scope.spec.ts` checks 236 items and a 736-item set across multiple API pages.
The tests inspect AI filter counts, approval counts, and the verification request.

### Rule W-216 — PostgreSQL projection order must match Python key order (2026-09-06)

Release preparation rejected 236 unique source IDs as duplicate canonical keys.
The production database returned 11 adjacent pairs in an order that Python rejected.
Locale-sensitive PostgreSQL order treats case and underscores differently from Python string order.

The PostgreSQL Studio projector must order entity keys with `COLLATE "C"`.
This keeps the streamed source in the same order as the Python release digest accumulator.
Do not remove the core uniqueness check or sort the full document corpus in memory.
SQLite tests alone cannot detect this PostgreSQL collation difference.

`backend/tests/test_publication_postgres_order.py` exercises the real PostgreSQL source through Publication preparation.
It accepts distinct mixed-case and underscore keys and rejects actual duplicate keys.
Use a disposable database with an English ICU locale through `PUBLICATION_TEST_POSTGRES_URL`.
The test rolls back its isolated schema and does not write to Wikidata.

### Rule W-217 — Publication must use saved credentials through a bounded worker grant (2026-09-06)

Both bot credentials existed in encrypted account storage, but Publication checked only empty Heroku config variables.
The signed-in request must resolve the exact saved credential for its account and target.
Publish and Resume must issue an encrypted execution grant with a 24-hour expiry.
The worker must enforce account, target, Publication, Execution, and expiry before authentication.
Never persist the request KEK, cookie, or plaintext token in job parameters or audit records.
Keep the original saved secret under the user's KEK.

The procedure and regression tests appear in [Publication credentials](../blocks/wikidata-studio/publication-credentials.md).


## Rule W-218 — Publication dry-runs use durable jobs

The 236-entity production dry-run exceeded Heroku's 30-second request limit.
The API must enqueue `wikidata_publication_dry_run` before any remote read.
The worker checks the original Approval Set digest and source currency.
The worker uses an encrypted credential grant scoped to its dry-run operation.
It reports progress and checks cancellation between pages of at most 50 entities.
The UI polls until a terminal status and then reads the Publication summary.
Only a valid, current receipt permits Publish. Failed reads cannot permit Publish.
See [the job flow](../blocks/wikidata-studio/publication-dry-run-job.md).


## Rule W-219 — Restore the last Publication and reuse current plans

The UI must read the latest sealed Publication when the page opens.
It must restore completed job progress and errors as well as active jobs.
The API may reuse a completed dry-run only for the same account, Release,
Approval Set, digest, and unexpired receipt. It must verify source currency.
A failed receipt remains failed when the API reuses it.
`force_refresh=true` always queues fresh remote checks.
Expired plans remain visible but cannot permit publication or cache reuse.
The plan summary exposes at most 50 blocked actions with their reasons.
The UI must distinguish a failed receipt from a stale receipt.


## Rule W-220 — Convert review decisions at the HTTP boundary

Stored Approval Decisions use `approve` and `reject`.
The entity read API must return `approved` and `rejected`.
An entity without a decision returns `pending`.
The schema must not accept command values as display statuses.
Tests must read entity pages after both review decisions.

## Rule W-221 — Expose explicit foreign QID consent

The blocked Plan exposes a consent option only for a foreign QID with a known revision.
The UI requires a separate, unchecked checkbox for each QID.
Each consent carries the entity key, QID, remote revision, and entity digest.
The HTTP adapter must pass these values to the worker.
A request with consent must perform fresh checks instead of reuse a cached Plan.
The core must compare the consent with the new observation and the Release entity.
A changed QID, revision, or digest must still block the action.
An unknown lookup must not offer consent or permit a write.
The UI clears the selection after a request and does not transfer it to another Plan.


## Rule W-222 — AI review remains advisory

The `wikidata_publication_ai_review` job compares a sealed proposal with a fresh remote item.
The `wikidata_publication_review` evaluator runs only through the eval-agent subprocess.
The worker never writes to Wikidata and never changes a Dry-run Receipt.
It offers consent only for a complete `full` verdict with positive identity and type checks.
A changed remote revision, absent evidence, or provider error cannot produce a recommendation.
The report binds the Publication, Plan, Release digest, entity digest, QID, and revision.
The curator must approve recommendations before the UI submits consent to a fresh dry-run.
Unknown lookups receive bounded retries but never mean that an item is absent.
Postgres stores partial and completed reports. Generic job messages omit the full report.
The cache key includes the exact evidence, model, evaluator code, and rubric.
An explicit override repeats the AI review. Rule changes invalidate report reuse.
See [AI review of blocked items](../blocks/wikidata-studio/publication-ai-review.md).

## Rule W-223 — Reference-only targets never become writes

The review of reference-only use exposed a SQL execution gap: the action insert admitted skip actions.
The executor must admit only create and update actions.
An explicit reference choice binds the current Plan, source, target, entity digest, QID, and revision.
The projection resolves inbound connections and preserves the selected record for review.
A fresh dry-run must block a changed or unavailable reference target.
See [reference-only use](../blocks/wikidata-studio/reference-only.md).

## Rule W-224 — Automatic resolution cannot convert uncertainty into approval

The live AI report mixed identity concerns with unsupported optional claims.
Automatic resolution must assess these questions separately and cite original source evidence.
Two model decisions cannot override a deterministic identity or source failure.
The policy reuses verified QIDs without updates and defers unresolved items and affected statements.
It approves only the retained subset under an explicit policy actor, never a fabricated human consent.
The job must preserve the full report and require a fresh passing dry-run before publication.
See [automatic resolution](../blocks/wikidata-studio/automatic-resolution.md).

## Rule W-225 — AI waits must not retain database transactions

The automatic job failed after its first item when a cache connection closed during an AI call.
The invalid transaction then prevented the worker from reading the next Release entity.
The Publication judge commits the caller session before each assessment.
A separate session owns the verdict cache and releases its transaction before the external call.
A failed cache write cannot invalidate the Release session or discard a valid verdict.
The integration test simulates a cache disconnect and verifies completion without Wikidata writes.

## Rule W-226 — Large AI events must not cause repeated assessments

The live job repeatedly stopped child processes because their output exceeded the default 64 KB line limit.
The reader reconstructs lines from bounded chunks and preserves Unicode and final events without a newline.
An event above 8 MiB fails explicitly. Stderr retains only an 8 KiB tail.
The automatic worker runs at most three items at once, with separate database sessions and Wikidata boundaries.
The coordinator saves each completed result and preserves a deterministic report order.
Cancellation and failures cancel and await all outstanding tasks.
Each item still requires both identity assessments and the same publication checks.

## Rule W-262 — The export quality gate must see audited holders and distinct records

Run 3494ebf5 job `89a2decf` failed `assert_wikidata_export_quality` with 317 findings.
86 holder names were `STATUS_UNKNOWN`. Two works had no P50 and no P2093. Two manuscripts shared one label and one shelfmark.
A holder name is resolved from a live Wikidata item, listed in `ABSTAINED_INSTITUTIONS`, or the build fails (Rule W-161).
A `Family, Given` name abstains as a private collector.
A QID enters `_INSTITUTIONS` only after `wbgetentities` confirms a library, museum, or archive.
Two manuscripts that each carry their own MARC shelfmark and a distinct P3959 receive that catalog id on the designation label.
A copied shelfmark whose source record disagrees stays unchanged, and Rule W-137 still blocks it.
A work whose title matches the record title keeps that record's author as P2093 when no P50 exists.

## Rule W-264 — Work candidates MUST NOT be folio-range or person-name strings (added 2026-10-01)

The AI verify batch on run `3494ebf5-ceb0-4702-a94e-c8f10be7f251` judged 183 approved works (`typesafe/jev-1.13.0`): 181 full, 1 partial, 1 fail. Both non-full verdicts traced to the same root cause — degenerate `named_work_in_500` candidates that the generic filters never covered:

- `work:(_א-_א)` (partial, `name_ok=partial`, p=0.32): the quoted folio-range parenthetical `([147]א-[154]א)` passed the min-length check because digits count as word characters, then normalized into the bare label `( א- א)`.
- `work:שמואל_ב_ר_בנבנשת_בר_שמואל_ז_ל_בן_בנבנשת` (fail, `type_ok=no`, p=0.21): the quoted translator's personal name from the note "משל המתרגם ..." was accepted as a work title. The underlying work is Boethius (P2093), so the row was a person genealogy typed as a written work.

`assess_work_candidate` now rejects both shapes. A candidate with fewer than 3 letters (digits excluded) plus a digit is `folio_range_title`. A 500 `named_work` with at least 2 standalone `בן`/`בר`/`ב"ר` connectors and no work-noun head is `person_name_not_work`. The genealogy guard is scoped to the 500 branch, so `curator_approved_work`, `known_wikidata_work`, and 505/245 paths stay untouched — real titles such as `פרוש התורה ליפת בן עלי (במדבר)` survive.

Re-assessment of all 1,151 previously accepted candidates in the run export rejected exactly the 2 degenerate candidates with zero false positives. The judge flags were true positives: fail-closed review held (neither item had an `existing_qid`, so nothing wrong could upload). Rebuilds recompute 500 candidates from raw MARC, so no data migration is needed. Verdict-cache salts stay unchanged because the surviving items' prompt-visible evidence is identical. The Studio build schema bumps to `source-aware-works-v10` (and to v10 again for the Rule W-72 P1684 catalog-prose extension) so canonical caches built before the guards invalidate and the degenerate rows cannot ride a stale cache into upload. Tests: `test_wikidata_work_candidates.py`.

## Rule W-266 — The Studio export MUST serve the canonical build's cache with canonical input shapes (added 2026-10-01)

The approved section export for run `3494ebf5-ceb0-4702-a94e-c8f10be7f251` returned 1406 items while the canonical Studio build carried 1856: all 105 person items and 345 works were silently missing, and manuscripts lost the HMO Wikibase `P2888`/`P973` links. Two independent drifts caused it. The export recomputed the build fingerprint **without `hmo_instance_qids`**, so the canonical cache row never matched and every export rebuilt ad-hoc; and the ad-hoc rebuild hand-rolled its input shapes — authority matches without `entity_kind`/`field` and NER entities without `start`/`end`/`confidence` — so person rows and offset-anchored contents-NER works degraded (Rule 47's WORK anchoring).

`_get_wikidata_items` now computes the same streamed fingerprint as the canonical sharded build and reuses its cache row; a cold rebuild passes `match_to_build_payload`, `_group_entity_rows`, and `hmo_instance_qids` so it produces the identical item set. The export is therefore Studio-table parity, which is what the two-phase upload consumes (W-191). The export quality checker gained three LOD gates: `person_without_external_identifier` (blocking), `manuscript_missing_catalog_id` (blocking), and `work_without_external_entity_link` (informational — a work whose only external link is its P31 class; a row with `existing_qid` is itself the external entity). Tests: `tests/test_section_export_router.py::TestWikidataStudioExportParity`, `tests/test_wikidata_export_quality_checker.py`.

## Rule W-268 — The fast review-table row path MUST replay the verdict staleness contract (added 2026-10-03)

After the run `3494ebf5` partial-scope rebuild (2026-10-03, 436 records rebuilt, false P1684 prose dropped), the review table still showed 446 stale partial verdicts: the cursor-paginated row path (`page_wikidata_items`) merges overrides + verdicts but never replayed the W-169 staleness contract that the merged blob view applies. The SHA-mismatch rule ("claims changed → verdict unknown") held in the merged view and silently did not exist in the fast table the curators actually read; the 134 unverified rows were just the 131 new works plus stragglers, not proof of staleness replay.

`page_wikidata_items` now mirrors the merged view per page: cached-QID adoption + stable-row mirroring (Rule W-168), local-reference targets on both row shapes, live value-label glosses, then `_sanitise_merged_verdicts` — a verdict whose fingerprint no longer matches the row reads as unknown, and a fresh verdict (matching `stable_cache_key`) is kept. This closes the gap without reintroducing the H12 whole-blob reads: the replay cost is per page, not per corpus. Tests: `tests/unit/test_wikidata_row_verdict_staleness.py`.

## Rule W-267 — A selected-scope rebuild MUST be a bounded patch that recomputes (added 2026-10-03)

Curators need to pick up builder fixes or curator edits without a full-corpus build. `POST /runs/{id}/wikidata-studio/rebuild-selected` (Studio toolbar: **Rebuild visible**) rebuilds only the records behind the chosen items: legacy slice build + canonical subset assembly, merged into the cache blob and the review read model by `local_id` — a rebuilt record may mint a person/work local_id that other rows share, and those are replaced too. The endpoint always recomputes (skip-cache is inherent), caps at 200 items per call, and a full rebuild supersedes the patch: corpus-wide passes (person coalescing, label disambiguation) ran only over the selected subset. In DB-free form the per-chunk build holds no session during CPU work — the essential-tier Postgres drops idle-in-transaction connections past 120 s (Rule W-261 class); chunked scope rebuilds therefore load inputs, commit, build, and open a fresh session per write. Tests: `tests/unit/test_wikidata_studio_rebuild_selected.py`.

### Rule W-270 — Foreign-block resolution: P3959 identity, block sweep, accept drawer (added 2026-10-17)

Release `f0992dbf` (run `3494ebf5`) planned 107 `block (present_foreign)`
actions, all reading "Foreign QID consent does not match the QID, revision,
and entity digest": 16 manuscripts were project data created by a former
project member, 54 works + ~33 persons were genuine scholarly matches, ~4
persons were false string matches. Zero wrong writes reached the wiki, but no
blocked item had an executed resolution path.

**Invariants:**

1. **P3959 is identity evidence, not an ownership channel.** W-302 supersedes
   the former manuscript override. An exact match does not authorize an edit
   or turn a foreign-created item into `present_owned`.
2. **Plan actions carry the reconcile method.**
   `TargetObservation.method` / `PlanActionRecord.reconcile_method`
   (migration `0051_plan_reconcile_method`, NULL = legacy) round-trip the
   reconcile outcome method so F3 can distinguish strong catalog-ID equality
   from a label match. The plan digest includes the method.
3. **Unexecuted blocks are swept deterministically before assessment.**
   `route_blocked_target` (`automatic_policy.py`): a shared strong identifier
   (P214/P8189/P244/P227/P213/P268/P3959) → the AI dual judge; nothing verifiable
   shared → defer with "A live-wiki item exists but shares no verifiable
   identifier; curator review required." The sweep never accepts a community
   item implicitly; reuse still requires the dual-judge same-entity verdict.
4. **Every blocked row gets the accept drawer.**
   `WikidataBlockedActionDrawer` renders for every blocked entity (not only
   those with a stamped `existing_qid`): remote item from
   `target_qid`/`target_revision`, a claims diff (`our_statements` /
   `entity_label` on `BlockedPlanAction`), and three choices — reuse without
   updates (reference-only), accept & update (sealed consent:
   qid + remote_revision + entity_digest; each click re-plans), or leave it
   out. The batch consent checkbox flow remains for multi-item consent
   (W-221). `PlanSummary.accepted_foreign_update_count` splits the outcome
   classes on the summary line.

Code: `backend/converter/wikidata/uploader.py`,
`backend/app/publication/wikidata_gateway.py`, `core.py`, `runtime.py`,
`automatic_policy.py`, `backend/app/pipeline/wikidata_publication_auto_job.py`,
`frontend/src/components/wikidata/WikidataBlockedActionDrawer.tsx`.

### Rule W-271 — A publication worker must survive its own infrastructure (added 2026-10-17)

The 2026-10-17 live passes wedged five times and crashed twice. Three
infrastructure holes, three guards:

1. **Bounded gateway calls.** WBI's synchronous HTTP has no timeout; one
   hung write parked a worker forever while its heartbeat kept the job
   "running" (claimable rows sat unclaimed behind stale leases). Every
   boundary call in `_SafeWikidataGatewaySession` now runs under
   `asyncio.wait_for` (write 600 s, reconcile 300 s, fetch/read-back
   120 s). A pre-send failure can be retried; a write timeout is
   `outcome_unknown` and requires recovery, not a blind retry (W-302).
2. **Dead-connection retries.** Heroku Postgres drops held connections
   after long network stretches and the next commit raises
   `cannot call Transaction.rollback(): the underlying connection is
   closed`, killing the whole pass. Execution workers re-run on a fresh
   session (bounded attempts), and the crash path marks the execution
   `paused` on a FRESH session so a resume can continue.
3. **Modal env validation.** A `mhm-jobs2` secret rebuild dropped
   `MASTER_KEY` (every sealed-credential decrypt crashed) and then
   `MODAL_JOBS_TOKEN` (every dispatch 401'd and silently degraded to the
   Heroku dyno). The app exposes `GET /healthz` naming missing keys; the
   `run` endpoint answers 503 naming them; a 401 dispatch logs the exact
   remediation.

### Rule W-272 — Stale `absent` plans must not create duplicates (added 2026-10-17; amended by W-302)

The run+target observation cache reuses `absent` across releases "by design
(content-independent)". After a write pass creates items, the next dry-run
still planned `create` for them (1,038 rows) and only the write preflight
caught the collision. Two guards close the class:

1. A new Plan rechecks `absent` and owned observations instead of reusing them.
2. A final CREATE preflight that finds any existing target blocks the action.
   It requires a fresh Plan, even when the authenticated user created the item.
   It never converts the sealed CREATE into an UPDATE (W-302).

---

### Rule W-275 — Every MARC field has a deliberate Wikidata fate, recorded and measured (added 2026-10-19)

The 2026-10-18 coverage audit of the 897-record 17th-century corpus (897 items
matched 1:1 by P3959) measured mapped fields against live `query.wikidata.org`
claims. Three defects shared one root cause: nobody held a single table saying
where each MARC field is supposed to land, so a field could drift to the wrong
property, sit at 0% with no owner, or vanish without a decision.

- `710` (the holding library, present on 897/897 records) was documented as
  `P50` — author — and measured 0%. A library is not an author. It belongs in
  `P195` (collection), which the projection already emitted at 71.7%.
- `100$a` (456 records) and `700$a` (665 records) produced **zero** author
  claims anywhere, because the WikiProject Manuscripts model puts authorship on
  the WORK and the work link (`P1574`) existed on only 152/897 items.
- Nine catalog-only fields carried real data (`907` digital-file ids, `952`
  rights, `957` colophons, `958` script, `921/934/915` local ids, `336-338`
  RDA, `034` coords) with no recorded fate at all.

`converter/wikidata/marc_field_map.py` is now the one table. Every field has
exactly one deliberate fate:

- **`map`** — projected onto named properties.
- **`evidence`** — preserved as source evidence or a reference, never a public
  claim. Not a coverage failure to emit no claim.
- **`out_of_model`** — deliberately not represented on Wikidata. The absence is
  a decision, not a gap.

`backend/scripts/marc_wikidata_coverage.py` measures the corpus against that
table and prints per-field coverage (of the records that carry the field) plus
per-property share. It exits non-zero when coverage regresses below a recorded
baseline, and on `--fail-below-target` below the plan's targets. Three sources:
`--projected` measures what the current code emits (how a work package's lift
is priced *before* upload), `--claims` replays a snapshot (CI), `--live` joins
real claims by P3959. CI runs it on the in-repo fixture
`backend/tests/unit/fixtures/marc_coverage_{corpus.tsv,claims.json,baseline.json}`
via `tests/unit/test_marc_wikidata_coverage.py`.

A projection change that moves a field MUST update `marc_field_map.py` in the
same change, then regenerate the fixture claims and baseline together so the
regression gate stays honest. Do not retune a target downward to make a
failure pass — record the shortfall and fix the projection.

### Rule W-276 — Identity and linked-tag MARC channels are complete (added 2026-10-19)

Two MARC channels were silently lossy in ingest:

1. **`035$a` fills the P3959 identity channel when `001` is absent.** The
   NLI export carries the same record number in agency-qualified form —
   `(IsJJNL)000118870NNL01-Aleph` is record `000118870`, which is also embedded
   in the 18-digit `001` `990001188700205171`. `control_number_from_035`
   strips the agency prefix and the `-Aleph` suffix and returns the digits;
   P3959 accepts the legacy 9-digit form as well as the 18-digit system number.
   A value that is not a clean number fails closed to no control number — an
   invented one would join a record to the wrong Wikidata item (the same
   fail-closed family as Rule W-66's canonical-control-number boundary).
   `001` remains the primary channel and always wins when present.
2. **MARC `880` projects as its linked tag.** An `880` is not a field of its
   own: `880$6` (`"245-01/(B"`) names the tag it mirrors (245), the occurrence,
   and the script. The `880` carries the romanized (ALA-LC Latin) form while
   the linked tag carries the vernacular. The row is no longer dropped —
   `resolve_linked_880` records the link in `linked_880` and routes the
   romanized form to `marc_880` / `marc_880_name`, which the label tier
   already probes as trusted catalog romanization (Rule W-65). The vernacular
   is never overwritten. An `880$6` that cannot be parsed is left in raw
   columns rather than guessed onto a tag.

All 25 `880` rows in the 17th-century corpus link to `245` and now supply the
romanized title. Tests: `tests/unit/test_marc_field_mapping_wp7.py`.

---

### Rule W-277 — A coverage measurement must prove its join works before it reports 0% (added 2026-10-19)

The WP9 harness shipped with two defects that both understated coverage, and
one of them made every work-layer field read exactly 0%:

1. **Broken work join.** A projected work reference is `__LOCAL:<local_id>`
   while the work object is filed under `<local_id>`. The lookup keyed on the
   un-prefixed id, so `P1574` never resolved to a work and `100$a` / `700$a` /
   `245$c` all reported 0% against real values of 89.5% / 45.9% / 100%.
2. **Inflated property share.** The counter incremented once per work per
   record. A work shared by many manuscripts pushed `P1476` to 167% of the
   corpus.

A coverage figure of 0% is indistinguishable from a broken join unless the
harness proves otherwise. `work_key()` normalises the `__LOCAL:` prefix on both
sides of the join, the property counter runs once per record, and
`test_marc_wikidata_coverage.py` pins both: work-layer fields must report a
non-zero covered count, and no property share may exceed 100%.

The same discipline applies to any new measurement: when a field reads 0%,
confirm the join resolves before reporting it as a data gap — and never set a
plan target against an unverified 0%.

---

### Rule W-281 — Read the field that holds the data; a gate must not hide a filled one (added 2026-10-21)

A coverage review of the 897-record 17th-century corpus found four
properties sitting far below what the catalogue actually contains. None was a
data gap — each was either an unread MARC column or a gate that rejected
evidence it already had.

| Property | Before | After | What was wrong |
|---|---|---|---|
| `P9302` script or style | 5.4% | **73.7%** | `958$a` (768 records) never read |
| `P1684` inscription | 0.9% | **62.8%** | `957$a` (617 records) never read |
| `P921` main subject | 2.3% | **50.9%** | gate demanded an explicit "primary" marker |
| `P136` genre | 15.1% | **27.8%** | gate demanded a second assertion |

**1. `958` script tradition was prose-only.** `script_type` came from keyword
scanning inside 500 notes, so the dedicated `958$a` / `958$b` fields were
invisible. The vocabulary already existed — `SCRIPT_TYPES` maps `תימנית` →
`YemeniteScript`, `אשכנזית` → `AshkenaziScript` and so on. Reading the field
was the whole fix. Three traditions (`פרובנצלית`, `מערבית`, `קראית`) have no
verified QID and stay unmapped (Rule R8: never invent one).

**2. `957` colophon was unreachable because its own label blocked it.**
`is_catalog_note_placeholder` rejects any string containing `קולופון` — the
scribe never names his own colophon, so the word marks cataloger apparatus
(Rule W-72). But NLI *labels* `957$a` with that word: `קולופון: "תם ונשלם …"`.
The fix strips the **label** at ingest rather than weaken the guard. One
optional parenthetical is allowed (`קולופון (דף קצה ע"א): …`). Apparatus
forms — `בסופו קולופון`, `קולופון המחבר בדף …`, `(קולופון 4)` — have no
separator after the word and are still rejected.

A second leak: pieces were joined into one compound *before* the check, so a
single `רשומה זמנית` note sank a real colophon with it. Pieces are now
filtered individually first.

**3. `P921` gated on a marker nobody sets.** `_is_primary_subject` demanded an
explicit `primary` flag or membership of a one-term allowlist, so 463
resolvable term-occurrences never projected. The gate is now **a verified
QID**: `resolve_subject_qid` is fail-closed and answers only from the static
crosswalk or a pre-stamped authority `wikidata_id`, so a hit *is* the
MARC/authority evidence Rule R26 asks for. Broad population containers
(`Jews`, `Judaism`) and unresolvable terms still fail closed.

**4. `P136` demanded two assertions where the term is the concept.** Of the
genres needing evidence, most *name the Wikidata concept directly* —
`Autograph manuscripts` → Q9026959 (autograph manuscript) is that exact idea,
so the cataloguer's genre heading is the evidence. Those now project.
`Illustrated works (Manuscript)` stays gated: "illustrated" is an attribute of
the object and needs corroboration, which `illuminated_instance_supported`
already provides for the P31 claim. The corpus sets **no** evidence flags at
all, so the old gate could never open for it.

**A gate must not hide a filled field.** When coverage is low, first check
whether the code reads the column that holds the data, then whether the gate
is rejecting evidence it already has. Only after both should you call it a
data gap — five properties here were genuinely corpus-capped (`P1680` 13.8%,
`P2048`/`P2049` 5.4%, `P1071` **0%**, `P953` 11.3%) and no change moves them.

Tests: `backend/tests/unit/test_marc_script_and_colophon.py` (13 cases),
`backend/tests/unit/test_marc_650_655_lod.py`
(`test_resolvable_secondary_subject_is_promoted_to_p921`,
`test_broad_subject_is_still_withheld_from_p921`,
`test_unresolvable_subject_is_not_promoted_to_p921`).

## Rule W-288 — A curator's drawer accept binds the QID on every judged path (added 2026-10-29)

`apply_wikidata_item_override` now maps `accepted_foreign_qid` onto
`existing_qid` when the item has none. Before, only the review-view layer
merged the QID ledger, so the verify scope judged the item without the
curator's binding and the duplicate axis kept failing it: run 47e03437's
four adopted persons (bound to Q1176777 / Q118924679 / Q209579 /
Q141175731) re-judged as live CREATE duplicates after the curator had
already chosen. The binding is evidence, not authorisation — the upload
path still requires the reconciled QID to match the accept (Rule W-99),
and a pre-bound QID is still validated against label conflicts by
`adopt_identifier_matched_duplicates`. The first four bindings after the
fix were re-judged at once: one clean (Q141175731 → full), one partial
(Q209579, curator review), and two rejected on real name conflicts —
P8189 exact matches that name materially different people — then reverted
from both the override and the ledger. An identifier match still needs
the name gate (Rule W-214), and a wrong binding must never authorise an
UPDATE. Tests:
`backend/tests/unit/test_wikidata_item_merge.py`.

## Rule W-290 — Reconciliation reads are batched before the per-item loop (added 2026-10-29)

The upload path reconciles each item against Wikidata through WDQS SPARQL,
one query per identifier — and the job called `upload_items` per item with
a fresh reconciler, so even the instance cache never helped. The dry-run of
run 47e03437 crawled at **~1.3 items/min (18 of 1831 in 8 min, ETA ~15 h)**.
`prewarm_reconciler_for_items` now batch-fills the per-item cache keys
(`ms:nnl:`, `ms:shelf:`, `person:viaf:`, `person:nli:`, `person:P244/P227/P213:`,
and `work:{lang}:{title}:{author}`) with one `VALUES` SPARQL per 40
identifiers before the loop, and `_make_reconciler` is a process singleton
so the warm cache survives the per-item calls. Per-item lookups become cache
hits. **Step-1 also fans out to parallel Modal shards**
(`MHM_WIKIDATA_UPLOAD_SHARD_SIZE`, default 80 items): each shard rebuilds
its slice, pre-warms the reconciler, and returns outcomes + created QIDs +
locals for the merge; the claimed container hands the merged step-1 state to
the finisher (`_step1_state`) for step-2 links and the terminal state. Scopes
at or below the shard size use the unsharded job. The default wave size is five
shards (`MHM_WIKIDATA_UPLOAD_SHARD_WAVES`).
The curator's drawer accept reaches the upload too — the job now passes
`accept_by_local_id` built from `accept_foreign_modify`/`accepted_foreign_qid`
overrides (it never did before: a foreign UPDATE could not be authorised).
Tests:
`backend/tests/unit/test_wikidata_reconciler_prewarm.py`.

## Rule W-291 — Bulk live upload is available separately from Publication (added 2026-10-31)

The earlier retirement of direct live uploads blocked the two-pass bulk path
for run 47e03437. The bulk `POST /wikidata-studio/upload` route and the
`wikidata_upload` job now accept `live`, as well as `test` and `dry_run`.
The default is `dry_run`. Job preparation unwraps the curator's target-specific
Settings credential and rejects a live job without it. An explicit `live`
target enables live mode without the legacy `MORATORIUM_LIFTED` environment
gate. The route queues the job; it does not write in the request.

The bulk path does not require a sealed Publication Release, approval set,
dry-run Receipt, or Publication Execution. Its two-pass job handles item
writes and deferred local links; those Publication guarantees must not be
attributed to it. The separate `POST /wikidata-studio/items/{local_id}/push`
route still returns `410 Gone` for `live` and permits `test`.

The compatibility panel lists all three targets after Publication is reported
unavailable on prepare, but currently disables its submit button for `test`
and `live`. This restriction does not block API clients from queuing bulk
live jobs. See `backend/app/routers/wikidata_studio.py`,
`backend/app/pipeline/run_job_params.py`, `backend/app/pipeline/wikidata_upload.py`,
and `frontend/src/components/wikidata/WikidataUploadPanel.tsx`. Regression:
`backend/tests/unit/test_wikidata_secret_keys.py::test_prepare_job_params_accepts_live_upload`.

## Rule W-292 — Sharded upload ownership, P2888 work identity, ledger persistence, and new/verified scope gates (added 2026-10-31)

On run 47e03437 job `b4905cb6` (239 items: 7 created, 231 skipped, 1 failed),
six upload-path gaps surfaced:
1. **Shard ownership auth:** `run_wikidata_upload_shard` did not call
   `ensure_authenticated()`, and `_get_authenticated_user()` made an
   unauthenticated `userinfo` call for bot passwords, marking 50 of our own
   `Q141...` person items as `foreign` (and `classify_ownership_with_uploader`
   previously also lacked a manuscript identity shortcut). Shards now
   authenticate slot uploaders once and `_get_authenticated_user()` reads
   the logged-in WBI session. W-302 removes the P3959 ownership shortcut.
2. **P2888 work identity:** 72 works skipped with `same_item without shared
   identifier` even though 101 of the 133 skipped QIDs were our own `Q141...`
   items carrying the exact same `P2888` HMO Wikibase Item URI. Works now
   pre-warm and reconcile by `wdt:P2888 <uri>` first, and
   `_apply_uncertain_duplicate_confirm` treats a matching live `P2888` as a
   verified identifier match without calling the LLM.
3. **LLM confirm context + retry:** 66 works skipped with `verdict=unsure`
   because `_build_prompt` sent only the title and omitted author and
   description. `_build_prompt` now includes catalog/live authors and
   descriptions, retries once on `httpx.HTTPError`, and memoizes by prompt
   hash.
4. **Live label+description collision:** `QDraft_Work_____by_52` (`כנף רננים`)
   failed after 3 retries on a collision with our own `Q141755060` because
   conflict adoption was gated on `self._is_test`. Live `CREATE` now adopts an
   owned conflicting QID or skips a foreign collision cleanly.
5. **Ledger persistence on reconciled skips:** `upload_items` now records
   `updated`, `exists`, and non-clashing `skipped` QIDs in
   `wikidata_qid_ledger` so reconciled items leave the `new` bucket.
6. **Scope & UI status:** `wikidata_upload_job` honors `update_existing=False`
   and `ai_verified_only=True` (while pre-seeding `created_qids` from known
   QIDs so `__LOCAL:` links resolve), and `resolveWikidataItemDataStatus`
   classifies identifierless persons as `local_only` and `upload_outcome=create`
   as `updated`.
Tests: `backend/tests/unit/test_wikidata_duplicate_confirm.py`,
`backend/tests/unit/test_wikidata_reconciler_prewarm.py`,
`frontend/tests/unit/wikidataUploadOutcomes.spec.ts`.

## Rule W-294 — Prof. Prebor's 9-point MARC-to-Wikidata conversion audit: MARC 942 shelfmark labels, manuscript codex P31, homonymous work separation, Ktiv P361, 100$c/700$c & role qualifiers, 500/740 folio works, exact-year dates without circa, place/script roles, and 581/title-page/colophon fidelity (added 2026-11-02)

Following Prof. Gila Prebor's audit of `Q141747170` (*Hizzuk Emunah*, `990000885680205171`), `Q141747098` (*Iggeret Sukkah*, `990000802880205171`), and `Q141175895` (*Derushim*, `990001915930205171`) across the 897-record 17th-century corpus:

1. **MARC 942 current shelfmark & structured English label:** `_extract_942_holdings` pairs `942$a/$x/$c/$z` with `710$a/$e` (`current owner`), ignoring `Unknown Library`, `Catalogue …` entries, and `former owner` entries, so `P217` uses the current library shelfmark (`Ms. 2473`, `Ms. EVR I 726`, `Ms. Kaufmann A 315`) rather than the `090$a` microfilm number (`F 28726`, `F 51052`, `F 12658`), and `manuscript_en_label` formats `<942$a>. <city>, <country>. <942$z>` (894/897 records). Former-owner shelfmarks (`Ms. 4088` for Adler) are preserved on `former_shelfmarks`, and owned-item updates in `uploader.py` update labels, descriptions, and qualifier changes (`APPEND_OR_REPLACE`).
2. **Manuscript codex (`Q123172729`) & scroll (`Q720106`) `P31`:** `_determine_instance_type` emits `P31 = Q123172729` (`manuscript codex`) alongside `Q87167` (`manuscript`) for multi-leaf codices (762/897 records), `Q720106` (`scroll`) for scrolls (`עמודות` / `מגלת אסתר`, 13 records), and `Q30103158` (`manuscript fragment`) for fragments, while `merge_legacy_into_canonical` retains safe legacy `P31` subclasses alongside canonical `Q87167`.
3. **Homonymous work separation & `100/245` coexistence:** `ledger_key_for_item` keys works by `P2888` HMO URI (or author-scoped key) instead of bare `local_id`, and `reconcile_work_by_label_and_author` rejects candidates whose `P2093` conflicts with the proposed author so generic titles (`דרושים`) by different authors (`קנטריני` vs. `אברהם`) never merge. `_add_contents` always checks `100/245` even when secondary `500` works exist.
4. **Ktiv digital collection (`P361 → Q118384267`):** Every manuscript with an NLI/Ktiv control number emits `P361 = Q118384267` (`Ktiv`) qualified with `P3831 = Q60474998` (`digitized collection`).
5. **Person names (`100$c`/`700$c`), roles, and uncertainty:** Ingest joins `100$c`/`700$c` (`מטרוקי`, `הלוי, אשכנזי`, `מבוצ'ץ'`) onto `$a` via trailing-comma alignment (preserving Hebrew trailing geresh `'`), maps `(ממנו)` to `P3342` + `P3831 = Q10359183` (`sender`), `(אליו)` to `P3342` + `P3831 = Q28008314` (`addressee`), and `former owner` (`700`/`710` personal names) to `P3342` + `P3831 = Q136357543` (`former owner`) + `P217` former shelfmark, and adds `P1480 = Q30230067` (`possibly`) when a name carries `?`.
6. **Folio-prefixed `500$a` works & `740$a` analytical titles:** `_extract_work_mentions` parses `דף X: ...` / `בדפים X: ...` with `folio_range` → `P1574` + `P958`, and `_extract_740_related_works` promotes `740$a` into `related_works` (`source_field="740"`).
7. **Exact-year dates, Hebrew dates, places, and scripts:** `P571` emits `P1480 = Q5727902` (`circa`) only when the source string has an explicit approximate marker (27/897 records, never on exact years `1681`/`1650`/`1675`) and records the Hebrew date string in `P1932` (779/897 records). `751$e = place of writing` resolves through `_PLACE_LABEL_QID_OVERRIDES` + KIMA into `P1071` (`Panevėžys` `Q1719466`, `Metz` `Q22690`), `related place` uses `P7153` + `P3831 = Q127695525` (`place of attestation`, never `provenance`), `500$a` `"באיטלקית באותיות לטיניות"` emits `P282 = Q8229` (`Latin script`) without false `ItalianScript` `P9302`, and `958$a = "קראית-אשכנזית"` maps to `AshkenaziScript` (`Q121094898`).
8. **Subjects, `581$a` bibliography, colophon folios, and title-page inscriptions:** `SUBJECT_TO_QID` covers `Midrash`, `Messiah`, `Religious disputations`, `Karaite law`, and `Jewish ethics`; `581$a` + `942` catalog entries feed `P528` (532/897 records); `957$a` parenthetical folios (`קולופון (בדף 21א):`) populate `P7416 = "21א"` on `P1684` (`Q372474`); and `500$a` `"בשער שבראשו: ..."` emits `P1684` with `P3831 = Q1339862` (`title page`).
9. **Full-corpus audit and correction report:** Check every existing record and repair the conversion rules. Export the checked QIDs, verified corrected QIDs, changed fields, and unresolved cases. Distinguish absent source data, untransferred source data, and uncertain identity or scope. Inspect per-item outcomes and live read-back before declaring completion.

**Separate performance work:** `_index_entities_by_control_number` indexes only summarized non-uploadable entities and precomputes `uploadable_ids` once per pass (eliminating the 72M-iteration \(O(N \times M)\) scan in `_rollup_sources_for`); `prefetch_entities_for_upload` batch-fetches full `wbgetentities` payloads (`50/request`) to serve labels, `P31`, duplicate metadata, `P3959`, and `wbi.item.new().from_json(...)` in memory; `warm_ownership_cache` batch-resolves creator ownership via `list=usercontribs` (`500/page`) and `share_caches_from` shares caches across slot uploaders; `_rate_limit()` runs only before `.write()` (never before read-only `exists` checks); and ledger-matched works owned by our account bypass LLM duplicate confirmation.
Tests: `backend/tests/unit/test_gila_prebor_9_points_audit.py`, `backend/tests/unit/test_wikidata_existence.py`, `backend/tests/unit/test_wikidata_duplicate_confirm.py`.

## Rule W-296 — Source-qualified builder fixes and honest corpus audit proposals (added 2026-11-05)

The full letter exposed gaps after the first audit pass.
The local rebuild must preserve source facts and unresolved identities through
the canonical merge and upload compiler.

1. Retain explicit MARC 700/800 scribes as `P11603 somevalue` with `P1932` source
   names when no authority-backed identity exists. Preserve source uncertainty.
   Do not create identifierless people.
2. Keep separate roles and folio ranges in statement identity. Qualifier order
   and display labels do not distinguish facts.
3. Use exact approved or audited author evidence. Explicit rejection blocks
   fallback. Cantarini's verified NLI/VIAF/QID tuple supplies `P50 → Q6076130`.
4. A secondary 500/740 or NER work needs its own author evidence. Canonical
   sanitation must not restore the parent record's author by fallback.
5. An anchored inserted sermon remains a separate, source-scoped work.
   Its section genre does not classify the whole manuscript. The parser infers
   no physical unit, folio, or authorship from insertion by a scribe.
6. Image metadata does not prove codex form. The final canonical pass enforces
   the same physical evidence as the builder. An exact source date removes
   stale circa only for the same date and precision.
7. Owned updates deduplicate exact reference semantics while preserving distinct
   sources. Reference repairs must reach the write path even when values match.
8. The user chose separate manuscript/work entities. Keep written-work P31 on
   works and physical P31 on manuscripts. Record this decision in Gila's response.
9. `--gila-audit` exports local proposals, known QIDs, catalog-status notes,
   recent item outcomes, and three review classes. Live snapshots can supply
   revision/claim-scoped work review proposals. The report performs no repair
   and leaves `corrected_qids` empty.

W-296 used `source-aware-works-v13` and `hmo-wikidata-v16`. W-300 advances
them to `source-aware-works-v14` and `hmo-wikidata-v17`.
Details: [Gila audit completion](../blocks/wikidata-studio/gila-audit-completion.md).

## Rule W-300 — Colophon field labels are stripped before the apparatus filter; the record-author fallback is limited to the main or sole content work (added 2026-11-05)

The Gila-audit code review found colophon facts lost at ingest and
same-title works merged in the studio build.

1. **Strip the `קולופון:` field label from every labeled colophon piece
   (`957$a`/`590$a`/`500$a`) before the W-72 apparatus filter.** The label
   is catalog apparatus; the text after it is the colophon content.
   Dropping the labeled piece whole lost `colophon_year` /
   `colophon_hebrew_year` / `colophon_scribe` for colophon-only records
   (`500$a: "קולופון: נכתב בשנת 1871"` produced no production year and no
   Hebrew year). True apparatus (`רשומה זמנית`, third-person
   `קולופון המחבר…` prose, cross-references) is still rejected and dropped.
2. **The record-author fallback for content works covers the main 245 work
   or the record's sole content work.** A secondary 500/740/contents-NER
   work keeps its own responsibility evidence (W-296: the Etz Chayim
   selection must not inherit Bagi). When the record projects no 100/245
   main work and the contents-NER work is its only content work, the
   record author attributes it. Without this, same-title works from
   records with different record authors merged into one item and lost
   their per-record association (Rule W-294 point 3).
3. P1684 transcription fragments merge with `" | "` as the separator
   (2e7c391c stripped P1684 newlines); the canonical redundancy check
   splits on the same separator.

Tests: `backend/tests/unit/test_marc_date_sources.py`,
`test_hebrew_gregorian_calendar.py`, `test_authority_supervisor_examples.py`,
`test_hmo_native_claims.py`, `test_wikidata_studio_works.py`,
`test_gila_prebor_9_points_audit.py`.

Schemas: `source-aware-works-v14` and `hmo-wikidata-v17`.

## Rule W-302 — Identity is not permission; writes bind the authorized target

The curator decision supersedes the P3959 ownership exception in W-270 and the
automatic CREATE-to-UPDATE conversion in W-272. A catalog identifier can
identify an item, but it cannot establish who created it or authorize an edit.

1. A live foreign item requires an explicit curator approval for its exact QID.
   The bulk upload override stores `accept_foreign_modify` and
   `accepted_foreign_qid`. Before a live foreign write, bulk upload rechecks
   the persisted run/local-item/QID approval and the prepared target. A missing
   approval or database failure blocks. Creator ownership remains separate from foreign approval;
   test-wiki uploads do not accept foreign modifications.
2. Publication consent binds the entity key, QID, remote revision, and sealed
   entity digest. A new Approval Set invalidates the current Plan; publish,
   resume, and execution check the current Plan and Approval Set. The gateway
   rechecks the revision and scopes foreign approval to the mutation. After
   remote preflight it checks that the Execution is running and that the
   Execution, Plan, and Approval Set are current before the gateway write.
   Neither this check nor the bulk approval recheck is atomic with the remote
   Wikidata write. A later revocation or cancellation can race the write.
3. Publication rechecks absence before CREATE. If any existing target is
   found, the action blocks and requires a fresh Plan. This also applies to
   a creator-owned target and a test-wiki CREATE label conflict. A write
   timeout is `outcome_unknown`, not proof that no write occurred.
4. Bulk upload pass 2 requires the same target QID as the authorized pass-1
   outcome. A foreign update also requires the recorded and current approval
   for that QID. A dry-run can use its `dry:<local_id>` placeholder.
5. In bulk upload, when a live work candidate has a target QID, its P31 check and applicable
   author/source identity checks must complete and agree. Otherwise adoption,
   update, and duplicate-avoiding creation block. A confirmed
   allowlisted work can still follow the existing link-only policy.
   A source-scoped work without a conclusive duplicate check cannot be created
   on live Wikidata. Publication checks sealed work author/source identity and
   requires verified written-work P31 values. Test Publication blocks generic
   reconciliation until a test-specific identity check is available.
6. The original audit found a title-only projection gap after ingest.
   W-305 closed that gap: `content_projection.py` now retains distinct title,
   author, and folio occurrences through the final P1574 claims.
   `test_gila_full_path_regressions.py` and `test_wikidata_studio_works.py`
   cover repeated source titles and distinct folio qualifiers.
7. The public run-job API rejects underscore-prefixed parameters. The trusted
   Modal worker, not a client, supplies `_step1_state` for deferred links.

Key code: `wikidata_upload.py`, `wikidata_upload_job.py`, `uploader.py`,
`wikidata_gateway.py`, `publication/core.py`, `marc_ingest.py`, and
`content_projection.py`. Tests: `test_wikidata_uploader_ownership_policy.py`,
`test_wikidata_upload_guards.py`, `test_wikidata_upload_job_progress.py`,
`test_wikidata_publication_gateway.py`, `test_publication_module.py`,
`test_publication_router.py`, `test_wikidata_studio_works.py`, and
`frontend/e2e/wikidata-item-drawer.spec.ts`. The current folio tests also
cover the final projected claims under W-305.

## Rule W-303 — Owner-only updates bind exact run and ledger evidence

The owner-only path is a restricted bulk upload, not a Publication Release.
An identity match or foreign approval cannot substitute for creator ownership
(W-302). The path must not turn incomplete evidence into a write.

1. `owner_only` is a boolean `wikidata_upload` job parameter. The upload alias
   accepts the query value `true` or `false`. Only `dry_run` and `live` are
   supported. Both require the curator's saved live Wikidata credential and a
   verified live login. Owner-only accepts bot passwords or JWT credentials.
   If supplied, `source` must be exactly `canonical` or `legacy`; the job API
   rejects other values before credential lookup and the worker revalidates it.
2. The job reads the live global ledger without writing it. It selects only a
   manuscript whose unique local ID is `QDraft_MS_<control number>` or
   `marc:<control number>`, with at least five digits. Its canonical `records`
   set must contain exactly that control number, and the selected run must
   contain it. The native record list must have exactly one string which
   matches the control number after stripping whitespace and surrounding quotes.
   The native item must have exactly one `P3959` with type `external-id`, rank
   `normal` or `preferred`, and value equal to that control number. Strict
   conversion and override checks prevent invalid ranks from defaulting to
   `normal`. The target must come from the exact
   `wikidata:marc:<local_id>` mapping. An override alone, a missing or invalid
   mapping, a conflicting built QID, duplicate local IDs, or a non-unique QID
   cannot authorize a target. A ledger read failure stops the job.
3. Works and persons cannot become owner-only targets. Any `__LOCAL:` value
   in a statement, qualifier, or reference blocks the whole item, even if its
   target could be resolved. The job does not partition those claims for a
   later pass. `P1574=Q234460` also blocks because generic text may hide
   unresolved source evidence. Foreign consent never grants access in this mode.
4. The authenticated session is pinned to the live Wikidata API without
   redirects. The target check requires the exact non-redirect item, a current
   positive revision, and a visible first-revision author equal to the
   authenticated account. The remote item must have exactly one `P3959` with
   rank `normal` or `preferred`, a value snak, `external-id` datatype, and
   string value equal to the source control number. Missing, multiple, malformed,
   deprecated, changed, or mismatched local or remote values or ranks block.
   Preview builds the proposed entity and rechecks the remote target after
   preparation. Before a live write, the uploader rechecks local and remote
   identity and creator, compares the fetched entity revision, and sends
   `baserevid`. Normal quality, validation, ownership, and write guards apply.
5. The job is asynchronous at the API boundary but processes items serially
   in one uploader session. Modal bypasses upload shards for this mode; the
   shard worker rejects it. Live outcomes can update audit and upload status,
   but neither live nor dry-run writes ledger mappings. The dry-run stores job
   results but makes no Wikidata writes or upload-status changes. Live item
   audit persistence is strict. On failure, the job preserves the item outcome,
   marks `audit_status=failed`, sets `aborted_audit`, fails, and stops before
   the next item. The remote write may already have succeeded; verify Wikidata
   before retrying. Audit failure cannot roll back a remote write. A worker
   exit after a remote write but before audit or job persistence can leave no
   audit row or saved outcome; absence is not evidence that no write occurred.
6. `would_update` means eligible to attempt an update at preview time, not a
   guarantee, approval, Publication receipt, or authorization for a later
   write. The preview does not prove all live write conditions will succeed.
   It uses the chosen source and approval filters, not review-table filters.
7. Owner-only claim construction skips cleanup of properties absent from the
   source and does not use `REPLACE_ALL`. With built `P31`, it blocks a
   proposed property if any remote claim is unmatched by the built claims.
   It preserves matching claim ranks and existing references, appends distinct
   references and new claims, and blocks rank, snak, qualifier, and ambiguous
   match conflicts. It blocks conflicting existing labels and descriptions
   rather than replacing or removing them; missing metadata and aliases can
   be added. Invalid qualifier or reference snaks block. Preview uses the same
   construction guard. For an existing item, `new_claims` counts entries in
   `added_properties`, including reference and metadata changes; it is not a
   distinct new-claim count. This does not establish complete source evidence.
   The job uses a local snapshot and
   overrides loaded before the item loop, without an atomic freshness check;
   remote `baserevid` does not protect against later local changes. See
   [owner-only claim safety](../blocks/wikidata-studio/owner-only-claim-safety.md).

Code: `run_job_params.py`, `wikidata_upload_job.py`, `wikidata_upload.py`,
`wikidata_qid_ledger.py`, `uploader.py`, and `modal/modal_jobs.py`. Tests:
`backend/tests/unit/test_wikidata_owner_only.py`,
`backend/tests/unit/test_wikidata_owner_preprocessing.py`,
`backend/tests/unit/test_wikidata_owner_metadata.py`, and
`frontend/e2e/wikidata-owner-preview.spec.ts` (mocked UI results only).

## Rule W-304 — Preserve source reference blocks; never invent old boundaries

The Gila audit found that flat `references` could combine snaks from distinct
sources into one Wikibase reference. A flat multi-snak list does not record
which snaks belonged together. The local reference-block migration addresses
that risk; it does not prove that historical live claims have been corrected.

1. Native statements carry `reference_blocks` and a flat compatibility view.
   Both views must agree semantically. Compatible claim merges retain complete
   distinct blocks, while equivalent blocks deduplicate. Claim rank and
   qualifiers still constrain which evidence can merge.
2. NLI, NLI authority, and VIAF source constructors return an unchanged
   `FreshSourceReference` marker. It creates one new block only for a statement
   without reference evidence. A plain list or JSON round-trip cannot create
   that marker. Fresh item snaks retain the explicit live Wikidata namespace.
3. Cache validation marks old flat multi-snak data stale. Merge, upload
   preparation, and Publication validation reject unproven grouping; rebuild
   from source rather than infer blocks. Zero or one flat snak can pass this
   grouping check. Invalid or inconsistent reference views also fail. The
   lower-level `_build_claim` does not replace the upstream grouping gate.
4. Shards, cache, overrides, section exports, Publication, and deferred writes
   must preserve the two views. A local target in a reference defers the whole
   statement in the general two-pass upload; owner-only blocks it. Publication
   profile `1-nodes` retains deferred statements for a later Release.
   QuickStatements marks omitted ambiguous or unresolved-reference statements.
5. Test wiki requires namespace evidence and verified target remapping; bare
   QIDs and unsupported explicit reference calendars fail closed. The test
   audit marks referenced items `test_reference_blocks_unverified`, not
   live-ready on that evidence alone. The frontend flat view does not show
   source block boundaries. A test write or an export is not a live receipt.

W-304 introduced build schema `source-aware-works-v19` and canonical salt
`hmo-wikidata-v21`. W-305 advances those versions. Code and limitations:
[reference blocks](../blocks/wikidata-studio/reference-blocks.md).
Regression suites include `test_wikidata_reference_blocks.py`,
`test_wikidata_shard_reference_merge.py`, `test_wikidata_reference_block_transport.py`,
`test_wikidata_fresh_source_blocks.py`, `test_wikidata_reference_marker_safety.py`,
`test_wikidata_fresh_source_test_wiki.py`, `test_wikidata_reference_time_contract.py`,
`test_wikidata_uploader_reference_blocks.py`, and
`test_wikidata_section_reference_overrides.py`. These local tests do not prove
a deployment, live write, or full historical repair.

## Rule W-305 — Preserve source identities and expose local and live differences

The 11 November 2026 audit compared 897 source records with live Wikidata.
It found missing component links, historical mixed works, and repeated references.
New regressions also exposed author-blind target reuse and main-work suppression.
The earlier selected-field audit could miss these defects despite zero reported transfer failures.

1. A contained-work occurrence includes title, author, and folio scope.
   Approved targets require compatible source author evidence.
   A same-title component cannot suppress a main work by another author.
   Preserve `source_title` in P1932 before label cleanup. Keep narrative exclusions as source evidence.
   Named commentaries and anchored Latin main works retain their supported source identity.
2. Canonical merge cannot erase a conflicting public QID or redirect one
   legacy work to several canonical identities. Safe local author evidence survives.
   The canonical author path applies the verified authority matcher.
3. Preserve raw 958 script terms beside normalized classes and in P1932.
   Preserve 942 catalogue names and codes separately. A prose 581 citation is not P528.
   Retain unresolved bibliography in source evidence instead of an invented source entity.
4. Component genre and person roles retain their scope.
   Defer a sender or recipient when the passage cannot be identified unambiguously.
   A generic related place does not establish manuscript attestation or custody.
5. The source-fact report compares final native and optional live claims.
   It checks verified target QIDs, available author evidence, source scope, and qualified meaning.
   Unresolved identities and local targets require explicit review.
   A correct local fact does not close a live gap or a live identity conflict.
   Value presence and source provenance have separate results. Missing or ambiguous references require review.
6. Historical proposals bind the QID, revision, full entity digest, and exact claims.
   Reference repair preserves each distinct source block and every other claim field.
   A duplicate colophon requires source text, active retained scope, equal language,
   equal datatype, equal rank, and valid folio values. Preserve all distinct references.
7. These proposals perform no writes and grant no ownership or approval.
   Validation rejects stale evidence and applied or uncertain prior outcomes.
   Historical work partitions remain explicit review proposals.
   A missing builder property does not authorize a historical claim deletion.
8. Canonical measurement reads durable HMO snapshots and current source context.
   It fails when those snapshots are absent, uses no production cache write,
   and exports separate fact, historical-proposal, and work-review artifacts.
   A corrected-QID receipt still requires a separate write and a fresh live comparison.
9. Explicit extraction rejection differs from pending approval.
   Preserve `rejected` through the API, events, cache fingerprints, imports, exports, and history.
   Auto-approve cannot replace rejection. Old unapproved rows remain pending after migration 0053.

W-305 introduced `source-aware-works-v21` and `hmo-wikidata-v22`. W-308 advances the canonical salt.
Implementation and operator limits:
[Gila source fidelity](../blocks/wikidata-studio/gila-source-fidelity.md).
Regressions: `test_gila_full_path_regressions.py`, `test_wikidata_gila_facts.py`,
`test_wikidata_gila_repairs.py`, and `test_hmo_canonical_wikidata.py`.

## Rule W-307 — Exact historical repairs require durable intent and complete proof

The historical audit proposes exact reference and colophon repairs.
A proposal alone does not authorize a write.
The separate executor requires an authorized QID set and the actor's normal credential.
The executor checks the current owner without foreign consent.
It binds each manuscript to one current source record through P3959.
It checks the reviewed source hash before each attempt.
It re-derives every colophon change from current raw MARC.

Before the POST, the executor persists the full proposal, proposal hash, source evidence,
QID, entity digest, and revision in `wikibase_cloud_writes`.
The audit channel is `wikidata_repair`.
The intent operation is `repair_intent`.
The executor then reads and checks the live revision, source, and owner again.
It sends only exact changed claims through one `wbeditentity` POST with `baserevid`.
The transport disables redirects and rejects a session adapter with retries.

A corrected receipt requires the returned revision and a complete entity comparison.
The comparison retains duplicate counts, ranks, qualifiers, references, and metadata.
Known pre-write API rejections produce `blocked`.
An unknown API error, transport failure after send, or unexpected result produces `uncertain`.
Either outcome stops the batch.
A pending or uncertain durable intent prevents a blind resend.
A lost local plan does not erase the durable exact intent.

## Rule W-308 — Preserve author-qualified source identities and immutable MARC context

The first fresh production rebuild rejected 12 canonical works without author claims.
Each work had an author-qualified local URI and several linked source records.
The projection combined the same-title records and lost each distinct source author.

The projection regenerates the complete local URI from current MARC title and author.
It uses the exact title forms from the graph producer: sanitized, shortened, and manuscript-scoped.
It also supports the raw title form in older snapshots.
The URI alone does not prove an author or a public QID.
A corroborated work retains only its matching source records.
Its source evidence and P2093 retain the author from those records.
An uncorroborated author-qualified URI cannot create a work.
An authorless title with the word `by` keeps its existing path.

`merge_marc_records` copies nested source values before it combines context.
The result must not share mutable source values from either input.
This also applies to a single-record context.
The old shallow copy added other records' languages to the first source record.
It caused 81 false missing-language facts during the complete source audit.

The local Wikidata measurement runs the same export quality gate as production.
It must pass that gate before it emits a successful measurement report.
The canonical salt is `hmo-wikidata-v23`.

## Rule W-309 — Warm review pages cannot load the complete cache blob

The review table used per-item SQL rows but its initialization still selected the full cache model.
Each page therefore loaded the complete `result_items` JSONB and QuickStatements text.
The small response did not prevent a large database read or memory use.

`ensure_rows_backfilled` first selects only the matching cache ID.
It preserves the approved-build fallback for an all-matches scope without its own cache.
It returns the existing row count without any corpus payload read.
Only an initial backfill selects `result_items`.
A missing cache remains an error even when orphan item rows exist.
A cache that disappears before the backfill also remains an error.
The SQL regression test rejects a warm-path query with either bulk payload column.

## Rule W-310 — Historical colophon wrappers require exact source equivalence

The Sukkah manuscript retained a malformed duplicate colophon after the earlier exact repair batch.
The old text had doubled quotes, one outer quote pair, and a terminal period.
The earlier comparison normalized doubled quotes but rejected the remaining transport wrapper.

Permit only the exact source text, that text in one quote pair, or that quoted text with one terminal period.
Apply this comparison after doubled-quote normalization.
Do not remove source words, internal punctuation, or uncertainty marks.
The retained claim must still match current MARC exactly.
All source, role, folio, language, datatype, rank, revision, ownership, and receipt checks remain mandatory.
The local command uses this correction; a live receipt remains necessary to establish a successful repair.

## Rule W-311 — Author conversion retains the credited source name

The Pancieri work had a proven person target but lost its source name during P2093 conversion.
The missing P1932 then prevented the normal source-identity gate from resolving that local P50.
A new P50 retains the exact literal author name in P1932.
The conversion preserves the rank, qualifiers, and complete reference blocks.
It does not override a person target or weaken the source-identity gate.

## Rule W-312 — Canonical cleanup prevents exact colophon wrappers from return

An upload restored old malformed colophons because the source still contained them.
The canonical sanitizer applies the shared source-equivalence guard after curator overrides.
This order preserves the base indices for those overrides.
Require one source record and one unique scoped counterpart with the same language and active rank.
Preserve exact source text, role, folio, and every complete reference block.
Retain both claims when the proof is ambiguous.
The canonical salt advances to `hmo-wikidata-v24`.

## Rule W-313 — Approved foreign manuscripts retain exact existing P31 ranks

Twelve source-proven manuscripts had a preferred native P31 and a normal community P31.
An additive upload refused these items despite exact target approval and agreement on the physical class.
For an approved foreign manuscript, one exact existing P31 supplies its active rank.
The value and every qualifier must agree.
The uploader preserves the existing claim identity and complete entity metadata.
Multiple matches, deprecated ranks, owned items, and other properties retain the strict conflict gate.
The rule does not authorize a community rank change.

## Rule W-314 — Optional prose work remains inside the job lifecycle

The source cache completed before optional AI prose extraction in the repair build.
The progress publisher and heartbeat stopped too early and concealed that phase.
Keep both tasks active until the whole job finishes.
A strict boolean `extract_provenance_prose` defaults to true.
A false value skips only the optional AI phase after the complete source build and cache save.
The quality gate, cancellation checks, and terminal receipt remain mandatory.


## Rule W-315 — The second upload pass preserves the complete source

The second upload pass must use `build_deferred_link_payload`.
The helper retains every source statement that has a resolved target.
The helper combines complete reference blocks for equivalent claims.
The source must contain P31; an incomplete source must stop before a write.
The helper preserves the live/test namespace of each target.
The existing ownership, source freshness, and foreign approval guards still apply.

The 12 November 2026 audit found a lost P1574 fragment relation on Q141746927.
The old partial payload caused the owned uploader to replace the other P1574 values.
A complete source payload prevents that replacement.
The regression checks the earlier GUID and both complete reference blocks.

## Rule W-316 — The review table reports receipts and refreshes after jobs

The review table must separate upload state from AI review state.
An `adopt` receipt proves an update only when its message confirms an update.
An unchanged receipt can confirm a completed upload check.
A reconcile-only adoption does not prove a successful upload.
A blocked row needs source review, even when it has no QID.
Reference-only rows, failed uploads, and unknown remote outcomes have separate states.
Every row contributes to exactly one upload count.

The table refreshes after a new terminal live upload or AI verify job.
The tracker uses the run, source, explicit upload target, and terminal job ID.
Historical terminal jobs do not cause a repeated reload.
Failed and cancelled live jobs also require a refresh of partial receipts.
A late response must not overwrite a newer table response.

On 12 November 2026, the old UI called 1,252 successful `adopt` receipts pending updates.
It also called 324 blocked rows new items.
The old table did not refresh after an external job completed.
These counts did not prove missing public uploads.

## Rule W-317 — A source audit requires exact identity proof

A public P50 can satisfy an author check only with explicit source-specific identity proof.
The proof must bind the control number and exact normalized author heading to one QID.
A matching name, an empty authority field, or an unapproved legacy match supplies no approval.
The audit must ignore deprecated author claims.
The audit normalizes doubled quote transport forms but retains uncertainty marks.
A unique source-compatible target can clear an earlier provisional identity flag.
Rejected catalogue notes remain source evidence; structured part titles retain identity review.
Public work source scope comes from complete source references and explicit control numbers.

The 12 November 2026 audit found false flags from quote transport and provisional statuses.
It also found catalogue notes among alleged missing standalone work links.
The regression cases retain contrary authors, uncertain names, and ambiguous scopes as review cases.


## Rule W-318 — A new review load stops an obsolete cursor walk

`fetchAllStudioItems` must check `isCurrent` before and after each page request.
A false result stops that cursor walk with `AbortError`.
The current HTTP request can finish; the old load must request no later page.
The component must reject old values, progress, and errors through the same request sequence.
A run change, source change, or unmount invalidates the old sequence.
The current load still reads every page and preserves the source parameters.

On 12 November 2026, an external Redis update restarted the Heroku web dyno.
Concurrent old cursor walks continued through the remaining pages during recovery.
The request queue exhausted the small connection pool and caused H12 timeouts.
A late-response guard alone did not stop that obsolete work.

## Rule W-320 — A person choice binds exact source identity and stays reference only

The 12 November 2026 audit found six native persons with incorrect public targets.
One pooled row contained 287 source records but only two exact source attestations.
A replacement global QID would assign that person to unrelated records.

Use the dedicated identity-choice endpoint and nullable `person_identity_choice` proof.
Require current item approval, an exact source fingerprint, expected previous target,
source name attestations, one NLI authority identifier, and a unique public human target.
Store the public revision and digest beside hashes of the source identity fields.
Record the event before the row change in the same transaction.
The final canonical projection must check that proof and narrow the source scope.
A missing chosen item, changed source, or out-of-scope local relation blocks the build.
The uploader must skip the public person write and the global ledger change.
Test mode must never target the chosen public QID.
The UI must count a valid current choice as reference only.
An earlier unknown write outcome still requires independent recovery.
See [person identity choices](../blocks/wikidata-studio/person-identity-choice.md).

The endpoint must use the same merged identity as the review table.
Store a ledger-only visible QID separately from the original projection QID.
Neither prior identity can authorize another arbitrary QID.
The first guarded live choice exposed this difference and returned 409 before any mutation.

## Rule W-321 — Single-item reads must not load the full Studio corpus

On 12 November 2026, three person choices succeeded before a fourth request returned503.
The old single-item helper loaded all2407 items and their verdict evidence.
The web process exceeded its memory quota.
Use an exact SQL row predicate for both the merged detail and raw choice source.
Retain the full statement payload for that one item.
Use the normal override, ledger, receipt, and verdict rules.
Expose a small `reference_only` flag on table rows because the table omits authority evidence.
An unknown POST requires a readback before any further mutation.
A CSV export must use its attached MARC context instead of a new empty-record context.

## Rule W-323 — One source retains one current retrieval on normal owned updates

On 12 November 2026, Q141175529 had four references for the same catalogue record and URL.
Only P813 differed. The uploader treated each retrieval date as a separate source identity.
The earlier exact-reference audit missed these date variants across the corpus.

Use the latest recorded retrieval only when every other reference snak matches exactly.
Require a source URL or external identifier and one valid day-precision Gregorian P813 value.
Preserve different pages, quotations, publication dates, identifiers, and ambiguous dates.
Do not replace a newer date with an older incoming date.
Normal owned updates can remove repeated blocks. Preserve existing blocks on append-only paths.
Owner-only and foreign append paths must skip another copy without a metadata replacement.
Test-wiki paths must not interpret the live P813 identifier.
Historical proposals must retain exact revisions, entity digests, and complete claim evidence.
The normal source, ownership, and execution guards still apply.
Report exact repeats and retrieval-date variants separately.
See [the reference contract](../blocks/wikidata-studio/reference-retrievals.md).

## Rule W-324 — Every existing write requires creator proof without an exception

On 12 November 2026, the user required an unconditional ban on edits to entities from other accounts.
Earlier guards allowed foreign edits after exact curator approval.
Saved approvals and cached classifications could therefore permit an unwanted edit.

Require the authenticated account to match the first-revision author before each existing-item write.
Retain the normal ownership, source, target, validator, and revision checks.
Do not let a cached owned result replace the creator proof.
Ignore historical foreign approvals. Reject new approvals at the item override API.
Block foreign Publication plans and recheck the creator immediately before each gateway send.
Compare the actual write target with the planned target.
Keep foreign QIDs available as references after identity checks.
Do not create a duplicate as a substitute for a blocked foreign update.
QuickStatements must omit existing-item commands because it has no authenticated creator proof.
This rule supersedes the foreign-edit exceptions in W-99, W-221, W-270, W-302, and W-313.
See [the creator-only contract](../blocks/wikidata-studio/creator-only-writes.md).

## Rule W-325 — Generated role lists cannot become person descriptions

On 12 November 2026, Q141953242 had a truncated list of person roles and manuscript identifiers as its English description.
The HMO exporter joined per-role RDF comments. The Wikidata filter missed the aggregate form.
Recognize the generated person-role prefix without a final-suffix requirement.
Use a concise source-enriched description or the existing generic person fallback.
Preserve specific biographies, source comments, and role evidence.
Advance the canonical fingerprint to `hmo-wikidata-v26`.
See [person description hygiene](../blocks/wikidata-studio/person-description-hygiene.md).

### Rule W-327 — Source choices retain exact scope and honest coverage (2026-11-13)

The Gila audit had complete public reads but still had unresolved source passages.
A public read did not prove complete conversion of every note.

Bind each source choice to a record, candidate key, source hash, folio, public target, evidence URL, and curator reason.
Require compatible public title, author, type, and bibliography metadata.
Recheck the source after the public lookup.
Record the proof event before the row update in the same transaction.
Clear prior approval and verdicts.
Reject proofs in the generic PATCH.
Re-prove imports and mark changed source evidence as stale.
Recheck selected public identities before a send.

Keep public reads, verified claims, source gaps, identity reviews, pending repairs, and unchecked passages separate.
A documented unresolved passage remains unresolved.
Retain the explicit difference between Gila's wording and the separate manuscript/work model.
A bibliographic citation never becomes an inscription or a catalogue code by inference.
See [Source review](../blocks/wikidata-studio/source-review.md).

### Rule W-328 — Exact repairs retain delays, intents, and immutable creator proof (2026-11-13)

Repeated source references remained after several uploads.
Server maxlag prevented the later bulk repair.
The gateway had a structured server delay but reduced it to a detail string.
A cached creator name also lacked an immutable identity check at the final send.

Use the existing Publication intents, checkpoints, receipts, and action queue for exact historical repairs.
Retain the complete public before entity and exact authorized QID.
Use `BULK_MAXLAG = 5` by default and retain numeric or HTTP-date Retry-After values. See W-349 for the administrator queue and W-353 for Studio.
Commit the intent result and `next_attempt_at` together.
A resumed worker must honor that date.
A confirmed rejection may retry after the delay.
An uncertain outcome requires exact public recovery; it never grants a blind resend.
A success needs the expected full public entity and current revision receipt.

The final existing-item guard must compare fresh authenticated and first-revision user IDs.
Hidden, missing, redirected, mismatched, or non-integer proof denies the write.
Cached names and old foreign approvals cannot replace that proof.
The Gila historical queue additionally requires Alexander Goldberg IL, user ID `6935067`.
Foreign targets remain excluded from edits and merges.
See [Repair retries](../blocks/wikidata-studio/repair-retries.md).

### Rule W-329 — Author promotion preserves distinct source blocks (2026-11-13)

The safe P50/P2093 merge regression produced two author claims.
An early optional P1932 qualifier prevented the compatible source claims from coalescence.

Compare source-linked peer work authors before addition of an optional credited name.
Require the same proven person, compatible work title, source record, rank, and scope qualifiers.
Retain every distinct reference block on the single author claim.
Never flatten the blocks or discard one source during promotion.
`test_merge_prefers_safe_p50_over_legacy_p2093` pins both source blocks and the original qualifier.

### Rule W-330 — Source-review results stay within their original view (2026-11-13)

A source-review save could finish after the curator selected another run with the same local item ID.
The old response could show an obsolete error or call the save callback for the new view.
Two regression tests reproduced these outcomes before the fix.

Bind the source-review component to both `runId` and `localId`.
Reset its forms, notice, and busy state when either value changes.
Ignore save success, failure, and completion callbacks after the original view unmounts.
Keep the existing guard against late source reads.
This UI rule does not cancel an accepted local save or grant a public write.
Tests: `frontend/tests/unit/wikidataSourceReview.spec.tsx`.

### Rule W-331 — Source choices retain the exact record and page scope (2026-11-14)

A work choice could retarget one claim that carried two source records.
A citation rejection could remove other page ranges for the same publication.
A library choice also replaced unrelated shelfmarks and discarded rank or references on unchanged claims.
Regression tests reproduced each defect before the fix.

Require exact source-record scope before a value change or removal.
Block shared or unproven scope and conflicting choices before claim mutation.
Reject a citation match only at its exact page scope.
Preserve historical claims and other records' claims.
Merge complete references for an unchanged value and retain its rank.
Add the selected record's reference to a compatible citation that lacks it.
Use `source-aware-works-v24` and `hmo-wikidata-v28` to invalidate older projections.
See [Source-choice scope](../blocks/wikidata-studio/source-choice-scope.md).

### Rule W-332 — Source candidate reads do not depend on import order (2026-11-14)

A fresh interpreter could not read source candidates.
The web helper imported `content_projection`, which imported the builder before its own mixin existed.
The broad suite masked the cycle because another test imported the builder first.

Import `structured_work_attribution` through the public `item_builder` facade.
Keep that explicit facade export available to source-review callers.
Run the candidate-read regression in a fresh interpreter.
The test must not depend on an earlier application or builder import.

### Rule W-333 — Repair audit operations retain the database contract (2026-11-14)

Wikidata deferred an exact reference repair before the edit.
The durable Publication intent retained `pre_send_retryable` and its retry date.
The secondary audit tried to store that 18-character state in a 16-character `operation` column.
Postgres rejected the audit insert and stopped the operator command.

The audit service maps this repair state to `repair_retry`.
The JSON receipt retains the full state and retry metadata.
The transport retains the API rejection code in its error text.
Resume the same durable execution after its retry date.
An audit failure cannot authorize a new plan or a blind resend.
Tests: `test_wikibase_audit.py` and `test_wikidata_gila_execution.py`.

### Rule W-334 — The Studio restores only the MHM Publication profile (2026-11-14)

Exact operator repairs use a separate `gila-exact-repair` Publication.
The Studio `latest` query selected the newest sealed Publication without a profile filter.
A newer repair could therefore replace the normal Release in the Studio panel.
A regression test reproduced this result through the authenticated route.

Filter the Studio query by `profile_name = mhm-wikidata`.
Return no Publication when the run has operator repairs only.
Keep the repair Publication, intent, retry date, and receipts intact.
Tests: `backend/tests/test_publication_router.py`.

### Rule W-335 — New public items pass final semantic and identity checks (2026-11-14)

The direct uploader did not repeat the semantic checks from the bulk path.
Invalid new items could therefore reach the write path through a direct caller.
A red regression also proved that conflicting person identifiers could return false absence.

Use `wikidata_creation_safety.creation_errors` after local references resolve and before login.
Reuse the shared export-quality gate for all hard semantic errors.
Require a supported entity type, active P31, and an English description.
A manuscript also needs its exact P3959 and a proven current P217.
Reject several active identities on one strong identifier property.
Reject generated person-role and manuscript lists as public descriptions.
The full-source audit found a named role list with a truncated final fragment.
The old canonical description filter missed that variant.
The canonical converter now uses the same predicate as the validator.
A regression covers the named, truncated form and preserves the original source entity.

Use a new reconciler immediately before the sole public CREATE write.
Exclude deprecated identifiers from this lookup without a change to the source payload.
A found target, unavailable lookup, or inconclusive work identity blocks CREATE.
Distinct person targets or conflicting authority values raise `PersonIdentityUncertainError`.
A conflict cannot prove absence and cannot authorize adoption.
Do not convert CREATE to UPDATE or edit a foreign target.
Retain creator user-ID proof, maxlag, and uncertain-outcome rules.

Tests: `test_wikidata_creation_safety.py`, `test_wikidata_upload_guards.py`,
`test_wikidata_publication_gateway.py`, and `test_wikidata_uploader_ownership_policy.py`.
See [CREATE guards](../blocks/wikidata-studio/creation-safety.md).

### Rule W-336 — Unresolved MARC 942 cannot promote microfilm to P217 (2026-11-14)

An ambiguous source record had two current call numbers in field 942.
The record also had `F 39896` in field 090.
The legacy projection used field 090 after the current shelfmark resolver withheld a value.
The canonical projection could restore that same value from an older HMO claim.
Red regressions reproduced both paths.

Use `current_shelfmark_requires_review` in both projections and in `manuscript_metadata.py`.
Withhold P217 when current 942 evidence remains unresolved.
Field 090 also cannot supply P217 when field 942 is absent.
Do not use the field 090 or stale HMO value in the public designation.
Retain the raw source and review evidence.
A reviewed source choice can supply a proven value through the existing scoped path.
The final CREATE guard requires that value before it permits a new manuscript.
Use `source-aware-works-v25` and `hmo-wikidata-v30` to invalidate older derived payloads.
Tests: `test_wikidata_creation_safety.py` and `test_hmo_canonical_wikidata.py`.

### Rule W-337 — Stale statement edits cannot publish QIDs as catalogue codes (2026-11-14)

A full source-derived audit found six catalogue transfer gaps.
Each stored positional edit supplied only a new work QID.
The current statement at that position held a P528 catalogue code.
The edit therefore replaced the code with a QID without an error.

`validate_item` now reports `CATALOG_CODE_IS_QID` for that form.
The build quality gate and final CREATE gate both enforce the error.
A stale edit requires source review against the current statement list.
Do not infer its intended work from its old position.
Do not delete the edit or change production data to obtain a clean measurement.
A blocked legacy case is a review case, not a corrected public item.
Tests: `test_wikidata_creation_safety.py`.

### Rule W-338 — Automatic exact repairs retain the saved delay and execution (2026-11-14)

Wikidata query-service lag repeatedly deferred the first reference repair.
The durable retry date survived each process, but the operator had to start each retry manually.
The SQL adapter also omitted the saved action date from the returned intent.

Use `publication/repair_retry_runner.py` for optional bounded automatic continuation.
Copy the reviewed plan once and resume its existing Publication execution.
Restore the saved date only from the matching action, attempt, and state.
Wait only for confirmed pre-send rejections with complete future retry dates.
Respect `next_attempt_at`, `Retry-After`, and the existing backoff.
Use a finite monotonic time budget and sleep steps of at most 30 seconds.
Commit the repository checkpoint before a wait to release the SQL connection.
Stop on absent retry metadata, an unknown outcome, or a blocked action.
Retain the existing source, revision, exact-claim, and creator user-ID checks on every resume.
Keep the lag limit for the repair path and creator user ID `6935067` for the automatic historical Gila scope.
The separate foreground exception in W-343 requires one explicit user confirmation.
Do not create a new intent after an uncertain response or guess a shorter delay.
The foreground CLI creates no additional queue, daemon, or job kind.
See [the retry contract](../blocks/wikidata-studio/repair-retries.md).

### Rule W-339 — Local candidate snapshots cannot authorize absence or a foreign edit (2026-11-15)

The Gila audit needed repeated comparisons over the same public candidate data.
Cached query answers did not retain a complete local copy for those filters.
The user requested local filters and confirmed that owned items must still reference verified foreign items.

Use the public candidate mirror for discovery and local comparisons.
Keep complete entity JSON, source revision, observation time, and active fact indexes.
Replace a snapshot and its indexes atomically; reject revision or time regression.
Preserve partial scopes, search continuation, caps, and unresolved redirects.

A local miss cannot prove global absence.
A local positive requires current identity confirmation before an adoption or reference choice.
An owned item may reference a verified foreign QID, but the mirror never authorizes an edit or merge into it.
The final public boundary retains the existing fresh existence, creator, source, revision, and exact-claim checks.
The Gila repair creator remains Alexander Goldberg IL, user ID `6935067`.

The first online SQLite run exposed an absent shared cache table.
The shared cache now logs read failures and releases the transaction before the public request, as cache rule R3 requires.
Identifier unions use native pipe syntax with quotes after the colon; generic OR and quotes after the equals sign can lose candidates.
See [the mirror contract](../blocks/caching/wikidata-mirror.md).

### Rule W-340 — Discovery request caps must also bound local scope reads (2026-11-15)

The first production mirror resume planned 1,447 queries.
Its request cap limited HTTP requests but left one SQL read for every planned query.
Those reads continued after the client reached the request cap.

Read saved query scopes in groups of at most 500.
Release the SQL transaction before an HTTP request.
Retain fresh candidates from completed queries beyond the request cap.
Ignore stale scopes and bypass saved scopes for an explicit refresh.
An unqueried scope remains partial; a cap never proves global absence.

The 1,200-query regression uses at most four SQL reads with a request cap of one.
The client still stops after an upstream error and retains saved progress.
See [the mirror contract](../blocks/caching/wikidata-mirror.md).

### Rule W-341 — Local measurements must retain complete curator choices (2026-11-15)

The Gila recheck found a partial override serializer in `WikidataChannel.build_measurement`.
It retained six editorial fields but omitted source choices, person choices, approval, accepted reference targets, and verdict metadata.
That measurement could disagree with the production projection before the audit started.

Use `override_row_to_dict` for canonical measurement inputs.
Do not maintain a separate list of override fields in the measurement tool.
Keep source choices, person choices, and reference-only targets subject to the normal projection checks.
The measurement must perform no database mutation or public edit.
The regression reads a saved override through the measurement adapter and checks the complete state and the absence of SQL mutations.

### Rule W-342 — Canonical measurement reads stay bounded and consistent (2026-11-16)

The current-source Gila measurement stopped during its sixth SELECT.
That query requested every canonical snapshot in one result.
The measurement stopped before the quality gate could run.

Read complete canonical snapshots in pages of at most 50 rows.
Use the UUID primary key as a cursor and retain the run filter on every page.
Do not truncate a snapshot or drop its source and authority evidence.
Postgres canonical measurements use one read-only repeatable-read transaction for all inputs.
Keep that transaction through every page so concurrent changes cannot mix input versions.
Report progress after each 500 snapshots and after the final short page.
Keep the complete curator serializer and the normal export quality gate.

The regression measures 205 snapshots across five bounded reads.
It checks exact order, nested evidence, exclusion of another run, and zero SQL mutations.
The suite also checks the Postgres transaction before the first read and keeps this guard outside the HMO measurement channel.

### Rule W-343 — A foreground reference repair has one confirmed attempt (2026-11-16)

Persistent query-service lag deferred the automatic reference repair queue.
The user requested the documented interactive exception for one prepared correction.
After the title canary, the user requested one confirmation for all remaining reference corrections on that item.
The MediaWiki maxlag manual permits that exception while a user waits.
It does not permit an automatic queue to claim interactive status.

Use `ForegroundReferenceGateway` only for reference corrections on one explicitly confirmed item.
One proposal can contain several reference corrections on that item.
Validate every change and retain the complete list in the sealed payload.
Reject a non-reference change even when another change is a valid reference correction.
Seal the complete plan, target QID, proposal digest, public revision, and exact claim payload.
Reject multiple item targets, colophon cleanup, another claim field, or a changed confirmation.
Expire the in-process confirmation after five minutes.
Consume its one attempt immediately before the sole POST, including on rejection or timeout.
Only the foreground path omits maxlag. Automatic repairs use the limit for their repair path.

Use the separate `gila-foreground-reference` Publication profile.
Retain the normal source, actor, creator ID `6935067`, bot-exclusion, revision, and exact-claim checks.
Commit the durable intent before the write and verify the complete public readback.
The automatic retry runner rejects this mode, including a zero wait budget.
An uncertain outcome requires the normal read-only recovery; it cannot grant another send.
The foreground gateway cannot execute an automatic plan, and the normal gateway cannot execute a foreground plan.

Tests: `test_wikidata_foreground_repair.py` plus the existing historical repair and creator suites.


### Rule W-344 — A due repair retry survives a slow commit (2026-11-16)

The normal reference queue received a confirmed `maxlag` rejection on Q141175480.
Its saved retry date was 12:30:52 UTC, but the runner returned at 12:30:56 UTC.
The execution remained paused and the intent remained `pre_send_retryable`.
The runner treated an already-due date as a reason to stop.
A slow commit could therefore defeat the explicit finite wait budget.

Accept a timezone-aware saved date that is future or already due.
Release the repository transaction before the wait or resume.
Wait until a future date without a shorter delay.
Resume an already-due action through the same Publication execution when the monotonic budget permits it.
Keep the current source, creator, revision, exact payload, and unknown-outcome checks.
Keep the lag limit for the repair path. Reject foreground plans in the automatic runner.
Never guess an absent retry date or resume after the finite budget expires.

The regression simulates a commit that finishes at or after the saved date.
It requires a successful resume without a second execution or an unnecessary sleep.
Companion cases retain creator, source, revision, and elapsed-budget refusals.


### Rule W-345 — A shared lag pause retains diagnostics and exact recovery (2026-11-17)

The automatic reference queue completed one of 1,602 candidates before repeated shared WDQS delays.
A 62-byte anonymous request also received `maxlag`, with raw `queryserviceLag=904` seconds.
The gateway retained the delay but discarded the host, lag type, and lag values.
The one-hour limit then reported a retryable pause as a stop.

Retain only typed, bounded API fields and the UTC observation time.
Store a versioned JSON envelope in the existing Publication intent detail.
Do not persist raw responses, arbitrary headers, tokens, or API info text.
Restore that evidence through SQL and the normal retry runner.
Expose `service_delay` for confirmed maxlag, the current item, and the durable next retry date.
Do not count a delayed item as complete.

The sequential CLI defaults to a finite 24-hour wait per item.
An explicit shorter limit remains valid.
On expiry, return `paused` with exit code 75 and the exact checkpoint.
A restart reuses the same plan and execution and honors the saved date.
Unknown outcomes, changed evidence, foreign creators, and absent retry dates still stop the queue.
Keep the lag limit for the repair path, creator user ID `6935067`, and every existing write guard.
A client status change does not prove that Wikimedia resolved its service delay.

Tests simulate a delay beyond one hour, SQL restoration, expiry, restart, safe diagnostics, and the unchanged refusal paths.
See [Sequential reference repairs](../blocks/wikidata-studio/reference-repair-queue.md).


### Rule W-346 — The queue can recover an item with a verified foreground receipt (2026-11-19)

The automatic job stopped on Q141175528 after a foreground repair completed that item.
Its checkpoint retained the old revision, so the administrator could not resume the queue.

Accept an administrator's request to check a blocked checkpoint after the normal scope and consent checks.
Require the same run, actor, and next item in the saved plan.
Check that the live item has a newer revision and matches the full expected result of the saved plan.
Require a successful foreground repair receipt that matches the current item fingerprint.
Keep a blocked item in place if an unresolved intent exists or proof is missing.
Commit the confirmed result in the new checkpoint before the next item can enter the queue.
Retain the previous job and Publication history.
Apply the lag limit and the existing write checks for all subsequent automatic edits.

See [Administrator backend reference repairs](../blocks/wikidata-studio/admin-reference-repairs.md).

### Rule W-347 — Check for brief recovery near the edit limit (2026-11-19)

The automatic reference job verified five edits in 25 seconds before Wikidata refused the next edit.
A test reproduces how a one-minute probe interval can miss a 25-second recovery window.

Use a 30-second read-only probe interval when Wikidata reports lag above the edit limit by at most one point.
Use a 60-second interval for other probe results.
Honor a longer `Retry-After` and the saved edit retry date.
Require a successful probe and apply the same maxlag to the edit.
Keep the same execution and the existing write checks.

See [Recovery checks](../blocks/wikidata-studio/repair-retries.md#recovery-checks-w-347).

### Rule W-348 — Bound Studio requests on the web dyno (2026-11-19)

The run overview requested the full Studio view just to show a few counts.
Repeated requests timed out on run `47e03437` before Heroku killed the web dyno for excess memory.
The saved items alone took 33 MiB of JSON. The full merge exceeded 700 MiB in a local replay.

Use the Studio status endpoint for the overview. Return only the public counts from the saved summary.
The sidebar route checks the size in SQL before it reads the payload. Above 16 MiB, the browser opens the paginated table.
When the saved canonical fingerprint matches the cache row and the recorded enrichment fingerprint differs from the current one, mark the sidebar view stale.
Serve the last saved items and suppress QuickStatements. Use the normal freshness check when the saved metadata cannot prove a change.
Keep the full freshness check for upload and Publication writes.

See [Studio cache freshness](../blocks/wikidata-studio/studio-cache-freshness.md#web-memory-limits-w-348).

### Rule W-349 — Use one lag limit for the administrator reference queue (2026-11-19)

The operator chose 100 for the reviewed administrator queue.
Use 100 for each read-only probe and edit in this queue. Report the same value in the status API.
Set the near-limit check interval relative to the same limit.
Keep the saved retry date, server delays, exact plan, and creator checks.
The CLI uses 5. Studio writes use the limit in W-353.

See [Administrator backend reference repairs](../blocks/wikidata-studio/admin-reference-repairs.md).

### Rule W-350 — Resume the same item after a preflight stop (2026-11-19)

The queue stopped at Q141175804 before it saved a plan.
Three older Publication attempts still showed an unknown outcome. Each stored the same deterministic datatype rejection.
Later runs verified updates to the same item at newer base revisions.

Show Resume when the worker stopped before it saved a plan. Keep the verified prefix and rerun every check for the next item.
Keep the verified foreground receipt path for a saved blocked plan.
Treat the known legacy datatype rejection as superseded only when a later successful Publication receipt binds the same item, entity key, actor, site, and environment.
Require a newer base revision and a matching receipt fingerprint in the successful intent.
Keep older Publication records. Preserve the checks for pending writes, current uncertain outcomes, and public verification.

See [Administrator backend reference repairs](../blocks/wikidata-studio/admin-reference-repairs.md).

### Rule W-351 — Retry a creator check after a timeout

The queue stopped at Q141748062 when the Wikidata request for the first revision timed out.
Distinguish a timeout from a confirmed creator mismatch.
When the administrator queue has no saved edit plan for the item, save `creator_retry_at` in the checkpoint. Retry the same item after five minutes.
Restore the saved time after a restart. Repeat the creator, source, and prior-write checks before an edit.
A creator mismatch or an uncertain write still stops the queue.

See [Administrator backend reference repairs](../blocks/wikidata-studio/admin-reference-repairs.md).

### Rule W-352 — Verify the original reference edit before resumption

The edit to Q141754606 succeeded, but the post-edit read did not confirm the returned revision.
For a saved plan with an unconfirmed result, show **Check previous repair and resume**.
Find the original Publication by the saved plan digest and run. Bind the intent to the actor and QID.
The recovery check has no edit capability. It requires the current creator and source proof and the exact result at a newer revision.
Record the receipt on the original intent. Save the confirmed item in the checkpoint before the worker advances.
If proof fails, retain the plan and stop at the same item.

See [Administrator backend reference repairs](../blocks/wikidata-studio/admin-reference-repairs.md).

### Rule W-353 — Preserve confirmed Studio lag rejections

WikibaseIntegrator can discard a confirmed `maxlag` rejection and raise a generic retry error.
Studio Publication and direct uploads send `maxlag=50`. Preserve the confirmed rejection and its `Retry-After` value before the library handles it.
Publication saves the due time on the action. The worker waits when all unresolved actions have confirmed lag rejections.
Resume the same execution when the earliest retry becomes due. Repeat the normal authorization and revision checks.
Direct uploads repeat the item checks after the delay within their existing attempt limit.
An uncertain outcome still requires proof. A generic retry error does not prove Wikidata rejected the edit.

See [Repair retries](../blocks/wikidata-studio/repair-retries.md).

### Rule W-354 — Use the Studio job limit for manuscript audit freshness

The production manuscript audit failed at the source step on 20 November 2026.
The full freshness check exceeded the 25-second limit for web requests.

Use `STUDIO_JOB_FRESHNESS_TIMEOUT_SECONDS` for both checks in the audit worker.
Keep the web limit for callers that use the default budget.
Report the freshness phase before live reads and before the save.
Acquire the job row lock after the final source check.
If the check fails, keep the last completed report.

See [Wikidata Manuscript Audit and Repair](../blocks/wikidata-studio/admin-gila-repairs.md).

### Rule W-355 — Rebuild stale sources before an audit retry

A production audit stopped because the saved Studio build failed the source check.
The job tray still showed the audit as active.

Offer a forced canonical build of the approved source when the worker returns a source rebuild failure.
Show the build job progress and start the audit only after the build succeeds.
Keep the source freshness and creator checks.
Use the private job detail endpoint to read the audit status when the active list omits the job.

See [Wikidata Manuscript Audit and Repair](../blocks/wikidata-studio/admin-gila-repairs.md).

### Rule W-356 — Keep the source statement for known stale catalogue edits

The production audit rebuild stopped when the six W-337 edits overwrote source catalogue codes.
Match the exact local item ID, position, and complete patch before the override can change a statement.
Withhold the matched edit even if the statement order changes again.
Keep the stored edit available for source review.
Report `STALE_CATALOGUE_EDIT` in Studio and in the manual review cases for audit point 6.
Keep `CATALOG_CODE_IS_QID` as a hard error for any invalid catalogue code that reaches validation.
Use `source-aware-works-v27` to invalidate old projections.

See the [six creation review cases](../blocks/wikidata-studio/creation-review-cases.md).

### Rule W-357 — Save reviewed claim hashes in remaining reference plans

Two production jobs stopped on the first item before they saved a plan.
The reviewed citation check returned the claim hashes under a key that the queue did not read.

Return the checked claim hashes in `source_sha256`, keyed by exact claim ID.
Save those hashes with the plan before a public edit.
Recheck the same evidence through the Publication workflow.
The original queue still uses MARC record hashes in that field.
Keep the exact revision, claim, creator, and prior outcome checks.

See [administrator reference repairs](../blocks/wikidata-studio/admin-reference-repairs.md).

### Rule W-358 — Check the audited source in the repair preparation worker

A large Studio source can exceed the web request limit before the audit page can queue a repair.
Require administrator access, a case from the latest audit, and creator proof before enqueue.
Give the prepare job the audited MARC fingerprint and Studio snapshot.
Check the MARC records, target mapping, and snapshot before the job creates the release.
Use the five-minute Studio freshness limit in the worker.
Keep the normal review, dry run, and creator checks before publication.

See [Wikidata Manuscript Audit and Repair](../blocks/wikidata-studio/admin-gila-repairs.md).

### Rule W-359 — Add the exact sourced Troki author link

The audit found that Q141175530 lacks P50. Its sourced P2093 has the complete author name.
The linked manuscript and the work refer to the known Ktiv catalogue records.
The canonical source has the same name and the proven author item.

Verify this exact evidence before preparing a release.
Bind the release to Q141175530 and its single sourced P50 Q168171.
Keep its original P2093, all other claims, and all metadata.
Refuse a conflicting author, identity, or source.
Recheck creator UID 6935067 and the target revision before each write.
Use the normal approval, dry run, and revision receipt.

See [Exact Troki authority](../blocks/wikidata-studio/gila-completion-packet.md).

### Rule W-360 — Fence Execution completion against active write leases

On 21 November 2026, a one-item Publication started multiple workers. An idle
worker paused the Execution while another worker held the write lease. The
gateway blocked the write before it reached Wikidata. Modal also reported
database pool timeouts.

Use the same Execution row lock for claim admission and the completion check.
Keep the Execution status while any action has a live lease.
Read the counters after the completion check acquires the lock.
Limit writers to the remaining actions and reserve a database connection for
progress and heartbeat updates. Read the persisted result after a parallel
pass. The existing creator, source, and Plan checks remain required.

The regression test pauses the active worker before authorization. It asserts
that an idle worker leaves the Execution active and that the gateway records
one write.

### Rule W-361 — Preserve lag delays during item preparation

On 21 November 2026, a repair paused after four lag rejections during the item read.
The client used the bulk limit of 5 in the read before the Studio edit.
It replaced the server response with a generic error and the worker marked the outcome as unknown.
The public item kept its original revision.

Use the Studio limit of 50 for the item read before the edit.
Preserve the confirmed rejection and its `Retry-After` value on the first response.
The worker saves the delay and repeats the normal checks before the next attempt.
The UI reports unresolved items when the upload pauses.

See [Repair retries](../blocks/wikidata-studio/repair-retries.md).

### Rule W-362 — Confirm a repair against the new revision

On 21 November 2026, a Wikidata edit added the sourced Troki author link.
The worker rejected the read-back because it expected the original revision.
The job tray also kept the repair jobs active after the server recorded their final states.

Apply the original revision check during reconciliation and before the edit.
Confirm the exact claims, source, and creator at the current public revision.
If a repair job leaves the active list, read the final state from its detail endpoint.

See [Manuscript repair workspace](../blocks/wikidata-studio/manuscript-repair-workspace.md).

### Rule W-363 — Retain resolved cases in the audit counts

The production audit removed the Troki case after the edit on 21 November 2026.
It left the verified count unchanged because it counted only missing author links.

Keep the exact author case in the total after the current source and live claim pass the checks.
Count the physical form and the documented scribe name when the source proves them.
Keep conflicting classifications and unknown person identities open for review.
Require source-bound claims, creator proof, and the audited revision for an automatic edit.

See [Gila completion packet](../blocks/wikidata-studio/gila-completion-packet.md).

## Rule W-364 — Require independent proof for automatic evidence repairs

The one-click job runs the Kimi evidence check for supported open cases.
The original MARC record supplies the role. An exact VIAF or NLI authority ID can confirm a person.
The preparation worker checks the current source, target, and revision. It constructs the statement from validated evidence.
The write path checks the first-revision creator and permits only the exact scoped update.
The final audit checks the sourced public statement and retains the case in the requirement total.
See [Kimi case review](../blocks/wikidata-studio/gila-case-review.md).

## Rule W-365 — Identify the public Wikidata candidate search client

Use the project User-Agent with its contact URL for public candidate searches.
The production API rejected the generic HTTP client with status 403.
The same search succeeded with the project header.
The candidate search is a required step before the Kimi evidence check.

## Rule W-366 — Keep exact source proof independent of Kimi

Retry incomplete responses and temporary service errors within a fixed limit.
A creator-verified repair can proceed when the current source and authority evidence prove one target.
Use one explicit production role and verify every jurisdiction named in MARC 751.
KIMA adds exact name candidates. Current Wikidata links must confirm the stated place.
A name without a source condition or conflicting candidates requires further evidence.

## Rule W-367 — Require current source evidence for work and scribe links

Add a missing work link only when one MARC occurrence matches one public work.
The public title must cite the same Ktiv record. Keep the original MARC title and folio qualifiers.
Skip an existing link for that work or source scope.
A GND scribe match requires both MARC life years and the exact person heading.
The job checks the first-revision creator of each manuscript it will edit.
The release validator permits the source-qualified work link on that manuscript at the audited revision.
The final audit checks source-qualified live links and the cited authority record.
See [case review](../blocks/wikidata-studio/gila-case-review.md).


## Rule W-368 — Pace the public reads in the manuscript evidence batch

Use one shared request schedule for evidence searches and exact Wikidata item reads.
Wait for the server's retry delay before the next public request in the batch.
Keep each read within its retry budget. Preserve the creator, revision, and source checks.
Production v840 lost 25 evidence checks after a burst of public read failures.
See [the evidence worker](../blocks/wikidata-studio/gila-case-review.md).


## Rule W-369 — Preserve existing claims in a scoped manuscript publication

A scoped Gila repair provides only the claims that the audit supports.
The write keeps other existing claims when the repair adds a new work or scribe link.
The write also keeps other claims when the scoped repair contains P31.
Production v840 and v841 removed existing P1574 and P11603 claims when the uploader applied its complete-source replacement rules.
The release uses the creator and revision guards before it writes.
See [the case review workflow](../blocks/wikidata-studio/gila-case-review.md).

## Rule W-370 — Verify each person role against the full MARC fields

Keep one audit check for each source occurrence and role. Keep one legacy
alignment warning when the full fields are unavailable. The prior audit
counted 287 flat alignment warnings twice. Bind evidence and Publication
preparation to the source copy from that repair cycle. Keep the first-creator
guard for every write. See [people coverage](../blocks/wikidata-studio/gila-people-coverage.md).

## Rule W-371 — Verify a published scribe through an independent authority

Honor the VIAF retry delay. If VIAF is unavailable, a linked Library of
Congress personal authority can verify a published scribe. Require the
exact VIAF citation, catalogue reference, MARC name, and both life dates.
This check grants no permission to write. Production v843 omitted a verified
scribe when VIAF returned HTTP 429. See [people coverage](../blocks/wikidata-studio/gila-people-coverage.md).

## Rule W-372 — Verify the exact role with the catalogue and the authority record

Use the exact MARC heading and both life dates to confirm a named role with
the linked Library of Congress personal authority. An author repair requires
a unique work and the correct catalogue reference. A copy role requires the
exact manuscript. Check the first creator and the current revision of the
target item before the write. Keep the existing claims. Verify the complete
item after the write. See [people coverage](../blocks/wikidata-studio/gila-people-coverage.md).

## Rule W-373 — Read exact MAZAL authority records when VIAF is unavailable

Use the imported MAZAL personal authority for the current J9U ID on the
Wikidata person. Require an exact preferred name and the stated life years.
A stated birth year can be one of the explicit alternatives in MAZAL.
An existing scribe claim needs an exact catalogue reference and a citation
to the same MAZAL record or VIAF record. Use MAZAL after a VIAF outage.
Keep a case open if the identity proof conflicts. The first-creator and
revision checks still apply to each live edit. See [people coverage](../blocks/wikidata-studio/gila-people-coverage.md).

## Rule W-374 — Bind the person to the exact MARC occurrence

Confirm the link between the exact control number and the current MAZAL ID
through NLI Alma SRU. The preferred name must identify one personal-name
occurrence. The selected occurrence must agree with the imported MARC fields
for the name and the role. Check the stated life dates when the source
provides them. A confirmed repair cites the exact authority query and the
catalogue record. Check the first creator and the current revision before
each write. See [people coverage](../blocks/wikidata-studio/gila-people-coverage.md).

## Rule W-375 — Continue the read-only audit when a claim ID belongs to another item

A merge can retain a claim ID from a different item. The read-only audit
counts the claim and its references. The historical proposal inventory
omits the unaddressable claim. The write planner still rejects a claim
ID outside its target. The v847 audit stopped on inherited claim IDs
in linked person items. See [historical repairs](../blocks/wikidata-studio/historical-repairs.md).

## Rule W-376 — Verify alternate MAZAL names and limit repairs to the proven role

Check the exact NLI catalogue association before you use a registered alternate
name from the imported MAZAL index. Use it when the record has no occurrence
with a preferred name. Require one exact occurrence in each MARC source.
An added author with no work title needs one exact work and one source author.
A second scribe needs a different explicit MARC occurrence for the existing
scribe claim. Keep the existing claims and reuse the exact catalogue citation.

## Rule W-377 — Keep the evidence for each verified scribe

Use a GND personal name or variant with the exact MARC name and both life
years. A MARC death year alone also needs the exact NLI catalogue association
and a matching year from the Library of Congress. Require the current person
item to agree with the death year. Keep the two citations on the scribe claim.

A reviewed case with different dates needs a published source for that exact
role. Bind the source to the control number, authority ID, and person item.
Check the full MARC heading and dates in both copies. Match one scribe
occurrence and keep the original date text. Check a cited secondary MARC
record when the proof uses it. Keep the creator and current revision checks.

## Rule W-378 — Bind a reviewed colophon to the exact scribe and manuscript

Use a reviewed colophon when a national person identifier is unavailable.
Require the exact MARC control number, scribe occurrence, and colophon
text. Require both cited catalogues on the verified person claim. Reject
active identifiers that those catalogues and the authority file disprove.
The manuscript claim must cite its own source and the confirmed identity.

A reviewed exemplar attribution requires the exact copy and provenance
notes. Verify the deprecated claim and the cited correction. Keep the
scribe of the physical copy. Count the correction as a verified case.

## Rule W-379 — Bind an external scribe item to its reviewed authority

For Immanuel ben Gad de Milhaud, require the live Wikidata person to cite
the Columbia record and link to the exact Digital Scriptorium name authority.
Match the reviewed MARC colophon or title-page note to the exact occurrence.
Link only the manuscript. For the Columbia volume 28 correction, keep the
verified Delfogit claim and cite the holding catalogue on the deprecated claim.

## Rule W-380 — Check the reviewed scribe identity and the source note

The audit checks the full set of MARC notes for the reviewed field. It also checks the exact contributor occurrence, scribe role, and person item. It requires the catalogue or authority citation on the manuscript statement.

Reject a reviewed link when a known incorrect authority ID has an active rank. Apply each correction only to the exact claim on an item that the project account created. Check the current revision before the edit.

## Rule W-381 — Preserve the signed name and folio scope

A MARC contributor heading can reverse the scribe's name and patronymic. A catalogue can attribute a folio to a scribe separately from the rest of the manuscript. Bind the reviewed correction to the exact MARC occurrence, note, and person.

Require `P1932` for the signed name or `P958` for the documented part. Require each reviewed citation and the source reference on the exact statement. The audit verifies the case after it checks these values.

## Rule W-382 — Check person names before public CREATE

After the fresh authority checks, search for each proposed label and alias in its language.
Search existing labels and aliases. A match requires identity review before CREATE.
If the query fails or returns an invalid result, block CREATE.
A name match alone cannot authorize an update or a new link.

## Rule W-383 — Check reviewed person catalogue entries before CREATE

A person with an exact reviewed scholarly entry can use its canonical URL in `P973`.
Require the approved Hebrew label, exact manuscript control numbers, human class, and scribe role.
Check the catalogue URL variants on existing items before CREATE.
Check labels and aliases before the write.
A name or entry match requires review. A failed query stops CREATE.

## Rule W-384 — Check aliases of a reviewed person entry in bounded batches

A reviewed person entry can use a stable query or a fragment that locates the exact passage.
The review records the exact URL, person name, and manuscript scope before CREATE.
The duplicate check reads all reviewed URL variants in batches of at most 64.
A candidate or an unavailable check stops CREATE.

## Rule W-385 — Retry interrupted GND reads

The v864 audit stopped after the GND service closed its connection.
Retry the same authority record twice after a transport error.
The reader waits one second and then two seconds.
The audit still requires the exact record and authority identifier.
The last transport error stops the audit.
## Rule W-386 — Compare current holding labels in Unicode NFC

The v867 repair sent a label that differed only in Unicode representation.
Wikidata returned the original revision. The verifier stopped the batch.
Convert the source label and the live label to NFC before comparison.
Send the same NFC source label for an eligible edit.
The audit can verify an equivalent live label with the same shelfmark proof.

## Rule W-387 — Verify reviewed VIAF links during an outage

The v890 audit reopened four live claims after it could no longer read their cited VIAF links.
Use an independent reviewed authority record when VIAF is unavailable.
Require the exact MARC role, source reference, and current Wikidata identifiers.
A fresh VIAF response with no matching proof keeps the case open.
See [Reviewed evidence when VIAF fails](../blocks/wikidata-studio/gila-authority-and-label-repair.md#reviewed-evidence-when-viaf-fails).

## Rule W-388 — Require exact author scope and reviewed public Studio CREATE

An individual contents entry can describe a different work from the main title.
Use the catalogue main author only for the matching main title.
Keep unauthored work candidates scoped to the source record until the evidence confirms a public identity.
Block public CREATE on the legacy upload path.
Publication checks creation safety at dry run and again before the public write.
See [Public CREATE guards](../blocks/wikidata-studio/creation-safety.md).

## Rule W-389 — Refresh the manuscript audit counts after verified edits

The audit page polls for the latest completed report and the date of the latest verified public write.
The page requests one fresh live audit if a verified write follows the previous audit start.
Keep the old counts and show their date until a fresh audit completes.
Count a receipt only when the new public read confirms the saved revision.
See [Manuscript repair workspace](../blocks/wikidata-studio/manuscript-repair-workspace.md).

## Rule W-390 — Combine duplicate drafts for one reviewed work occurrence

A Studio rebuild can produce a legacy work draft and a source-scoped draft for the same occurrence.
A reviewed source choice can combine that pair when both claims cite the selected record.
Require equal ranks and qualifiers. Preserve each complete reference block.
Use the reviewed public work for the single result. Other competing claims require review.
See [Exact scope for source choices](../blocks/wikidata-studio/source-choice-scope.md).

## Rule W-391 — Reproduce reviewed manuscript roles from exact MARC evidence

The former-owner audit found supported roles that the builder omitted. It also found
scribe names that the flat MARC import assigned to another person.

The legacy and canonical Studio builds use the same reviewed role records.
Each review identifies the MARC control number, the person field, and the
provenance or colophon field. The builder checks both field digests when the
original MARC fields exist. For an older import, the builder checks the digest
of the exact flat source that the review compared with the full MARC record.
A changed source requires a new review.

The builder adds the exact catalogue and authority references. It keeps the
stated name and records the folio in the reference when the review proves it.
A reviewed scribe can retain a named `somevalue` claim. The audit keeps that
identity open. A reviewed link to an existing person requires the same role,
person, and citations on the public claim before the audit verifies it.

The builder requires a matching letter occurrence before it can interpret
`ממנו` as a sender role. The evidence list retains ambiguous source roles.

## Rule W-392 — Preserve reviewed former-owner evidence and reject a known wrong identity

The public statement for Isaac Lampronti cites folio 1r of British Library Or. 10616.
The audit previously left the case open because the NLI record lacked an exact authority link for the role.
The reviewed role binds the ownership note to the person field.
The audit checks the active NLI authority ID and the folio in the same reference block as the reviewed sources.

The NLI record for Ms. 4002 named Saadia Gaon as a former owner.
He died in 942. The manuscript dates to 1689.
The reviewed exclusion binds the former-owner field to the date note.
Both build paths suppress the active link for that role.
The audit and automatic repairs reject the same person for the same MARC occurrence.
The audit keeps the case open until evidence identifies the later owner.

## Rule W-393 — Require exact proof for projected person identifiers and roles

The first public revision of Q141175664 attached authority IDs for Joseph Alter Hager to Chaim ben Yechia Altiri.
The MARC record named Altiri in an ownership note. The note gave no authority ID.
The project removed the false NLI and VIAF claims from Q141175664.

A Studio build compares the exact MARC person field with the MAZAL authority record.
A direct MARC authority ID or exact life dates can prove identity when the headings agree.
A former-owner link also needs the exact owner role and a public provenance note.
Reject an authority match if the copy dates after the person's death.

The build can reuse verified role evidence from an audit of the same source snapshot.
Check the control number, original field, role, person target, and work scope.
Preserve exact reviewed role choices. Drop projected person identifiers and role links that lack proof.
Apply the gate before identity merges and again after overrides.
Recreate the prior pooled projection only for validation of a saved person choice.
Check its original records and identifier before the choice replaces the projection.
The new automatic projection uses its own proofs before identity merges.
Keep the authority ID that the reviewed choice proves.
Keep a source-attested author name as text when the item link lacks proof.
The exact Troki author link requires MARC 100, the full heading, and the author role.
Check the exact life dates against the MAZAL record.
Bind the proof to the reviewed work and author targets.

## Rule W-394 — Verify former owners in MARC 710

The person audit skipped MARC 710. The proof check then removed sourced Elkan Nathan Adler links from the build.

Read a personal MARC 710 heading with the exact former-owner role.
Require the named owner's public MARC 561 note or a matching MARC 942 shelfmark for the copy.
Check the same name in the independent MAZAL person record.
Accept the identity with an exact MARC authority ID, exact life dates, or the reviewed Adler identity.
Reject conflicting IDs, dates, and shelfmarks.
Carry a proved link to an existing person from the full MARC record when the older build input omits it.
Add the single proved owner shelfmark to the draft when the draft omits it.
Apply curator overrides after this step.

The build and audit use the same proof rule. The audit also checks the live human item and the reference for the exact manuscript.
Count unresolved personal entries as open cases. Keep institutions and current owners in the holdings checks.

See [People, roles, and authority links](../blocks/wikidata-studio/gila-people-coverage.md).

## Rule W-395 — Bind reviewed MARC 710 owners to one copy

Ktiv uses MARC 710 subfield `$c` for the country in its personal former-owner headings.
Rule W-394 rejected these headings because it treated the subfield as a possible personal title.

Record the digest of the exact MARC 710 field and the digest of each source field that confirms the former owner.
A reviewed location requires both the exact heading and the city in `$x`.
Require an existing Wikidata person and the reviewed personal MAZAL authority or an independently documented identity.
Read the official NLI authority record if the local MAZAL index omits a reviewed person.
Use a reviewed former shelfmark only when the matched MARC 942 field contains it.
A documented sale can prove former ownership without a former shelfmark.
The builder adds the exact MARC name as P1932. This lets the role pass the draft person check when the person already exists on Wikidata.
The live audit also checks the person item and the reference for the exact copy.
A documentary review pins the source URL, names, copies, and exact Wikidata targets.
For a joint heading, the audit requires one cited former-owner claim for each reviewed person.
The final check drops active former-owner claims without a person target.
For a verified MARC 710 target, it takes the qualifiers and citations from the exact proof after overrides.

See [People, roles, and authority links](../blocks/wikidata-studio/gila-people-coverage.md).

## Rule W-396 — Restore reviewed MARC 700 former-owner claims from the exact proof

Confirm the same person in the NLI authority, the MARC 700 heading, and the note for the copy.
Record the digest of both MARC fields and cite the public sources.
For a flat import, record its digest only after the audit ties the import to the full MARC record.
The final builder check uses the approved name, role, and references after it applies overrides.
The live audit requires one claim with the reviewed human target and the exact qualifiers and citations.
It checks the identifier, project identity link, or Hebrew sitelink in the review.

See [People, roles, and authority links](../blocks/wikidata-studio/gila-people-coverage.md).

## Rule W-397 — Reject a disproved authority match after source choices

A saved source choice can restore a MAZAL ID after a public repair removes it.
Record the specific rejected ID for the project person on Wikidata and in HMO.
At the proof check, remove that ID and the old approval evidence for the same pair.
Keep valid identifiers for other people. A reviewed claim can still use the project person if the copy proves the role.

See [People, roles, and authority links](../blocks/wikidata-studio/gila-people-coverage.md).

## Rule W-398 — Check the exact BnF identifier for a reviewed person

Use a BnF authority if the MARC record and the public copy evidence identify the same person.
Record the authority property with the review. The audit checks the exact active identifier on the human item.
The public creation check searches for the BnF ID and stops if other identifiers identify a different item.
A reviewed owner can also use an approved catalogue entry as the identifier for the person.
The creation check requires the exact catalogue URL, name, and manuscript scope.
The builder keeps the role only for the exact MARC fields in the review.

See [People, roles, and authority links](../blocks/wikidata-studio/gila-people-coverage.md).

## Rule W-399 — A correct value does not cancel a contradiction

The canonical build could retain both the MARC 942 shelfmark and an old microfilm number as P217.
Remove a conflicting canonical P217 before reconciliation when the current MARC 942 resolves the shelfmark.
Require one active current shelfmark and the matching English label in the final canonical item.
Keep the catalogue identifier suffix when the build uses it to distinguish records.
Rebuild the canonical source with the current fingerprint.
An audit fact with a known contradiction cannot count as verified or prepare an append-only correction.
An explicitly reviewed claim replacement still requires the exact revision, claim digest, and creator proof.
An audit case with a public proof revision cannot pass against a different revision.
Verify whole fields only for exact unambiguous 001 data or a complete single-subfield 957 inscription.

## Rule W-400 — Keep attested MARC person roles without a guessed identity

The manual review inventory had 449 missing former-owner roles.
The original 700 fields use the NLI `PreferredLanguageHeading` marker in subfield 8 and the heading language in subfield 9.
Accept this exact local pair. Other subfield 8 values can link a component and do not establish whole-manuscript scope.
Use a supported structured relator code when the same field has no role term. Never default an unknown declared role to author.
For an unambiguous former owner, retain `P3342` with the former-owner qualifier, exact credited name, and source reference.
Use a named unknown value if no person target has proof. Do not create a person item for that claim.
The final role guard checks the exact original 700 name, qualifiers, and catalogue reference again.
Distinguish the attested annotation role `מעיר` from commentary. Keep `פרשן` out of P11105.
Use `source-aware-works-v44` and `hmo-wikidata-v48` to invalidate prior builds.

## Rule W-402 — Never add a claim again after another editor removes it, and never make a VIAF value from a J9U ID

On 2026-11-10, other editors removed wrong NLI J9U IDs (P8189) from 13 person items that the project created.
On 2026-11-11, the pipeline added the same IDs again, because an update on a project-created item adds each built claim that is not live.
The HMO items for the same people held the wrong J9U ID in the VIAF ID property and a VIAF URL made from it.

- The uploader reads the edit history of each existing item before it builds the update (`converter/wikidata/removal_ledger.py`).
  The history is the ledger. An autocomment `wbremoveclaims-remove:1` from another editor blocks the exact property and value.
  A changed claim (`wbsetclaimvalue`, `wbsetclaim-update`) or several removed claims block the whole property.
- The uploader skips a blocked claim that is not live, logs it, and records it in `removal_ledger_skips`.
  A claim that is still live stays unchanged.
- The uploader stops the item with `REMOVAL_LEDGER` when it cannot read the creator or the complete history (10 pages of 500 revisions).
- An NLI J9U ID (`987` and 12 to 17 more digits, `is_nli_j9u_id`) is never a VIAF ID.
  `graph_builder._extract_authority_identifiers`, `authority._viaf_id_from_uri`, and `authority_hardening._viaf_id_from` refuse it.
- The 13 disproved J9U pairs are in `_REJECTED_MAZAL_MATCHES` (Rule W-397). The proof check removes them from the Wikidata item and from the HMO item.
- The HMO merge keeps claims that are absent from the new payload. A rebuild alone does not remove the old P272 and P290 values from the 13 HMO items.
  Remove them with a reviewed repair on the HMO Wikibase: `backend/scripts/repair_hmo_j9u_viaf_claims.py`.
  The read-only mode writes a plan with the exact claim IDs and base revisions. The write mode runs on Heroku,
  removes only the planned claim IDs, and stops an item that changed after the plan.

The ledger reads edit summaries only. An edit through `wbeditentity` without claim details does not enter the ledger.
- Each skip is in the upload receipt: `UploadResult.ledger_skips` and `UploadOutcome.ledger_skips` in the job result and the progress rows. A skipped connection in the second pass has the status `ledger_skipped`. The Studio upload table lists each skipped claim, and the count strip shows the total.

## Rule W-403 — A person that the community deleted stays blocked until a reviewed version passes

On 2026-12-02, Epìdosis deleted 13 project person items after Geagea showed that their J9U IDs belonged to other people.
A missing ledger QID blocks a live upload only until a new reconcile, and the test path creates a new item for a missing QID (W-181).
So a new build could create the same people again automatically.

- `converter/wikidata/community_deleted.py` lists each deleted QID with the HMO item of the same person.
- The uploader refuses each live write whose target QID or P2888 HMO link is in the list, before any network call (`COMMUNITY_DELETED`).
- `creation_errors` refuses the same items, so the Publication plan check and its final CREATE also stop them.
- The test wiki is not blocked, so the pipeline can still prepare and check a reviewed version there.
- The pipeline stays automatic. A person leaves the list only through a reviewed code change, after the community checks the reviewed version on the talk page.
- No reviewed role in `wikidata_reviewed_role_sources.json` may point to a deleted person. Use the W-400 named unknown value (`somevalue` with the exact name in P1932) instead. A test enforces this.

## Rule W-404 — An NLI catalogue record number is never an authority ID

On 2026-12-02, Geagea showed that `99…` numbers are NLI catalogue records (P3959), not NLI authority IDs (P8189).
The graph builder also read every bare number of five or more digits as a VIAF ID and a VIAF URL, so a catalogue record number could become a fake VIAF ID.

- `converter/authority/evidence.py` has one classifier, `identify_nli_identifier(value)`. It returns `authority_j9u` (987…), `catalogue_record` (99…5171) or `unknown`.
- `authority_value_fits(pid, value)` is the one check for the authority properties. P8189 takes only a J9U ID. P214, P244, P227, P213 and P268 never take an NLI number.
- The graph builder (`_extract_authority_identifiers`), `authority.py`, `authority_hardening.py` and `normalize_viaf_id` never make a VIAF ID or a VIAF URL from an NLI number.
- The person builder adds P8189 only for a J9U ID. The W-393 proof gate (`strip_unproved_person_ids`) drops an NLI number in the wrong property, even when a proof lists it.
- The validator reports `P8189_BAD_PREFIX` and `NLI_NUMBER_IN_AUTHORITY`.
- A J9U ID still needs the W-393 exact proof, and the W-397 rejected pairs stay rejected. Tests: `tests/unit/test_nli_identifier_classifier.py`.

## Rule W-405 — A new person needs notability evidence before CREATE

On 2026-12-02, Geagea wrote that a person who is only mentioned in manuscript records gives an item with only a name and P31, which does not meet Wikidata notability.
`app/pipeline/wikidata_person_notability.py` gives each person CREATE one result:

- `CREATE` — (a) a proved NLI J9U ID; (b) a proved ID in another authority database, or a W-383/W-395 reviewed person entry in another database; or (c) a reviewed independent published source (a biography or a scholarly work) in `wikidata_reviewed_person_sources.json`, bound to the exact name and NLI record.
- `HOLD_FOR_REVIEW` — "manuscript mention only". The person stays blocked. The manuscript keeps the name as a W-400 named unknown value.
- `HOLD_FOR_REVIEW` — "candidate": two or more distinct NLI records, dates, a place or a role, and a link from a manuscript on Wikidata. Catalogue records alone never create a person (curator decision, 2026-12-02); the candidate needs a reviewed scholarly entry. The gate then agrees with the `NO_IDENTIFIER` check (W-383).
- `SKIP` — no name, or no authority and no source record.

A catalogue entry is a mention, not an independent source.
`creation_errors` and the test-wiki upload both apply the gate, and the upload receipt shows the result, the evidence and what is missing.
Without corpus context (a single-item or Publication check), the gate cannot show the candidate evidence, and it still holds the person.
The W-403 deletion block still applies to a person that passes.
`scripts/person_notability_dry_run.py` runs all the checks on an evidence file without writes. The 13 deleted people: `docs/audits/geagea-13-dry-run-2026-12-02/`.
