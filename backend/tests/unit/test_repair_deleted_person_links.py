"""The exact repair of live links to deleted person items (Rules W-400, W-403)."""

from __future__ import annotations

import asyncio
from copy import deepcopy

import pytest

from app.pipeline.wikidata_gila_execution import WriteRejectedError
from scripts import repair_deleted_person_links as repair

QID, CLAIM, CONTROL, FIELD = repair.TARGETS[0]
NAME = "הוניק, יצחק בן אלכסנדר"
HMO_URL = "https://mhm-hmo.wikibase.cloud/wiki/Item:Q1223"


def _snak(pid, value, datatype):
    if datatype == "wikibase-item":
        datavalue = {"value": {"entity-type": "item", "numeric-id": int(value[1:]), "id": value},
                     "type": "wikibase-entityid"}
    else:
        datavalue = {"value": value, "type": "string"}
    return {"snaktype": "value", "property": pid, "hash": "h", "datavalue": datavalue, "datatype": datatype}


def _claim(value="Q141953257", name=NAME):
    return {
        "mainsnak": _snak("P3342", value, "wikibase-item"), "type": "statement", "id": CLAIM, "rank": "normal",
        "qualifiers": {"P1932": [_snak("P1932", name, "string")],
                       "P3831": [_snak("P3831", "Q136357543", "wikibase-item")]},
        "references": [{"hash": "r", "snaks": {
            "P248": [_snak("P248", "Q118384267", "wikibase-item")],
            "P3959": [_snak("P3959", CONTROL, "external-id")],
            "P854": [
                _snak("P854", f"https://www.nli.org.il/en/discover/manuscripts/hebrew-manuscripts/viewerpage?vid=NNL_ALEPH{CONTROL}", "url"),
                _snak("P854", f"https://www.nli.org.il/he/discover/manuscripts/hebrew-manuscripts/itempage?docId=PNX_MANUSCRIPTS{CONTROL}&scope=KTIV&vid=KTIV", "url"),
                _snak("P854", HMO_URL, "url"),
            ],
        }}],
    }


def _entity(claim=None, revision=100):
    return {"id": QID, "lastrevid": revision, "claims": {"P3342": [claim or _claim()],
                                                        "P31": [{"id": "x", "mainsnak": {}, "rank": "normal"}]}}


_HISTORY = [{"user": repair.CREATOR, "comment": "create"}, {"user": repair.CREATOR, "comment": "edit"}]


def test_every_target_has_one_reviewed_unknown_value_role() -> None:
    for _qid, _claim_id, control, field in repair.TARGETS:
        role = repair._role(control, field)
        assert role.person_qid is None
        assert role.property_id == "P3342"


def test_the_plan_keeps_the_name_and_role_and_drops_the_value_and_hmo_url() -> None:
    row = repair.plan_target(QID, CLAIM, CONTROL, FIELD, _entity(), _HISTORY)

    assert row["status"] == "ready", row["problems"]
    after = row["after"]
    assert after["mainsnak"] == {"snaktype": "somevalue", "property": "P3342", "datatype": "wikibase-item"}
    assert after["id"] == CLAIM
    assert [s["datavalue"]["value"] for s in after["qualifiers"]["P1932"]] == [NAME]
    urls = [s["datavalue"]["value"] for s in after["references"][0]["snaks"]["P854"]]
    assert HMO_URL not in urls and len(urls) == 2
    assert row["deleted_qid"] == "Q141953257"


@pytest.mark.parametrize(
    ("entity", "history", "problem"),
    [
        (_entity(_claim(value="Q5")), _HISTORY, "not a deleted item"),
        (_entity(_claim(name="אחר")), _HISTORY, "P1932 name"),
        (_entity(), [*_HISTORY, {"user": "Geagea", "comment": "edit"}], "other editors"),
        (_entity(), [{"user": "Someone", "comment": "create"}], "creator"),
        ({"id": QID, "lastrevid": 1, "claims": {}}, _HISTORY, "absent"),
    ],
)
def test_the_plan_blocks_a_target_that_is_not_the_reviewed_claim(entity, history, problem) -> None:
    row = repair.plan_target(QID, CLAIM, CONTROL, FIELD, entity, history)

    assert row["status"] == "blocked"
    assert any(problem in text for text in row["problems"])
    assert "after" not in row


class _Gateway:
    def __init__(self, entity, *, after=None, reject=False):
        self.entity, self.after, self.reject = entity, after, reject
        self.writes = []

    async def fetch(self, qid):
        return deepcopy(self.after if self.writes and self.after else self.entity)

    async def assert_allowed(self, qid):
        return None

    async def write(self, qid, revision, claims):
        if self.reject:
            raise WriteRejectedError("rejected (maxlag)", code="maxlag")
        self.writes.append((qid, revision, claims))
        return revision + 1


def _ready_row():
    return repair.plan_target(QID, CLAIM, CONTROL, FIELD, _entity(), _HISTORY)


def _expected_after(row):
    entity = _entity(revision=101)
    entity["claims"]["P3342"] = [deepcopy(row["after"])]
    return entity


def test_execute_verifies_the_complete_result() -> None:
    row = _ready_row()
    gateway = _Gateway(_entity(), after=_expected_after(row))

    receipt = asyncio.run(repair.execute_row(row, gateway))

    assert receipt["status"] == "verified"
    assert gateway.writes == [(QID, 100, [row["after"]])]


def test_execute_does_not_write_when_the_item_changed() -> None:
    gateway = _Gateway(_entity(revision=101))

    receipt = asyncio.run(repair.execute_row(_ready_row(), gateway))

    assert receipt["status"] == "blocked"
    assert gateway.writes == []


def test_execute_reports_uncertain_when_the_result_differs() -> None:
    row = _ready_row()
    wrong = _expected_after(row)
    wrong["claims"]["P3342"][0]["rank"] = "deprecated"

    receipt = asyncio.run(repair.execute_row(row, _Gateway(_entity(), after=wrong)))

    assert receipt["status"] == "uncertain"


def test_a_rejected_write_is_blocked_not_uncertain() -> None:
    receipt = asyncio.run(repair.execute_row(_ready_row(), _Gateway(_entity(), reject=True)))

    assert receipt["status"] == "blocked"
