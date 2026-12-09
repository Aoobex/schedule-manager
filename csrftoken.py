"""轻量 CSRF 保护。

会话中保存一个随机令牌，模板通过 csrf_token() 渲染到 meta 与隐藏域，
写请求需要带 X-CSRF-Token 头或 csrf_token 字段。令牌不一致直接 403。
"""

import hmac
import secrets

from flask import abort, current_app, request, session
from markupsafe import Markup

SESSION_KEY = "_csrf_token"
SAFE_METHODS = ("GET", "HEAD", "OPTIONS", "TRACE")
WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")


def get_csrf_token():
    token = session.get(SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        session[SESSION_KEY] = token
    return token


def csrf_field():
    return Markup(
        '<input type="hidden" name="csrf_token" value="%s">' % get_csrf_token()
    )


def _submitted_token():
    token = request.headers.get("X-CSRF-Token") or request.headers.get("X-CSRFToken")
    if token:
        return token
    if request.form:
        token = request.form.get("csrf_token")
        if token:
            return token
    payload = request.get_json(silent=True)
    if isinstance(payload, dict) and isinstance(payload.get("csrf_token"), str):
        return payload["csrf_token"]
    return None


def validate_csrf():
    """before_request 钩子：所有写请求校验令牌。"""
    if request.method not in WRITE_METHODS:
        return None
    expected = session.get(SESSION_KEY)
    submitted = _submitted_token()
    if not expected or not submitted or not hmac.compare_digest(expected, submitted):
        abort(403)
    return None


def init_csrf(app):
    app.before_request(validate_csrf)
    app.jinja_env.globals["csrf_token"] = get_csrf_token
    app.jinja_env.globals["csrf_field"] = csrf_field
