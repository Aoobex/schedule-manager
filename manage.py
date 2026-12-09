"""运维命令：迁移、备份、恢复、校验、创建管理员、冒烟。

用法示例：
    python manage.py migrate
    python manage.py backup
    python manage.py restore --from backups/schedule-20261209-101500.db
    python manage.py verify
    python manage.py create-admin alice
    python manage.py smoke
"""

import argparse
import json
import os
import shutil
import sqlite3
import sys
from datetime import datetime

from config import BASE_DIR, Config


def _sqlite_path(uri):
    prefix = "sqlite:///"
    if not uri.startswith(prefix):
        raise SystemExit("当前命令仅支持 sqlite 数据库：%s" % uri)
    return uri[len(prefix):]


def build_app(database_uri=None, auto_migrate=False):
    class RuntimeConfig(Config):
        pass

    if database_uri:
        RuntimeConfig.SQLALCHEMY_DATABASE_URI = database_uri
    RuntimeConfig.AUTO_MIGRATE = False

    from app import create_app

    return create_app(RuntimeConfig)


def default_backup_dir():
    return os.path.join(BASE_DIR, "backups")


def cmd_migrate(args):
    uri = args.database or Config.SQLALCHEMY_DATABASE_URI
    path = _sqlite_path(uri)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    app = build_app(uri)
    from migrations import ensure_schema, current_version

    report = ensure_schema(app)
    print(
        json.dumps(
            {
                "database": path,
                "schema_version": current_version(app),
                "applied": report["applied"],
                "skipped": report["skipped"],
                "added_columns": report["added_columns"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def _copy_database(source_path, out_dir, tag):
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = os.path.join(out_dir, "%s-%s.db" % (tag, stamp))
    source_con = sqlite3.connect(source_path)
    target_con = sqlite3.connect(target)
    try:
        source_con.backup(target_con)
    finally:
        target_con.close()
        source_con.close()
    return target


def _table_counts(con):
    counts = {}
    for table in ("user", "task", "recurring_task", "task_request"):
        try:
            counts[table] = con.execute(
                "select count(*) from %s" % table
            ).fetchone()[0]
        except sqlite3.OperationalError:
            counts[table] = None
    return counts


def cmd_reset(args):
    """清空业务数据，保留表结构与迁移版本；执行前自动备份。"""
    uri = args.database or Config.SQLALCHEMY_DATABASE_URI
    path = _sqlite_path(uri)
    if not os.path.exists(path):
        raise SystemExit("数据库不存在：%s" % path)

    con = sqlite3.connect(path)
    try:
        before = _table_counts(con)
        if not args.yes:
            print(
                json.dumps(
                    {
                        "dry_run": True,
                        "database": path,
                        "counts": before,
                        "tasks_only": bool(args.tasks_only),
                        "hint": "确认后加 --yes 执行；执行前会自动备份到 backups/",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        backup = _copy_database(path, args.output or default_backup_dir(), "pre-reset")
        con.execute("DELETE FROM task_request")
        con.execute("DELETE FROM recurring_task")
        con.execute("DELETE FROM task")
        cleared = ["task_request", "recurring_task", "task"]
        if not args.tasks_only:
            con.execute("DELETE FROM user")
            cleared.append("user")
        con.commit()

        # 重置自增序列，让新数据从 1 开始（表不存在时忽略）
        names = "','".join(cleared)
        try:
            con.execute("DELETE FROM sqlite_sequence WHERE name IN ('%s')" % names)
            con.commit()
        except sqlite3.OperationalError:
            pass

        con.execute("VACUUM")
        after = _table_counts(con)

        print(
            json.dumps(
                {
                    "database": path,
                    "backup": backup,
                    "cleared": cleared,
                    "tasks_only": bool(args.tasks_only),
                    "counts_before": before,
                    "counts_after": after,
                    "hint": "打开 /register 重新注册账号；需要管理员可用 manage.py create-admin",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    finally:
        con.close()


def cmd_backup(args):
    uri = args.database or Config.SQLALCHEMY_DATABASE_URI
    source = _sqlite_path(uri)
    if not os.path.exists(source):
        raise SystemExit("数据库不存在：%s" % source)
    out_dir = args.output or default_backup_dir()
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = os.path.join(out_dir, "schedule-%s.db" % stamp)

    source_con = sqlite3.connect(source)
    target_con = sqlite3.connect(target)
    try:
        source_con.backup(target_con)
    finally:
        target_con.close()
        source_con.close()
    print(json.dumps({"backup": target, "size": os.path.getsize(target)}, ensure_ascii=False))


def cmd_restore(args):
    if not os.path.exists(args.source):
        raise SystemExit("备份文件不存在：%s" % args.source)
    target = _sqlite_path(args.database or Config.SQLALCHEMY_DATABASE_URI)
    os.makedirs(os.path.dirname(target), exist_ok=True)

    safety = None
    if os.path.exists(target):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        safety = os.path.join(default_backup_dir(), "pre-restore-%s.db" % stamp)
        os.makedirs(os.path.dirname(safety), exist_ok=True)
        shutil.copy2(target, safety)

    con = sqlite3.connect(args.source)
    dest = sqlite3.connect(target)
    try:
        con.backup(dest)
    finally:
        dest.close()
        con.close()

    check = sqlite3.connect(target)
    try:
        integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
        counts = {
            table: check.execute("select count(*) from %s" % table).fetchone()[0]
            for table in ("user", "task", "recurring_task")
        }
    finally:
        check.close()

    print(
        json.dumps(
            {
                "restored": target,
                "from": os.path.abspath(args.source),
                "pre_restore_backup": safety,
                "integrity_check": integrity,
                "counts": counts,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def cmd_verify(args):
    uri = args.database or Config.SQLALCHEMY_DATABASE_URI
    path = _sqlite_path(uri)
    if not os.path.exists(path):
        raise SystemExit("数据库不存在：%s" % path)

    con = sqlite3.connect(path)
    try:
        tables = [
            row[0]
            for row in con.execute(
                "select name from sqlite_master where type='table' order by name"
            )
        ]
        required = {"user", "task", "recurring_task"}
        missing = required - set(tables)
        columns = {
            row[1]: {"type": row[2], "notnull": bool(row[3]), "default": row[4]}
            for row in con.execute("PRAGMA table_info(task)")
        }
        new_columns = ["title", "notes", "scheduled_time", "completed_at", "version"]
        report = {
            "database": path,
            "tables": tables,
            "missing_tables": sorted(missing),
            "task_columns": columns,
            "missing_new_columns": [c for c in new_columns if c not in columns],
            "indexes": [
                row[1] for row in con.execute("PRAGMA index_list(task)")
            ],
            "counts": {},
            "precheck": {},
        }
        for table in ("user", "task", "recurring_task", "task_request"):
            if table in tables:
                report["counts"][table] = con.execute(
                    "select count(*) from %s" % table
                ).fetchone()[0]

        if "task" in tables:
            report["precheck"] = {
                "null_completed": con.execute(
                    "select count(*) from task where completed is null"
                ).fetchone()[0],
                "long_description": con.execute(
                    "select count(*) from task where length(description) > 120"
                ).fetchone()[0],
                "legacy_rows_without_title": con.execute(
                    "select count(*) from task where title is null"
                ).fetchone()[0],
                "orphan_user_refs": con.execute(
                    "select count(*) from task "
                    "where user_id not in (select id from user)"
                ).fetchone()[0],
                "pk_range": con.execute(
                    "select coalesce(min(id),0), coalesce(max(id),0) from task"
                ).fetchone(),
            }
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        con.close()


def cmd_smoke(args):
    from app import smoke_test

    smoke_test(args.database or Config.SQLALCHEMY_DATABASE_URI)


def cmd_set_password(args):
    """重置已有账号的密码（忘记密码时用）。"""
    import getpass

    from extensions import db
    from models import User

    app = build_app(args.database)
    with app.app_context():
        user = User.query.filter_by(username=args.username).first()
        if user is None:
            raise SystemExit("用户不存在：%s" % args.username)
        password = args.password or getpass.getpass("输入新密码：")
        if not password:
            raise SystemExit("密码不能为空")
        user.set_password(password)
        db.session.commit()
        print(json.dumps({"username": user.username, "password_reset": True}, ensure_ascii=False))


def cmd_create_admin(args):
    from extensions import db
    from models import User

    app = build_app(args.database)
    with app.app_context():
        user = User.query.filter_by(username=args.username).first()
        password = args.password
        if not password:
            import getpass

            password = getpass.getpass("输入密码：")
        if not password:
            raise SystemExit("密码不能为空")
        if user is None:
            user = User(username=args.username, role="admin")
            db.session.add(user)
        user.role = "admin"
        user.set_password(password)
        db.session.commit()
        print(json.dumps({"username": user.username, "role": user.role}, ensure_ascii=False))


def main(argv=None):
    parser = argparse.ArgumentParser(description="日程管理系统运维命令")
    parser.add_argument("--database", help="覆盖数据库地址，例如 sqlite:///path/app.db")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("migrate", help="执行版本化迁移")
    p.set_defaults(func=cmd_migrate)

    p = sub.add_parser("backup", help="生成数据库备份")
    p.add_argument("--output", help="备份目录，默认 backups/")
    p.set_defaults(func=cmd_backup)

    p = sub.add_parser("restore", help="用备份覆盖数据库（先自动保留当前库）")
    p.add_argument("--from", dest="source", required=True, help="备份文件路径")
    p.set_defaults(func=cmd_restore)

    p = sub.add_parser("reset", help="清空业务数据，保留表结构与迁移版本（默认先备份）")
    p.add_argument("--yes", action="store_true", help="确认执行；不加只做预演")
    p.add_argument("--tasks-only", action="store_true", help="只清任务与循环任务，保留账号")
    p.add_argument("--output", help="备份目录，默认 backups/")
    p.set_defaults(func=cmd_reset)

    p = sub.add_parser("verify", help="校验表结构、数量与旧数据预检")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("smoke", help="表结构与读写冒烟")
    p.set_defaults(func=cmd_smoke)

    p = sub.add_parser("create-admin", help="创建或提升管理员")
    p.add_argument("username")
    p.add_argument("--password", help="非交互密码（缺省交互输入）")
    p.set_defaults(func=cmd_create_admin)

    p = sub.add_parser("set-password", help="重置已有账号的密码")
    p.add_argument("username")
    p.add_argument("--password", help="非交互密码（缺省交互输入）")
    p.set_defaults(func=cmd_set_password)

    args = parser.parse_args(argv)

    # --database 写在子命令之前：python manage.py --database sqlite:///x.db migrate
    if args.database:
        os.environ["SCHEDULE_DATABASE_URI"] = args.database

    return args.func(args)


if __name__ == "__main__":
    sys.exit(main() or 0)
