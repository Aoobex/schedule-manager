"""接口测试：认证、归属、CSRF、幂等、版本冲突、删除后重放。"""

import uuid

from conftest import api_headers, create_task_api, create_user, csrf_token, login


def _day(client, day="2026-12-09"):
    return client.get("/api/tasks?date=" + day)


def test_api_requires_login(client):
    response = client.get("/api/tasks")
    assert response.status_code == 401
    assert response.get_json()["error"] == "unauthenticated"


def test_create_returns_card_and_replay_is_idempotent(auth_client):
    rid = uuid.uuid4().hex
    payload = {
        "title": "  准备会议材料  ",
        "date": "2026-12-09",
        "scheduled_time": "09:30",
        "notes": "会议室 B",
        "request_id": rid,
    }
    first = auth_client.post("/api/tasks", json=payload, headers=api_headers(auth_client))
    assert first.status_code == 201
    task = first.get_json()["task"]
    assert task["title"] == "准备会议材料"
    assert task["scheduled_time"] == "09:30"
    assert task["notes"] == "会议室 B"
    assert task["version"] == 1
    assert task["completed"] is False
    assert task["is_legacy"] is False

    second = auth_client.post("/api/tasks", json=payload, headers=api_headers(auth_client))
    assert second.status_code == 200
    assert second.get_json()["task"]["id"] == task["id"]


def test_same_request_id_with_different_content_conflicts(auth_client):
    rid = uuid.uuid4().hex
    payload = {"title": "A", "date": "2026-12-09", "request_id": rid}
    assert auth_client.post("/api/tasks", json=payload, headers=api_headers(auth_client)).status_code == 201

    changed = dict(payload, title="B")
    response = auth_client.post("/api/tasks", json=changed, headers=api_headers(auth_client))
    assert response.status_code == 409
    assert response.get_json()["error"] == "request_conflict"


def test_validation_errors_are_reported_per_field(auth_client):
    response = auth_client.post(
        "/api/tasks",
        json={"title": "   ", "date": "2026-13-01"},
        headers=api_headers(auth_client),
    )
    assert response.status_code == 422
    payload = response.get_json()
    assert set(payload["fields"]) == {"title", "date", "request_id"}

    response = auth_client.post(
        "/api/tasks",
        json={"title": "x" * 121, "date": "2026-12-09", "request_id": uuid.uuid4().hex},
        headers=api_headers(auth_client),
    )
    assert response.status_code == 422
    assert "title" in response.get_json()["fields"]


def test_csrf_token_required(auth_client):
    response = auth_client.post(
        "/api/tasks",
        json={"title": "无令牌", "date": "2026-12-09", "request_id": uuid.uuid4().hex},
    )
    assert response.status_code == 403
    assert response.get_json()["error"] == "csrf_failed"


def test_patch_updates_fields_and_bumps_version(auth_client):
    created = create_task_api(auth_client, title="初稿").get_json()["task"]
    response = auth_client.patch(
        f"/api/tasks/{created['id']}",
        json={"version": created["version"], "title": "定稿", "notes": "已确认"},
        headers=api_headers(auth_client),
    )
    assert response.status_code == 200
    task = response.get_json()["task"]
    assert task["title"] == "定稿"
    assert task["notes"] == "已确认"
    assert task["version"] == created["version"] + 1


def test_patch_reschedule_changes_day_counts(auth_client):
    created = create_task_api(auth_client, title="改期任务").get_json()["task"]
    auth_client.patch(
        f"/api/tasks/{created['id']}",
        json={"version": created["version"], "date": "2026-12-10"},
        headers=api_headers(auth_client),
    )
    old_day = _day(auth_client, "2026-12-09").get_json()
    new_day = _day(auth_client, "2026-12-10").get_json()
    assert old_day["counts"]["total"] == 0
    assert new_day["counts"]["total"] == 1
    assert new_day["tasks"][0]["date"] == "2026-12-10"


def test_patch_stale_version_conflicts_with_current_task(auth_client):
    created = create_task_api(auth_client, title="并发").get_json()["task"]
    auth_client.patch(
        f"/api/tasks/{created['id']}",
        json={"version": created["version"], "title": "第一改"},
        headers=api_headers(auth_client),
    )
    stale = auth_client.patch(
        f"/api/tasks/{created['id']}",
        json={"version": created["version"], "title": "第二改"},
        headers=api_headers(auth_client),
    )
    assert stale.status_code == 409
    payload = stale.get_json()
    assert payload["error"] == "version_conflict"
    assert payload["task"]["title"] == "第一改"
    assert payload["task"]["version"] == created["version"] + 1


def test_noop_patch_keeps_version(auth_client):
    created = create_task_api(auth_client, title="不变").get_json()["task"]
    response = auth_client.patch(
        f"/api/tasks/{created['id']}",
        json={"version": created["version"], "title": "不变"},
        headers=api_headers(auth_client),
    )
    assert response.status_code == 200
    assert response.get_json()["task"]["version"] == created["version"]


def test_completion_sets_time_once_then_restore(auth_client):
    created = create_task_api(auth_client, title="打卡").get_json()["task"]
    first = auth_client.put(
        f"/api/tasks/{created['id']}/completion",
        json={"version": created["version"], "completed": True},
        headers=api_headers(auth_client),
    )
    assert first.status_code == 200
    completed = first.get_json()["task"]
    assert completed["completed"] is True
    assert completed["completed_at"].endswith("Z")
    assert completed["version"] == created["version"] + 1

    repeat = auth_client.put(
        f"/api/tasks/{created['id']}/completion",
        json={"version": completed["version"], "completed": True},
        headers=api_headers(auth_client),
    )
    assert repeat.status_code == 200
    again = repeat.get_json()["task"]
    assert again["completed_at"] == completed["completed_at"]
    assert again["version"] == completed["version"]

    restore = auth_client.put(
        f"/api/tasks/{created['id']}/completion",
        json={"version": again["version"], "completed": False},
        headers=api_headers(auth_client),
    )
    restored = restore.get_json()["task"]
    assert restored["completed"] is False
    assert restored["completed_at"] is None
    assert restored["version"] == again["version"] + 1

    stale = auth_client.put(
        f"/api/tasks/{created['id']}/completion",
        json={"version": created["version"], "completed": False},
        headers=api_headers(auth_client),
    )
    assert stale.status_code == 409


def test_delete_requires_version_and_blocks_late_replay(auth_client, app):
    rid = uuid.uuid4().hex
    created = create_task_api(auth_client, title="待删除", request_id=rid).get_json()["task"]

    missing = auth_client.delete(f"/api/tasks/{created['id']}", headers=api_headers(auth_client))
    assert missing.status_code == 422

    stale = auth_client.delete(
        f"/api/tasks/{created['id']}",
        headers={**api_headers(auth_client), "If-Match": "99"},
    )
    assert stale.status_code == 409

    deleted = auth_client.delete(
        f"/api/tasks/{created['id']}",
        headers={**api_headers(auth_client), "If-Match": str(created["version"])},
    )
    assert deleted.status_code == 204

    day = _day(auth_client).get_json()
    assert day["counts"]["total"] == 0

    replay = auth_client.post(
        "/api/tasks",
        json={"title": "待删除", "date": "2026-12-09", "request_id": rid},
        headers=api_headers(auth_client),
    )
    assert replay.status_code == 410
    assert replay.get_json()["error"] == "task_deleted"


def test_other_user_cannot_read_or_modify(auth_client, client, app):
    created = create_task_api(auth_client, title="私有任务").get_json()["task"]
    bob_id = create_user(app, username="bob")
    login(client, app, username="bob")
    other = client.get("/api/tasks?date=2026-12-09").get_json()
    assert other["counts"]["total"] == 0

    assert (
        client.patch(
            f"/api/tasks/{created['id']}",
            json={"version": created["version"], "title": "改别人的"},
            headers=api_headers(client),
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/tasks/{created['id']}",
            headers={**api_headers(client), "If-Match": str(created["version"])},
        ).status_code
        == 404
    )
    assert bob_id


def test_day_endpoint_sorts_and_counts(auth_client):
    create_task_api(auth_client, title="下午", scheduled_time="18:00").get_json()
    create_task_api(auth_client, title="上午", scheduled_time="08:00").get_json()
    create_task_api(auth_client, title="未定时").get_json()

    payload = _day(auth_client).get_json()
    assert [t["title"] for t in payload["tasks"]] == ["上午", "下午", "未定时"]
    assert payload["counts"] == {"pending": 3, "completed": 0, "total": 3}
    assert payload["date"] == "2026-12-09"


def test_month_summary_endpoint(auth_client):
    create_task_api(auth_client, title="十二月", date="2026-12-15").get_json()
    response = auth_client.get("/api/tasks/summary?month=2026-12")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["days"]["2026-12-15"]["pending"] == 1
    assert payload["totals"]["pending"] >= 1

    bad = auth_client.get("/api/tasks/summary?month=2026-13")
    assert bad.status_code == 422
