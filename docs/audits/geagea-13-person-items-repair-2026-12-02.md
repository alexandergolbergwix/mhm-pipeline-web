# Repair plan: 13 person items with wrong J9U IDs (2026-12-02)

This file is the complete plan to fix the 13 person items that Geagea reported.
It records what is done, with evidence, and what is still open.
Update this file when a step changes state.

## 1. The problem

The pipeline created 13 person items on Wikidata. Each item got an NLI J9U ID (P8189) that belongs to a different person.

- The same wrong J9U ID was in the HMO Wikibase item, in P272 (VIAF ID).
- The HMO item also had a VIAF URL made from the J9U number, in P290 (same as). A J9U ID is not a VIAF ID, so that URL was fabricated.
- On 2026-11-10, other editors removed the wrong IDs. On 2026-11-11, the pipeline added them again.
- On Q141953231, an editor added 987015168052505171 on 2026-11-10, then the pipeline put the removed wrong ID back on 2026-11-11.

Geagea also says that the names do not match any name form in the J9U records. This agrees with the audit: the J9U IDs were wrong from the start.
His remaining objection: each item has only a name, and its only source is the project site. Step 4.1 answers this objection.

### Causes in the code

| Cause | Where | State |
|---|---|---|
| An older build (before 2026-07-24) treated every bare number as a VIAF ID, and the Mazal ID entered `authority_id` | `rdf_enrichment._fill_person_authority`, `graph_builder._extract_authority_identifiers` | Fixed on 2026-07-24 (bare values) and on 2026-12-02 (VIAF URLs and `(VIAF)` labels) |
| The HMO merge keeps claims that are absent from a new payload | HMO item upload | Still true. Old wrong claims need an exact repair |
| HMO P272 with a `987…` value maps to public P8189 without a check of the match | `hmo_wikidata_pq_mapper.route_authority_identifier` | Covered since 2026-11-28 by the W-393 proof check in every production build |
| An update on a project-created item adds every built claim that is not live | `converter/wikidata/uploader.py` | Fixed on 2026-12-02 by the removal ledger (W-402) |
| The check before CREATE searches only by identifier and one exact label | `app/pipeline/wikidata_duplicate_probe.py` | Open (step 6.3) |

## 2. The 13 items

| # | Wikidata | HMO | Name | Wrong J9U ID | The ID belongs to | Manuscript |
|---|---|---|---|---|---|---|
| 1 | Q141758224 | Q1187 | אהרן אמיטו | 987007257211705171 | Aaron ha-Levi (Q2820057) | 990000776020205171 |
| 2 | Q141953245 | Q1125 | יוסף בן דוד אלחמדי | 987007258572605171 | Yosef Ben-David (Q16130567) | to find |
| 3 | Q141953231 | Q1119 | יצחק בן משה פשא | 987007260765205171 | Profiat Duran (Q461521) | to find |
| 4 | Q141953258 | Q1245 | משה בן יעקב טריביש | 987007265556505171 | Maharil (Q324313) | to find |
| 5 | Q141953233 | Q1129 | יהודה בן זרחיה קזני | 987007297849505171 | Yehuda Zerachia Segal (Q6914213) | to find |
| 6 | Q141953254 | Q1214 | יעקב בן יצחק דה-פריס | 987007305889305171 | יצחק פרידמן מהוסיאטין (Q121484127) | 990001406710205171 |
| 7 | Q141953257 | Q1223 | יצחק בן אלכסנדר הוניק | 987007307983105171 | אלכסנדר סנדר אייכנשטיין (Q12259852) | 990001253400205171 |
| 8 | Q141953259 | Q1030 | יוסף החזן בן יהודה | 987007309253605171 | Yehuda Heller Kahana (Q8051291) | 990000825080205171 |
| 9 | Q141953256 | Q1215 | יחיא דהבני | 987007309747205171 | Benny Don-Yechiya (Q6609840) | 990001827870205171 |
| 10 | Q141412152 | Q1085 | דוד סולל | 987007312004505171 | David Sultan (Q1176777) | 990000776020205171 |
| 11 | Q141953252 | Q1207 | יחיא בן דוד גברא | 987007316096305171 | דוד שלוש ממרקש (Q50424301) | 990001827870205171 |
| 12 | Q141953246 | Q1181 | יהודה בן משה בן סעדיה אלצנעאני | 987007358126105171 | יהודה בן סעדיה (Q111719671) | 990001219490205171 |
| 13 | Q141953263 | Q1072 | מכיר משיריטי | 987007412341105171 | מכיר בן יצחק (Q118927343) | 990000856010205171 |

The external audit supplied the manuscript IDs. Confirm each one on the NLI page before you use it.

## 3. Done

| Step | What | Evidence |
|---|---|---|
| A | No P8189 on any of the 13 Wikidata items. Each has only P31, P1559, and P2888 | `wbgetentities` read, 2026-12-02 |
| D1 | All 13 pairs are in `_REJECTED_MAZAL_MATCHES` (W-397). 9 pairs were new | `backend/app/pipeline/wikidata_person_authority_proof.py`, commit `9a0b7895` |
| D2 | Removal ledger: the uploader reads the item history and does not add back a claim that another editor removed or changed (W-402) | `backend/converter/wikidata/removal_ledger.py`, commit `9a0b7895` |
| D3 | A J9U ID is never a VIAF ID or a VIAF URL (`is_nli_j9u_id`) | `evidence.py`, `graph_builder.py`, `authority.py`, `authority_hardening.py`, commit `9a0b7895` |
| Deploy | Heroku `v920` and Modal `mhm-jobs` with the fixes; tests: 4,135 unit and 1,015 route tests pass | 2026-12-02 |
| C1, C2 | 26 claims removed from the 13 HMO items: each P272 wrong J9U ID and each P290 VIAF URL | `backend/scripts/repair_hmo_j9u_viaf_claims.py`, Heroku `v921`, 13 receipts `removed`, a new read shows 0 J9U values |
| C (extra) | Q1181 had P290 = Q111719671 (Judah ben Saadia, Nagid of Egypt, died 1078), a different person. Removed | `--same-as` mode, Heroku `v922`, revision 171089 |
| B4 check | The two possible duplicates are different people (see step 4.3) | `wbgetentities` read, 2026-12-02 |

## 4. Open: Wikidata items (live writes on wikidata.org)

Each step in this section is a live write. Each step needs explicit approval from Alexander.
The pipeline must make each change through the items builder and its creator-only guards (W-324). It must not edit an item that another user created.

### 4.1 Add an independent source to each item

This step answers Geagea's objection.

1. For each person, open the manuscript record on NLI. Confirm that the record names the person.
2. Copy the permalink from the NLI page by hand. NLI blocks automated reads, so do not build the URL from a pattern.
3. Add a reference to the Hebrew name statement (P1559): stated in (P248) = Ktiv (Q118384267), and reference URL (P854) = the NLI permalink.
4. Add the role of the person in the manuscript, if the record states it.
5. If a Wikidata item for the manuscript exists, link the person from that item, but only if the project created that item.
6. Find the manuscript for items 2, 3, 4, and 5 in the HMO record ("linked to manuscript 99…").

If no manuscript record names a person, request deletion of that item yourself. All 13 items are project creations.

### 4.2 Item 3 (Q141953231): the probable correct J9U ID

1. Open https://www.nli.org.il/en/authorities/987015168052505171 by hand.
2. Confirm that the record is Isaac ben Moses Pasha: name, dates, and role.
3. If it is the same person, add P8189 = 987015168052505171 with the Ktiv reference.
4. Add the same ID to the HMO item Q1119.

The removal ledger does not block this ID. It blocks only 987007260765205171.

### 4.3 Items 2 and 12: no merge

| Our item | Candidate | Why it is a different person |
|---|---|---|
| Q141953245 (יוסף בן דוד אלחמדי) | Q16130567 | Israeli geographer, 1933–2012 |
| Q141953246 (יהודה בן משה בן סעדיה אלצנעאני) | Q111719671 | Nagid of Egypt, died 1078; a different patronymic |

Do not merge. A merge also edits an item that another user created. Add dates and roles from the manuscript record to make the items distinct.

### 4.4 Keep the exact-match link (P2888)

Keep P2888 to the HMO item. After step 4.1, the item has a source that does not depend on the project site.

### 4.5 Reply to Geagea

1. Do steps 4.1 and 4.2 first, so that he sees the sources on the items.
2. Write a reply: state the cause, the removed IDs, the pipeline fixes (W-402), and the new Ktiv references.
3. Alexander reviews the reply and posts it. The pipeline does not post on talk pages.

## 5. Open: HMO source data

### 5.1 The authority rows in the project database

The `AuthorityMatch` rows for these 13 people can still hold the wrong Mazal ID.
The next HMO item upload can write that ID again in another HMO property (for example the Mazal ID), because the HMO merge does not read the Wikidata removal ledger.

1. Done 2026-12-02: a read-only query on `authority_matches` (in a `READ ONLY` transaction) found these rows:
   - No row has a J9U ID in `viaf_id`. Each wrong J9U ID is in `mazal_id`.
   - Run `48ba6c13` has an approved row with the wrong `mazal_id` for each of the 13 people. That run is the source of the HMO items.
   - Run `48ba6c13` also has an approved row for יהודה בן משה בן סעדיה אלצנעאני with `wikidata_qid` = Q111719671. This row is the source of the Q1181 same-as link.
   - Run `fcd47b6a` has approved rows for אמטו, אהרן and משריטי, מכיר with the wrong `mazal_id`.
   - Run `fcd47b6a` also has an approved row for "אהרן בן יוסף," (author) with 987007257211705171. That ID belongs to Aaron ben Joseph ha-Levi, so this match can be correct. Review it separately; do not reject it with the 13 people.
   - Runs `3494ebf5`, `47e03437`, `a8512d19`, and `f4e8e4b3` have the same wrong IDs in rows that are not approved. The canonical build reads only approved rows.
   - The same wrong IDs also appear in rows for other names (for example צרפתי, יוסף בן אהרן). Those rows are not approved.
2. Mark each wrong approved match (16 rows for the 13 people, and the Q111719671 row) as rejected through the curator decision path, so that the `entity_event` log records it (W-21).
3. Add a guard to the HMO build: a J9U ID in `_REJECTED_MAZAL_MATCHES` must not reach the HMO item.
4. Add a guard for the same-as link Q1181 → Q111719671, so that a new HMO upload does not write it again.

### 5.2 Store an identifier only after a check

Store a J9U ID in HMO only after a person opens the NLI authority record and confirms the name and dates (step 4.2 for Q1119).

## 6. Open: pipeline

### 6.1 Show ledger skips in the job receipts

The uploader records skipped claims in `removal_ledger_skips` and in the log. Add them to the upload job result, so that the curator sees each skipped claim.

### 6.2 Ledger limits

The ledger reads edit summaries only. A `wbeditentity` edit that does not name the claims does not enter the ledger.
Decide if the uploader must also compare the claims of older revisions for each project-created item.

### 6.3 Check before CREATE (step D4)

Before the pipeline creates a person item, it must search existing items by all name variants and by dates.
Rules W-382 and W-384 describe this check, but no code does the alias and date search today.

1. Search the labels and aliases in Hebrew and English, in bounded batches.
2. Compare birth, death, and floruit dates with the MARC dates.
3. Stop the CREATE and ask for review when a candidate matches the name and the dates do not conflict.

### 6.4 Rebuild and dry run

1. Rebuild the Studio source for the 13 people. The rejected list applies only when a build runs.
2. Run a dry run for the 13 items. Confirm that no wrong J9U ID and no VIAF URL appears.
3. Test each change on test.wikidata.org before any live write.

## 7. Decisions for Alexander

| Decision | Options |
|---|---|
| Live writes for step 4.1 | Approve each item after the NLI permalink is confirmed |
| Item 3 J9U ID | Confirm 987015168052505171 on the NLI page, or leave it out |
| A person with no manuscript record | Add a source, or request deletion |
| Reply to Geagea | Review the draft, then post it |
| Database read for step 5.1 | Approve the read-only query on Heroku Postgres |

## 8. Rules

- W-324: the pipeline edits only items that the project created.
- W-393: a person identifier needs exact proof.
- W-397: a disproved authority match stays rejected.
- W-402: the pipeline never adds back a claim that another editor removed, and never makes a VIAF value from a J9U ID.
