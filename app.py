"""应用工厂与入口。

开发：python app.py
生产：use waitress/gunicorn，SCHEDULE_ENV=production 并设置 SCHEDULE_SECRET_KEY
"""

import os
import sqlite3
import mimetypes

from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy.exc import SQLAlchemyError

from config import Config
from csrftoken import init_csrf
from extensions import db, login_manager
from migrations import ensure_schema

# 站点清单文件需要正确的 MIME 类型
mimetypes.add_type("application/manifest+json", ".webmanifest")


def _wants_json():
    return request.path.startswith("/api/")


def _configure_file_logging(app):
    """可选的文件日志：设置 SCHEDULE_LOG_FILE 后，应用与 werkzeug 的日志写入同一文件。

    后台静默运行时没有控制台，靠这个文件留痕；按 5 MB 轮转，保留 5 份。
    """
    log_file = os.environ.get("SCHEDULE_LOG_FILE")
    if not log_file:
        return
    import logging
    from logging.handlers import RotatingFileHandler

    target = os.path.abspath(log_file)
    directory = os.path.dirname(target)
    if directory:
        os.makedirs(directory, exist_ok=True)

    handler = RotatingFileHandler(
        target, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    )
    handler.setLevel(logging.INFO)

    import re

    ansi_pattern = re.compile(r"\x1b\[[0-9;]*m")

    class _StripAnsi(logging.Filter):
        """日志文件里不要终端颜色码。"""

        def filter(self, record):
            if isinstance(record.msg, str):
                record.msg = ansi_pattern.sub("", record.msg)
            return True

    handler.addFilter(_StripAnsi())

    for logger in (app.logger, logging.getLogger("werkzeug")):
        logger.setLevel(logging.INFO)
        already = any(
            getattr(existing, "baseFilename", None) == target
            for existing in logger.handlers
        )
        if not already:
            logger.addHandler(handler)


def create_app(config_object=Config):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_object)
    if hasattr(config_object, "validate_for_runtime"):
        config_object.validate_for_runtime()

    os.makedirs(app.instance_path, exist_ok=True)

    # 启动脚本用文件锁判断实例是否在运行，并记录 PID
    lock_file = os.environ.get("SCHEDULE_LOCK_FILE")
    if lock_file:
        from runtimelock import acquire

        acquire(lock_file)
    pid_file = os.environ.get("SCHEDULE_PID_FILE")
    if pid_file:
        directory = os.path.dirname(os.path.abspath(pid_file))
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(pid_file, "w", encoding="ascii") as handle:
            handle.write(str(os.getpid()))

    app.json.ensure_ascii = False
    app.json.sort_keys = False

    db.init_app(app)
    login_manager.init_app(app)
    init_csrf(app)

    from staylogin import init_stay_login

    init_stay_login(app)

    from api.tasks import bp as tasks_api
    from services.tasks import ApiError
    from views.pages import bp as main_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(tasks_api)

    @login_manager.user_loader
    def load_user(user_id):
        from models import User

        try:
            return db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None

    @login_manager.unauthorized_handler
    def unauthorized():
        if _wants_json():
            return (
                jsonify(
                    {
                        "error": "unauthenticated",
                        "message": "登录状态已失效，请重新登录",
                    }
                ),
                401,
            )
        flash("登录状态已过期，请重新登录")
        target = request.full_path.rstrip("?") if request.method == "GET" else None
        if target:
            return redirect(url_for("main.login", next=target))
        return redirect(url_for("main.login"))

    @app.errorhandler(ApiError)
    def handle_api_error(error):
        return jsonify(error.to_dict()), error.status

    @app.errorhandler(403)
    def forbidden(_error):
        if _wants_json():
            return (
                jsonify(
                    {
                        "error": "csrf_failed",
                        "message": "表单校验失败，请刷新页面后重试",
                    }
                ),
                403,
            )
        return render_template(
            "error.html", code=403, message="表单校验失败，请刷新页面后重试"
        ), 403

    @app.errorhandler(404)
    def not_found(_error):
        if _wants_json():
            return jsonify({"error": "not_found", "message": "资源不存在"}), 404
        return render_template("error.html", code=404, message="页面不存在"), 404

    @app.errorhandler(410)
    def gone(_error):
        if _wants_json():
            return jsonify({"error": "gone", "message": "资源已删除"}), 410
        return render_template("error.html", code=410, message="内容已删除"), 410

    @app.errorhandler(500)
    def server_error(_error):
        if _wants_json():
            return (
                jsonify({"error": "server_error", "message": "服务器开小差了，请稍后重试"}),
                500,
            )
        return (
            render_template("error.html", code=500, message="服务器开小差了，请稍后重试"),
            500,
        )

    @app.errorhandler(SQLAlchemyError)
    def database_error(error):
        db.session.rollback()
        app.logger.exception("数据库异常: %s", error.__class__.__name__)
        if _wants_json():
            return (
                jsonify({"error": "server_error", "message": "数据库暂时不可用，请稍后重试"}),
                500,
            )
        return (
            render_template("error.html", code=500, message="数据库暂时不可用，请稍后重试"),
            500,
        )

    _configure_file_logging(app)

    if app.config.get("AUTO_MIGRATE", True):
        try:
            ensure_schema(app)
        except Exception:
            app.logger.exception("数据库迁移失败")
            raise

    app.logger.info(
        "application ready port=%s database=%s",
        os.environ.get("SCHEDULE_PORT", "5000"),
        app.config.get("SQLALCHEMY_DATABASE_URI"),
    )

    return app


def __getattr__(name):
    """惰性暴露 app，兼容 flask --app app run；导入模块时不产生副作用。"""
    if name == "app":
        return create_app()
    raise AttributeError(name)


def _sqlite_path(uri):
    prefix = "sqlite:///"
    if not uri.startswith(prefix):
        return None
    return uri[len(prefix):]


def smoke_test(database_uri=None):
    """轻量自检：数据库可读写、旧表齐全。用于部署后冒烟。"""
    uri = database_uri or Config.SQLALCHEMY_DATABASE_URI
    path = _sqlite_path(uri)
    if path is None:
        raise SystemExit("smoke 仅支持 sqlite 数据库")
    con = sqlite3.connect(path)
    try:
        names = {
            row[0]
            for row in con.execute("select name from sqlite_master where type='table'")
        }
        required = {"user", "task", "recurring_task", "task_request"}
        missing = required - names
        if missing:
            raise SystemExit("缺少数据表: %s" % ", ".join(sorted(missing)))
        cols = {row[1] for row in con.execute("PRAGMA table_info(task)")}
        required_cols = {
            "title",
            "notes",
            "scheduled_time",
            "completed_at",
            "version",
        }
        if required_cols - cols:
            raise SystemExit("task 表缺少字段: %s" % ", ".join(sorted(required_cols - cols)))
        print("smoke ok: tables=%d tasks=%d" % (
            len(names),
            con.execute("select count(*) from task").fetchone()[0],
        ))
    finally:
        con.close()


if __name__ == "__main__":
    create_app().run(
        host=os.environ.get("SCHEDULE_HOST", "127.0.0.1"),
        port=int(os.environ.get("SCHEDULE_PORT", "5000")),
        debug=False,
    )
