"""迁移与备份测试：旧库升级、重复执行、长描述与完成状态保留。"""

import os
import sqlite3

from app import create_app
from config import Config


LEGACY_SCHEMA = """
CREATE TABLE user (
    id INTEGER NOT NULL PRIMARY KEY,
    username VARCHAR(80) NOT NULL UNIQUE,
    password_hash VARCHAR(128) NOT NULL,
    role VARCHAR(20)
);
CREATE TABLE task (
    id INTEGER NOT NULL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES user (id),
    date DATE NOT NULL,
    description TEXT NOT NULL,
    completed BOOLEAN
);
CREATE TABLE recurring_task (
    id INTEGER NOT NULL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES user (id),
    type VARCHAR(20) NOT NULL,
    description TEXT NOT NULL,
    last_completed DATE
);
"""


def _build_legacy_db(path):
    con = sqlite3.connect(path)
    con.executescript(LEGACY_SCHEMA)
    con.execute(
        "INSERT INTO user (id, username, password_hash, role) VALUES (1, 'legacy', 'x', 'user')"
    )
    long_text = "旧任务原文" * 60
    con.execute(
        "INSERT INTO task (id, user_id, date, description, completed) VALUES (1, 1, '2025-09-17', '111', 0)"
    )
    con.execute(
        "INSERT INTO task (id, user_id, date, description, completed) VALUES (2, 1, '2025-09-17', '222', 1)"
    )
    con.execute(
        "INSERT INTO task (id, user_id, date, description, completed) VALUES (3, 1, '2025-09-18', ?, NULL)",
        (long_text,),
    )
    con.execute(
        "INSERT INTO recurring_task (id, user_id, type, description, last_completed) "
        "VALUES (1, 1, 'daily', '打卡', '2025-09-17')"
    )
    con.commit()
    con.close()
    return long_text


def _config_for(path, auto_migrate=True):
    class MigrationConfig(Config):
        ENV_NAME = "testing"
        TESTING = True
        SECRET_KEY = "migration-secret"
        SQLALCHEMY_DATABASE_URI = "sqlite:///" + str(path).replace("\\", "/")
        AUTO_MIGRATE = auto_migrate

    return MigrationConfig


def test_legacy_database_upgrades_in_place(tmp_path):
    db_path = tmp_path / "legacy.db"
    long_text = _build_legacy_db(db_path)

    app = create_app(_config_for(db_path))

    con = sqlite3.connect(db_path)
    try:
        columns = {row[1] for row in con.execute("PRAGMA table_info(task)")}
        assert {"title", "notes", "scheduled_time", "completed_at", "version"} <= columns
        indexes = {row[1] for row in con.execute("PRAGMA index_list(task)")}
        assert "ix_task_user_date_completed" in indexes

        rows = con.execute(
            "select id, description, completed, version, title from task order by id"
        ).fetchall()
        assert rows[0][1] == "111"
        assert rows[0][2] == 0
        assert rows[0][3] == 1
        assert rows[0][4] is None  # 旧任务标题保持空，读取时回退 description
        assert rows[1][2] == 1  # 已完成状态保留
        assert rows[2][1] == long_text  # 长描述完整保留
        assert rows[2][2] == 0  # 空完成状态归一为待办

        versions = [row[0] for row in con.execute("select version from schema_migration order by version")]
        assert versions == [1, 2]
        assert con.execute("select count(*) from task_request").fetchone()[0] == 0
    finally:
        con.close()


def test_migration_is_idempotent(tmp_path):
    db_path = tmp_path / "legacy2.db"
    _build_legacy_db(db_path)
    create_app(_config_for(db_path))
    app = create_app(_config_for(db_path))  # 第二次启动不应重复加列或报错

    from migrations import ensure_schema, pending_versions

    with app.app_context():
        report = ensure_schema(app)
        assert report["applied"] == []
        assert pending_versions() == []


def test_empty_database_initialises(tmp_path):
    app = create_app(_config_for(tmp_path / "fresh.db"))
    with app.app_context():
        from migrations import current_version
        from models import IdempotencyRecord, Task, User

        assert current_version(app) == 2
        assert User.query.count() == 0
        assert Task.query.count() == 0
        assert IdempotencyRecord.query.count() == 0


def test_backup_and_verify_commands(tmp_path, capsys):
    import manage

    db_path = tmp_path / "app.db"
    _build_legacy_db(db_path)
    uri = "sqlite:///" + str(db_path).replace("\\", "/")
    create_app(_config_for(db_path))

    backup_dir = tmp_path / "backups"
    manage.main(["--database", uri, "backup", "--output", str(backup_dir)])
    files = list(backup_dir.glob("schedule-*.db"))
    assert len(files) == 1

    manage.main(["--database", uri, "verify"])
    out = capsys.readouterr().out
    assert "missing_new_columns" in out
    assert '"task": 3' in out or "task" in out

    manage.main(["--database", uri, "smoke"])
    assert "smoke ok" in capsys.readouterr().out

    # 备份可独立打开且数据一致
    con = sqlite3.connect(files[0])
    try:
        assert con.execute("select count(*) from task").fetchone()[0] == 3
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        con.close()
    assert os.path.exists(files[0])
