"""Replace live manuscript links to deleted person items with a named unknown value.

On 2026-12-02 the Wikidata community deleted 13 project person items (Rule W-403).
Three project manuscripts still have a P3342 claim whose value is a deleted item.
The builder now gives each of these roles as a W-400 named unknown value
(``somevalue`` with the exact name in P1932), and its reference has no HMO URL.

Plan mode reads public Wikidata only and writes a plan file. It stops a target when:

* the claim is absent, or its value is not a deleted item,
* the P1932 name, the P3831 role or the P3959 record differ from the reviewed role,
* the builder statement is not ``somevalue``,
* an editor other than the creator edited the item (Rule W-324 / W-402).

Execute mode needs the live Publication credential (Heroku only). For each item it
reads the entity again, requires the planned revision and the planned claim, checks
creator user ID 6935067, sends one revision-bound ``wbeditentity`` with only the
changed claim, and verifies the complete entity after the write. An uncertain
outcome stops the batch (Rule W-307).

Usage::

    python -m scripts.repair_deleted_person_links --out plan.json
    python -m scripts.repair_deleted_person_links --execute --plan plan.json --out receipts.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

import requests

from app.pipeline.wikidata_gila_execution import (
    LiveRepairGateway,
    WriteRejectedError,
    expected_entity,
    semantic_entity,
)
from app.pipeline.wikidata_reviewed_person_roles import _REVIEWED, ReviewedPersonRole
from converter.wikidata.community_deleted import COMMUNITY_DELETED
from converter.wikidata.removal_ledger import parse_removal_ledger

API = "https://www.wikidata.org/w/api.php"
CREATOR = "Alexander Goldberg IL"
_USER_AGENT = "MHMPipeline/1.0 (repair of links to deleted items, Rule W-403)"
SUMMARY = (
    "Replace a link to a deleted person item with unknown value and the name as stated "
    "in the NLI catalogue record ([[User talk:Alexander Goldberg IL]])"
)

# Manuscript QID, claim ID, NLI record, reviewed MARC field.
TARGETS: tuple[tuple[str, str, str, str], ...] = (
    ("Q141362081", "Q141362081$523DA9BB-6411-463B-A4BA-601572E16D31", "990001253400205171", "700:1"),
    ("Q141175885", "Q141175885$986F8681-948F-42AC-A1EE-A9CE737537BE", "990001827870205171", "700:3"),
    ("Q141175891", "Q141175891$E776CDCA-678D-4D08-B2C0-D1B566549444", "990001875220205171", "700:5"),
)


def _get(params: Mapping[str, str]) -> dict[str, Any]:
    for attempt in range(4):
        response = requests.get(API, params={**params, "format": "json"},
                                headers={"User-Agent": _USER_AGENT}, timeout=30)
        if response.status_code == 429 or not response.text.strip():
            time.sleep(5 * (attempt + 1))
            continue
        response.raise_for_status()
        return response.json()
    raise RuntimeError("Wikidata did not answer the read.")


def read_entity(qid: str) -> dict[str, Any]:
    entity = _get({"action": "wbgetentities", "ids": qid, "props": "info|labels|descriptions|aliases|claims|sitelinks"})
    return entity["entities"][qid]


def read_history(qid: str) -> list[dict[str, Any]]:
    revisions: list[dict[str, Any]] = []
    params = {"action": "query", "prop": "revisions", "titles": qid, "rvprop": "ids|user|comment",
              "rvlimit": "max", "rvdir": "newer"}
    while True:
        data = _get(params)
        page = next(iter(data["query"]["pages"].values()))
        revisions += page.get("revisions", [])
        if "continue" not in data:
            return revisions
        params = {**params, **data["continue"]}


def _find_claim(entity: Mapping[str, Any], claim_id: str) -> dict[str, Any] | None:
    for rows in (entity.get("claims") or {}).values():
        for row in rows:
            if row.get("id") == claim_id:
                return row
    return None


def _snak_values(snaks: list[Mapping[str, Any]]) -> list[object]:
    values = []
    for snak in snaks:
        value = (snak.get("datavalue") or {}).get("value")
        values.append(value.get("id") if isinstance(value, Mapping) else value)
    return values


def _datatypes(claim: Mapping[str, Any]) -> dict[str, str]:
    snaks = [claim["mainsnak"], *(s for rows in (claim.get("qualifiers") or {}).values() for s in rows)]
    for reference in claim.get("references") or []:
        snaks += [s for rows in reference["snaks"].values() for s in rows]
    return {snak["property"]: snak["datatype"] for snak in snaks if snak.get("datatype")}


def _snak(row: Mapping[str, Any], datatypes: Mapping[str, str]) -> dict[str, Any]:
    pid = str(row["property"])
    datatype = datatypes.get(pid) or {"P304": "string"}.get(pid)
    if not datatype:
        raise ValueError(f"No datatype for {pid}.")
    value = row["value"]
    if datatype == "wikibase-item":
        datavalue = {"value": {"entity-type": "item", "numeric-id": int(str(value)[1:]), "id": value},
                     "type": "wikibase-entityid"}
    else:
        datavalue = {"value": value, "type": "string"}
    return {"snaktype": "value", "property": pid, "datavalue": datavalue, "datatype": datatype}


def _grouped(rows: list[Mapping[str, Any]], datatypes: Mapping[str, str]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(str(row["property"]), []).append(_snak(row, datatypes))
    return grouped


def after_claim(before: Mapping[str, Any], role: ReviewedPersonRole, control: str) -> dict[str, Any]:
    """Convert the builder statement to the exact claim JSON for the same claim ID."""
    statement = role.statement(control)
    if statement.value_type != "somevalue" or statement.value is not None:
        raise ValueError("The builder statement is not a named unknown value.")
    datatypes = _datatypes(before)
    return {
        "mainsnak": {"snaktype": "somevalue", "property": statement.property_id,
                     "datatype": datatypes[statement.property_id]},
        "type": "statement",
        "qualifiers": _grouped(statement.qualifiers, datatypes),
        "id": before["id"],
        "rank": before["rank"],
        "references": [{"snaks": _grouped(block, datatypes)} for block in statement.reference_blocks],
    }


def _role(control: str, field: str) -> ReviewedPersonRole:
    roles = [role for role in _REVIEWED.get(control, ()) if role.field == field]
    if len(roles) != 1:
        raise ValueError(f"{control} {field}: expected one reviewed role, found {len(roles)}.")
    return roles[0]


def check_before(claim: Mapping[str, Any] | None, role: ReviewedPersonRole, control: str) -> list[str]:
    """Return the reasons why the live claim is not the planned target."""
    if claim is None:
        return ["the claim is absent"]
    problems = []
    value = (claim["mainsnak"].get("datavalue") or {}).get("value") or {}
    if claim["mainsnak"].get("property") != role.property_id:
        problems.append("the claim has another property")
    if not isinstance(value, Mapping) or value.get("id") not in COMMUNITY_DELETED:
        problems.append("the claim value is not a deleted item")
    qualifiers = claim.get("qualifiers") or {}
    if _snak_values(qualifiers.get("P1932", [])) != [role.name]:
        problems.append("the P1932 name differs from the reviewed role")
    if _snak_values(qualifiers.get("P3831", [])) != [role.role_qid]:
        problems.append("the P3831 role differs from the reviewed role")
    if set(qualifiers) - {"P1932", "P3831"}:
        problems.append("the claim has other qualifiers")
    references = claim.get("references") or []
    if len(references) != 1 or _snak_values(references[0]["snaks"].get("P3959", [])) != [control]:
        problems.append("the claim does not have one reference block for the NLI record")
    if role.person_qid is not None:
        problems.append("the reviewed role still links a person")
    return problems


def plan_target(qid: str, claim_id: str, control: str, field: str, entity: Mapping[str, Any],
                revisions: list[Mapping[str, Any]]) -> dict[str, Any]:
    role = _role(control, field)
    claim = _find_claim(entity, claim_id)
    problems = check_before(claim, role, control)
    if not revisions or revisions[0].get("user") != CREATOR:
        problems.append("the creator is not the project account")
    if others := sorted({str(r.get("user")) for r in revisions if r.get("user") != CREATOR}):
        problems.append(f"other editors changed the item: {', '.join(others)}")
    ledger = parse_removal_ledger(revisions, CREATOR)
    if ledger.blocked_properties or ledger.removed_values:
        problems.append("the removal ledger is not empty")
    row: dict[str, Any] = {
        "qid": qid, "claim_id": claim_id, "control": control, "field": field, "name": role.name,
        "revision": entity.get("lastrevid"), "status": "blocked" if problems else "ready", "problems": problems,
        "before": deepcopy(claim),
    }
    if claim is not None and not problems:
        row["after"] = after_claim(claim, role, control)
        row["deleted_qid"] = claim["mainsnak"]["datavalue"]["value"]["id"]
    return row


def build_plan() -> list[dict[str, Any]]:
    plan = []
    for qid, claim_id, control, field in TARGETS:
        entity = read_entity(qid)
        time.sleep(1)
        plan.append(plan_target(qid, claim_id, control, field, entity, read_history(qid)))
        time.sleep(1)
    return plan


class _Gateway(LiveRepairGateway):
    def _write_parameters(self, qid, revision, claims, token, en_label=None, en_description=None) -> dict:
        parameters = super()._write_parameters(qid, revision, claims, token, en_label, en_description)
        parameters["summary"] = SUMMARY
        return parameters


async def execute_row(row: Mapping[str, Any], gateway: Any) -> dict[str, Any]:
    receipt: dict[str, Any] = {"qid": row["qid"], "claim_id": row["claim_id"], "before_revision": row["revision"],
                               "status": "blocked", "after_revision": None}
    if row.get("status") != "ready" or not isinstance(row.get("after"), dict):
        return {**receipt, "reason": "the plan row is not ready"}
    write_started = False
    try:
        fresh = await gateway.fetch(row["qid"])
        if fresh.get("lastrevid") != row["revision"]:
            return {**receipt, "reason": "the item changed after the plan"}
        if semantic_entity(_find_claim(fresh, row["claim_id"])) != semantic_entity(row["before"]):
            return {**receipt, "reason": "the claim changed after the plan"}
        await gateway.assert_allowed(row["qid"])
        proposal = {"changes": [{"claim_id": row["claim_id"], "after": row["after"]}]}
        expected = expected_entity(proposal, fresh)
        write_started = True
        after_revision = await gateway.write(row["qid"], row["revision"], [deepcopy(row["after"])])
        after = await gateway.fetch(row["qid"])
        if (after_revision <= row["revision"] or after.get("lastrevid") != after_revision
                or semantic_entity(after) != semantic_entity(expected)):
            return {**receipt, "status": "uncertain", "after_revision": after_revision,
                    "reason": "the live state does not match the complete intended result"}
        return {**receipt, "status": "verified", "after_revision": after_revision}
    except WriteRejectedError as error:
        return {**receipt, "reason": str(error)}
    except Exception as error:  # noqa: BLE001 — every outcome becomes a receipt
        status = "uncertain" if write_started else "blocked"
        return {**receipt, "status": status, "reason": f"{type(error).__name__}: {error}"}


async def execute(plan: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    from app.settings import get_settings  # noqa: PLC0415
    from converter.wikidata.uploader import WikidataUploader  # noqa: PLC0415

    token = get_settings().wikidata_publication_live_token.strip()
    if not token:
        raise SystemExit("WIKIDATA_PUBLICATION_LIVE_TOKEN is not configured.")
    gateway = _Gateway(WikidataUploader(token=token, allow_live=True, mark_as_bot=False))
    del token
    receipts = []
    for row in plan:
        receipt = await execute_row(row, gateway)
        receipts.append(receipt)
        print(json.dumps(receipt, ensure_ascii=False), flush=True)
        if receipt["status"] == "uncertain":
            break
    return receipts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--plan", type=Path)
    args = parser.parse_args()
    if args.execute:
        if not args.plan:
            raise SystemExit("--execute needs --plan.")
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        result = asyncio.run(execute(plan))
    else:
        result = build_plan()
        for row in result:
            print(row["qid"], row["status"], "; ".join(row["problems"]))
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if any(row["status"] != ("verified" if args.execute else "ready") for row in result):
        sys.exit(1)


if __name__ == "__main__":
    main()
