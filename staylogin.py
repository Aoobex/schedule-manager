"""持久登录 Cookie（“保持登录”）。

浏览器关掉后仍保持登录；Cookie 里带签名时间戳，每次请求都会重新签发，
闲置超过 ``IDLE_MINUTES``（默认 60 分钟）就失效。服务端校验时间戳，
不依赖浏览器是否遵守 Cookie 的 Expires。

会话本身也是永久会话（同样 60 分钟滑动过期），“保持登录”Cookie 负责在
浏览器丢掉会话 Cookie 后恢复登录。
"""

from flask import current_app, request, session
from flask_login import current_user, login_user
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from extensions import db

COOKIE_NAME = "stay_token"
SALT = "schedule-stay-login-v1"
_INVALID_FLAG = "schedule.stay_cookie_invalid"


def _serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt=SALT)


def max_age_seconds():
    override = current_app.config.get("STAY_COOKIE_MAX_AGE_SECONDS")
    if override:
        return int(override)
    minutes = int(current_app.config.get("IDLE_MINUTES", 60))
    return max(60, minutes * 60)


def _secure():
    return bool(current_app.config.get("SESSION_COOKIE_SECURE", False))


def set_stay_cookie(response, user):
    token = _serializer().dumps({"uid": user.id})
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=max_age_seconds(),
        httponly=True,
        samesite="Lax",
        secure=_secure(),
        path="/",
    )


def clear_stay_cookie(response):
    response.delete_cookie(COOKIE_NAME, path="/")


def _restore_user():
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return
    try:
        data = _serializer().loads(token, max_age=max_age_seconds())
    except (BadSignature, SignatureExpired):
        request.environ[_INVALID_FLAG] = "1"
        return

    from models import User

    uid = data.get("uid") if isinstance(data, dict) else None
    user = db.session.get(User, uid) if uid else None
    if user is None:
        request.environ[_INVALID_FLAG] = "1"
        return

    login_user(user, remember=False, fresh=False)
    session.permanent = True


def init_stay_login(app):
    @app.before_request
    def _stay_login_before_request():
        if current_user.is_authenticated:
            return None
        if request.path.startswith("/static/"):
            return None
        _restore_user()
        return None

    @app.after_request
    def _stay_login_after_request(response):
        if request.path.startswith("/static/"):
            return response
        if current_user.is_authenticated:
            # 每次访问都重新签发，形成 60 分钟滑动过期
            set_stay_cookie(response, current_user)
        elif request.environ.get(_INVALID_FLAG):
            clear_stay_cookie(response)
        return response
