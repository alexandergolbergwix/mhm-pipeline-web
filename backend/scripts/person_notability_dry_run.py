"""Dry run of the person CREATE checks on an evidence file (Rules W-403, W-404, W-405).

The script writes nothing to a wiki or a database. For each person it builds the
item that the old pipeline built, with every authority candidate, and then runs
the current checks: the NLI number classifier, the W-393 proof gate, the item
validator, the community-deletion block and the notability gate.

Evidence file shape::

    {"people": [{
        "heading": "אמטו, אהרן", "label": "אהרן אמטו",
        "deleted_qid": "Q141758224", "hmo_qid": "Q1187",
        "records": ["990000776020205171"],
        "roles": {"990000776020205171": "former owner"},
        "manuscripts": {"990000776020205171": "Q141175745"},
        "candidates": [{"mazal_id": "...", "viaf_id": "...", "wikidata_qid": "...", "approved": false}],
        "proofs": []
    }]}

``proofs`` lists the identifiers that an exact name-and-date check proved; the
evidence collector fills it from the Mazal authority records.

Usage::

    python -m scripts.person_notability_dry_run --evidence evidence.json --out report.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

from app.pipeline.wikidata_creation_safety import creation_errors
from app.pipeline.wikidata_person_authority_proof import PersonProof, PersonProofs, _names, strip_unproved_person_ids
from app.pipeline.wikidata_person_notability import ManuscriptLink, person_notability
from converter.authority.evidence import PERSON_AUTHORITY_PROPERTIES, identify_nli_identifier
from converter.rdf.graph_builder import GraphBuilder
from converter.wikidata.community_deleted import community_deletion_block
from converter.wikidata.item_models import WikidataItem, WikidataStatement
from converter.wikidata.item_validator import validate_item
from converter.wikidata.property_mapping import hmo_wikibase_item_url

ROLE_PROPERTIES = {
    "former owner": "P3342",
    "mentioned": "P3342",
    "signatory": "P1891",
    "contributor": "P767",
}
_AUTHORITY_CODES = {"P8189_BAD_PREFIX", "NLI_NUMBER_IN_AUTHORITY"}


def _old_item(person: dict) -> WikidataItem:
    """Rebuild the item with every candidate ID, as the old pipeline did."""
    statements = [WikidataStatement("P31", "Q5", "item")]
    for candidate in person["candidates"]:
        if mazal := candidate.get("mazal_id"):
            statements.append(WikidataStatement("P8189", mazal, "external-id"))
        if viaf := candidate.get("viaf_id"):
            statements.append(WikidataStatement("P214", viaf, "external-id"))
    if person.get("hmo_qid"):
        statements.append(WikidataStatement("P2888", hmo_wikibase_item_url(person["hmo_qid"]), "url"))
    unique = {(st.property_id, str(st.value)): st for st in statements}
    return WikidataItem(
        local_id=f"person:{person['heading']}", entity_type="person",
        labels={"he": person["label"]}, descriptions={"en": "person in a Hebrew manuscript record"},
        statements=list(unique.values()), records=list(person["records"]),
    )


def _graph_viaf_values(person: dict) -> list[str]:
    """Run the graph-builder parser on the raw values that once became a fake VIAF URL."""
    builder = SimpleNamespace(_is_http_uri=GraphBuilder._is_http_uri)
    found = []
    for candidate in person["candidates"]:
        mazal = candidate.get("mazal_id") or ""
        raw = [mazal, f"https://viaf.org/viaf/{mazal}", *person["records"]]
        result = GraphBuilder._extract_authority_identifiers(builder, raw)
        found += [uri for uri in result["same_as_uris"] if "viaf.org" in uri]
        if result.get("viaf_id"):
            found.append(f"viaf_id={result['viaf_id']}")
    return sorted(set(found))


def _proofs(person: dict) -> PersonProofs:
    proved = frozenset((row["property"], row["value"]) for row in person.get("proofs", ()))
    if not proved:
        return PersonProofs()
    proof = PersonProof(names=frozenset(_names(person["heading"])), property_id="P3342", role_qid=None,
                        identifiers=proved)
    return PersonProofs(by_control={cn: [proof] for cn in person["records"]})


def _links(person: dict) -> list[ManuscriptLink]:
    links = []
    for cn in person["records"]:
        pid = ROLE_PROPERTIES.get(person["roles"].get(cn, ""))
        if pid:
            links.append(ManuscriptLink(f"manuscript:{cn}", person["manuscripts"].get(cn), pid))
    return links


def dry_run(person: dict) -> dict:
    item = _old_item(person)
    before = sorted(f"{st.property_id}={st.value}" for st in item.statements if st.property_id in PERSON_AUTHORITY_PROPERTIES)
    wrong_kind = sorted(
        f"{st.property_id}={st.value} ({identify_nli_identifier(st.value)})"
        for st in item.statements
        if st.property_id in PERSON_AUTHORITY_PROPERTIES and any(
            issue.code in _AUTHORITY_CODES and str(st.value) in issue.message for issue in validate_item(item))
    )
    deleted = community_deletion_block(item)
    strip_unproved_person_ids([item], _proofs(person))
    after = sorted(f"{st.property_id}={st.value}" for st in item.statements if st.property_id in PERSON_AUTHORITY_PROPERTIES)
    item.existing_qid = None
    decision = person_notability(item, manuscript_links=_links(person))
    errors = creation_errors(item, manuscript_links=_links(person))
    return {
        "heading": person["heading"],
        "label": person["label"],
        "deleted_qid": person.get("deleted_qid"),
        "hmo_qid": person.get("hmo_qid"),
        "records": person["records"],
        "roles": person["roles"],
        "manuscripts": person["manuscripts"],
        "authority_ids_before": before,
        "authority_ids_with_wrong_kind": wrong_kind,
        "authority_ids_after_proof_gate": after,
        "viaf_values_from_graph_builder": _graph_viaf_values(person),
        "community_deleted": deleted or "",
        "notability": decision.to_dict(),
        "create_allowed": not errors,
        "create_errors": errors,
    }


def _markdown(rows: list[dict]) -> str:
    lines = [
        "| Person | Deleted QID | NLI records | IDs before → after | Gate | Reason | Missing |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        gate = row["notability"]
        lines.append(
            f"| {row['label']} | {row['deleted_qid']} | {len(row['records'])} "
            f"| {len(row['authority_ids_before'])} → {len(row['authority_ids_after_proof_gate'])} "
            f"| {gate['result']} | {gate['reason']} | {'; '.join(gate['missing'])} |"
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    people = json.loads(args.evidence.read_text(encoding="utf-8"))["people"]
    rows = [dry_run(person) for person in people]
    summary = {
        "people": len(rows),
        "results": {result: sum(row["notability"]["result"] == result for row in rows)
                    for result in ("CREATE", "HOLD_FOR_REVIEW", "SKIP")},
        "create_allowed": sum(row["create_allowed"] for row in rows),
        "authority_ids_left_after_proof_gate": sum(len(row["authority_ids_after_proof_gate"]) for row in rows),
        "nli_record_numbers_in_authority_properties": sum(
            identify_nli_identifier(value.split("=", 1)[1]) == "catalogue_record"
            for row in rows for value in row["authority_ids_after_proof_gate"]),
        "viaf_values_from_nli_numbers": sum(len(row["viaf_values_from_graph_builder"]) for row in rows),
    }
    args.out.write_text(json.dumps({"summary": summary, "people": rows}, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    print(_markdown(rows))


if __name__ == "__main__":
    main()
