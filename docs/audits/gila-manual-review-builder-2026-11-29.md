# Gila manual review: first builder corrections

The final production audit `ab57f01d-8194-4e3e-9fcc-73bd16a9f0fe` reports 5,771 manual-review checks. A read-only count separates distinct causes. These cases are not all missing Wikidata statements.

| Cause | Cases | Decision |
| --- | ---: | --- |
| Missing proof for a person role | 1,317 | Fix exact former-owner and annotator conversion first. Do not infer a person identity. |
| Subject identity or scope | 909 | Review the work and heading together. Do not add broad subjects to a manuscript by default. |
| Bibliographic identity | 552 | Identify the exact catalogue edition and locator. Keep the source citation. |
| Source identity or scope | 550 | Preserve the source distinction. Of these, 546 concern MARC 751. A related place does not prove provenance. |
| Catalogue status evidence | 465 | Keep the record status as catalogue metadata, not as a manuscript fact. |

The 909 subject cases include 535 `Judaism` and 45 `Jews` headings. The word alone does not establish the subject of a specific work or component. The other cases include contents, inscriptions, holding identity, dates, physical form, and source gaps.

## Former owners and annotators

Former owners account for 449 missing-role cases. The original fields use the NLI `PreferredLanguageHeading` marker in subfield 8. They pair it with `heb` or `lat` in subfield 9. This literal is not a [numeric MARC field link](https://www.loc.gov/marc/bibliographic/ecbdcntf.html). An actual component link or material qualifier still prevents a whole-manuscript claim.

The updated builder preserved **433 of those 449 roles on 264 manuscripts** in a local replay of the original MARC. It used a referenced named unknown value on P3342. It kept the former-owner qualifier and the credited name. It created no person items and resolved no identities. Six family headings and ten corporate headings remain outside this rule.

The original fields also supply **52 exact annotator occurrences**. The parser distinguishes `מעיר` from `פרשן`. The builder requires a supported person target before it adds a resolved P11105 claim. The parser also recognizes supported subfield 4 codes on the original field. It does not default an unknown declared role to author.

This replay used an isolated local builder and the frozen original MARC from the audit. It does not count public edits or certify every claim on these items. None of the 897 records in the saved project build input has original structured fields. Use the original MARC for a source rebuild before you measure the complete public delta.
