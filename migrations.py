"""版本化数据库迁移。

不依赖 Alembic，按 schema_migration 表记录已应用版本，逐个执行幂等 DDL。
空库与旧库（仅含 user/task/recurring_task）都能反复执行。
"""

from datetime import datetime, timezone

from sqlalchemy import text

from extensions import db

SCHEMA_TABLE = "schema_migration"


def _utc_now_iso():
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _columns(conn, table):
    rows = conn.exec_driver_sql("PRAGMA table_info(%s)" % table).fetchall()
    return [row[1] for row in rows]


def _index_names(conn, table):
    rows = conn.exec_driver_sql("PRAGMA index_list(%s)" % table).fetchall()
    return [row[1] for row in rows]


def _add_column_if_missing(conn, table, column, ddl_type):
    if column not in _columns(conn, table):
        conn.exec_driver_sql(
            "ALTER TABLE %s ADD COLUMN %s %s" % (table, column, ddl_type)
        )
        return True
    return False


def _migration_0001(conn):
    """任务表扩展字段、完成状态归一、组合索引。"""
    added = []
    for column, ddl_type in (
        ("title", "TEXT"),
        ("notes", "TEXT"),
        ("scheduled_time", "TIME"),
        ("completed_at", "DATETIME"),
        ("version", "INTEGER NOT NULL DEFAULT 1"),
    ):
        if _add_column_if_missing(conn, "task", column, ddl_type):
            added.append(column)

    # 历史记录的空完成状态按待办处理
    conn.exec_driver_sql("UPDATE task SET completed = 0 WHERE completed IS NULL")
    # 版本号补默认值
    conn.exec_driver_sql("UPDATE task SET version = 1 WHERE version IS NULL")
    # 空字符串描述按空串处理，避免 NOT NULL 旧数据异常
    conn.exec_driver_sql("UPDATE task SET description = '' WHERE description IS NULL")

    if "ix_task_user_date_completed" not in _index_names(conn, "task"):
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_task_user_date_completed "
            "ON task (user_id, date, completed)"
        )
    return {"added_columns": added}


def _migration_0002(conn):
    """创建幂等记录表。"""
    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS task_request (
            id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES user (id),
            request_id VARCHAR(64) NOT NULL,
            payload_hash VARCHAR(64) NOT NULL,
            task_id INTEGER,
            status VARCHAR(16) NOT NULL DEFAULT 'created',
            created_at DATETIME NOT NULL,
            expires_at DATETIME NOT NULL
        )
        """
    )
    indexes = _index_names(conn, "task_request")
    if "uq_task_request_user_req" not in indexes:
        conn.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_task_request_user_req "
            "ON task_request (user_id, request_id)"
        )
    if "ix_task_request_task_id" not in indexes:
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_task_request_task_id "
            "ON task_request (task_id)"
        )
    if "ix_task_request_expires_at" not in indexes:
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_task_request_expires_at "
            "ON task_request (expires_at)"
        )
    return {}


MIGRATIONS = (
    (1, "task_fields_and_index", _migration_0001),
    (2, "task_request_table", _migration_0002),
)


def _ensure_schema_table(conn):
    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS schema_migration (
            version INTEGER NOT NULL PRIMARY KEY,
            name VARCHAR(120) NOT NULL,
            applied_at VARCHAR(40) NOT NULL
        )
        """
    )


def applied_versions(conn=None):
    own = conn is None
    if own:
        with db.engine.connect() as conn:
            _ensure_schema_table(conn)
            conn.commit()
            rows = conn.exec_driver_sql(
                "SELECT version FROM schema_migration ORDER BY version"
            ).fetchall()
        return [row[0] for row in rows]
    _ensure_schema_table(conn)
    rows = conn.exec_driver_sql(
        "SELECT version FROM schema_migration ORDER BY version"
    ).fetchall()
    return [row[0] for row in rows]


def pending_versions():
    done = set(applied_versions())
    return [(v, n) for v, n, _ in MIGRATIONS if v not in done]


def ensure_schema(app):
    """补齐表结构并执行未应用的迁移，返回执行报告。"""
    with app.app_context():
        db.create_all()
        report = {"applied": [], "skipped": [], "added_columns": []}
        with db.engine.begin() as conn:
            _ensure_schema_table(conn)
            done = {
                row[0]
                for row in conn.exec_driver_sql(
                    "SELECT version FROM schema_migration"
                ).fetchall()
            }
            for version, name, fn in MIGRATIONS:
                if version in done:
                    report["skipped"].append({"version": version, "name": name})
                    continue
                detail = fn(conn) or {}
                report["added_columns"].extend(detail.get("added_columns", []))
                conn.exec_driver_sql(
                    "INSERT INTO schema_migration (version, name, applied_at) "
                    "VALUES (?, ?, ?)",
                    (version, name, _utc_now_iso()),
                )
                report["applied"].append({"version": version, "name": name})
        return report


def current_version(app):
    with app.app_context():
        versions = applied_versions()
        return versions[-1] if versions else 0
