# Wikidata Studio — How it works: build and cache

> Up: [Wikidata Studio](README.md)

*Continued in [guards-and-upload.md](guards-and-upload.md) (reconcile, upload
job, moratorium, QS download, AI review + autofix).*

### Build pipeline + fingerprint cache

Research summaries use `studio_items_for_project` to read existing snapshots
and attach live Wikidata QIDs from the ledger.
`studio_fingerprints_for_project` reads scalar metadata for both sources and
approval modes. See [research refresh rules](../research/refresh-and-audit.md).

`GET /runs/{id}/wikidata-studio` (`wikidata_studio.py:643`) loads records,
matches, entity approvals, and overrides, plus `hmo_instance_qids_for_run`
(control_number → live HMO Wikibase QID, so P2888/P973 point at the uploaded
item instead of the static slug), then computes
`compute_build_fingerprint(...)` — a SHA-256 over every build input
(`wikidata_studio.py:84`). Cache logic:

- **Fingerprint match** → serve `WikidataStudioCache.result_items` instantly.
- **Fingerprint differs** → serve the stale cache with `cache_stale=true`; the
  curator must click Rebuild (no passive background job on page load). *(Note:
  this supersedes CLAUDE.md Rule W-26's "invalidated automatically" wording —
  the cache is *detected* stale automatically, but rebuild is curator-driven.)*
- **No cache row** → enqueue a `wikidata_studio_build` run-job and 409 with
  `{code: "studio_build_in_progress", job_id}`; the frontend attaches to the job
  (`useRunJobAttachment`) and renders live step progress via `JobProgressInline` —
  the 409 detail is never shown as an error while the build runs (HMO-parity,
  frontend R15/W-106).

The build schema is part of the fingerprint. The current schema is
`source-aware-works-v44`. It retains Rule W-294's MARC 942 shelfmark labels,
manuscript codex P31, homonymous work separation, Ktiv P361, and
500/740/581/957/title-page projection. The cache check also treats a cached
person carrying an ERROR-level `NO_IDENTIFIER` issue as
stale (`wikidata_studio.py:50`). The current builder either emits an external
identifier or omits the person, so this shape can only come from an older
cache. GET marks that cache `cache_stale=true`; the curator must force-rebuild
before reviewing or uploading it.

Schema v13 added source-scoped authors, named unknown scribes, qualified claim
identity, and physical-form evidence (W-296). Its canonical salt was
`hmo-wikidata-v16`. See [Gila audit completion](gila-audit-completion.md).

Schema v14 (Rule W-300) strips colophon field labels (957/590/500) at ingest
and limits the record-author fallback to the main 245 work or the record's
sole content work. Schema v15 retains distinct source folios at ingest (W-302).
The current canonical salt is `hmo-wikidata-v48`. Salt v48 writes only
public domain (`Q19652`) for P6216 and drops the Mishnah tractate Gittin
(`Q176506`) from P136, because the tractate is not a genre. W-305 preserves repeated
title/author/folio occurrences and rejects ambiguous work aliases.
W-304 covers explicit source blocks and fresh
reference namespace markers. Old flat multi-snak reference data is stale and
must be rebuilt from source; see [reference blocks](reference-blocks.md).

### Sharded build on Modal (batch-build parity with rdf_build)

`wikidata_studio_build` is Modal-eligible (`modal_job_client.MODAL_JOB_KINDS`).
Heroku claims the row; the claimed container orchestrates (Rule W-237):

- `wikidata_studio_batches.py` streams control numbers + fingerprint inputs
  page by page (server-side cursors) — `compute_build_fingerprint_streamed`
  is byte-identical to the sequential fingerprint, so the cache contract
  holds; a fresh cache row finalises the job with no fan-out.
- CN slices default to 2,000 records and can be changed with
  `MHM_WIKIDATA_BUILD_SHARD_SIZE`. They fan out via `run_wikidata_studio_build_shard.starmap`
  (`modal/modal_jobs.py`). Each shard loads its slice with one `IN` query
  per table, prewarms transliterations, and returns lossless native item
  payloads (`native_item_payload` — plain dataclasses, JSON-safe).
- The orchestrator merges shards (`merge_shard_items`): persons/works match
  by the builder's own `local_id` key; compatible evidence and reference blocks
  merge, while identity conflicts fail closed. Manuscripts never dedupe. Then the corpus-wide
  finish pipeline (`finish_native_items`: local refs, hygiene, validate, QS),
  the export quality gate, the same cache-row upsert, and the item-rows
  write run once over the merged corpus.
- Modal outage / dispatch failure degrades to the unchanged sequential local
  job (Rule W-15). `canonical`-source builds always run the sequential local
  job: the canonical assembler consumes the legacy native items as input, so
  the sharded path implements `legacy` semantics only (dispatch gate in
  `run_job_service._execute_job`).
- The canonical job commits the read transaction before it loads entities
  (Rule W-261). A dropped connection retries from the last finished batch,
  at most 3 times. The resume object keeps the entities, the transliteration
  cache, and a finished item build. A new process still reads the entities
  again from `hmo_canonical_entities`, because that list is not written to
  Postgres until the cache upsert.
- The Modal function and the web wait budget are both 24 hours. Long CPU
  phases run in a worker thread so the heartbeat keeps flowing. Entity-load
  statements do not use the 5-minute client cap.
- Two catalog records that really share one MARC shelfmark get the catalog
  id on the designation label. A shelfmark that does not match the source
  record stays unchanged, and the quality gate still blocks it (Rule W-137).
- A holder name is resolved, explicitly abstained, or the build fails
  (Rule W-161). A `Family, Given` name abstains as a private collector.
- After the entity load, the job starts "fingerprinting canonical entities"
  and counts those entities. The load counter stays at its last value only
  until that step starts (Rule W-259).
- Assembly reports one rising item count. The count covers preparing
  entities, native items, merging records, claims, local references,
  validation, and serialising. The count never moves backwards
  (Rule W-259 / R132). The page and the
  job tray show that pass name and the item count on the running step.
  The step sends `0/N items` as soon as assembly starts, before the first
  batch finishes. When that count finishes, the step names the next activity
  and starts its count at 0: writing QuickStatements, each export-quality
  check, adopting known duplicates, and saving items.
  Each activity shows a countdown. The countdown can run over. The whole
  build counts down from the measured 1 h 26 min, scaled by the entity total.
  Every step also shows a short description of its work. Record load,
  transliteration, and provenance mining each show their own count.

### Per-item rows read model (cursor pagination + streaming export)

`wikidata_studio_item_rows` (migration `0047`) stores one row per built
entity per `(run_id, approved_only, source)`, written at build time (both
sequential and sharded) and lazily backfilled from the cache blob
(`ensure_rows_backfilled`). The cache blob stays a staleness cache and an
upload source, never a table read path — the same fix as
`hmo_studio_item_rows` (2026-09-19 H12).

- `GET /wikidata-studio/items/page` — SQL keyset pagination on
  `(sort_value, local_id)` with opaque cursors; per-page merge with
  overrides/verdicts/upload writes reproduces the legacy item shape for
  `limit` rows only. `fetchAllStudioItems` walks `next_cursor` (never
  offsets).
- `GET /wikidata-studio/items/export` — streamed SQL-side (Rule W-247
  pattern): rows stream off the table in build order, each partition merges
  + enriches (duplicate probe, verify evidence with partition-scoped MARC),
  and `json_array_stream` / incremental CSV emit O(1 item) memory. No
  request-scoped session is held for the stream; auth + 409 pre-check run
  in their own session window first.

The canonical source is fail-closed about WHY it is empty: `_canonical_missing_detail`
(wikidata_studio.py) diagnoses built-but-not-uploaded (HMO items exist, zero live
QIDs), no HMO item build, or a stale/partial read-back, and the Studio error panel
matches those stable markers to offer the right CTA (Upload HMO items now /
Open HMO Studio). For the stale/partial case the detail names the last succeeded
upload's failed/unresolved counts — the canonical gate persists only after a fully
clean two-pass upload (`hmo_item_upload.py`), so a bare "re-upload" advice would
be unreachable while failures remain; with a dirty last upload the detail says
"fix those in HMO Studio (Retry failed / resolve links), then re-upload".

Canonical enrichment applies a second notability boundary after matching
the HMO projection with fresh MARC/authority items. Trusted VIAF/NLI/QID on
authority evidence are stamped first (HMO `kind`+`identifier` and legacy
`viaf_uri`/`mazal_id`/`wikidata_qid` — Rule W-188). Then
`merge_legacy_into_canonical` omits persons unless the item has an existing
QID or a publishable P214/P8189/P244/P227/P213/P268 statement (Rule W-154).
The canonical assembler repeats recover-then-omit after curator overrides
and reconciliation, immediately before validation and cache persistence.

The cache is source-scoped (`legacy` or `canonical`). Every cache lookup and upsert includes the source, and the source is included in the `wikidata_studio_build` job parameters, so a forced canonical rebuild cannot silently return or overwrite the legacy row; old cache rows with a null source are treated as legacy for compatibility.

The merged read model keeps ledger QIDs in the display row, but it does not add
those QIDs to the stable verdict projection. Only local IDs returned by the
cached duplicate probe adoption enter that projection. This keeps a QID created
by an earlier upload from invalidating a valid stored AI verdict (Rule W-205).

`execute_studio_build` (`wikidata_studio.py:448`, also called by the job)
snapshots the MARC dictionaries before later database work. It prewarms Hebrew
transliterations with one short-lived bulk cache session for reads and another
for writes. The concurrent external calls do not share the build session or
hold a cache transaction. The build then runs `build_items_for_run` in a
threadpool, applies curator overrides *before*
validation (`_build_sync`, `pipeline/wikidata_studio.py:223`), validates every
item, exports QuickStatements, stamps `local_id` + `approved` per item, and
upserts the cache row. `?force_rebuild=true` bypasses the fingerprint check
but still writes the cache. Server-side slicing (entity_type filter, search,
sort, pagination, max 500/page) is applied on the cached items. The modern
**Items panel** (`WikidataItemsPanel`) loads the full corpus for client-side
table filters by calling `fetchAllStudioItems` — repeated `GET`s at
`page_size=500` until `total` is satisfied (never exceed the API cap in one
request).

Before grouping build inputs, `build_items_for_run` runs every MARC record, approved authority match, and approved NER entity key through `canonical_control_number`. This makes harmless storage formatting such as surrounding quotes or whitespace equivalent to the record’s clean 001. The normalisation is a build-boundary requirement: grouping any one source by its raw control number can silently remove its authority/person or NER/work projection.

**Cancel (Rule W-236):** `execute_studio_build` takes `should_cancel` — an awaitable that raises `JobCancelledError`. It is polled at every phase boundary and, through a `threading.Event` bridge (a 1 s watcher task maps the async check onto a sync flag), inside `build_items_for_run`'s per-record loop. A cancel aborts the build at the next record or phase, skips the cache upsert, and the job finalizes `cancelled`; a cancel that lands during `_mine_provenance_prose` is re-checked before the `succeeded` finish, so mining can never override Cancel.

Canonical source mode reads durable `hmo_canonical_entities` rows first; the per-run HMO cache is only a migration fallback. This keeps Wikidata Studio projections independent of cache retention. Claim predicates and item values are translated to public Wikidata P/Q only through `hmo_wikidata_pq_mapper` (ontology local-name / ledger URI → allowlist; bare project Cloud QIDs never become Wikidata values — Rule W-100).

**Canonical enrichment (Rule W-125):** before validation, `execute_studio_build`
also runs the legacy MARC/authority builder (`build_items_for_run`,
`return_native=True`) and merges those claims onto HMO-rooted items via
`wikidata_canonical_enrichment.merge_legacy_into_canonical`. Canonical
`local_id`, P2888/P973 bridges, and `existing_qid` win; research claims
(P571/P1071/P407/P1574/P217/P195/…, person dates/VIAF/Mazal, work P50)
are unioned. The build fingerprint includes the MARC/authority enrichment
fingerprint so either input invalidates the cache. The current canonical salt
is `hmo-wikidata-v48`.
Summary flag: `legacy_enriched`; `projection_source` becomes
`hmo_wikibase+marc` when enrichment applied.

When a matched legacy item uses a different local ID, the merge records the
legacy-to-canonical alias and rewrites every `__LOCAL:` value in statements,
qualifiers, and reference metadata before final resolution (Rule W-203).
This preserves links such as a work `P50` claim when the person item changes
from a legacy Mazal ID to the canonical HMO ID.

The finalizer also normalizes work author claims (Rule W-204). A safe `P50`
target wins over a duplicate `P2093` fallback, and the retained claim receives
the removed claim's references and qualifiers. An unresolved `P50` yields to
`P2093` so the work keeps its source-backed author signal.

The projection applies one final role-specific author check (Rule W-206).
Primary MARC authors outrank `(מיוחס לו)` attributions. A contained work uses
its own catalogue attribution, not the manuscript compiler. Person QIDs require
a heading match, and manuscript languages never become person P1412 claims.
Canonical context also receives approved contents-NER rows before work-author
sanitation. Structured `WORK_AUTHOR`, content-author, MARC-author, and approved
authority evidence may create `P50` or `P2093`. A title fragment after the
Hebrew ל-preposition never creates `P2093`. A work with a matched MARC record
and no author evidence drops inherited `P2093` claims (Rule W-209).

Final canonicalization is source-scoped and runs after overrides and person
publishability filtering (Rule W-155). Hard-rejected authority matches cannot
reintroduce biographical dates or a public person item; broad `P921` values
and `P195` values without a verified current-holder match are removed. Only
after that pass does the builder resolve `__LOCAL:` targets, so no surviving
statement points at a person or work that the public item set omitted. Then
`sanitize_studio_items_for_live` clears false live `existing_qid` stamps
(W-190 persons; liturgy/concept work QIDs) and rewrites in-corpus `__LOCAL:`
to any remaining identity-safe live Q (Rule W-194). Judge/audit apply the
same sanitizer with live `wbgetentities` labels because a stale cache can
still hold pre-gate QIDs. Accepted
work evidence carries its source MARC control number for AI verification.

**Canonical rollup (Rule W-117):** only `manuscript` / `person` / `work` become
Studio items. HMO classes with `summarized_in_wikidata` strategy contribute
allowlisted claims onto the parent item when they share a control number
(`hmo_canonical_wikidata._rollup_sources_for`). Build summary reports
`rolled_up_entities` and `summarized_hmo_nodes`.

The HMO-to-Wikidata boundary is deliberately narrow. `hmo_instance_qids_for_run`
reads the run upload ledger, and `hmo_wikidata_projection` accepts a link only
when the ontology URI exactly matches the canonical `MS_<control-number>` URI
and the local QID is syntactically valid. Control numbers are canonicalised at
this lookup boundary, including MARC values stored with surrounding quotes.
Conflicting QIDs for one manuscript are omitted. The builder emits the real
HMO Wikibase `/wiki/Item:Q<n>` URL; it never treats a local QID as a global
Wikidata QID and falls back to the stable slug when no safe HMO mapping exists.

### Item overrides, approval, statement exclude

`WikidataItemOverride` stores a sparse curator diff per `(run_id, local_id)`:
`labels` / `descriptions` / `aliases` (null clears a key), `add_statements`,
`remove_statements` (indices into builder output), `statement_edits`
(`{"<idx>": partial}`), item-level `approved` (`None` = unreviewed), and
optional `accept_foreign_modify` + `accepted_foreign_qid` (Rule W-99 —
explicit per-QID permission to UPDATE a community Wikidata item).
`PATCH /items/{local_id}` merges partially and emits a versioning event
(`wikidata_override` entity type, Rule W-21). Overrides are re-applied at every
rebuild by `_apply_override` (`pipeline/wikidata_studio.py`) — edits first,
then removals, then appended statements. The inline ✗ Exclude button in the UI
just PATCHes `remove_statements` (Rule W-27). The drawer foreign-accept
checkbox PATCHes the accept pair. `local_id_for_item` gives the
stable handle: `item.local_id`/`id`, else `entity_type::<first external id or label>`.

AI judge failures use `overall="abstain"`,
`verification_status="provider_error"`, `judge_failure=true`, and
`verification_error`. The read model converts legacy `unknown` and
`verification_failed` rows before stale-verdict checks. A force rebuild changes the whole-run build
cache only; it does not invalidate unchanged per-item verdicts. A changed
per-item stable fingerprint removes the old verdict. Judge failures never enter
the shared `ai_verdict` inference cache, so a later verify run can retry them.

### Validator moat layer

`item_validator.validate_item` maps each check to a named 2026-04 community
complaint. ERROR codes include: `EMPTY_LABEL`, `ANONYMOUS_PERSON`,
`KOVETZ_PLACEHOLDER`, `TRAILING_PUNCTUATION`, `INVERTED_NAME_LABEL`,
`INSTITUTION_AS_PERSON`, `P3959_ON_HUMAN`, `P8189_BAD_PREFIX`,
`P1559_LATIN_AS_HE`, `MULTIPLE_P1559_SAME_LANG`, `NO_IDENTIFIER`,
`HE_LABEL_IS_LATIN`, `EN_LABEL_IS_HEBREW`, `AMBIGUOUS_SINGLE_NAME`,
`P50_ON_MANUSCRIPT`, `P7416_AS_QUANTITY`, `BAD_VALUE_QID`, `P31_WRONG_QID`,
`P31_MANUSCRIPT_AS_HUMAN`, `P3959_ON_NON_MANUSCRIPT`; warnings include
`VIAF_ON_NON_PERSON` and `MISSING_P3959`. Known-bad QID tables
(`_KNOWN_BAD_P31_QIDS`: Q179808 Palme d'Or; `_KNOWN_BAD_VALUE_QIDS`:
Q21857942) pin past copy-paste catastrophes so they can never sneak back. The
validator runs in **two places**: build time (`validation_issues` per item →
UI badges) and as a **hard gate inside the upload path**.


### Verification evidence contract

The builder keeps catalog identifiers in P3959/source metadata rather than public labels, and each person item records compact `authority_evidence` (VIAF/NLI identity, preferred names, and dates). Verification and `fetch_merged_wikidata_items` both run `attach_local_reference_targets` on the complete item set before fingerprinting or stale sanitisation, so internal `__LOCAL:<id>` evidence cannot make persisted verdicts disappear. Work items and source manuscripts carry `work_candidate_evidence`; a new work without accepted evidence fails validation. Before the eval-agent fixture write, `wikidata_verify_evidence.enrich_items_with_verify_evidence` attaches a multi-channel `verify_evidence` pack (MARC + VIAF + Mazal + existing Wikidata + HMO Wikibase) and `attach_wikidata_marc_context` ensures the same slice used by cache keys (Rule W-124). Verify fetch canonicalises quoted control numbers so Studio `record_ids` still join run MARC. The evaluator prompt surfaces each pack plus the WikiProject Manuscripts skill block. `w124_v1` / `records_marc_v8` keys include the evidence pack, work evidence, prompt-visible statement labels, qualifiers, references, authority, local targets, and the MARC slice. Static genre/subject QIDs require verified `QID_LABELS`; uncertain mappings and broad `Jews` P921 claims fail closed.

### Semantic projection safety

Work projection uses `work_candidates.assess_work_candidate`: clean Hebrew
MARC 505 titles are structural contents evidence; MARC 500 titles require the
semantically anchored named-work parser; rejected NER stays rejected; Latin-only
505 headings require authority/QID evidence. Accepted and rejected decisions
retain source field/text, folio, sequence, and reason. Two shape guards close
the degenerate 500 classes (Rule W-264): a title with fewer than 3 letters plus
a digit is `folio_range_title`, and a 500 candidate with at least 2 standalone
`בן`/`בר`/`ב"ר` connectors and no work-noun head is `person_name_not_work` —
the genealogy guard never touches curator-approved, known-QID, or 505/245
paths. Embedded authors are
removed from public labels and used only for exact author linking; works do not
inherit manuscript P407. Hebrew work labels receive English only from trusted
catalog romanization. Other R21 authority/person/manuscript semantic gates remain
fail-closed.

### Modular builder boundary

`item_builder.py` preserves the public `WikidataItemBuilder` API and owns only shared state, orchestration, reconciliation, and compatibility exports. Projection behavior is split by entity concern: manuscript core, manuscript metadata, contents/subjects, person linking, person construction, and work construction. The extracted mixins emit `WikidataItem`/`WikidataStatement` models. Rule W-304 adds `reference_blocks` to the serialization and write contract.
### Export contracts and work identity

The legacy section export (`/wikidata-studio/export`) serves the canonical
build's cache: it computes the same streamed fingerprint as the sharded Studio
build (`hmo_instance_qids` included) and, on a cold miss, rebuilds with the
canonical input shapes — `match_to_build_payload` (with `entity_kind`/`field`)
and `_group_entity_rows` (with NER offsets) — so the export is Studio-table
parity, persons and HMO `P2888`/`P973` links included (Rule W-266). The export
stamps each row with item-level `approved`, `ai_verdict`, and
`ai_verdict_at` from `WikidataItemOverride`; its root `approved_only` remains
the authority/NER input filter and `approval_scope` states that explicitly. CSV
rows retain records, statements, validation issues, authority evidence, work
candidate evidence, and complete verdict JSON. Work projection resolves only exact
verified aliases, approved content-level work QIDs, exact authority author QIDs,
or safe P2093/local-person fallbacks; it never fuzzy-matches a title. Contents-NER
`author`/`work_author` metadata is consumed before title splitting so source-backed
authors cannot disappear between enrichment and item construction.


When `HMO_CANONICAL_FIRST=true`, the Wikidata Studio build route defaults legacy requests to the durable canonical HMO projection. The flag is the rollout boundary; explicit legacy mode remains available while it is disabled.
AI verification loads and the read path retains the same curator
override-merged item state used by the
review view before computing verdict fingerprints (R65). This keeps labels,
descriptions, aliases, and statement edits from making a freshly judged item
appear stale on the next table read.
Derived ledger QIDs and local-reference display labels are excluded from this
stable validation boundary (R66).
The read path calls the same `slim_item_for_verdict_persist` projection used
by write-through persistence before comparing stable keys (R67).
Stable keys also omit display-only labels generated for `__LOCAL:` targets, so
subset verification and full-table reads share the same durable item state
(R68).
Before stale sanitisation the merge path also replays cached QID adoption and
live value-label glosses so the table hashes the same item state verify wrote
(R72 / Rule W-169).

### Corpus-scale projection + sticky-full verify (Rule W-171)

Mode-α projection uses shared predicates (`isbd_title`, `work_link_specificity`,
`identity_compatible` at person-link emit, leaf-unit extent, incipit gate,
per-record work-title alias subtraction, century vs embedded CE year) — never
control-number allowlists. Verify scope partitioning
(`wikidata_verify_scope.partition_wikidata_verify_cache`) reuses a prior
`full`/`pass` verdict when the schema-agnostic `claims_fingerprint` still
matches (sticky-full), so a payload-neutral schema bump does not re-judge
unchanged fulls. Override merge carries `ai_verdict` for that fallback;
`override_cache`, claim edits, and duplicate-class transitions still re-judge.
Work candidate consolidation happens before upload. The content projection
reuses an exact structured or approved work QID for related-work rows. The work
projection scopes a duplicate title by its resolved author when two source
records name different authors. The build quality gate blocks a source-backed
work that has no `P50` or `P2093` claim. The canonical HMO adapter also copies
the approved author from the anchor MARC record before the legacy merge.

See [source repair safeguards](source-repair-safeguards.md) for post-override cleanup and the optional prose parameter.
