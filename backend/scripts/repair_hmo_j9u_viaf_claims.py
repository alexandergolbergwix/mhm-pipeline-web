"""Remove the 13 disproved J9U IDs and the VIAF URLs made from them on the HMO Wikibase (Rule W-402).

Each HMO person item below holds a J9U ID that belongs to a different person
(live NLI audit, 2026-12-02) in P272 (VIAF ID) and a VIAF URL made from that
number in P290 (same as). The HMO merge keeps claims that are absent from a
new payload, so a rebuild does not remove them.

Plan (read only, no credentials):
    python -m scripts.repair_hmo_j9u_viaf_claims --out plan.json

Write (on Heroku, where the server OAuth credentials are):
    python -m scripts.repair_hmo_j9u_viaf_claims --execute --plan plan.json --out receipts.json

The write mode removes only the claim IDs in the plan. It stops an item when
its revision, its claim IDs, or its claim values changed after the plan.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Mapping

import requests

from app.pipeline.wikidata_person_authority_proof import _REJECTED_MAZAL_MATCHES

_API = "https://mhm-hmo.wikibase.cloud/w/api.php"
_USER_AGENT = "MHMPipeline/1.0 (HMO repair, Rule W-402)"
_VIAF_ID = "P272"
_SAME_AS = "P290"
# The 13 people of the 2026-12-02 audit: Wikidata QID → (HMO QID, wrong J9U ID).
_AUDIT_WIKIDATA_QIDS = (
    "Q141758224", "Q141953245", "Q141953231", "Q141953258", "Q141953233", "Q141953254", "Q141953257",
    "Q141953259", "Q141953256", "Q141412152", "Q141953252", "Q141953246", "Q141953263",
)
TARGETS = tuple(
    (hmo, j9u) for wikidata, hmo, j9u in _REJECTED_MAZAL_MATCHES if wikidata in _AUDIT_WIKIDATA_QIDS
)


def _value(claim: Mapping[str, Any]) -> object:
    return (claim.get("mainsnak") or {}).get("datavalue", {}).get("value")


def read_entities(qids: list[str]) -> dict[str, Mapping[str, Any]]:
    response = requests.get(
        _API,
        params={"action": "wbgetentities", "ids": "|".join(qids), "props": "info|claims", "format": "json"},
        headers={"User-Agent": _USER_AGENT}, timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("error"):
        raise RuntimeError(f"wbgetentities failed: {payload['error']}")
    return payload["entities"]


def plan_item(hmo: str, j9u: str, entity: Mapping[str, Any]) -> dict[str, Any]:
    """Return the exact claims to remove, or the reason the item is refused."""
    claims = entity.get("claims") or {}
    expected = {_VIAF_ID: j9u, _SAME_AS: f"https://viaf.org/viaf/{j9u}"}
    remove: list[dict[str, str]] = []
    problems: list[str] = []
    for pid, value in expected.items():
        matches = [claim for claim in claims.get(pid, []) if _value(claim) == value]
        if len(matches) != 1:
            problems.append(f"{pid}: {len(matches)} claims with {value!r}, expected 1")
            continue
        remove.append({"property": pid, "value": value, "claim_id": matches[0]["id"]})
    if entity.get("id") != hmo or "missing" in entity or type(entity.get("lastrevid")) is not int:
        problems.append("the item is missing or has no revision")
    return {
        "hmo_qid": hmo, "wrong_j9u": j9u, "base_revid": entity.get("lastrevid"),
        "remove": remove, "refused": problems,
    }


def build_plan() -> list[dict[str, Any]]:
    entities = read_entities([hmo for hmo, _ in TARGETS])
    return [plan_item(hmo, j9u, entities.get(hmo) or {}) for hmo, j9u in TARGETS]


def execute(plan: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from app.services.wikibase_credentials import build_server_wikibase_writer  # noqa: PLC0415
    from converter.wikibase.cloud_client import wikibase_edit_summary  # noqa: PLC0415

    writer = build_server_wikibase_writer()
    writer.ensure_authenticated()
    live = read_entities([row["hmo_qid"] for row in plan])
    receipts: list[dict[str, Any]] = []
    for row in plan:
        current = plan_item(row["hmo_qid"], row["wrong_j9u"], live.get(row["hmo_qid"]) or {})
        if row["refused"] or current["refused"] or current != row:
            receipts.append({**row, "status": "stopped", "reason": "the live item changed after the plan"})
            continue
        result = writer._post_with_retry({
            "action": "wbremoveclaims",
            "claim": "|".join(claim["claim_id"] for claim in row["remove"]),
            "baserevid": str(row["base_revid"]),
            "summary": wikibase_edit_summary(
                f"remove disproved J9U {row['wrong_j9u']} and the VIAF URL made from it (Rule W-402)"
            ),
            "bot": "1",
            "token": writer._get_csrf_token(),
            "format": "json",
        })
        if result.get("success") == 1:
            receipts.append({**row, "status": "removed", "new_revid": (result.get("pageinfo") or {}).get("lastrevid")})
        else:
            # The server answer decides; an error is a stop, never a retry with a new base revision.
            receipts.append({**row, "status": "failed", "error": result.get("error")})
    return receipts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--execute", action="store_true", help="remove the claims in --plan")
    parser.add_argument("--plan", type=Path, help="a plan written by the read-only mode")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.execute:
        if args.plan is None:
            parser.error("--execute requires --plan")
        rows = execute(json.loads(args.plan.read_text()))
    else:
        rows = build_plan()
    args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=2))
    for row in rows:
        status = row.get("status") or ("refused" if row["refused"] else "planned")
        print(row["hmo_qid"], row["wrong_j9u"], f"rev {row['base_revid']}", status,
              [claim["claim_id"] for claim in row["remove"]], row["refused"] or "")
    return 1 if any(row["refused"] or row.get("status") in ("stopped", "failed") for row in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
