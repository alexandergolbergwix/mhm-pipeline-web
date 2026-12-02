from scripts.repair_hmo_j9u_viaf_claims import TARGETS, plan_item

_J9U = "987007257211705171"


def _claim(claim_id, value):
    return {"id": claim_id, "mainsnak": {"datavalue": {"value": value}}}


def _entity(**claims):
    return {"id": "Q1187", "lastrevid": 7, "claims": claims}


def test_the_targets_are_the_13_audited_people():
    assert len(TARGETS) == 13 and len({hmo for hmo, _ in TARGETS}) == 13
    assert ("Q1187", _J9U) in TARGETS


def test_the_plan_removes_only_the_exact_wrong_claims():
    entity = _entity(
        P272=[_claim("a", _J9U)],
        P290=[_claim("b", f"https://viaf.org/viaf/{_J9U}"), _claim("c", "https://www.wikidata.org/entity/Q141758224")],
    )
    row = plan_item("Q1187", _J9U, entity)
    assert row["refused"] == [] and row["base_revid"] == 7
    assert [claim["claim_id"] for claim in row["remove"]] == ["a", "b"]


def test_a_missing_or_duplicated_claim_refuses_the_item():
    entity = _entity(P272=[_claim("a", _J9U), _claim("d", _J9U)])
    row = plan_item("Q1187", _J9U, entity)
    assert len(row["refused"]) == 2


def test_a_different_item_is_refused():
    assert plan_item("Q1187", _J9U, {"id": "Q9", "lastrevid": 7, "claims": {}})["refused"]


def test_the_same_as_plan_removes_only_the_wrong_wikidata_link():
    wrong = "https://www.wikidata.org/entity/Q111719671"
    entity = {"id": "Q1181", "lastrevid": 9, "claims": {"P290": [_claim("x", wrong), _claim("y", "https://example.org/k")]}}
    row = plan_item("Q1181", "", entity, same_as=wrong)
    assert row["refused"] == [] and row["wrong_same_as"] == wrong and "wrong_j9u" not in row
    assert [claim["claim_id"] for claim in row["remove"]] == ["x"]
