"""测试夹具：临时 SQLite 库、账号、CSRF 令牌与请求助手。"""

import os
import sys

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app import create_app  # noqa: E402
from config import Config  # noqa: E402
from extensions import db  # noqa: E402
from models import User  # noqa: E402


def make_test_config(db_path):
    class TestConfig(Config):
        ENV_NAME = "testing"
        TESTING = True
        SECRET_KEY = "test-secret"
        SQLALCHEMY_DATABASE_URI = "sqlite:///" + str(db_path).replace("\\", "/")
        AUTO_MIGRATE = True
        IDEMPOTENCY_RETENTION_HOURS = 48

    return TestConfig


@pytest.fixture()
def app(tmp_path):
    application = create_app(make_test_config(tmp_path / "test.db"))
    # 不长期持有 app context：否则 Flask 的 g 会跨请求复用，
    # 让“已登录”状态泄漏到后续匿名请求，测不出真实的 401/302 行为
    yield application
    with application.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


def csrf_token(client):
    with client.session_transaction() as session:
        token = session.get("_csrf_token")
    if token:
        return token
    client.get("/login")
    with client.session_transaction() as session:
        return session.get("_csrf_token")


def create_user(app, username="alice", password="pw123456", role="user"):
    with app.app_context():
        user = User(username=username, role=role)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        return user.id


def login(client, app, username="alice", password="pw123456"):
    token = csrf_token(client)
    response = client.post(
        "/login",
        data={"username": username, "password": password, "csrf_token": token},
        follow_redirects=False,
    )
    assert response.status_code in (302, 303), response.status_code
    return response


@pytest.fixture()
def user_id(app):
    return create_user(app)


@pytest.fixture()
def auth_client(client, app, user_id):
    login(client, app)
    return client


def api_headers(client):
    return {"X-CSRF-Token": csrf_token(client)}


def create_task_api(client, **overrides):
    payload = {
        "title": "写周报",
        "date": "2026-12-09",
        "request_id": __import__("uuid").uuid4().hex,
    }
    payload.update(overrides)
    response = client.post("/api/tasks", json=payload, headers=api_headers(client))
    return response
