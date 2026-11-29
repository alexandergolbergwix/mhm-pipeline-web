# Gila’s Wikidata audit — 28 November 2026

The project has **not completed all nine requests**. The latest production audit verifies **12,243 of 18,031 structured checks (67.9%)**. It leaves **5,788 checks open (32.1%)**. This is a check-level percentage, not a percentage of fully corrected manuscripts.

## Structured checks

| Audit result | Checks | Share |
| --- | ---: | ---: |
| Verified | 12,243 | 67.9% |
| Manual review | 5,772 | 32.0% |
| Audit flags a repair | 8 | 0.04% |
| Not checked | 8 | 0.04% |

The audit also lists 38,497 unchecked source passages. They do not enter the percentage and do not establish 38,497 defects. The audit flags 90 cases where the source lacks data. It verifies 187 correction receipts against the public revisions. This receipt total is not a count of complete manuscripts.

**891 of 897 manuscripts (99.3%) have at least one specific open check.** This count excludes the passage inventory, the project model decision, and cases with no data in the source. The other six manuscripts have no specific open check under this count. All 897 still have unchecked passages, so the audit does not certify any manuscript against every request.

| Gila’s request | Verified checks | Total checks |
| --- | ---: | ---: |
| 1. Labels and current shelfmarks | 2,921 | 3,054 |
| 2. Physical form and work model | 1,680 | 1,779 |
| 3. Work identities and links | 680 | 1,032 |
| 4. Qualified Ktiv membership | 896 | 897 |
| 5. People, roles, and authority evidence | 966 | 2,488 |
| 6. Contents and folios | 727 | 1,091 |
| 7. Dates, places, languages, script, and extent | 3,605 | 4,356 |
| 8. Sources, bibliography, and inscriptions | 1,448 | 4,121 |
| 9. Corpus coverage and receipts | 896 public identities verified | 897 source records, plus unchecked passages and receipt reviews |

One check can contribute to more than one request. Do not sum the request rows to get an overall percentage. The project keeps manuscript and work items separate. That decision differs from Gila’s request for both classes on one manuscript item.

## Direct public recheck

The [Wikidata Action API](https://www.wikidata.org/w/api.php?action=help&modules=wbgetentities) returned all 897 manuscript QIDs from the project list at 20:14–20:15 UTC. All 897 have the expected source ID and the digital-collection qualifier on Ktiv membership. The production audit omitted the mapping for source `990001680850205171`. The recheck used the previously recorded [Q141754492](https://www.wikidata.org/wiki/Q141754492). A matching source ID does not resolve the separate Hannover identity conflict.

The other 896 manuscript revisions match the production audit. This comparison does not establish that every related entity stayed at the same revision.

The API returned 869 distinct active work targets, 1,196 active manuscript-to-work statements, and 133 statements with folio qualifiers. These figures count public statements. They do not certify that all expected statements exist or that all titles and qualifiers are correct.

The recheck found 456 repeated source reference blocks on 16 entities, including 15 manuscripts. This rule includes otherwise identical references with different retrieval dates. Ten of the blocks are also exact duplicates, all on the separate [Hannover item Q134926101](https://www.wikidata.org/wiki/Q134926101). The earlier production audit had a wider entity scope and reported 468 repeated blocks on 25 entities.

## Examples from the letter

- [חזוק אמונה, Q141747170](https://www.wikidata.org/w/index.php?title=Q141747170&oldid=2573622257): The correct shelfmark, copy year, and former owner are public. The [main work](https://www.wikidata.org/w/index.php?title=Q141175530&oldid=2574537051) links Isaac of Troki. The [Hamburg account](https://www.wikidata.org/w/index.php?title=Q141990625&oldid=2564473298) still lacks a manuscript link at folios 70ב–71א. The scribe name remains in the record without an authority link.
- [אגרת סוכה, Q141747098](https://www.wikidata.org/w/index.php?title=Q141747098&oldid=2573622202): The corrected work link, Panevėžys, Karaite-Ashkenazi script, and the colophon at 21א are public. The colophon retains `שמואל(?)`. The [Etz Chayim selections](https://www.wikidata.org/w/index.php?title=Q141990668&oldid=2575079452) now have a link at 21ב–22ב. The identity of the full source work remains open. Wikidata returns different pages for the [Sukkah title](https://www.wikidata.org/w/index.php?title=Q141754992&oldid=2572075444) and the [historical Hannover page ID](https://www.wikidata.org/w/api.php?action=query&pageids=135331293&prop=info&format=json).
- [דרושים, Q141175895](https://www.wikidata.org/w/index.php?title=Q141175895&oldid=2574379112): The manuscript links [Cantarini’s work](https://www.wikidata.org/w/index.php?title=Q141755239&oldid=2574052198). The old mixed item is [a redirect](https://www.wikidata.org/w/api.php?action=query&titles=Q141175543&redirects=1&format=json). The [Weisz catalogue page](https://sammlungen.ub.uni-frankfurt.de/freimann/content/pageview/6528464) and the Latin alphabet are public. The source review does not establish the scope of each language or codex form.

The three example manuscripts preserve the Hebrew copy dates and have no circa qualifier on the copy year. See the [11 November source comparison](gila-live-wikidata-2026-11-11-examples.md) for the original evidence.

## Priority for review

Start with the eight cases that the audit flags for repair. Four concern missing subject references or a genre on three manuscripts: [Q134624941](https://www.wikidata.org/wiki/Q134624941), [Q141747589](https://www.wikidata.org/wiki/Q141747589), and [Q141748190](https://www.wikidata.org/wiki/Q141748190). The other four are historical proposals on [Q124636964](https://www.wikidata.org/wiki/Q124636964), [Q1479285](https://www.wikidata.org/wiki/Q1479285), [Q1673256](https://www.wikidata.org/wiki/Q1673256), and [Q458707](https://www.wikidata.org/wiki/Q458707). Check the original MARC field and the current claim before each edit.

The largest review queues concern sources and inscriptions (2,665 checks) and people and roles (1,522 checks). The 90 cases with no source data comprise 83 physical extents and seven current shelfmarks. Do not treat these cases as transfer errors. Resolve work identities and folio scope before an edit assigns either one.

## Evidence

- Production run: `47e03437-09f2-4d6b-aea7-89fe79d76198`.
- Full-source audit: `dd257312-dfbd-4c0e-be09-36efaf9a00ef`. It finished at 18:41 UTC on 28 November 2026.
- The audit compared the source with 3,214 related public entities. It did not resolve all 3,219 requested entities.
- This report made no Wikidata or database edits.
