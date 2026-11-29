# Global rules (system-wide invariants)

> Up: [System Design](system-design.md) · [AGENTS.md](../../AGENTS.md)

Block-specific rules live in each block's `rules.md`. These apply everywhere:

- **G1 — Trust boundaries are process boundaries.** Modal and the eval-agent
  are reached via HTTPS/subprocess only; the FastAPI backend never imports
  their code. *Why:* keeps deploys, dependencies, and failure domains
  independent.
- **G2 — Shared converter code is upstream-owned; divergences are explicit.**
  Use `pipeline/scripts/sync_converter_to_web.sh` for shared code. A web-side
  incident fix or extracted module must be documented, regression-tested, and
  ported upstream before the next full sync; never let a sync silently erase
  it. *Why:* the desktop repo remains the shared source of truth, while the
  modular web builder currently has documented W-43/W-68/W-69/W-70/W-71/W-72/W-78/W-79/W-80 divergences.
- **G3 — No external inference call bypasses `cache_lookup_or_call`.**
  *Why:* cost, latency, and rate-limit protection are enforced in one place.
- **G4 — Nothing durable lives only on dyno disk.** Any on-disk build result
  needs a Postgres write-through counterpart. *Why:* Heroku wipes local disk
  on every deploy/restart (Rule W-39 incident).
- **G5 — Never hold an open DB transaction across a slow external call.**
  Commit before HTTP-with-retry / subprocess / SSE work. *Why:* the 2-minute
  idle-in-transaction timeout kills the connection mid-job (Rule W-40).
- **G6 — External writes are fail-closed.** Wikidata/Wikibase uploads pass
  reconcile + validator gates inside the write path; lookup errors block,
  never create. Publication live writes require a sealed Release, a current
  Dry-run Receipt, and a server-held target-bound credential (W-212).
  Existing Wikidata updates require creator proof without a foreign-approval exception (W-324).
  The final guard compares fresh authenticated and first-revision user IDs (W-328).
  The bulk live upload API uses a session-released Settings credential for
  existing items. Studio public CREATE requires Publication and semantic
  checks at dry run and before the write (W-291, W-388). *Why:* the April mass-merge / June
  mass-duplicate incidents.
- **G7 — Curator mutations are events first.** `apply_event(...)` before the
  read-model update, for all versioned entity types. *Why:* the event log is
  the authoritative history; read-models are caches.
  Source choices and their clears follow this rule. A source choice does not grant publication approval (W-327).
- **G8 — Every user-visible UI surface gets an e2e spec** (Playwright with
  deterministically mocked backend), and any new public-endpoint or guard
  behaviour extends its pinning test suite. *Why:* tests are the regression
  contract; docs describe, tests enforce.

Full incident history: repo root [CLAUDE.md](../../CLAUDE.md) (W-1…W-400).

The [loopback reference-repair control](blocks/wikidata-studio/local-reference-repair-ui.md) retains the exact reviewed queue and all downstream access checks. Its local operator key cannot grant a Studio or foreground exception.

The [administrator reference worker](blocks/wikidata-studio/admin-reference-repairs.md) requires current role and source proof before public writes. Its private Postgres checkpoint and direct cross-host lease replace local process ownership.
