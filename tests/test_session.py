"""登录持久化与闲置超时：持久 Cookie、跨浏览器恢复、滑动续期、过期跳转。"""

import time
from datetime import timedelta

from app import create_app
from conftest import csrf_token, make_test_config


def login_with(client, next_url=None, username="alice", password="pw123456"):
    token = csrf_token(client)
    data = {"username": username, "password": password, "csrf_token": token}
    if next_url:
        data["next"] = next_url
    return client.post("/login", data=data, follow_redirects=False)


def _set_cookies(response):
    return response.headers.getlist("Set-Cookie")


def test_login_sets_persistent_cookies(app, user_id):
    client = app.test_client()
    response = login_with(client)
    cookies = _set_cookies(response)
    session_cookie = next((c for c in cookies if c.startswith("session=")), "")
    stay_cookie = next((c for c in cookies if c.startswith("stay_token=")), "")

    assert session_cookie, cookies
    assert stay_cookie, cookies
    # 带过期时间：关闭浏览器后 Cookie 不会消失
    assert "Expires=" in session_cookie
    assert "Expires=" in stay_cookie
    assert "Max-Age=3600" in stay_cookie
    assert "HttpOnly" in session_cookie
    assert "HttpOnly" in stay_cookie
    assert "SameSite=Lax" in session_cookie or "samesite=Lax" in session_cookie
    assert "SameSite=Lax" in stay_cookie or "samesite=Lax" in stay_cookie


def test_closing_browser_keeps_login_via_session_cookie(app, user_id):
    client = app.test_client()
    login_with(client)
    cookie = client.get_cookie("session")
    assert cookie is not None

    # 模拟关掉浏览器后重开：新客户端只带上原来的会话 Cookie
    fresh = app.test_client()
    fresh.set_cookie("session", cookie.value, domain="localhost")
    response = fresh.get("/tasks")
    assert response.status_code == 200
    assert "日期工作台" in response.get_data(as_text=True)


def test_closing_browser_keeps_login_without_session_cookie(app, user_id):
    client = app.test_client()
    login_with(client)
    stay = client.get_cookie("stay_token")
    assert stay is not None

    # 浏览器丢掉会话 Cookie（例如只保留持久 Cookie）时也能恢复登录
    fresh = app.test_client()
    fresh.set_cookie("stay_token", stay.value, domain="localhost")
    response = fresh.get("/tasks")
    assert response.status_code == 200


def test_expired_stay_cookie_is_rejected(app, user_id):
    client = app.test_client()
    login_with(client)
    stay = client.get_cookie("stay_token")
    fresh = app.test_client()
    # 伪造过期令牌：直接篡改签名后的载荷不可行，改用短生命周期实例验证（见下个用例）
    fresh.set_cookie("stay_token", stay.value + "broken", domain="localhost")
    response = fresh.get("/tasks")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_unauthorized_redirects_to_login_and_remembers_target(app):
    client = app.test_client()
    response = client.get("/tasks?date=2026-12-09")
    assert response.status_code == 302
    location = response.headers["Location"]
    assert "/login" in location and "next=" in location

    page = client.get(location)
    assert page.status_code == 200
    assert "登录状态已过期" in page.get_data(as_text=True)


def test_login_returns_to_requested_page(app, user_id):
    client = app.test_client()
    response = login_with(client, next_url="/calendar?year=2026&month=12")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/calendar?year=2026&month=12")


def test_login_ignores_external_next(app, user_id):
    client = app.test_client()
    for bad in ("https://evil.example/x", "//evil.example/x", "/login?next=/tasks"):
        response = login_with(client, next_url=bad)
        assert response.headers["Location"].endswith("/tasks"), bad


def test_idle_timeout_defaults_and_meta(app, auth_client):
    assert app.config["IDLE_MINUTES"] == 60
    assert app.config["PERMANENT_SESSION_LIFETIME"] == timedelta(minutes=60)
    assert app.config["SESSION_REFRESH_EACH_REQUEST"] is True

    html = auth_client.get("/tasks").get_data(as_text=True)
    assert 'name="idle-timeout" content="3600"' in html


def test_activity_refreshes_session_and_stay_cookie(app, auth_client):
    first = auth_client.get("/tasks")
    assert first.status_code == 200
    cookies = _set_cookies(first)
    # 每次请求都会重新签发，形成滑动过期
    assert any(c.startswith("session=") for c in cookies)
    assert any(c.startswith("stay_token=") for c in cookies)


def test_logout_clears_login(app, auth_client):
    response = auth_client.get("/logout")
    cookies = _set_cookies(response)
    assert any(c.startswith("stay_token=") and "Expires=Thu, 01 Jan 1970" in c for c in cookies)

    after = auth_client.get("/tasks")
    assert after.status_code == 302
    assert "/login" in after.headers["Location"]


def test_idle_timeout_expires_session_and_stay_cookie(tmp_path):
    base = make_test_config(tmp_path / "short.db")

    class ShortIdleConfig(base):
        PERMANENT_SESSION_LIFETIME = timedelta(seconds=2)
        STAY_COOKIE_MAX_AGE_SECONDS = 2

    application = create_app(ShortIdleConfig)
    with application.app_context():
        from extensions import db
        from models import User

        user = User(username="alice")
        user.set_password("pw123456")
        db.session.add(user)
        db.session.commit()

    client = application.test_client()
    login_with(client)
    assert client.get("/tasks").status_code == 200

    # 停止活动超过有效期：会话与保持登录 Cookie 都失效，需要重新登录
    time.sleep(3.2)
    expired = client.get("/tasks")
    assert expired.status_code == 302
    assert "/login" in expired.headers["Location"]
