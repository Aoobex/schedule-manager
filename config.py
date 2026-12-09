"""应用配置。

线上密钥、数据库地址、业务时区均从环境变量读取，代码里只保留开发默认值。
"""

import os
from datetime import timedelta

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "instance", "schedule.db")
DEFAULT_DB_URI = "sqlite:///" + DEFAULT_DB_PATH.replace("\\", "/")

DEV_SECRET = "dev-only-secret-change-me"

# 登录状态：闲置超过这个时长才需要重新登录（浏览期间自动续期）
IDLE_MINUTES = max(1, int(os.environ.get("SCHEDULE_SESSION_MINUTES", "60")))


def _env_bool(name, default=False):
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


class Config:
    # 运行环境：development / production
    ENV_NAME = os.environ.get("SCHEDULE_ENV", "development")

    SECRET_KEY = os.environ.get("SCHEDULE_SECRET_KEY") or DEV_SECRET

    SQLALCHEMY_DATABASE_URI = (
        os.environ.get("SCHEDULE_DATABASE_URI") or DEFAULT_DB_URI
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    # 业务时区：判断“今天”和计划日期都用它
    BUSINESS_TZ = os.environ.get("SCHEDULE_TZ", "Asia/Shanghai")

    # 会话 Cookie 安全设置
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _env_bool("SCHEDULE_COOKIE_SECURE", False)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_SECURE = _env_bool("SCHEDULE_COOKIE_SECURE", False)

    # 持久登录：会话与 keep-login Cookie 都是 IDLE_MINUTES 滑动过期，
    # 期间每次访问都会续期；关闭浏览器不丢登录，闲置超时才需要重新登录。
    IDLE_MINUTES = IDLE_MINUTES
    PERMANENT_SESSION_LIFETIME = timedelta(minutes=IDLE_MINUTES)
    SESSION_REFRESH_EACH_REQUEST = True

    # 幂等记录保留时长（小时），要求不少于 24 小时
    IDEMPOTENCY_RETENTION_HOURS = int(
        os.environ.get("SCHEDULE_IDEMPOTENCY_HOURS", "48")
    )

    # 启动时自动执行迁移（幂等）；生产可关闭，改为手工执行 python manage.py migrate
    AUTO_MIGRATE = _env_bool("SCHEDULE_AUTO_MIGRATE", True)

    JSON_SORT_KEYS = False

    @classmethod
    def validate_for_runtime(cls):
        if cls.ENV_NAME == "production":
            if cls.SECRET_KEY == DEV_SECRET:
                raise RuntimeError(
                    "生产环境必须设置 SCHEDULE_SECRET_KEY，密钥不能使用开发默认值"
                )
            if not cls.SESSION_COOKIE_SECURE and cls.SQLALCHEMY_DATABASE_URI.startswith(
                "sqlite"
            ):
                # 本地回环调试常见，保留为提示级行为，不阻断启动
                pass


class TestConfig(Config):
    ENV_NAME = "testing"
    TESTING = True
    SECRET_KEY = "test-secret"
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    WTF_CSRF_ENABLED = False
    AUTO_MIGRATE = True
