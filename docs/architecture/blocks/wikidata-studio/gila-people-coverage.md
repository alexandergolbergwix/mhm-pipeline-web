# People, roles, and authority links in Manuscript Audit and Repair

The first audit loads the complete MARC fields for the project records. It uses
the original structured fields if the project import has them. For a flat
record, it requests MARCXML from NLI Alma SRU with the exact MMS ID. It checks
field 001 and retains source order. It keeps the local Alma fields beside
the standard fields. A missing response leaves an explicit audit case.

The audit stores the source copy in its private job parameters. The first
and final audits in the same repair cycle use this copy. The other eight
requirements still use the project source. Evidence review and Publication
preparation use the same copy for scribe claims. The release verifies the
source digest, the candidate, the current revision, and the first creator.

The audit gives one check to each personal-name occurrence and role. A linked
880 heading adds a name form to its base occurrence. The old flat role and date
warning has one audit row. When the full fields exist, the source role checks
take the place of the legacy scribe and alignment rows. The audit compares
the work author with the exact linked work, and copy roles with the exact
manuscript. The named role needs a source-bound reference. An authority link
needs an exact source ID or independent authority evidence. An uncertain
source name can have a verified unknown-value claim. Other identities stay
open for review. Manuscript notes remain in the source passage report.

The audit honors the VIAF retry delay. It retries once within an eight-second
wait budget. It defers further VIAF requests after a second HTTP 429 or a
longer delay. For an existing scribe claim with an exact VIAF citation, the
audit can then use the linked Library of Congress personal authority. The
authority heading must match the MARC name and both life dates. The fallback
applies to published claims with the exact catalogue reference. It grants no
permission to write. Tests exercise both retry paths and reject conflicting
evidence. The code lives in wikidata_gila_authority_reads.py.

The audit can also verify a role with the person's exact Library of Congress
authority record. It requires the full MARC name, both life dates, the correct
role, and the exact catalogue reference. For a scribe, the claim must cite
the same authority record. The VIAF fallback still applies to earlier claims.
The audit reads authors on linked work items and counts a repeated link to
the same work once when it selects the work for a source occurrence.

The audit also uses the preferred personal names and life dates in the
imported MAZAL authority file. It checks the exact MAZAL ID on the live
person. If MAZAL lists alternate birth years, the MARC year must be one
of those years. The audit still requires the exact death year. A scribe
claim must cite the MAZAL record or the person's exact unavailable VIAF
record. The audit still requires the catalogue reference. In production
v845, the VIAF outage left the verified Modena claim open because the
Library of Congress used a different Hebrew heading.

When the life dates do not identify the person, the audit can use the
catalogue association with MAZAL. It checks the exact control number and
authority ID through NLI Alma SRU. The audit checks for one MARC 100 or 700
occurrence with a preferred name in both copies of the source. If a copy has
no preferred name, the audit checks the registered alternate names from
MAZAL. The audit also checks the role and any stated dates. The claim must cite
the exact SRU query and the catalogue record. The code that reads the
authority association lives in `wikidata_gila_catalogue_authority.py`.

A GND authority can prove a scribe if its preferred name or variant matches
the MARC name and both life years. A death year alone needs the exact NLI
association, the same year in a Library of Congress citation note, and the
same year on the person item. Both cited sources must stay on the claim.

For a reviewed date difference, the catalogue reader checks the exact
manuscript and person. It also checks the exact MARC name, dates, and role.
If the evidence cites a second MARC record, the audit reads that record.
The Vatican catalogue and NLI sources document the reviewed cases.
See the [scribe evidence note](../../../audits/2026-11-22-scribe-evidence.md).

The audit can verify a reviewed colophon with no external person ID.
It checks the exact MARC note and the references on both live items.
For a verified exemplar, it checks the deprecated claim and its holding
catalogue citation. See the [Delfogit evidence](../../../audits/2026-11-22-delfogit-authority.md).
For a reviewed external person, the audit checks the authority ID and its
holding catalogue. See the [Milhaud evidence](../../../audits/2026-11-22-milhaud-immanuel-authority.md).

The role planner in `wikidata_gila_people.py` supports scribes, authors, and
former owners. An author repair requires a unique work for the exact MARC
title. A MARC 700 author entry without a title needs a single source author,
a single exact linked work, and an exact catalogue association. A copy role
requires the exact manuscript. The planner can add a second scribe when
the existing scribe claim cites the catalogue and matches a different
explicit scribe in MARC. The planner keeps existing claims and unknown
values. It adds missing references and reuses a valid catalogue citation.
A conflict or an uncertain source
leaves the case open. Before a live edit, the operator must check the current
revision and the first creator of the exact target.

The page displays counts for the full MARC records, verified roles, verified
authority links, and preserved uncertainties. The new point 5 denominator
counts source roles, so it differs from the old projection count.

The normal repair button runs the complete cycle. An administrator can send
a body with `people_links` to `POST /api/admin/wikidata-gila-repairs/repair-all`
to limit writes to scribe claims on the listed items and scribe targets. The request allows 1 to 50 pairs. The cycle still audits all nine requirements. The selection does
not authorize edits to items with other creators. The same first-revision
guards and checked Publication workflow apply.

Tests in `test_wikidata_gila_people.py` check the exact NLI control number,
field preservation, linked-script role counts, authority evidence, and
write scope. `test_gila_case_review.py` checks evidence and creator proof.

The audit also checks the reviews for al-Qati‘i, al-Hagagi, Eladwi, Mehler,
and Bashiri. Each review binds the exact MARC note to a live person item and a
catalogue or authority citation. The person record must have no active
authority ID that the review found incorrect. The plan can update an older
name qualifier only when the exact review identifies that qualifier.
See the [source review](../../../audits/2026-11-22-remaining-scribe-authorities.md).

A reviewed colophon can supply the signed name if the MARC heading reverses
the names. A reviewed catalogue can limit a scribe to a specific part of a
manuscript. The plan writes the value in `P1932` or `P958` as applicable.
The audit checks the exact qualifier and all required citations.
See the [scribe authority review](../../../audits/2026-11-23-scribe-authority-review.md).

The deduplicated scribe repair uses signed names and exact catalogue records.
For each new person it checks authority IDs, multilingual names, and aliases.
The Hoter and Fano reviews limit the scribe claim to the documented part.
See the [repair evidence](../../../audits/2026-11-23-deduplicated-scribe-repair.md).

The second authority review grouped the open scribe occurrences by name.
It ran NLI and VIAF checks in parallel with the catalogue reviews.
The repair applies each verified identity to its exact occurrences in one batch.
See the [second source review](../../../audits/2026-11-23-scribe-authority-batch.md).

The Yemenite scribe review uses named entries from the scholarly catalogue.
The audit checks the recorded `P973` person entry and the exact manuscript note.
See the [catalogue evidence](../../../audits/2026-11-23-yemenite-scribe-authority.md).

The second scribe review reuses existing person items and exact signed copies.
It records the folio or page range when a manuscript has work by more than one scribe.
See the [second scribe authority review](../../../audits/2026-11-23-scribe-authority-followup.md).

### Reviewed manuscript roles

The builder and audit share [the reviewed role records](../../../../backend/app/pipeline/wikidata_reviewed_role_sources.json).
The [role projector](../../../../backend/app/pipeline/wikidata_reviewed_person_roles.py) checks the exact person and note fields.
For older imports, it checks the digest of the flat source that the review compared with the complete MARC record.

The Lampronti review requires the live NLI authority ID and the citation to folio 1r.
The date note for Ms. 4002 excludes Saadia Gaon from its former-owner role.
The builder removes the active false link after it applies the local source choices.
The audit keeps the later owner case open. The repair plans reject the excluded identity.

The regression tests cover the legacy build, source changes, duplicate claims,
the evidence for the folio, and the rejection of a false authority match.
See [the role tests](../../../../backend/tests/unit/test_wikidata_reviewed_person_roles.py).

The Studio checks authority IDs and role links against the exact MARC person field before publication (W-393).
A build can reuse proof from a live audit of the same source snapshot.
The gate keeps exact reviewed roles after the build applies overrides.
An unresolved source role stays in the audit even when the build omits the public link.
The build keeps a source-attested work author name as text if the item link lacks proof.

### MARC 700 former owners

Check the public ownership note for the exact copy and the NLI authority for the same person.
A similar name in an authority record and a former-owner term in MARC 700 do not prove the identity.
The review can use a public catalogue transcription of an inscription or a transfer note.
It stores the digests of the role field and the note in the reviewed role records.
For the older Ktiv import, the review also stores the digest of the exact local record that the audit matched to the full MARC record.
The audit checks the live person, the exact name and role qualifiers, and the reference for the copy.
A reviewed person can use a verified MAZAL ID, a project identity link, or the verified Hebrew sitelink.
For a project identity link, the review checks the project person and the public catalogue note for the same copy.

### MARC 710 former owners

Ktiv can place a personal former owner in MARC 710.
The shared proof check requires the exact role and a public MARC 561 note or matching MARC 942 shelfmark.
It checks the named person in MAZAL and requires a direct identifier, two exact life dates, or the reviewed Adler identity.
The full MARC record can supply a proved link to an existing person when the older build input omits the link.
The builder adds the single proved shelfmark before it applies curator overrides.
The live audit also requires a human target, the verified MAZAL ID, and a citation for the exact manuscript.
The person audit counts unresolved personal entries. The holdings checks still cover institutions and current owners.

### Reviewed Ktiv owner entries

`wikidata_reviewed_710_owners.json` records the reviewed MARC 710 field and the MARC fields that prove ownership for each copy.
The builder and audit compare the exact fields and check the person authority before they use the review.
They read the official NLI person authority if the local MAZAL index omits it.
A reviewed sale can prove ownership without a former shelfmark. The builder adds a shelfmark only if a reviewed MARC 942 field gives it.
The builder adds the exact MARC name as P1932 so it can keep a proved role for a person outside the draft.
The audit requires the reviewed Wikidata person and an exact citation, even when the record has other former owners.

For Yehuda Levi Nahum, the proof uses both the former shelfmark in MARC 942 and the exact entry in his catalogue in MARC 581.

For Heimann Chajim Rosenberg, the proof uses the MARC 561 note, the former holder field, and the UCLA collection guide.
Ktiv gives the current UCLA shelfmark for each manuscript. The former-owner claim has no former shelfmark.

### Documented former owners

Published sources can identify a collector when MAZAL has only a collection heading.
`reviewed_owner_authority.py` binds each reviewed identity to a source URL, two labels, and exact manuscript records.
The creation check searches both the published source and the person names for duplicates.
The builder emits a claim for each reviewed person in the source heading.
The audit checks each live person, the published source URL, and the citation for the exact copy.
The Yaakov cases require both collectors. The Epstein cases use the YIVO guide to distinguish the Paris collector from the American rabbi.

### Final former-owner check

The builder drops active former-owner claims that lack a proved person target.
The final check restores the qualifiers and citations from a reviewed MARC 700 or a verified MARC 710 proof.
It removes dates and citations that an override adds without proof.
The audit still records the unresolved source case.

An older source choice can preserve an incorrect MAZAL ID after a live repair.
The person proof check excludes the exact rejected ID for the recorded project person.
It also removes the stale approval evidence for that ID before it prepares the output.

A reviewed MARC 700 former owner can use a BnF authority ID (P268).
The review cites the BnF authority and the evidence for the copy.
The audit checks the exact P268 value on the human item and checks the qualifiers and citations on the manuscript.
The publication check stops if the BnF ID and another identifier point to different items.
An approved catalogue entry can identify a former owner when a standard identifier has a conflict.
Aharon Araki has the same patronym in the copy and in a dated Yemenite manuscript.
The authority entry applies only to the reviewed copy.
