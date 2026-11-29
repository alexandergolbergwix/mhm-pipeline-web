# Task index — where to start

> Up: [System Design](system-design.md) · [AGENTS.md](../../AGENTS.md)

| You are asked to… | Read first |
|---|---|
| Add/modify a background operation | [job-service](blocks/job-service/README.md) |
| Touch NER, ingest, or the entity table | [extraction](blocks/extraction/README.md) |
| Change matching, guards, or authority data | [authority](blocks/authority/README.md) |
| Change ontology output or graph build | [rdf-graph](blocks/rdf-graph/README.md) |
| Touch anything that writes to Wikidata | [wikidata-studio](blocks/wikidata-studio/README.md) — read its `rules.md` **before** coding |
| Enrich canonical Studio with full MARC/authority claims (W-125) | [wikidata-studio build](blocks/wikidata-studio/build-and-cache.md) + `wikidata_canonical_enrichment.py` |
| Recover VIAF/NLI onto identifierless Studio persons (W-188) | [wikidata-studio build](blocks/wikidata-studio/build-and-cache.md) + Rule W-188; never CREATE name-only people (W-154 / W-185) |
| Debug incomplete AI verify (judged ≪ scope, false “eval-agent error”) | [eval-agent](blocks/eval-agent/README.md) R30–R31 + Rules W-126/W-127 + `verify_outcome.py` |
| Debug `MissingGreenlet` during a Wikidata Studio build | [wikidata-studio](blocks/wikidata-studio/README.md) R100 + Rule W-197; inspect transliteration prewarm and the worker log |
| Fix verify stalling ~50 items on DeepSeek / no runner.exit | [eval-agent](blocks/eval-agent/README.md) R31 + [job-service](blocks/job-service/README.md) R20 + Rule W-127 |
| Fix verify modal stuck RUNNING / VERDICTS (0) after R14/H12 | [job-service](blocks/job-service/README.md) R20 + Rule W-128 + reopen modal |
| Continue AI verify after dyno OOM / restart | [job-service](blocks/job-service/README.md) R22 + [eval-agent](blocks/eval-agent/README.md) R33 + [frontend](blocks/frontend/README.md) R18 + Rule W-130 |
| Avoid Basic-dyno OOM during Studio + verify | [wikidata-studio](blocks/wikidata-studio/README.md) R55 + [eval-agent](blocks/eval-agent/README.md) R34 + [frontend](blocks/frontend/README.md) R18 + Rule W-131 |
| Limit parallel verify/build on one dyno (crash-safe queue) | [job-service](blocks/job-service/README.md) R21 + Rule W-129 + `RUN_JOB_MAX_*` env |
| Map HMO / project Wikibase P/Q → public Wikidata | [wikidata-studio](blocks/wikidata-studio/README.md) R38 + `hmo_wikidata_pq_mapper.py` + [docs/wikidata-data-access.md](../wikidata-data-access.md) |
| Change upload ownership / foreign-modify accept | [wikidata-studio guards](blocks/wikidata-studio/guards-and-upload.md) + Rule W-99 |
| Preview or change owner-only manuscript updates | [owner-only upload](blocks/wikidata-studio/owner-only-upload.md) + Rule W-303; dry-run needs a live credential and is not authorization |
| Diagnose reference grouping, old caches, or test-wiki reference writes | [reference blocks](blocks/wikidata-studio/reference-blocks.md) + Rule W-304 |
| Diagnose repeated citations with different retrieval dates | [retrieval rule](blocks/wikidata-studio/reference-retrievals.md) + Rule W-323 |
| Diagnose canonical author gaps or source contamination | [canonical source identity](blocks/wikidata-studio/canonical-source-identity.md) + [immutable context](blocks/eval-agent/source-context.md) + W-308 |
| Apply authorized exact historical repairs | [historical repairs](blocks/wikidata-studio/historical-repairs.md) + Rule W-307 |
| Prevent invalid new public items | [CREATE guards](blocks/wikidata-studio/creation-safety.md) + W-335/W-336/W-388; never infer absence from a conflict |
| Audit Gila source facts or prepare historical repair proposals | [Gila source fidelity](blocks/wikidata-studio/gila-source-fidelity.md) + Rule W-305; canonical measurement is read-only |
| Preview all nine requirements without edits, or run a scoped repair | [Corpus preflight](blocks/wikidata-studio/gila-corpus-repair.md) |
| Add proof for catalogue citations, scans, genres, and inscriptions | [Add source evidence for requirement 8](blocks/wikidata-studio/gila-corpus-repair.md#add-source-evidence-for-requirement-8) |
| Download verified manuscript data or proven claim errors | [Manuscript audit exports](blocks/wikidata-studio/gila-audit-exports.md) |
| Audit the nine manuscript requirements and prepare a scoped repair | [Wikidata Manuscript Audit and Repair](blocks/wikidata-studio/admin-gila-repairs.md) |
| Run all eligible manuscript repairs and verify the result | [Manuscript repair workspace](blocks/wikidata-studio/manuscript-repair-workspace.md) + W-389 |
| Export all nine Gila acceptance points and current correction receipts | [Gila completion packet](blocks/wikidata-studio/gila-completion-packet.md); no network or public write |
| Align projection with WikiProject Manuscripts | [docs/wikidata-manuscripts-data-model.md](../wikidata-manuscripts-data-model.md) + studio R36 / Rule W-98 |
| Change MARC 500/505 work candidates or Studio item counts | [extraction ingest](blocks/extraction/ingest.md) + [Wikidata Studio R22](blocks/wikidata-studio/rules.md) |
| Resolve duplicate draft claims for a reviewed work | [Exact scope for source choices](blocks/wikidata-studio/source-choice-scope.md) + W-390 |
| Touch Wikibase Cloud items/schema | [hmo-wikibase-studio](blocks/hmo-wikibase-studio/README.md) — schema AI verify: eval-agent [R17](blocks/eval-agent/rules.md), Rule W-47 |
| Enforce four HMO pillars (Wikibase root / WD map / ontology 1:1 / enrichment) | [hmo-wikibase-studio](blocks/hmo-wikibase-studio/README.md) R45 + Rule W-102 |
| Choose Wikidata upload target (dry-run / test / live) | [wikidata-studio](blocks/wikidata-studio/README.md) R6 + Rule W-103; test remaps live P/Q (exact label + datatype, adopt-on-conflict W-187 / W-189) then refuses leftover snaks (Rules W-182 / W-183 / W-186) |
| Add an AI-verify surface | [eval-agent](blocks/eval-agent/README.md) |
| Debug a missing P407/extent/shelfmark on a TSV-ingested run | [Wikidata Studio R60](blocks/wikidata-studio/rules.md) + Rule W-138 + `marc_ingest._unwrap_marc_value` |
| Debug an unresolved `__LOCAL:` target or duplicate work title | [Wikidata Studio R60](blocks/wikidata-studio/rules.md) + Rule W-138 + `wikidata_local_refs.py` |
| Upload Wikidata items whose connections point at not-yet-written drafts | [Wikidata Studio R94](blocks/wikidata-studio/rules.md) + Rule W-192 + `partition_unresolved_local` / two-pass `wikidata_upload_job` |
| Prepare a live Publication Release with unresolved connections | [Upload readiness](blocks/wikidata-studio/upload-readiness.md) + Rule W-214; explicit deferral and a later Release |
| Debug test-upload `blocked/skipped` on manuscripts that already exist | [Wikidata Studio R95](blocks/wikidata-studio/rules.md) + Rule W-193 + `_claim_exists` quantity/time match |
| Check whether a CREATE candidate already exists on Wikidata | [Wikidata Studio R61](blocks/wikidata-studio/rules.md) + Rule W-139 + `wikidata_duplicate_probe.py` |
| Fix `unsupported by MARC` verdicts on evidenced claims | [Wikidata Studio R59](blocks/wikidata-studio/rules.md) + Rule W-137 + `marc_verify_context.RAW_TAG_FALLBACK` |
| Debug manuscripts sharing a label/shelfmark or emitting several P3959 | [Wikidata Studio R59](blocks/wikidata-studio/rules.md) + Rule W-137 + `identity_control_number` |
| Debug AI verdicts persisted but showing `—` / not verified in the review table | [Wikidata Studio R64–R68 / R72 / R110 / R113](blocks/wikidata-studio/rules.md) + Rules W-136/W-148/W-149/W-150/W-151/W-152/W-169/W-207/W-210/W-211 + `wikidata_item_views.py` / `wikidata_verdict_cache.py` |
| Analyze partial/fail AI verdicts with Codex | [eval-agent](blocks/eval-agent/README.md) + [Wikidata Studio R25](blocks/wikidata-studio/rules.md) for item/QID evidence |
| Audit Wikidata export quality/failure counts | [wikidata-studio](blocks/wikidata-studio/README.md) — run `check_wikidata_export_quality.py` |
| Measure MARC → Wikidata coverage, or price a projection change before upload | [wikidata-studio skills](blocks/wikidata-studio/skills.md) — `marc_wikidata_coverage.py` + `marc_field_map.py` (Rules W-275/W-276) |
| Audit a test.wikidata.org upload for live readiness | [wikidata-studio skills](blocks/wikidata-studio/skills.md) — `audit_test_wikidata_upload.py` (natives + test wiki entities + live identity clash; do not copy test Q/P) |
| LLM-judge a test.wikidata.org upload before www.wikidata.org | [wikidata-studio skills](blocks/wikidata-studio/skills.md) — `judge_test_wikidata_live_ready.py` + eval-agent `wikidata_test_live_ready` (natives only; test Q/P never copied; `skip_for_live` excluded from written live-ready, W-195) |
| Live write after a person heading clash / uncertain duplicate | [Wikidata Studio R97](blocks/wikidata-studio/rules.md) + Rules W-195/W-302 — identifierless clash-cleared persons skip; DeepSeek confirms uncertain matches fail-closed; pass 2 binds the first-pass QID and foreign approval; never copy test Q/P |
| Live write of a catalog work that already exists as prayer/literary title | [Wikidata Studio R99](blocks/wikidata-studio/rules.md) + Rule W-196 — skip CREATE/UPDATE; store `link_qid`; manuscripts may P1574; never merge community QIDs |
| Add caching or an external API call | [caching](blocks/caching/README.md) |
| Add a curator-mutable field | [versioning-export](blocks/versioning-export/README.md) |
| Add an endpoint (esp. unauthenticated) | [platform-security](blocks/platform-security/README.md) |
| Build UI | [frontend](blocks/frontend/README.md) |
| Deploy, migrate, configure | [deployment](blocks/deployment/README.md) |
| Finish up any code change (docs sync) | [.cursor/skills/docs-on-code-change/SKILL.md](../../.cursor/skills/docs-on-code-change/SKILL.md) (gate) → [.codex/skills/docs-architecture-sync/SKILL.md](../../.codex/skills/docs-architecture-sync/SKILL.md) (how) |
| Deploy or push to GitHub/Heroku | [.cursor/skills/pre-deploy-docs-sync/SKILL.md](../../.cursor/skills/pre-deploy-docs-sync/SKILL.md) — **mandatory** final docs audit via [task-index](task-index.md) before any push/deploy |
| Add or fix a MARC-derived manuscript claim (extent, digital access, material) | [wikidata-studio](blocks/wikidata-studio/README.md) — Rule W-140; recover deterministically before generating |
| Change LLM extraction of MARC provenance prose | [wikidata-studio](blocks/wikidata-studio/README.md) — `marc_llm_extract.py`, Rule W-140; proposals stay advisory |

| Add or change a holding-institution → QID mapping | [wikidata-studio](blocks/wikidata-studio/README.md) — `holding_institutions.py`, Rules W-143 / W-26; fetch the QID live and record its label |
| Change duplicate detection (keys, batching, statuses) | [wikidata-studio](blocks/wikidata-studio/README.md) — `wikidata_duplicate_probe.py`, Rules W-144 / W-145; `absent` requires every key answered |
| Add or change an internal entity link (person/work/manuscript roles) | [wikidata-studio](blocks/wikidata-studio/README.md) — `ROLE_TO_PID`, `person_linking.py`, Rule W-146; never create an item for the sake of an edge |
| Change what a verify job reports before the first verdict | [job-service](blocks/job-service/README.md) — `verify_job._scope_progress`, `VERIFY_SCOPE_PHASES`, Rule W-147 |

| Review foreign QIDs with AI before consent | [Publication AI review](blocks/wikidata-studio/publication-ai-review.md) + W-222 |

| Use an existing QID without updates | [Reference-only use](blocks/wikidata-studio/reference-only.md) + W-223 |

| Resolve a full Publication with AI and automatic deferral | [Automatic resolution](blocks/wikidata-studio/automatic-resolution.md) + W-224 |
| Change corpus maps, SPARQL console, or Research Assistant tools | [research](blocks/research/README.md) + [agent.md](blocks/research/agent.md) + Rules W-228 / W-229 / W-230 / W-231 |
| Recover a Publication upload that stays running after a worker failure | [Publication](blocks/wikidata-studio/production-publication.md) + W-227; inspect the execution job and resume the paused Execution |
| Change extraction approval or rejection | [Explicit rejection](blocks/extraction/rejection.md) + [versioning and export](blocks/versioning-export/README.md) + W-305 |

| Repair source colophons, credited authors, or approved foreign manuscript ranks | [Source repair safeguards](blocks/wikidata-studio/source-repair-safeguards.md) + W-311–W-314 |

| Correct upload counts or a lost second-pass relation | [Upload counts and source resolution](blocks/wikidata-studio/upload-counts-and-resolution.md) + W-315–W-317 |


| Correct a pooled person target without a global key change | [Person identity choices](blocks/wikidata-studio/person-identity-choice.md) — W-320; exact source scope, reference-only use, normal versioned endpoint |

Creator-only edits and reference reuse: [Wikidata policy](blocks/wikidata-studio/creator-only-writes.md), Rule W-324.
Joined person-role descriptions: [description hygiene](blocks/wikidata-studio/person-description-hygiene.md), Rule W-325.

| Task | Guide |
|---|---|
| Review a source occurrence or Gila coverage | [Source review](blocks/wikidata-studio/source-review.md) |
| Preflight all people and current label repairs | [Bulk authority and current label repair](blocks/wikidata-studio/gila-authority-and-label-repair.md) |
| Run or extend the creator-only manuscript repair job | [Case review](blocks/wikidata-studio/gila-case-review.md) and Rules W-364 to W-384 |
| Preflight and repair all requirement 6 cases | [Full contents preflight](blocks/wikidata-studio/gila-contents-preflight.md) |
| Resume an exact historical repair, with an optional finite wait | [Repair retries](blocks/wikidata-studio/repair-retries.md); retain due dates after slow commits and typed service-delay evidence (W-344–W-345) |
| Run reviewed reference repairs one item at a time | [Sequential reference repairs](blocks/wikidata-studio/reference-repair-queue.md); exact checkpoints, creator checks, and normal maxlag |
| Store Wikidata candidates and apply filters locally | [Local Wikidata mirror](blocks/caching/wikidata-mirror.md); optional [QLever discovery](blocks/caching/wikidata-qlever.md) |
| Apply confirmed reference corrections to one item while the user waits | [Foreground reference repair](blocks/wikidata-studio/foreground-reference-repair.md); automatic repairs retain maxlag |
| Compare original MARC associations | [MARC occurrences](blocks/extraction/marc-occurrences.md) |

For a separate repair inventory, see the [repair plan](blocks/wikidata-studio/repair-plan.md). Retain normal source and Publication review.

To control an existing reviewed reference queue from the local browser, use the [local reference-repair UI](blocks/wikidata-studio/local-reference-repair-ui.md).

To deploy administrator-only reference controls, use [administrator backend repairs](blocks/wikidata-studio/admin-reference-repairs.md).

For live administrator repair counters and retry states, use [live reference progress](blocks/wikidata-studio/live-reference-progress.md).
