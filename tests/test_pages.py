"""页面与旧功能回归：登录、工作台、月历、循环打卡、管理员。"""

from conftest import create_user, csrf_token, login


def test_index_is_public(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "日程管理系统" in response.get_data(as_text=True)


def test_login_redirects_to_workbench(client, app, user_id):
    response = login(client, app)
    assert response.headers["Location"].endswith("/tasks")


def test_workbench_renders_shell(client, app, user_id):
    login(client, app)
    response = client.get("/tasks?date=2026-12-09")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'name="csrf-token"' in html
    assert "新增任务" in html
    assert "2026-12-09" in html
    assert "workbench.js" in html


def test_workbench_invalid_date_falls_back_to_today(client, app, user_id):
    login(client, app)
    response = client.get("/tasks?date=2026-99-99")
    assert response.status_code == 200
    assert "日期参数不合法" in response.get_data(as_text=True)


def test_dashboard_shows_today_counts(client, app, user_id):
    login(client, app)
    response = client.get("/dashboard")
    assert response.status_code == 200
    assert "日期工作台" in response.get_data(as_text=True)


def test_legacy_calendar_and_add_task(client, app, user_id):
    login(client, app)
    assert client.get("/calendar?year=2026&month=12").status_code == 200

    token = csrf_token(client)
    response = client.post(
        "/add_task",
        data={"date": "2026-12-09", "description": "旧表单添加", "csrf_token": token},
    )
    assert response.status_code == 302
    assert "year=2026" in response.headers["Location"]

    tasks = client.get("/get_tasks/2026-12-09").get_json()["tasks"]
    assert tasks[0]["description"] == "旧表单添加"
    assert tasks[0]["completed"] is False


def test_legacy_get_tasks_invalid_date_returns_empty(client, app, user_id):
    login(client, app)
    assert client.get("/get_tasks/not-a-date").get_json()["tasks"] == []


def test_recurring_checkin_requires_post_and_csrf(client, app, user_id):
    login(client, app)
    token = csrf_token(client)
    client.post(
        "/add_recurring",
        data={"type": "daily", "description": "喝水", "csrf_token": token},
    )
    page = client.get("/recurring")
    assert page.status_code == 200
    assert "喝水" in page.get_data(as_text=True)

    from extensions import db
    from models import RecurringTask

    with app.app_context():
        task_id = RecurringTask.query.first().id

    # GET 不再写数据
    assert client.get(f"/complete_recurring/{task_id}").status_code == 405

    done = client.post(
        f"/complete_recurring/{task_id}",
        data={"csrf_token": token},
    )
    assert done.status_code == 302

    with app.app_context():
        assert db.session.get(RecurringTask, task_id).last_completed is not None


def test_form_post_without_csrf_is_rejected(client, app, user_id):
    login(client, app)
    response = client.post(
        "/add_recurring", data={"type": "daily", "description": "无令牌"}
    )
    assert response.status_code == 403


def test_admin_page_requires_admin(client, app, user_id):
    login(client, app)
    assert client.get("/admin").status_code == 302


def test_admin_can_change_role(client, app):
    admin_id = create_user(app, username="root", role="admin")
    target_id = create_user(app, username="bob")
    login(client, app, username="root")
    response = client.get("/admin")
    assert response.status_code == 200

    token = csrf_token(client)
    changed = client.post(
        f"/admin/change_role/{target_id}",
        data={"role": "admin", "csrf_token": token},
    )
    assert changed.status_code == 302

    from extensions import db
    from models import User

    with app.app_context():
        assert db.session.get(User, target_id).role == "admin"
        assert db.session.get(User, admin_id).role == "admin"

    # 不能修改自己的角色
    client.post(
        f"/admin/change_role/{admin_id}",
        data={"role": "user", "csrf_token": token},
    )
    with app.app_context():
        assert db.session.get(User, admin_id).role == "admin"


def test_change_password(client, app, user_id):
    login(client, app)
    token = csrf_token(client)
    response = client.post(
        "/change_password",
        data={
            "current_password": "pw123456",
            "new_password": "newpw123",
            "csrf_token": token,
        },
    )
    assert response.status_code == 302
    client.get("/logout")

    fresh = app.test_client()
    assert login(fresh, app, password="newpw123").status_code == 302


def test_unknown_page_returns_404_page(client):
    response = client.get("/no-such-page")
    assert response.status_code == 404
    assert "页面不存在" in response.get_data(as_text=True)


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.get_json()["status"] == "ok"
