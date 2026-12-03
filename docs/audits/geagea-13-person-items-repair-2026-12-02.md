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
| 2 | Q141953245 | Q1125 | יוסף בן דוד אלחמדי | 987007258572605171 | Yosef Ben-David (Q16130567) | 990001875220205171 |
| 3 | Q141953231 | Q1119 | יצחק בן משה פשא | 987007260765205171 | Profiat Duran (Q461521) | 990000864590205171 |
| 4 | Q141953258 | Q1245 | משה בן יעקב טריביש | 987007265556505171 | Maharil (Q324313) | 990038384110205171 |
| 5 | Q141953233 | Q1129 | יהודה בן זרחיה קזני | 987007297849505171 | Yehuda Zerachia Segal (Q6914213) | 990000856010205171 |
| 6 | Q141953254 | Q1214 | יעקב בן יצחק דה-פריס | 987007305889305171 | יצחק פרידמן מהוסיאטין (Q121484127) | 990001406710205171 |
| 7 | Q141953257 | Q1223 | יצחק בן אלכסנדר הוניק | 987007307983105171 | אלכסנדר סנדר אייכנשטיין (Q12259852) | 990001253400205171 |
| 8 | Q141953259 | Q1030 | יוסף החזן בן יהודה | 987007309253605171 | Yehuda Heller Kahana (Q8051291) | 990000825080205171 |
| 9 | Q141953256 | Q1215 | יחיא דהבני | 987007309747205171 | Benny Don-Yechiya (Q6609840) | 990001827870205171 |
| 10 | Q141412152 | Q1085 | דוד סולל | 987007312004505171 | David Sultan (Q1176777) | 990000776020205171 |
| 11 | Q141953252 | Q1207 | יחיא בן דוד גברא | 987007316096305171 | דוד שלוש ממרקש (Q50424301) | 990001827870205171 |
| 12 | Q141953246 | Q1181 | יהודה בן משה בן סעדיה אלצנעאני | 987007358126105171 | יהודה בן סעדיה (Q111719671) | 990001219490205171 |
| 13 | Q141953263 | Q1072 | מכיר משיריטי | 987007412341105171 | מכיר בן יצחק (Q118927343) | 990000856010205171 |

The external audit supplied the manuscript IDs for items 1 and 6 to 13. The control numbers of the authority rows (step 5.1) supplied items 2 to 5, and they agree with the audit for the other items. Confirm each one on the NLI page before you use it.

## 3. Done

| Step | What | Evidence |
|---|---|---|
| A | No P8189 on any of the 13 Wikidata items. Each has only P31, P1559, and P2888 | `wbgetentities` read, 2026-12-02 |
| D1 | All 13 pairs are in `_REJECTED_MAZAL_MATCHES` (W-397). 9 pairs were new | `backend/app/pipeline/wikidata_person_authority_proof.py`, commit `9a0b7895` |
| D2 | Removal ledger: the uploader reads the item history and does not add back a claim that another editor removed or changed (W-402) | `backend/converter/wikidata/removal_ledger.py`, commit `9a0b7895` |
| D3 | A J9U ID is never a VIAF ID or a VIAF URL (`is_nli_j9u_id`) | `evidence.py`, `graph_builder.py`, `authority.py`, `authority_hardening.py`, commit `9a0b7895` |
| Deploy | Heroku `v920` and Modal `mhm-jobs` with the fixes; tests: 4,135 unit and 1,015 route tests pass | 2026-12-02 |
| C1, C2 | 26 claims removed from the 13 HMO items: each P272 wrong J9U ID and each P290 VIAF URL | `backend/scripts/repair_hmo_j9u_viaf_claims.py`, Heroku `v921`, 13 receipts `removed`, a new read shows 0 J9U values |
| C3 | 15 wrong approved authority rows unapproved, with 15 `entity_event` records | Resolver route, 2026-12-02 (section 5.1) |
| C (extra) | Q1181 had P290 = Q111719671 (Judah ben Saadia, Nagid of Egypt, died 1078), a different person. Removed | `--same-as` mode, Heroku `v922`, revision 171089 |
| B4 check | The two possible duplicates are different people (see step 4.3) | `wbgetentities` read, 2026-12-02 |

## 4. Open: Wikidata items (live writes on wikidata.org)

**State on 2026-12-02 09:18 UTC: Epìdosis deleted all 13 Wikidata items** after Geagea's request on the user talk page. Epìdosis wrote that they can be recreated with appropriate references, and suggested creating 2–3 items first for review by Geagea and Epìdosis. So steps 4.1 to 4.4 now apply to new items that a person creates by hand, 2–3 at a time, after review. Done 2026-12-02: Rule W-403 blocks the 13 people for live writes and for each public CREATE (`converter/wikidata/community_deleted.py`). The pipeline stays automatic; the first 2–3 reviewed versions go to the talk page for a check before the system creates the others.

Each step in this section is a live write. Each step needs explicit approval from Alexander.
The pipeline must make each change through the items builder and its creator-only guards (W-324). It must not edit an item that another user created.

### 4.1 Add an independent source to each item

This step answers Geagea's objection.

1. For each person, open the manuscript record on NLI. Confirm that the record names the person.
2. Copy the permalink from the NLI page by hand. NLI blocks automated reads, so do not build the URL from a pattern.
3. Add a reference to the Hebrew name statement (P1559): stated in (P248) = Ktiv (Q118384267), and reference URL (P854) = the NLI permalink.
4. Add the role of the person in the manuscript, if the record states it.
5. If a Wikidata item for the manuscript exists, link the person from that item, but only if the project created that item.

If no manuscript record names a person, request deletion of that item yourself. All 13 items are project creations.

### 4.1a The first reviewed people (prepared 2026-12-02)

These people have the strongest evidence. The other people are only "mentioned" in a list, or a 700 field names them as former owners with no other evidence. Wikidata search found no existing item for these names.
Each new item links to an existing project manuscript item, so it is not an item with a name only.

**1. Moses ben Jacob Treves (משה בן יעקב טריויס), signatory, Venice 1677**

| Evidence | Value |
|---|---|
| Manuscript | NLI 990038384110205171, "כתב סמיכה לרבנות לר' יהודה בריאל", Venice 1677; Wikidata Q141175901 |
| Holder | The Jewish Theological Seminary of America, `B (NS) PP 489` |
| Exact source text | 500$a: "חתומים בתוספת המלצות בכתב ידם: שלמה חי סארוול, יעקב בן משה הלוי, משה בן יעקב טריויס" |
| 700 heading | "טריביש, משה בן יעקב", role "(חותם)" |
| Independent source | JTS Library, "A New Rabbi in 17th-Century Italy" (2016), https://www.jtsa.edu/torah/a-new-rabbi-in-17th-century-italy/ — the same document (caption `B (NS) PP489`); "Three eminent rabbis of the Venetian community signed the document". The page does not name the signers |
| Do not use | The 700$c "הלוי" and 700$d "נפטר 1692" values: the record does not state which 700 name they belong to (W-322) |

Proposed item: P31 = Q5; he label "משה בן יעקב טריויס", alias "משה בן יעקב טריביש"; description "17th-century rabbi in Venice, signatory of the 1677 ordination of Judah Briel"; P106 = rabbi, with the JTS reference; P1559 with the NLI record reference.
Proposed manuscript change on Q141175901: add P1891 (signatory) = the new person, P1932 = "משה בן יעקב טריויס", with the NLI record reference. Q141175901 already has P1891 for אליקום בן משה.
Judah Briel already has an item (Q25493274). Q141175901 can also link to him.

**2. Judah ben Moses ben Saadia al-San'ani (יהודה בן משה בן סעדיה אלצנעאני), the manuscript was written for him, 1650**

| Evidence | Value |
|---|---|
| Manuscript | NLI 990001219490205171, "תכלאל", 1650; Wikidata Q141175796 |
| Holder | The British Library, `Or. 2417` |
| Exact source text | 957$a: "ונכתב על שם ... יהודה בן מש' בן סעדיה אלצנעאני אללוי" |
| 700 heading | "אלצנעאני, יהודה בן משה בן סעדיה", role "בעלים קודמים" |
| Independent source | G. Margoliouth, Catalogue of the Hebrew and Samaritan Manuscripts in the British Museum, part 2, no. 715. Q141175796 already has P528 = 715 and P973 to the archive.org copy of part 2 |
| Not the same person | Q111719671 (Judah ben Saadia, Nagid of Egypt, died 1078) |

Proposed item: P31 = Q5; he label "יהודה בן משה בן סעדיה אלצנעאני"; description "17th-century Yemenite Jew for whom British Library Or. 2417 was copied in 1650"; P1559 with the NLI record reference and the Margoliouth reference (with the page number).
Proposed manuscript change on Q141175796: add P88 (commissioned by) or P127 (owned by, with the former-owner qualifier) = the new person. Decide which property the WikiProject Manuscripts model uses for "ונכתב על שם".

**3. Isaac ben Moses Pasha (יצחק בן משה פשא), author of a poem, 1651 — only if step 4.2 confirms the NLI authority**

| Evidence | Value |
|---|---|
| Manuscript | NLI 990000864590205171, "כתר תורה", 1651 |
| Holder | Institute of Oriental Manuscripts, Russian Academy of Sciences, St. Petersburg, `Ms. C 82` |
| Exact source text | 500$a: "בדף 278ב: ""זה השיר חברו כהר' יצחק בכהר' משה פשא נ""ע"" פותח: ""אנשי אמונים דרשו היטב""" |
| 700 role | "בעלים קודמים" (former owner). The note shows that he wrote the poem; the builder must not use the former-owner role |
| Independent source | NLI authority 987015168052505171, only after a person confirms it |
| Context | The Pasha family is a Karaite family (for example Moses ben Elijah Pasha); this is not proof for Isaac |

**Open checks before the test upload**

1. Open each NLI record page by hand and copy its permalink.
2. Find the page of Margoliouth no. 715 in the archive.org copy, and confirm that it names Judah ben Moses ben Saadia.
3. Confirm 987015168052505171 for Isaac Pasha (step 4.2), or leave him out.
4. Decide the property for "written for" on Q141175796.
5. Check Q141953242 (the scribe on Q141175796). Geagea wrote on 2026-11-12 that it is a duplicate of Q8055907.

**Builder path:** W-154 omits a person without an external identifier. W-383 and W-398 allow a reviewed published source as the identity, through `REVIEWED_OWNER_AUTHORITIES` in `converter/wikidata/reviewed_owner_authority.py` (exact URL, exact labels, exact manuscript records). Add one entry for each confirmed person, rebuild only the selected records, and run the test upload to test.wikidata.org with the curator session. W-403 does not block the test wiki.

### 4.1b Findings during preparation (2026-12-02)

**Three live manuscripts point to deleted people.** The builder emitted these links from reviewed roles in `wikidata_reviewed_role_sources.json`:

| Manuscript | Claim ID | Deleted person |
|---|---|---|
| Q141362081 (990001253400205171) | `Q141362081$523DA9BB-6411-463B-A4BA-601572E16D31` | Q141953257 (הוניק, יצחק בן אלכסנדר) |
| Q141175885 (990001827870205171) | `Q141175885$986F8681-948F-42AC-A1EE-A9CE737537BE` | Q141953252 (גברא, יחיא בן דוד) |
| Q141175891 (990001875220205171) | `Q141175891$E776CDCA-678D-4D08-B2C0-D1B566549444` | Q141953245 (אלחמדי, יוסף בן דוד) |

- Done (local): the three reviewed roles now give a named unknown value (W-400) with the NLI reference, and no HMO site URL. A test keeps reviewed roles away from deleted people.
- Open: repair the three live claims on the manuscripts. Each is a live write on a project-created manuscript and needs approval. Use an exact claim repair (revision, claim ID, creator proof), not a full item update.

**The builder has no CREATE path for a person whose identity source is independent.**
- Reviewed roles with a `person_qid` link to an existing person. Without one, they give a named unknown value (W-400).
- The entries that created the 13 deleted items used the HMO item URL as `identity_url`. That is the project site, which Geagea does not accept as a source.
- `REVIEWED_OWNER_AUTHORITIES` binds an independent URL, but only for MARC 710 owners that already have a QID.

Next step (a new session): add a reviewed person-creation entry that binds the exact MARC fields (digests), the exact name forms, the English label and description, an independent identity URL, and the role property on the manuscript (P1891 for Treves, P88 for al-San'ani). The builder then emits the person with that source and the manuscript claim to the local person. `creation_errors` accepts the person only through that entry. Test on test.wikidata.org first. Section 4.1a has the evidence for both people.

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
2. Done 2026-12-02: the curator unapproved the 15 rows below through the resolver route (13 in `48ba6c13`, 2 in `fcd47b6a`; both calls returned 200). A read-only check shows 0 of the 15 rows approved, 15 `authority_match.patch` events in `project_events`, and only the separate-review row still approved with a wrong value. The resolver also reported that other, older conflicts remain in run `fcd47b6a`; they are not part of this repair.
   The 15 wrong approved rows: The row for אלצנעאני also holds the Q111719671 link, and the `fcd47b6a` rows also hold the wrong QIDs Q2820057 and Q118927343, so the same 15 unapprovals remove them.
   - Path: `POST /api/runs/{run_id}/hmo-studio/authority-conflicts/resolve` with `{"keep_match_ids": [], "unapprove_match_ids": [...]}`, one call for each run. The resolver accepts explicit rows outside a collision group, and it calls `_apply_approval` and `_record_match_event` for each row, so the `entity_event` log records each change (W-21). It does not need `legacy_authority_mutations_enabled`.
   - The call needs a curator session with write access to the run.
   - No path can approve the rows again: re-enrichment, verify jobs, auto-approve, and bulk approve return 410 while `legacy_authority_mutations_enabled` is off.

   | Run | Match ID | Manuscript | Name | Wrong value |
   |---|---|---|---|---|
   | 48ba6c13 | 8093dae0-501b-49bd-87eb-451a7d34979b | 990000776020205171 | אמטו, אהרן | 987007257211705171 |
   | 48ba6c13 | 43cebd7e-c438-466e-83bb-69a0f033e9ad | 990001875220205171 | אלחמדי, יוסף בן דוד | 987007258572605171 |
   | 48ba6c13 | 6b7c25b5-0198-417f-86de-a06c385d47dc | 990000864590205171 | פשא, יצחק בן משה | 987007260765205171 |
   | 48ba6c13 | 3828ebeb-be78-4fda-8322-c271017270d8 | 990038384110205171 | טריביש, משה בן יעקב | 987007265556505171 |
   | 48ba6c13 | 8197c56b-59a7-497a-a9bc-f93eebe09e40 | 990000856010205171 | קזני, יהודה בן זרחיה | 987007297849505171 |
   | 48ba6c13 | ae11d7ab-e6b6-47ea-8b7b-1db157941a24 | 990001406710205171 | דה-פריס, יעקב בן יצחק | 987007305889305171 |
   | 48ba6c13 | 37ce0579-51b7-4982-8fa3-bf81b2f05400 | 990001253400205171 | הוניק, יצחק בן אלכסנדר | 987007307983105171 |
   | 48ba6c13 | accaa3a3-6e11-45a9-bfde-9d10dff8877c | 990000825080205171 | יוסף החזן בן יהודה | 987007309253605171 |
   | 48ba6c13 | 84e4c782-2acd-4d5c-a481-89c8f50731db | 990001827870205171 | דהבני, יחיא | 987007309747205171 |
   | 48ba6c13 | 8554d514-91b1-453a-9787-fc132c4eefac | 990000776020205171 | סולל, דוד | 987007312004505171 |
   | 48ba6c13 | 05957492-711d-4428-8dd9-17a5c717c64d | 990001827870205171 | גברא, יחיא בן דוד | 987007316096305171 |
   | 48ba6c13 | a25aeaee-4330-4639-a348-7ac53171a303 | 990001219490205171 | אלצנעאני, יהודה בן משה בן סעדיה | 987007358126105171, Q111719671 |
   | 48ba6c13 | 5426551c-17aa-41aa-b250-9374bc6394fe | 990000856010205171 | משריטי, מכיר | 987007412341105171 |
   | fcd47b6a | 325f3328-720a-49bf-a965-52d32ad36b52 | 990000776020205171 | אמטו, אהרן | 987007257211705171, Q2820057 |
   | fcd47b6a | 42943aad-b1d8-4f76-b1ae-caabc0ceeac3 | 990000856010205171 | משריטי, מכיר | 987007412341105171, Q118927343 |

   Run IDs: `48ba6c13-115c-4763-bff1-c08b9031b518` and `fcd47b6a-1538-4a85-b526-e8fe579d6495`.

   Separate review, not in the list: run `fcd47b6a`, match `689e4669-bbc6-41ac-9352-32008af92b78`, "אהרן בן יוסף," (author) in 990000825080205171, with 987007257211705171 and Q2820057 (Aaron ben Joseph ha-Levi). Confirm the author of that manuscript before you change it.
3. Add a guard to the HMO build: a J9U ID in `_REJECTED_MAZAL_MATCHES` must not reach the HMO item.
4. Add a guard for the same-as link Q1181 → Q111719671, so that a new HMO upload does not write it again.

### 5.2 Store an identifier only after a check

Store a J9U ID in HMO only after a person opens the NLI authority record and confirms the name and dates (step 4.2 for Q1119).

## 6. Open: pipeline

### 6.1 Show ledger skips in the job receipts

The uploader records skipped claims in `removal_ledger_skips` and in the log. Add them to the upload job result, so that the curator sees each skipped claim.

Done 2026-12-02:

- `UploadResult.ledger_skips` holds the skips of one item, once each, also after a write retry.
- `UploadOutcome.ledger_skips` carries them into the stored job result (`run_jobs.result.outcomes`) and into the live progress rows.
- In the second pass, a connection that the ledger skipped gets the status `ledger_skipped`, not `linked`.
- The Studio upload table lists each skipped claim under the item message ("Not re-added: P… = …"), and the count strip shows the total.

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

### 6.5 Notability gate and dry run on the 13 people (2026-12-02)

Geagea's second point: `99…` numbers are catalogue records (P3959), and a person with only manuscript mentions does not meet notability.
Rules W-404 (the NLI number classifier) and W-405 (the notability gate) answer it. Alexander chose rules 2a/2b/2c for the gate.

The dry run (`scripts/person_notability_dry_run.py`) used read-only evidence: `run_records` (the exact heading and the inverted form, all runs), `authority_matches`, `mazal_authorities` and the Wikidata P3959 search.
Evidence and report: [geagea-13-dry-run-2026-12-02/](geagea-13-dry-run-2026-12-02/).

| Check | Result |
|---|---|
| Notability gate | 13 HOLD_FOR_REVIEW: 12 "manuscript mention only", 1 "candidate" (Treves) |
| CREATE allowed after all checks | 0 |
| Authority IDs left after the proof gate | 0 of 24 candidates |
| NLI catalogue numbers in an authority property | 0 |
| VIAF values made from an NLI number | 0 |
| Exact NLI authority record for a catalogue heading | none of the 13 |

Findings:

1. Each wrong J9U record names a different person (for example 987007257211705171 is אהרן, active 13th–14th century). No Mazal person record has any of the 13 catalogue headings.
2. Treves (טריביש, משה בן יעקב) is in two NLI records: 990038384110205171 (signatory, Q141175901) and 990000629890205171 (contributor, Q141746962). The gate marks him as a candidate. Curator decision (2026-12-02): he also needs a reviewed scholarly entry. Before a CREATE, a curator must confirm that both records name the same person, a reviewed scholarly entry must exist, and the community must review the item on the talk page (W-403).
3. al-San'ani has two `authority_matches` rows with J9U 987007597467905171. Only one is approved: run fcd47b6a, match 8c882433-70ea-4b83-b753-cd480a281538 (approved 2026-06-20). The row in run a8512d19 (match 81254b8a-722b-4dc7-a622-376d8cba6ab9) is not approved. This J9U record is not in the Mazal copy, so nothing proves it, and the proof gate drops it. Done 2026-12-02: the curator unapproved the row through the resolver route (200). A read-only check shows 0 of the 5 al-San'ani rows approved and one `authority_match.patch` event at 13:37:44 UTC.
4. דוד סולל has the role "subject" only, so no manuscript role links him.
5. Spelling: the NLI 700 heading is "אמטו, אהרן". Geagea writes אהרן אמיטו. Use אמיטו in replies; the code keeps the exact source form, because the checks match the MARC heading.

The reply to Geagea waits for the deploy of W-404/W-405 and for this result, because it states that the check exists in the pipeline. It also replaces the earlier commitment to "2–3 items first".

### 6.6 Repair of the 3 live links to deleted items (prepared 2026-12-02)

Three project manuscripts still have a P3342 claim whose value is a deleted person item.
`backend/scripts/repair_deleted_person_links.py` changes each claim to the builder statement: the W-400 named unknown value.

| Manuscript | Claim | Deleted item | Name (P1932) | Revision |
|---|---|---|---|---|
| Q141362081 | `$523DA9BB-6411-463B-A4BA-601572E16D31` | Q141953257 | הוניק, יצחק בן אלכסנדר | 2575831861 |
| Q141175885 | `$986F8681-948F-42AC-A1EE-A9CE737537BE` | Q141953252 | גברא, יחיא בן דוד | 2575831848 |
| Q141175891 | `$E776CDCA-678D-4D08-B2C0-D1B566549444` | Q141953245 | אלחמדי, יוסף בן דוד | 2575831852 |

Each change, on the same claim ID:

1. The main value changes from the deleted item to "unknown value" (`somevalue`).
2. The reference loses the HMO URL (`https://mhm-hmo.wikibase.cloud/wiki/Item:Q…`).
3. The qualifiers P1932 and P3831 (former owner), the rank, P248 Ktiv, P3959 and the two NLI URLs stay the same.

Plan check (read-only, 2026-12-02): all 3 targets are `ready`. Only Alexander Goldberg IL edited the items, the removal ledger is empty, and the simulated result changes only P3342 on each item.
Execute mode runs on Heroku with `WIKIDATA_PUBLICATION_LIVE_TOKEN`. It requires the planned revision and claim, creator user ID 6935067 and no bot exclusion, sends one revision-bound `wbeditentity` per item, and verifies the complete entity after the write. An uncertain outcome stops the batch.

**Result (2026-12-02, Heroku v925):** all 3 edits are `verified`. The first run was refused before the edit (`maxlag`), and nothing was written. The second run succeeded.

| Manuscript | Before revision | After revision |
|---|---|---|
| Q141362081 | 2575831861 | 2576979760 |
| Q141175885 | 2575831848 | 2576979771 |
| Q141175891 | 2575831852 | 2576979791 |

A separate read-only check confirmed each claim: `somevalue`, the exact P1932 name, P3831 = Q136357543, two NLI URLs and no HMO URL.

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
- W-404: an NLI catalogue record number is never an authority ID.
- W-405: a new person needs notability evidence before CREATE.
- W-402: the pipeline never adds back a claim that another editor removed, and never makes a VIAF value from a J9U ID.
