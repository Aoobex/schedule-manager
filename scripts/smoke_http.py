"""HTTP 冒烟脚本：对运行中的实例走一遍核心流程。

用法：
    python scripts/smoke_http.py http://127.0.0.1:5057

会注册一个一次性测试账号（smoke_时间戳），只读取自身数据，结束后不清理任务，
建议对测试库或旧库副本运行。
"""

import re
import sys
import time
import uuid

import requests

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:5057"
results = []


def check(name, condition, detail=""):
    results.append({"check": name, "ok": bool(condition), "detail": detail})
    if not condition:
        raise SystemExit("失败：%s %s" % (name, detail))


def main():
    session = requests.Session()

    health = session.get(BASE + "/healthz", timeout=10)
    check("healthz", health.status_code == 200 and health.json()["status"] == "ok")

    username = "smoke_%d" % int(time.time())
    login_page = session.get(BASE + "/login", timeout=10)
    token = re.search(r'name="csrf_token" value="([^"]+)"', login_page.text).group(1)
    register = session.post(
        BASE + "/register",
        data={"username": username, "password": "smoke-pass-1", "csrf_token": token},
        allow_redirects=False,
        timeout=10,
    )
    check("register", register.status_code == 302, str(register.status_code))

    login = session.post(
        BASE + "/login",
        data={"username": username, "password": "smoke-pass-1", "csrf_token": token},
        allow_redirects=False,
        timeout=10,
    )
    check("login", login.status_code == 302 and login.headers["Location"].endswith("/tasks"))

    workbench = session.get(BASE + "/tasks", timeout=10)
    check(
        "workbench",
        workbench.status_code == 200
        and 'name="csrf-token"' in workbench.text
        and "新增任务" in workbench.text,
    )
    api_token = re.search(r'name="csrf-token" content="([^"]+)"', workbench.text).group(1)
    headers = {"X-CSRF-Token": api_token}

    day = session.get(BASE + "/api/tasks", timeout=10)
    check("day empty", day.status_code == 200 and day.json()["counts"]["total"] == 0)
    today = day.json()["today"]

    request_id = uuid.uuid4().hex
    payload = {
        "title": "冒烟任务",
        "date": today,
        "scheduled_time": "09:15",
        "notes": "由 smoke_http.py 创建",
        "request_id": request_id,
    }
    created = session.post(BASE + "/api/tasks", json=payload, headers=headers, timeout=10)
    check("create", created.status_code == 201, str(created.status_code))
    task = created.json()["task"]

    replay = session.post(BASE + "/api/tasks", json=payload, headers=headers, timeout=10)
    check("idempotent replay", replay.status_code == 200 and replay.json()["task"]["id"] == task["id"])

    patched = session.patch(
        BASE + "/api/tasks/%d" % task["id"],
        json={"version": task["version"], "title": "冒烟任务（改）"},
        headers=headers,
        timeout=10,
    )
    check("patch", patched.status_code == 200 and patched.json()["task"]["title"] == "冒烟任务（改）")
    version = patched.json()["task"]["version"]

    done = session.put(
        BASE + "/api/tasks/%d/completion" % task["id"],
        json={"version": version, "completed": True},
        headers=headers,
        timeout=10,
    )
    check(
        "complete",
        done.status_code == 200
        and done.json()["task"]["completed"] is True
        and done.json()["task"]["completed_at"].endswith("Z"),
    )
    completed_version = done.json()["task"]["version"]

    restored = session.put(
        BASE + "/api/tasks/%d/completion" % task["id"],
        json={"version": completed_version, "completed": False},
        headers=headers,
        timeout=10,
    )
    check("restore", restored.status_code == 200 and restored.json()["task"]["completed_at"] is None)

    summary = session.get(
        BASE + "/api/tasks/summary?month=" + today[:7], timeout=10
    )
    check(
        "month summary",
        summary.status_code == 200 and today in summary.json()["days"],
    )

    deleted = session.delete(
        BASE + "/api/tasks/%d" % task["id"],
        headers={**headers, "If-Match": str(restored.json()["task"]["version"])},
        timeout=10,
    )
    check("delete", deleted.status_code == 204)

    late = session.post(BASE + "/api/tasks", json=payload, headers=headers, timeout=10)
    check("late replay after delete", late.status_code == 410)

    for path in ("/dashboard", "/calendar", "/recurring"):
        page = session.get(BASE + path, timeout=10)
        check("page " + path, page.status_code == 200, str(page.status_code))

    print("smoke ok: %s" % username)
    for item in results:
        print("  [ok] %s" % item["check"])


if __name__ == "__main__":
    main()
