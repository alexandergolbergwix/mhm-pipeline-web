# Wikidata Manuscript Audit and Repair

Select **Manuscript audit and repair** in the Admin sidebar to open `/admin/wikidata-gila-repairs`.
Open **How repairs work** for the source review, release, and dry run steps.
Use [Repair shelfmarks and contents](gila-holdings-and-contents.md) for the reviewed corrections to requirements 1 and 6.
The API requires the administrator role and current access to the Gila project.
The project and run come from the server reference seed.

## Live audit

1. Build the canonical Wikidata Studio source.
2. Start the audit. The page shows the current phase and live Wikidata read count.
3. Open any of the nine requirements. Filter the cases by status, QID, catalog ID, or source text.

`POST /api/admin/wikidata-gila-repairs/start` creates one durable `wikidata_gila_audit` job per run.
The job uses the build slot and the normal job heartbeat and cancel controls.
The generic start route refuses this job kind.
Only administrators can read or cancel it.
The page polls `GET /api/admin/wikidata-gila-repairs` for phase and summary.
The API keeps the last finished report available during a new audit.
The job tray checks the private job detail after the audit leaves the active list.
Select **View** in the tray to return to the audit page.

The worker reads the saved canonical build, current MARC records, and the production QID ledger.
The worker uses the five-minute job limit for each Studio freshness check (W-354).
If the source is missing or stale, the worker stops before it reads Wikidata.
Select **Rebuild source and run audit** to build the canonical source from approved records (W-355).
The page shows progress from the Studio build job.
Keep the tab open so the page can start the audit after the build succeeds.
If the build fails, the page shows its error and keeps the last audit report.
The page shows a separate phase for the check before the worker saves the report.
The worker streams the canonical build and keeps its audit fields.
It checks current public revisions for the project items, audited reference scope, and linked work and person items.
The Action API supplies complete entities in batches of up to 50.
The worker keeps batch data in a temporary directory and caches at most 24 complete items in memory.
The report records historical proposal proof without copies of its claim payloads.
Missing or redirected items cannot supply a verified record.
The scope covers known QIDs. A wider duplicate search needs separate evidence.

The worker uses the Gila comparison and completion packet.
It checks that the same build and source records remain current before it saves the report.
It stores the case inventory in compressed private job parameters.
`GET /api/admin/wikidata-gila-repairs/cases` returns up to 50 cases per request from the current report.
A source gap, unresolved identity, or unchecked passage remains visible.
The open-case list omits original fields that have exact whole-field proof at the current revision.
Point 6 includes the six old work edits when the build detects their exact signatures (W-356).
Each case links to source review. The case cannot prepare a repair release.
The job summary contains counts and requirement states.
The result panel states whether work remains and shows verified claims and requirements.
The panel shows the date of the last completed audit during a new check.
The panel uses the same audit date to show repeated references on project-created and other items.
If the remaining reference queue finishes after that audit, select **Verify repairs on Wikidata**.
The next audit reads Wikidata again and checks all nine requirements.
Select **Preview all repairs** to inspect the candidates without a public edit.
Use the [corpus preview and repair workflow](gila-corpus-repair.md) for the separate preview and write modes.
Select **Prepare eligible release** to review and publish a scoped release manually.
Review and verify repairs on the same page. See the [repair workspace](manuscript-repair-workspace.md).
The **Ready to prepare** filter shows only cases with evidence for a repair release.
Cases on items with a known different creator stay in manual review.
The manuscript and work model has its own review case under point 2. See also [Kimi case review](gila-case-review.md).

Select **Download audit evidence** to export checked manuscript IDs and revisions, open review cases, and verified reference queue receipts.
The export keeps the audit date and the receipt dates.
Older audit reports show an empty mapping field until a new audit saves the checked manuscripts.
The export shows the unchecked passage count. Open the audit page for the passages.
The evidence route requires administrator access and the latest completed audit ID.

## Repair

Use **Review source** to save an evidence-backed decision in the normal Studio source review.
Rebuild the canonical source and run the audit again after a source change.
Missing source evidence, possible duplicates, and choices about the manuscript model require review.
The audit needs public proof before it can confirm a correction.

Use **Prepare repair release** for a source-supported case with a confirmed target.
`POST /api/admin/wikidata-gila-repairs/prepare` accepts a case ID and audit ID.
The server checks the current source, canonical build, item, and target.
The preparation worker checks the audited MARC fingerprint, current target, and Studio build.
It uses the five-minute Studio freshness limit (W-358).
An anonymous first-revision check refuses items with a different or unknown creator before preparation.
The Publication job seals one existing item and checks the audited build again.
The operator uses the normal Publication review, dry run, and publish controls on this page.
Only an update to the exact selected QID can pass.
The gateway requires fresh proof that both the first revision and the active Wikidata account have UID `6935067`.
A different, hidden, or unavailable creator remains outside the write scope.
The worker applies the same guard before each send.

The exact Ḥizzuq Emunah case can prepare an author-only release when the audit verifies the linked manuscript, work, and author authority (W-359).
The release adds P50 to Q141175530 and keeps the existing author name and other statements.

Select **Review reference queue** to open the citation scope on the same page.
Confirm the scope on the reference queue page before the worker starts.
Select **Review open cases** for work that needs source review or a repair release.
The reference queue has its own progress and verified receipts.
Run a new audit after publication to check live results across the nine requirements.

## Files

- `admin_gila_repairs.py` provides the role gates, status, cases, and preparation routes.
- `wikidata_gila_audit_job.py` owns the audit, live batch reads, and cases.
- `wikidata_reference_reader.py` validates complete public snapshots.
- `wikidata_publication_prepare_job.py`, `publication/runtime.py`, and `publication/wikidata_gateway.py` enforce the scoped release.
- `AdminGilaRepairs.tsx` and `gilaRepairs.ts` provide the live console.
- `test_admin_gila_repairs.py`, `test_publication_source_projection.py`, and `admin-gila-repairs.spec.ts` check the routes, scope, and user controls.
