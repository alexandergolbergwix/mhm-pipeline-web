"""Role-aware person linking for manuscript projections."""

from __future__ import annotations

from collections import defaultdict

from converter.wikidata.item_builder import (
    P_AUTHOR,
    P_INVENTORY_NUMBER,
    P_OBJECT_HAS_ROLE,
    P_OBJECT_NAMED_AS,
    P_SIGNIFICANT_PERSON,
    P_SOURCING_CIRCUMSTANCES,
    Q_ADDRESSEE_ROLE,
    Q_FORMER_OWNER_ROLE,
    Q_NLI,
    Q_POSSIBLY,
    Q_PRESUMABLY,
    Q_SENDER_ROLE,
    ROLE_TO_PID,
    WikidataItem,
    WikidataStatement,
    _is_anonymous_name,
    _is_institutional_name,
    _is_role_descriptor,
    _person_key,
    _strip_name_quotes,
    logger,
)
from converter.wikidata.role_normalize import normalize_marc_role

_SIGNIFICANT_PERSON_ROLE_QIDS: dict[str, str] = {
    "former owner": Q_FORMER_OWNER_ROLE,
    "בעלים קודמים": Q_FORMER_OWNER_ROLE,
    "בעלים קודם": Q_FORMER_OWNER_ROLE,
    "(ממנו)": Q_SENDER_ROLE,
    "ממנו": Q_SENDER_ROLE,
    "copied from": Q_SENDER_ROLE,
    "(אליו)": Q_ADDRESSEE_ROLE,
    "אליו": Q_ADDRESSEE_ROLE,
    "addressee": Q_ADDRESSEE_ROLE,
}


_AMBIGUOUS_SENDER_ROLES = {"copied from", "(ממנו)", "ממנו"}


def _public_person_qid_ok(marc_name: str, person_item: WikidataItem) -> bool:
    """True when a resolved public QID may be attached to this MARC agent."""
    if getattr(person_item, "heading_mismatch", None):
        return False
    from converter.authority.heading_fidelity import identity_compatible  # noqa: PLC0415

    labels = person_item.labels or {}
    for key in ("he", "en"):
        label = str(labels.get(key) or "").strip()
        if label and not identity_compatible(marc_name, label):
            return False
    return True


class PersonLinkingMixin:
    def _add_person_claims(
        self,
        item: WikidataItem,
        record: dict[str, object],
        ref: list[dict[str, str]],
    ) -> None:
        """Add person-related claims using resolved Wikidata QIDs.

        WikiProject Manuscripts / DS data model:
        - P50 (author) belongs on WORK items, never on manuscripts
        - P11603 (transcribed by) goes directly on manuscripts (scribes)
        - P127 (owned by) goes directly on manuscripts (owners)
        - P11105 (annotator), P88 (commissioned by), P110 (illustrator) are
          manuscript-side agent properties

        Authors are linked via P1574: MS → exemplar of → Work → P50 → Author.
        Anonymous / unresolved authorship stays in source evidence only —
        never as manuscript-side P50 (including somevalue).
        """
        seen_person_keys: set[tuple[str, str]] = set()
        attested_names: dict[tuple[str, str], set[str]] = defaultdict(set)
        commentator_names: set[str] = set()
        for contrib in record.get("contributors") or []:
            if not isinstance(contrib, dict):
                continue
            heading = _strip_name_quotes(str(contrib.get("name") or "")).strip().rstrip(",;:")
            source_role = str(contrib.get("role") or "")
            if source_role == "commentator":
                commentator_names.add(heading)
            if (
                contrib.get("field") == "700"
                and contrib.get("source_role_scope") == "whole_manuscript"
            ):
                source_name = _strip_name_quotes(str(contrib.get("raw_name_a") or heading))
                attested_names[(heading, source_role)].add(source_name.strip().rstrip(",;:"))

        def _add_person_statement(
            name: str,
            role: str,
            viaf_uri: str | None,
            mazal_id: str | None,
            source_field: str = "",
        ) -> None:
            if not name:
                return
            key = _person_key(name, viaf_uri, mazal_id)
            role_norm = normalize_marc_role(role)
            clean_name = _strip_name_quotes(name)
            credited_name = clean_name.strip().rstrip(",;:")
            if (
                role_norm == "commentator" and (credited_name, "annotator") in attested_names
                and credited_name not in commentator_names
            ):
                role = role_norm = "annotator"
            claim_key = (key, role_norm)
            if claim_key in seen_person_keys:
                return

            # Normalize role for lookup (case-insensitive, strip MARC wrappers).
            # A seller is not an owner (the data model forbids modelling auction
            # houses as P127) and a censor is not one either. A *former* owner,
            # however, is now a P3342 "significant person" edge rather than a
            # P127 ownership claim, so dropping it only cost us the link: 49
            # approved former-owner rows produced nothing at all (Rule W-146).
            if role_norm in {"seller", "censor"}:
                logger.info("Skipping non-ownership role %r for %r", role, name)
                seen_person_keys.add(claim_key)
                return
            if role_norm in {"editor", "compiler", "contributor"}:
                # Editorial roles are not manuscript-side claims; authorship of
                # contained works belongs on the work item via P1574 → P50.
                logger.info("Skipping work-side editorial role %r for %r", role, name)
                seen_person_keys.add(claim_key)
                return
            pid = ROLE_TO_PID.get(role_norm) or ROLE_TO_PID.get(role_norm.upper())
            if pid is None:
                logger.warning("Skipping unsupported MARC/NER role %r for %r", role, name)
                return
            seen_person_keys.add(claim_key)

            # Institutional "authors" were mis-attached as P50 (Geagea /
            # Q139085958). Re-route institutional names away from authorship.
            if pid == P_AUTHOR and _is_institutional_name(name):
                pid = "P195"  # collection evidence only — no MS claim below
            source_names = attested_names.get((credited_name, "former owner"), ())
            exact_former_owner = (
                role_norm == "former owner" and len(source_names) == 1 and bool(ref)
            )
            if exact_former_owner:
                credited_name = next(iter(source_names))
            # Anonymous authorship must not become manuscript P50 somevalue
            # (Property:P50 forbids any P50 on manuscripts). Keep the signal in
            # MARC/HMO evidence; work projection may still emit P2093 on works.
            if pid == P_AUTHOR and _is_anonymous_name(clean_name):
                logger.info(
                    "Skipping anonymous author %r on manuscript (use P1574→work path)",
                    clean_name,
                )
                return

            if pid == "P195":
                return

            occurrence_qualifiers: list[dict[str, str]] = []
            if pid == P_SIGNIFICANT_PERSON and role_norm in {
                "copied from",
                "addressee",
                "(ממנו)",
                "(אליו)",
                "ממנו",
                "אליו",
            }:
                from converter.wikidata.content_projection import letter_content_occurrences

                letters = letter_content_occurrences(record)
                scopes = [
                    entry
                    for entry in letters
                    if clean_name in str(entry.get("source_text") or entry.get("title") or "")
                    and entry.get("folio_range")
                ]
                if len(scopes) != 1 and (letters or role_norm in _AMBIGUOUS_SENDER_ROLES):
                    item.work_candidate_evidence.append(
                        {
                            "accepted": False,
                            "candidate_kind": "person_role",
                            "source_field": source_field,
                            "source_record_id": str(record.get("_control_number") or ""),
                            "source_text": name,
                            "role": role_norm,
                            "reason": "person_role_scope_unresolved",
                        }
                    )
                    return
                if scopes:
                    occurrence_qualifiers.append(
                        {
                            "property": "P958",
                            "value": str(scopes[0]["folio_range"]),
                            "type": "string",
                        }
                    )

            person_item = self._get_or_create_person(name, viaf_uri, mazal_id, role, record)
            resolved_key = (person_item.local_id, role_norm)
            if resolved_key != claim_key and resolved_key in seen_person_keys:
                return
            seen_person_keys.add(resolved_key)
            resolved_qid = self._person_qids.get(key) or person_item.existing_qid

            # Guard: well-known institutional QIDs must never appear as P50.
            _INSTITUTIONAL_QIDS_BLOCKLIST = {Q_NLI}  # Q188915
            if pid == P_AUTHOR and resolved_qid in _INSTITUTIONAL_QIDS_BLOCKLIST:
                return

            # P50 (author) must NEVER appear directly on a manuscript item.
            # Person items are still created so authority IDs are not lost;
            # work projection attaches them via P1574 → work → P50.
            if pid == P_AUTHOR:
                logger.debug(
                    "Suppressing P50 on manuscript for %r (constraint: use P1574 path)",
                    name,
                )
                return

            # Public QID only when the resolved identity names the MARC agent
            # (Rule W-171). A heading_mismatch / same-family conflict must not
            # paint a foreign QID onto P11603 / P3342 / …
            if resolved_qid and not _public_person_qid_ok(clean_name, person_item):
                logger.info(
                    "Withholding public QID %s for MARC agent %r (identity gate)",
                    resolved_qid,
                    clean_name,
                )
                resolved_qid = None

            role_qualifiers: list[dict[str, str]] = occurrence_qualifiers
            if pid == P_SIGNIFICANT_PERSON:
                role_qid = _SIGNIFICANT_PERSON_ROLE_QIDS.get(role_norm)
                if role_qid:
                    role_qualifiers.append(
                        {
                            "property": P_OBJECT_HAS_ROLE,
                            "value": role_qid,
                            "type": "item",
                        }
                    )
                if role_qid == Q_FORMER_OWNER_ROLE:
                    for fs in record.get("former_shelfmarks") or []:
                        if not isinstance(fs, dict):
                            continue
                        holder = str(fs.get("holder") or "").strip().casefold()
                        sm = str(fs.get("shelfmark") or "").strip()
                        if sm and holder and (
                            holder in clean_name.casefold()
                            or clean_name.casefold() in holder
                            or any(
                                str(lbl).strip().casefold() in holder
                                for lbl in (person_item.labels or {}).values()
                                if str(lbl).strip()
                            )
                        ):
                            role_qualifiers.append(
                                {
                                    "property": P_INVENTORY_NUMBER,
                                    "value": sm,
                                    "type": "string",
                                }
                            )
                            break
            if "?" in str(name) or "？" in str(name):
                role_qualifiers.append(
                    {
                        "property": P_SOURCING_CIRCUMSTANCES,
                        "value": Q_POSSIBLY,
                        "type": "item",
                    }
                )

            if resolved_qid:
                if exact_former_owner:
                    role_qualifiers.append({
                        "property": P_OBJECT_NAMED_AS, "value": credited_name, "type": "string",
                    })
                item.statements.append(
                    WikidataStatement(
                        property_id=pid,
                        value=resolved_qid,
                        value_type="item",
                        qualifiers=role_qualifiers,
                        references=ref,
                    )
                )
            elif (
                not person_item.labels
                and (exact_former_owner or (pid == "P11603" and source_field[:3] in {"700", "800"}))
                and not _is_anonymous_name(clean_name)
                and not _is_role_descriptor(clean_name)
                and not _is_institutional_name(clean_name)
            ):
                unambiguous_qualifiers = [
                    q for q in role_qualifiers if q["property"] != P_INVENTORY_NUMBER
                ]
                item.statements.append(WikidataStatement(
                    property_id=pid,
                    value=None,
                    value_type="somevalue",
                    qualifiers=[*unambiguous_qualifiers, {
                        "property": P_OBJECT_NAMED_AS,
                        "value": credited_name,
                        "type": "string",
                    }],
                    references=ref,
                ))
            elif not person_item.labels:
                logger.info("Skipping unresolved %s claim for %r", role, name)
                return
            else:
                local_quals = list(role_qualifiers) + [
                    {
                        "property": P_OBJECT_NAMED_AS,
                        "value": name.strip().rstrip(",;:"),
                        "type": "string",
                    },
                ]
                if not any(q.get("property") == P_SOURCING_CIRCUMSTANCES for q in local_quals):
                    local_quals.append(
                        {
                            "property": P_SOURCING_CIRCUMSTANCES,
                            "value": Q_PRESUMABLY,
                            "type": "item",
                        }
                    )
                item.statements.append(
                    WikidataStatement(
                        property_id=pid,
                        value=f"__LOCAL:{person_item.local_id}",
                        value_type="item",
                        references=ref,
                        qualifiers=local_quals,
                    )
                )

        # From MARC authority matches (structured name fields 100/700/etc.)
        for match in record.get("marc_authority_matches") or []:
            if match.get("approved") is False:
                continue
            _add_person_statement(
                str(match.get("name", "")),
                str(match.get("role", "")),
                match.get("viaf_uri"),
                match.get("mazal_id"),
                str(match.get("field") or ""),
            )

        # From NER entities (extracted from note fields)
        for entity in record.get("entities") or []:
            _add_person_statement(
                str(entity.get("person", "")),
                str(entity.get("role", "")),
                entity.get("viaf_uri"),
                entity.get("mazal_id"),
            )

        # From MARC 700/710 contributors (ensures audited roles such as
        # (ממנו)/(אליו)/former owner link even when AuthorityMatch rows
        # were not manually ticked).
        for contrib in record.get("contributors") or []:
            if not isinstance(contrib, dict):
                continue
            _add_person_statement(
                str(contrib.get("name", "")),
                str(contrib.get("role", "")),
                contrib.get("viaf_uri"),
                contrib.get("mazal_id"),
                str(contrib.get("field") or ""),
            )
