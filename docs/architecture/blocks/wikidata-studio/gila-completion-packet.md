# Gila completion packet

> Up: [Wikidata Studio](README.md) · W-296, W-305, W-307, W-322

The packet classifies every source fact and source case against all nine email points.
The audit checks the supported physical classes from the manuscript source.
It counts a scribe name with its source reference. The person identity remains a separate check.
The exact Troki author case keeps its identity after the edit. A public claim with the expected author, source name, and Ktiv reference counts as verified.
It separates `verified`, `manual_review`, `repair_required`, and `not_checked`.
An unresolved work target remains a manual case.
A known target with an absent supported statement remains a repair case.
A present value with missing or mismatched references does not pass.
A known contradiction stays open even if the expected value also appears.
Do not send an append-only repair for that case. The exact replacement needs separate proof.
An unaligned person date or role stays in the requirement 5 inventory when full MARC cannot resolve it.
The packet counts the review once, not again as a public fact.

Each source record needs a unique control number and a current public entity response.
Each fact needs a unique fact ID and the same revision as its public response.
A stale audit row becomes `not_checked`.
A redirect response does not create another manuscript identity.
Two distinct public entities with the same source ID remain an explicit duplicate case.
The packet does not merge them or alter the ledger.

`corrected_qids` requires a receipt with `status=verified`, `corrected=true`, and the current public revision.
A later revision requires a new verification before that receipt can supply current proof.
The packet does not grant authorization for any public edit.
It retains historical proposals for the separate guarded executor.
Each historical proposal must match the current target revision and complete entity digest.
A changed target becomes `not_checked` instead of a ready correction.
For a proposed repair, the audit checks the first creator of the actual write target.
A work target can have a different creator from the manuscript that supplies the source.
An unavailable creator or a different creator keeps the case out of the automatic repair list.

From the repository root:

```bash
backend/.venv/bin/python backend/scripts/export_gila_completion.py \
  --audit state/gila-completion-2026-11-12/full-audit.json \
  --live-snapshot state/gila-completion-2026-11-12/live-snapshot.json \
  --output-dir state/gila-completion-2026-11-12/acceptance
```

Use `--receipts PATH` for each verified receipt array.
The exporter writes complete JSON, separate CSV inventories, a nine-point table, and a SHA256 manifest.
It performs no network request, database write, or public edit.
`all_records_read` does not mean `all_requirements_verified`.

## Exact Troki authority

The audited exact heading `יצחק בן אברהם מטרוקי` resolves to `Q168171`.
The public entity has NLI ID `987007297464205171` and VIAF ID `67288238`.
The official [NLI authority](https://www.nli.org.il/en/a-topic/987007297464205171) gives the same name and years, 1533–1594.
The [manuscript source](https://www.nli.org.il/en/manuscripts/NNL_ALEPH990000885680205171/NLI) gives that complete author heading.
The shorter heading `יצחק בן אברהם` does not select this identity.
The source author must also retain the exact life dates `1533-1594`.
Absent, uncertain, or different life dates do not select this audited fallback.
An explicit rejected or conflicting authority match still blocks the fallback.
The local authority entry does not prove that the current public work already has P50.

The audit can now offer the exact missing P50 on Q141175530 (W-359).
It checks the work's cited Ktiv record, the exact existing author name, the linked manuscript, and the public author IDs.
The creator check precedes release preparation.
The release contains only the sourced P50 statement and uses the normal review, dry run, and publish flow.
A changed source, author, target, or manuscript link stops preparation.

The current build versions are `source-aware-works-v44` and `hmo-wikidata-v47`.
A fresh normal build must precede a public source update.

## Requirement 9 on the audit page

The card shows the number of verified manuscript mappings and the number of source passages that need proof.
It also shows current receipts from the repair job that started the final audit.
The user can inspect the requirement from the same card.
The card uses separate counts for mappings, passages, and receipts.

The packet can verify a complete original MARC 001 or single-subfield MARC 957 field.
MARC 001 requires the exact public P3959 and an unambiguous manuscript mapping.
MARC 957 requires a unique audit case for the complete field and the same public revision.
Every matched inscription must remain active and cite the exact catalogue record.
Additional subfields, a stale revision, or an absent reference keep the passage unchecked.
The passage total stays separate from the structured claim total.
`source-passages.csv` includes the proof property, revision, and matching statement IDs where available.

See [manuscript audit exports](gila-audit-exports.md) for the two read-only downloads.

## Files and tests

- `backend/app/pipeline/wikidata_gila_completion.py` defines the packet and its proof checks.
- `backend/scripts/export_gila_completion.py` exports the packet from saved evidence.
- `backend/tests/unit/test_wikidata_gila_completion.py` checks stale revisions, source gaps, duplicate IDs, and receipt proof.
- `backend/tests/unit/test_wikidata_troki_author_identity.py` checks exact identity and rejection guards.
- `backend/converter/wikidata/troki_author_repair.py` checks the exact source and target.
- `backend/tests/test_gila_exact_troki_author_repair.py` checks the exact public repair scope.
- [Person dates](../extraction/person-dates.md) defines the flattened-date boundary and its tests.
