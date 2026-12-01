import pytest
from app.models.item_override import WikidataItemOverride
from app.models.user import User
from sqlalchemy import select

ENDPOINT = "/api/runs/{run_id}/wikidata-studio/admin/item-approval"
LOCAL_ID = "QDraft_ADMIN_APPROVAL_TEST"


@pytest.mark.asyncio
async def test_item_approval_is_admin_only_and_sets_the_flag(sample_run, db_session):
    client = sample_run["client"]
    url = ENDPOINT.format(run_id=sample_run["run_id"])
    body = {"local_ids": [LOCAL_ID], "approved": True}

    assert (await client.post(url, json=body)).status_code == 403

    user = await db_session.get(User, sample_run["user_id"])
    user.role = "admin"
    await db_session.commit()

    response = await client.post(url, json=body)
    assert response.status_code == 200
    assert response.json()["local_ids"] == [LOCAL_ID]

    row = (await db_session.execute(select(WikidataItemOverride).where(
        WikidataItemOverride.run_id == sample_run["run_id"],
        WikidataItemOverride.local_id == LOCAL_ID,
    ))).scalar_one()
    assert row.approved is True


@pytest.mark.asyncio
async def test_item_approval_rejects_more_than_ten_items(sample_run, db_session):
    client = sample_run["client"]
    user = await db_session.get(User, sample_run["user_id"])
    user.role = "admin"
    await db_session.commit()
    url = ENDPOINT.format(run_id=sample_run["run_id"])
    body = {"local_ids": [f"QDraft_X_{i}" for i in range(11)], "approved": True}

    assert (await client.post(url, json=body)).status_code == 422
