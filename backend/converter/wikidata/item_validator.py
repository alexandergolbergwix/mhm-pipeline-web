"""Pre-approval validator for Wikidata items produced by the pipeline.

Every check here maps directly to a real community complaint from the
2026-04 incident (Pallor, Geagea, Kolja21, Epìdosis, Mcampany). The
validator is the last safety net before a user can tick "Approved" in
the Wikidata Studio — any ``ERROR``-severity issue blocks approval.

Why a separate module and not a unit test?  Unit tests catch regressions
in the *builder*; this validator catches bad items regardless of where
they came from (a stale `authority_enriched.json`, a manual edit in the
Q/P browser, a hand-added claim). It's the moat closest to the upload
action, so it's the one that must never miss.

Each issue records:

    severity      — ``"error"`` (blocks approval) or ``"warning"`` (informational)
    code          — short stable identifier (e.g. ``"P3959_ON_HUMAN"``)
    message       — human-readable explanation
    reference     — talk-page URL the user can cite back to the community
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from converter.authority.evidence import (
    PERSON_AUTHORITY_PROPERTIES,
    authority_value_fits,
    identify_nli_identifier,
)
from converter.wikidata.catalog_references import STALE_CATALOGUE_EDIT, STALE_CATALOGUE_EDIT_MESSAGE
from converter.wikidata.reviewed_owner_authority import reviewed_owner_authority_urls
from converter.wikidata.reviewed_scribe_authority import reviewed_scribe_authority_urls


@dataclass
class ValidationIssue:
    severity: str          # "error" | "warning"
    code: str
    message: str
    reference: str = ""    # community-link citing the rule


# ── Known-bad signals ────────────────────────────────────────────────────

_ANONYMOUS_KEYWORDS = {
    "unknown", "anonymous", "anon", "anon.",
    "לא ידוע", "אלמוני", "אלמונית", "פלוני",
    "משומד", "שאלוניקי",            # role / place descriptors
    "?", "-", "—", "[?]",
}

_INSTITUTIONAL_KEYWORDS = {
    # keep in sync with item_builder._INSTITUTIONAL_KEYWORDS
    "library", "libraries", "museum", "archive", "archives",
    "collection", "foundation", "institute", "institution",
    "society", "academy", "school", "college", "university",
    "seminary", "theological", "yeshiva", "beit", "bet",
    "ספרייה", "ספריה", "ספריית",       # construct form "library of X"
    "מוסד", "מכון", "חברה", "אקדמיה",
    "ישיבה", "בית", "אוסף", "מועדון",
    "מוזיאון", "מוזיאוני", "ארכיון", "ארכיוני",
    "bodleian", "palatina", "biblioteca",
}

_PLACEHOLDER_LABELS = {
    # Hebrew cataloging placeholders ("file" / "compilation" / etc.)
    "קובץ", "קובץ.", "קבץ", "קבץ.",
    "קובץ בקבלה", "קובץ בקבלה.",
    "קובץ מדרשים", "קובץ מדרשים.",
    "כתב יד", "כתב יד.",
    "מחזור", "סידור",            # when standing alone without a discriminator
    "אוסף",
    # Biblical category heading used as catch-all (Geagea audit 2026-04-15):
    # "Writings" (ketuvim) was flagged as nonsense on manuscript labels.
    "כתובים", "כתובים.",
}

_HEBREW_SCRIPT = re.compile(r"[\u0590-\u05ff]")
_LATIN_SCRIPT = re.compile(r"[A-Za-z]")

# Community-talk references (human-readable, not SPARQL)
_REF_NOTABILITY = "https://www.wikidata.org/wiki/Wikidata:Notability"
_REF_P3959 = "https://www.wikidata.org/wiki/Property:P3959"
_REF_P8189 = "https://www.wikidata.org/wiki/Property:P8189"
_REF_P214 = "https://www.wikidata.org/wiki/Property:P214"
_REF_P1559 = "https://www.wikidata.org/wiki/Property:P1559"
_REF_HELP_LABEL = "https://www.wikidata.org/wiki/Help:Label"
_REF_VIAF_NAMETYPE = (
    "https://www.wikidata.org/wiki/Wikidata_talk:WikiProject_Authority_control"
)
_REF_P50_CONSTRAINT = "https://www.wikidata.org/wiki/Property:P50"
_REF_P7416 = "https://www.wikidata.org/wiki/Property:P7416"
_REF_DATA_MODEL = (
    "https://www.wikidata.org/wiki/Wikidata:WikiProject_Manuscripts/Data_Model"
)

# QIDs that are NEVER valid P31 values for any item in this project.
# Detected by the 2026-06-04 property audit: Q179808 = Palme d'Or (Cannes film
# festival award) was our Q_PALIMPSEST constant — a copy-paste error that would
# have tagged every palimpsest manuscript as "instance of: Palme d'Or".
# NOTE: Q5 (human) is intentionally absent here — persons legitimately use P31=Q5.
# The manuscript-specific guard (no manuscript may be P31=Q5) lives in check 16b below.
_KNOWN_BAD_P31_QIDS: dict[str, str] = {
    "Q179808": "Palme d'Or (Cannes film award) — correct palimpsest QID is Q274076",
}

# WikiProject Manuscripts discourages these as manuscript P31 values.
_DISCOURAGED_MANUSCRIPT_P31: dict[str, str] = {
    "Q213924": "codex — use Q87167 (manuscript) or Q33308141 (composite) instead",
    "Q113016548": "discouraged manuscript subclass — use Q87167",
    "Q95065857": "discouraged manuscript subclass — use Q87167",
    "Q284465": "lectionary — emit as P136 genre, not P31",
}

# QIDs that are NEVER valid as qualifier/property values anywhere in this project
# because they are wrong entities entirely. Keyed by QID, value is explanation.
# Detected by the 2026-06-04 property audit.
_KNOWN_BAD_VALUE_QIDS: dict[str, str] = {
    "Q21857942": (
        "Stolpersteine in Upper Austria (Wikimedia list) — was wrongly used as "
        "Q_POSSIBLY. Correct 'possibly' QID is Q30230067."
    ),
    "Q1145267": (
        "Curt Paul Janz (Swiss writer) — was wrongly used as a provenance role qualifier; "
        "never emit this QID as a generic role value."
    ),
}


# ── The 11 checks ────────────────────────────────────────────────────────


_GENERATED_PERSON_DESCRIPTION = re.compile(
    r"^(?:person|author)\b.{0,200}?\blinked to manuscript\s+\d+", re.I | re.S,
)


def is_generated_person_description(value: object) -> bool:
    """Identify generated role lists, including named and truncated variants."""
    return isinstance(value, str) and bool(_GENERATED_PERSON_DESCRIPTION.search(value.strip()))


def _stmt_values(item: Any, pid: str) -> list[str]:
    """Return every value of property *pid* on *item* as strings."""
    out: list[str] = []
    for s in getattr(item, "statements", []) or []:
        if getattr(s, "property_id", "") == pid:
            out.append(str(getattr(s, "value", "") or ""))
    return out


def _any_label(item: Any) -> str:
    labels = getattr(item, "labels", {}) or {}
    return str(labels.get("he") or labels.get("en") or
               next(iter(labels.values()), "") or "")


def _contains_institutional(text: str) -> str | None:
    """Return the matched keyword if *text* looks like an institutional label.

    Uses word-boundary matching so "collection" inside "Moses Collection Gaster"
    is only flagged when the keyword is the FIRST or LAST token (a boundary
    position) — which signals a real institutional entity. A keyword sandwiched
    between other name-like tokens is most likely a MARC-artifact qualifier
    that the builder's _strip_person_name_qualifiers should have removed; we
    suppress the false-positive here as a belt-and-suspenders guard.
    """
    import re as _re
    lo = text.lower().strip()
    tokens = lo.split()
    for kw in _INSTITUTIONAL_KEYWORDS:
        if not _re.search(r"\b" + _re.escape(kw) + r"\b", lo):
            continue
        if len(tokens) <= 2:
            return kw
        # For 3+ token labels only flag when the keyword is at a boundary
        # (first or last token), not when it is sandwiched between other tokens.
        if tokens[0] == kw or tokens[-1].rstrip(".,") == kw:
            return kw
    return None


def validate_item(item: Any) -> list[ValidationIssue]:
    """Run every check against *item* and return the issues (may be empty)."""
    issues: list[ValidationIssue] = []
    etype = getattr(item, "entity_type", "") or ""
    label = _any_label(item).strip()
    labels = getattr(item, "labels", {}) or {}

    descriptions = getattr(item, "descriptions", {}) or {}
    if etype == "person" and isinstance(descriptions, dict):
        if any(is_generated_person_description(value) for value in descriptions.values()):
            issues.append(ValidationIssue(
                "error", "GENERATED_PERSON_DESCRIPTION",
                "A generated person-role and manuscript list cannot serve as a public description.",
                _REF_HELP_LABEL,
            ))

    # 1. Empty label
    if not label:
        issues.append(ValidationIssue(
            "error", "EMPTY_LABEL",
            "Item has no label in any language — cannot be created.",
            _REF_HELP_LABEL,
        ))

    # 2. Anonymous / role-descriptor-only label (persons only)
    if etype == "person" and label and label.lower() in _ANONYMOUS_KEYWORDS:
        issues.append(ValidationIssue(
            "error", "ANONYMOUS_PERSON",
            f"Person with non-identifying label {label!r} — "
            f"fails notability (Wikidata:Notability).",
            _REF_NOTABILITY,
        ))

    # 3. Placeholder kovetz-style catalog label (manuscripts)
    if etype == "manuscript" and label in _PLACEHOLDER_LABELS:
        issues.append(ValidationIssue(
            "error", "KOVETZ_PLACEHOLDER",
            f"Label {label!r} is a generic catalog placeholder — "
            "replace with shelfmark-based label "
            '(e.g. "Hebrew manuscript, NLI, <shelfmark>"), '
            "move the placeholder to an alias.",
            "https://www.wikidata.org/wiki/User_talk:Alexander_Goldberg_IL"
            "#Checks_on_the_import",
        ))

    # 4. Trailing punctuation on the label — ERROR since 2026-04-24 per Epìdosis
    #    complaint on Q139231415: trailing commas made the Hebrew name look
    #    incomplete and required manual correction on 280 items.
    if label and label[-1] in ",;:.":
        issues.append(ValidationIssue(
            "error", "TRAILING_PUNCTUATION",
            f"Label ends with {label[-1]!r} — MARC ISBD artefact; "
            "strip before upload (Epìdosis report, Q139231415).",
            _REF_HELP_LABEL,
        ))

    # 5. MARC inverted form used as label ("Surname, Given") — ERROR since
    #    2026-04-24. Epìdosis explicitly corrected these on Q139230386 and
    #    asked the pipeline to emit natural order in labels, keeping the
    #    inverted form only in P1559 (native name).
    if label and "," in label and etype == "person":
        before, after = label.split(",", 1)
        if before.strip() and after.strip() and not after.strip()[0].isdigit():
            # W-53: trailing אבן after an inverted heading is an Ibn patronymic,
            # not MARC inversion to fix in the label slot.
            if not after.strip().endswith("אבן"):
                issues.append(ValidationIssue(
                    "error", "INVERTED_NAME_LABEL",
                    f"Label {label!r} is in MARC-inverted form — "
                    "use natural 'Given Surname' in labels and keep the "
                    "inverted form in P1559 only (Epìdosis report, "
                    "Q139230386).",
                    _REF_P1559,
                ))

    _check_label_hygiene(item, etype, label, issues)

    # 6. Institutional keyword on a person (P31=Q5)
    if etype == "person":
        kw = _contains_institutional(label)
        if kw:
            issues.append(ValidationIssue(
                "error", "INSTITUTION_AS_PERSON",
                f"Label contains institutional keyword {kw!r} but "
                f"entity_type=person (P31=Q5). Should be an "
                f"organisation (Q43229) or routed to P195 (collection).",
                "https://www.wikidata.org/wiki/User_talk:Alexander_Goldberg_IL"
                "#Multiple_erroneous_new_items_created",
            ))

    # 7. P3959 (NNL bibliographic) present on a person — should be P8189
    if etype == "person" and _stmt_values(item, "P3959"):
        issues.append(ValidationIssue(
            "error", "P3959_ON_HUMAN",
            "P3959 (NNL item ID) is a BIBLIOGRAPHIC identifier "
            "(prefix 99…). Human items should use P8189 "
            "(NLI J9U ID, prefix 9870…) instead.",
            _REF_P3959,
        ))

    # 8. P8189 takes only an NLI J9U authority ID (Rule W-404)
    for val in _stmt_values(item, "P8189"):
        if val and not authority_value_fits("P8189", val):
            issues.append(ValidationIssue(
                "error", "P8189_BAD_PREFIX",
                f"P8189 value {val!r} must start with '9870…' "
                "(authority record) — values starting with '99…' are "
                "bibliographic catalog IDs and belong on manuscripts, "
                "not people.",
                _REF_P8189,
            ))

    # 8b. Other authority properties never take an NLI number (Rule W-404)
    for pid in sorted(PERSON_AUTHORITY_PROPERTIES - {"P8189"}):
        for val in _stmt_values(item, pid):
            if val and not authority_value_fits(pid, val):
                issues.append(ValidationIssue(
                    "error", "NLI_NUMBER_IN_AUTHORITY",
                    f"{pid} value {val!r} is an NLI {identify_nli_identifier(val)} number. "
                    "An NLI catalogue record goes only to P3959 and a J9U ID only to P8189.",
                    _REF_P8189,
                ))

    # 9. VIAF ID attached to an organisation
    if etype != "person" and _stmt_values(item, "P214"):
        # VIAF nameType validation should have stripped it; double-check here
        issues.append(ValidationIssue(
            "warning", "VIAF_ON_NON_PERSON",
            "P214 (VIAF) is attached to a non-person item. VIAF "
            "clusters come in four types — Personal / Corporate / "
            "Geographic / Uniform-title. Verify nameType matches the "
            "target's P31.",
            _REF_VIAF_NAMETYPE,
        ))

    # 10. P1559 language/script mismatch (e.g. Latin text tagged 'he') —
    #     ERROR since 2026-04-24 per Epìdosis request on Q139230386
    #     ("please make sure that only names in Hebrew script are entered
    #     as being in Hebrew").
    p1559_langs: list[str] = []
    for s in getattr(item, "statements", []) or []:
        if getattr(s, "property_id", "") != "P1559":
            continue
        val = getattr(s, "value", "")
        if isinstance(val, str) and ":" in val and val[:2].isalpha():
            lang, _, text = val.partition(":")
            text = text.strip('"')
        elif isinstance(val, dict):
            lang = str(val.get("language", ""))
            text = str(val.get("text", ""))
        else:
            continue
        p1559_langs.append(lang)
        if lang == "he" and _LATIN_SCRIPT.search(text) and not _HEBREW_SCRIPT.search(text):
            issues.append(ValidationIssue(
                "error", "P1559_LATIN_AS_HE",
                f"P1559 value {text!r} is tagged Hebrew (he) but "
                "contains only Latin characters — the Wikidata site "
                "flags this as a data-quality error (Q139230386).",
                _REF_P1559,
            ))

    # 10b. Same language tag used twice on P1559 — Q139230386 had two
    #      he-tagged values; Epìdosis asked us to emit one canonical
    #      value per language.
    seen: set[str] = set()
    for lang in p1559_langs:
        if lang and lang in seen:
            issues.append(ValidationIssue(
                "error", "MULTIPLE_P1559_SAME_LANG",
                f"Multiple P1559 statements tagged {lang!r} — emit "
                "one canonical native-name value per language "
                "(Epìdosis report, Q139230386).",
                _REF_P1559,
            ))
            break
        if lang:
            seen.add(lang)

    # 11. Notability — person with no external identifier and no existing QID
    if etype == "person" and not getattr(item, "existing_qid", ""):
        identifiers = any(
            _stmt_values(item, pid)
            for pid in ("P214", "P8189", "P244", "P227", "P213", "P268")
        )
        if not identifiers and not (reviewed_scribe_authority_urls(item) or reviewed_owner_authority_urls(item)):
            issues.append(ValidationIssue(
                "error", "NO_IDENTIFIER",
                "Person item needs a supported authority identifier or a reviewed scholarly entry "
                "for its exact manuscript scope.",
                _REF_NOTABILITY,
            ))

    # 12. Hebrew label slot contains only Latin script — common cataloger
    #     error on institutional items (Q139231608 "The Jewish Theological
    #     Seminary of Breslau" was stored in the `he` label slot). The
    #     Hebrew label should either be in Hebrew script or empty — never
    #     a pure Latin string mis-tagged as Hebrew.
    he_label = labels.get("he") if isinstance(labels, dict) else ""
    if he_label and isinstance(he_label, str):
        has_latin = bool(_LATIN_SCRIPT.search(he_label))
        has_hebrew = bool(_HEBREW_SCRIPT.search(he_label))
        if has_latin and not has_hebrew:
            issues.append(ValidationIssue(
                "error", "HE_LABEL_IS_LATIN",
                f"Hebrew label slot contains Latin-only text "
                f"{he_label!r} — store the Latin form in the `en` "
                "label, not `he` (Kolja21 report, Q139231608).",
                _REF_HELP_LABEL,
            ))

    # 12b. English label slot contains Hebrew script — regression guard for
    #      the 2026-06-04 bug where Hebrew titles were assigned to both `en`
    #      and `he` slots. An `en` label that is pure Hebrew is useless and
    #      misleading to English-speaking Wikidata editors.
    en_label = labels.get("en") if isinstance(labels, dict) else ""
    if en_label and isinstance(en_label, str):
        has_heb_in_en = bool(_HEBREW_SCRIPT.search(en_label))
        has_latin_in_en = bool(_LATIN_SCRIPT.search(en_label))
        if has_heb_in_en and not has_latin_in_en:
            issues.append(ValidationIssue(
                "error", "EN_LABEL_IS_HEBREW",
                f"English label slot contains Hebrew-only text "
                f"{en_label!r} — the `en` label must be a shelfmark-based "
                "form (\"Jerusalem, NLI, <shelfmark>\") or a Latin "
                "transliteration, never raw Hebrew script.",
                _REF_HELP_LABEL,
            ))

    # 13. Person label is a single short Latin surname with no identifier —
    #     Q139231258 style ("Winter"). Covered by NO_IDENTIFIER when no
    #     external IDs are attached, but we additionally surface this as
    #     a dedicated code so curators see the actionable signal.
    if (
        etype == "person"
        and label
        and _LATIN_SCRIPT.search(label)
        and not _HEBREW_SCRIPT.search(label)
        and " " not in label
        and "," not in label
        and len(label) < 15
        and not getattr(item, "existing_qid", "")
    ):
        identifiers_present = any(
            _stmt_values(item, pid)
            for pid in ("P214", "P8189", "P244", "P227", "P213", "P268")
        )
        if not identifiers_present:
            issues.append(ValidationIssue(
                "error", "AMBIGUOUS_SINGLE_NAME",
                f"Person label {label!r} is a single short name with no "
                "external identifier — ambiguous, fails Wikidata:Notability "
                "(Epìdosis report, Q139231258).",
                _REF_NOTABILITY,
            ))

    # 14. P50 directly on a manuscript — explicit Property:P50 constraint violation
    #     (2026-06-04 property audit). The constraint page states: "use exemplar
    #     of (P1574) to connect the manuscript to the work(s) it contains; NEVER
    #     connect directly the manuscript to the author(s)". The correct chain is:
    #     manuscript → P1574 → work → P50 → person. Any P50 on a manuscript item
    #     is a data-model error regardless of how it got there.
    if etype == "manuscript":
        for s in getattr(item, "statements", []) or []:
            if getattr(s, "property_id", "") == "P50":
                issues.append(ValidationIssue(
                    "error", "P50_ON_MANUSCRIPT",
                    "P50 (author) appears directly on a manuscript item. "
                    "Property:P50 constraint forbids this: 'use exemplar of "
                    "(P1574) to connect the manuscript to the work(s) it "
                    "contains; never connect directly the manuscript to the "
                    "author(s)'. Route through manuscript→P1574→work→P50→person.",
                    _REF_P50_CONSTRAINT,
                ))
                break  # one error is enough

    # 15. P7416 used as a quantity/count — wrong property use
    #     (2026-06-04 property audit). P7416 "folio(s)" is a STRING citation
    #     qualifier meaning "this statement references folio N of source X".
    #     It is NOT a physical count property. To record the number of leaves
    #     in a manuscript use P1104 (number of pages) with unit Q107256474
    #     (leaf). WikiProject Manuscripts Data Model, section "number of pages":
    #     "Specifies the number of folia of a manuscript."
    for s in getattr(item, "statements", []) or []:
        if getattr(s, "property_id", "") == "P7416":
            if getattr(s, "value_type", "") == "quantity":
                issues.append(ValidationIssue(
                    "error", "P7416_AS_QUANTITY",
                    f"P7416 'folio(s)' is a STRING citation qualifier — its "
                    f"data type on Wikidata is String, not Quantity. To record "
                    f"the physical folio/leaf count use P1104 (number of pages) "
                    f"with unit Q107256474 (leaf). P7416 may only appear as a "
                    f"string qualifier (e.g. 'statement cites folio 15r').",
                    _REF_P7416,
                ))
                break

    # 16b. Known-bad value QID in ANY statement — catches copy-paste errors
    #      that put wrong entities in qualifier or statement values.
    #      Example: Q21857942 ("Stolpersteine in Upper Austria") was used as
    #      Q_POSSIBLY in P1480/P5102 qualifiers.
    for s in getattr(item, "statements", []) or []:
        val = str(getattr(s, "value", "") or "")
        if val in _KNOWN_BAD_VALUE_QIDS:
            explanation = _KNOWN_BAD_VALUE_QIDS[val]
            issues.append(ValidationIssue(
                "error", "BAD_VALUE_QID",
                f"Statement {getattr(s, 'property_id', '?')} has known-wrong "
                f"value {val!r}: {explanation}",
                _REF_DATA_MODEL,
            ))
        for q in getattr(s, "qualifiers", []) or []:
            if isinstance(q, dict) and q.get("value") in _KNOWN_BAD_VALUE_QIDS:
                qval = str(q["value"])
                explanation = _KNOWN_BAD_VALUE_QIDS[qval]
                issues.append(ValidationIssue(
                    "error", "BAD_VALUE_QID",
                    f"Qualifier {q.get('property', '?')} on "
                    f"{getattr(s, 'property_id', '?')} has known-wrong "
                    f"value {qval!r}: {explanation}",
                    _REF_DATA_MODEL,
                ))

    for catalog_code in _stmt_values(item, "P528"):
        if re.fullmatch(r"Q[1-9][0-9]*", catalog_code.strip()):
            issues.append(ValidationIssue(
                "error", "CATALOG_CODE_IS_QID",
                "A Wikidata item ID replaced a catalogue code. Review the statement edit "
                "against the current source and statement position.",
                _REF_DATA_MODEL,
            ))
    if getattr(item, "stale_catalogue_edit", False):
        issues.append(ValidationIssue(
            "warning", STALE_CATALOGUE_EDIT, STALE_CATALOGUE_EDIT_MESSAGE, _REF_DATA_MODEL,
        ))

    # 16. Known-bad P31 QID — sanity check against copy-paste errors in
    #     property_mapping.py. Catches cases like Q179808 (Palme d'Or) being
    #     used instead of Q274076 (palimpsest), discovered in the 2026-06-04
    #     audit. Any P31 value that is in _KNOWN_BAD_P31_QIDS is an error.
    for p31_val in _stmt_values(item, "P31"):
        if p31_val in _KNOWN_BAD_P31_QIDS:
            explanation = _KNOWN_BAD_P31_QIDS[p31_val]
            issues.append(ValidationIssue(
                "error", "P31_WRONG_QID",
                f"P31 value {p31_val!r} is known-wrong: {explanation}. "
                "Check property_mapping.py constants and verify each QID "
                "against live Wikidata before adding.",
                _REF_DATA_MODEL,
            ))

    # 16b. Manuscripts must never be P31=Q5 (human). Person items legitimately
    #      use Q5; this guard is scoped to manuscript entity_type only.
    if etype == "manuscript":
        for p31_val in _stmt_values(item, "P31"):
            if p31_val == "Q5":
                issues.append(ValidationIssue(
                    "error", "P31_MANUSCRIPT_AS_HUMAN",
                    "Manuscript item has P31=Q5 (human). Manuscripts use "
                    "Q87167 (manuscript) or a more specific subclass. "
                    "Check property_mapping.py Q_MANUSCRIPT constant.",
                    _REF_DATA_MODEL,
                ))
            if p31_val in _DISCOURAGED_MANUSCRIPT_P31:
                issues.append(ValidationIssue(
                    "error", "DISCOURAGED_P31",
                    f"Manuscript P31={p31_val!r} is discouraged by WikiProject "
                    f"Manuscripts: {_DISCOURAGED_MANUSCRIPT_P31[p31_val]}.",
                    _REF_DATA_MODEL,
                ))
        # Location claims without explicit evidence invent holder geography.
        if _stmt_values(item, "P17") or _stmt_values(item, "P131"):
            issues.append(ValidationIssue(
                "error", "LOCATION_WITHOUT_GEO_EVIDENCE",
                "Manuscript carries P17/P131. Do not infer country/admin location "
                "from catalog institution alone; keep holder evidence on P195.",
                _REF_DATA_MODEL,
            ))

    # 16c. New work items require explicit accepted candidate evidence.
    if etype == "work" and not getattr(item, "existing_qid", None):
        evidence = getattr(item, "work_candidate_evidence", []) or []
        accepted = [
            row for row in evidence
            if isinstance(row, dict) and row.get("accepted") is True
        ]
        if not accepted:
            issues.append(ValidationIssue(
                "error", "WORK_WITHOUT_SOURCE_EVIDENCE",
                "New work item has no accepted MARC 505, structured MARC 500, "
                "curator-approved NER, or authority evidence.",
                _REF_NOTABILITY,
            ))

    # 17a. P3959 on a non-manuscript item — Geagea complaint 2026-04-15.
    #      P3959 is a BIBLIOGRAPHIC record identifier: it belongs on the
    #      manuscript (Q87167 instance), not on person or work items.
    #      (The same control number appears inside reference snaks on persons/
    #      works where it correctly documents the source record — that usage
    #      is fine; only a MAIN STATEMENT on a non-manuscript is flagged.)
    if etype != "manuscript":
        if _stmt_values(item, "P3959"):
            issues.append(ValidationIssue(
                "error", "P3959_ON_NON_MANUSCRIPT",
                "P3959 (NNL item ID) appears as a main statement on a "
                f"non-manuscript item (entity_type={etype!r}). "
                "P3959 is the bibliographic catalog number; it belongs only "
                "on manuscript items. For persons use P8189 (J9U entity ID). "
                "For works, add the catalog number inside the reference snak "
                "block, not as a main claim.",
                "https://www.wikidata.org/wiki/Property_talk:P8189/Duplicates/humans",
            ))

    # 17b. Manuscript missing P3959 (NNL item ID / MARC 001) — hard ERROR.
    #     P3959 is the primary reconcile key for manuscripts (Rule W-30).
    if etype == "manuscript":
        if not _stmt_values(item, "P3959"):
            issues.append(ValidationIssue(
                "error", "MISSING_P3959",
                "Manuscript item has no P3959 (NNL item ID / MARC 001 field). "
                "Every manuscript must carry the NLI catalog control number so "
                "reconcile-before-create can deduplicate and SPARQL can recover "
                "the source record.",
                "https://www.wikidata.org/wiki/Property:P3959",
            ))

    return issues


_GENERIC_DESCRIPTION_PATTERNS = (
    "hebrew manuscripts ontology",
    "hmo)",
    "in the hebrew manuscripts",
)


def _any_description(item: Any) -> str:
    descriptions = getattr(item, "descriptions", {}) or {}
    if isinstance(descriptions, dict):
        return str(
            descriptions.get("en") or descriptions.get("he")
            or next(iter(descriptions.values()), "") or "",
        ).strip()
    return ""


def _check_label_hygiene(
    item: Any,
    etype: str,
    label: str,
    issues: list[ValidationIssue],
) -> None:
    from converter.rdf.rdf_helpers import clean_marc_label, label_language_for_text  # noqa: PLC0415

    desc = _any_description(item)
    if desc and label and desc.strip().casefold() == label.strip().casefold():
        issues.append(ValidationIssue(
            "warning", "DESCRIPTION_REPEATS_LABEL",
            "Description merely repeats the label — add substantive catalog "
            "context (shelfmark, role, manuscript scope).",
            _REF_HELP_LABEL,
        ))

    if desc:
        desc_lo = desc.casefold()
        if not desc_lo or desc_lo == label.strip().casefold():
            issues.append(ValidationIssue(
                "warning", "GENERIC_DESCRIPTION",
                "Description is empty or identical to the label.",
                _REF_HELP_LABEL,
            ))
        elif any(pat in desc_lo for pat in _GENERIC_DESCRIPTION_PATTERNS):
            issues.append(ValidationIssue(
                "warning", "GENERIC_DESCRIPTION",
                "Description looks like a generic ontology boilerplate string.",
                _REF_HELP_LABEL,
            ))

    if label:
        cleaned = clean_marc_label(label, strip_ms_scope=True)
        terminal_geresh = bool(re.search(r"[\u0590-\u05ff]'$", label.strip()))
        if cleaned != label.strip() and not (terminal_geresh and cleaned == label.strip()[:-1]):
            issues.append(ValidationIssue(
                "warning", "LABEL_QUOTE_NOISE",
                "Label carries ISBD quote noise or an (in MS …) scope suffix.",
                _REF_HELP_LABEL,
            ))
        # A single ASCII quote between Hebrew letters is a legitimate
        # gershayim abbreviation mark (e.g. פע"ח or רס"ג), not an ISBD
        # wrapper. Remove those marks before checking wrapper balance.
        wrapper_text = re.sub(
            r'(?<=[\u0590-\u05ff])"(?=[\u0590-\u05ff])',
            "",
            label,
        )
        if '""' in wrapper_text or (wrapper_text.count('"') % 2 == 1):
            issues.append(ValidationIssue(
                "warning", "LABEL_QUOTE_NOISE",
                "Label has unbalanced or doubled ISBD quote wrappers.",
                _REF_HELP_LABEL,
            ))

    labels = getattr(item, "labels", {}) or {}
    if isinstance(labels, dict):
        for lang, text in labels.items():
            if not text:
                continue
            expected = label_language_for_text(str(text))
            if lang == "he" and expected == "en" and _LATIN_SCRIPT.search(str(text)):
                if not _HEBREW_SCRIPT.search(str(text)):
                    issues.append(ValidationIssue(
                        "warning", "LABEL_LANG_MISMATCH",
                        f"Latin-only text tagged as Hebrew label ({text!r}).",
                        _REF_HELP_LABEL,
                    ))
            if lang == "en" and expected == "he" and _HEBREW_SCRIPT.search(str(text)):
                if not _LATIN_SCRIPT.search(str(text)):
                    issues.append(ValidationIssue(
                        "warning", "LABEL_LANG_MISMATCH",
                        f"Hebrew text tagged as English label ({text!r}).",
                        _REF_HELP_LABEL,
                    ))


def worst_severity(issues: list[ValidationIssue]) -> str:
    """Return the worst severity among *issues* ('error' > 'warning' > 'ok')."""
    if any(i.severity == "error" for i in issues):
        return "error"
    if any(i.severity == "warning" for i in issues):
        return "warning"
    return "ok"
