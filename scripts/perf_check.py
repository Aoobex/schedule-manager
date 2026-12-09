"""单日 100 条任务的交互性能采样（Chromium headless）。

用法：
    python scripts/perf_check.py http://127.0.0.1:5057

输出：首屏渲染耗时、勾选反馈（点击到 aria-checked 变化）、完成请求往返耗时。
用于对照验收项 A09 的 ≤100 ms 目标，实机仍需在目标设备复测。
"""

import json
import re
import sys
import time
import uuid

import requests
from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:5057"


def account_and_tasks():
    session = requests.Session()
    username = "perf_%d" % int(time.time())
    password = "perf-pass-1"
    page = session.get(BASE + "/login", timeout=10)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    session.post(
        BASE + "/register",
        data={"username": username, "password": password, "csrf_token": token},
        timeout=10,
    )
    login = session.post(
        BASE + "/login",
        data={"username": username, "password": password, "csrf_token": token},
        allow_redirects=False,
        timeout=10,
    )
    assert login.status_code == 302, login.status_code

    workbench = session.get(BASE + "/tasks", timeout=10)
    api_token = re.search(r'name="csrf-token" content="([^"]+)"', workbench.text).group(1)
    headers = {"X-CSRF-Token": api_token}
    day = session.get(BASE + "/api/tasks", timeout=10).json()["today"]

    for index in range(100):
        payload = {
            "title": "性能样本 %02d" % index,
            "date": day,
            "scheduled_time": "%02d:%02d" % (8 + index % 12, (index * 7) % 60),
            "notes": "自动生成的第 %d 条样本" % index,
            "request_id": uuid.uuid4().hex,
        }
        response = session.post(BASE + "/api/tasks", json=payload, headers=headers, timeout=10)
        assert response.status_code == 201, response.text
    return username, password, day


def main():
    username, password, day = account_and_tasks()

    with sync_playwright() as play:
        browser = play.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 390, "height": 844},
            is_mobile=True,
            has_touch=True,
            locale="zh-CN",
        )
        page = context.new_page()
        started = time.time()
        page.goto(BASE + "/login", wait_until="networkidle")
        page.fill("#username", username)
        page.fill("#password", password)
        page.click('button[type="submit"]')
        page.wait_for_url(re.compile(r".*/tasks$"))
        page.wait_for_function(
            "() => document.querySelectorAll('#pending-list .wb-card').length === 100",
            timeout=30000,
        )
        render_ms = (time.time() - started) * 1000

        page.evaluate(
            """
            () => {
                window.__feedback = null;
                const list = document.getElementById('completed-list');
                const start = performance.now();
                const observer = new MutationObserver(() => {
                    if (list.querySelector('.wb-card')) {
                        window.__feedback = performance.now() - start;
                        observer.disconnect();
                    }
                });
                observer.observe(list, { childList: true });
                document.querySelector('#pending-list .wb-card .wb-check').click();
            }
            """
        )
        page.wait_for_selector("#completed-list .wb-card")
        feedback_ms = page.evaluate("() => window.__feedback || 0")

        undo_visible = page.is_visible("#undo-toast")

        page.wait_for_timeout(300)
        roundtrip_ms = page.evaluate(
            """
            () => {
                const entries = performance.getEntriesByType('resource')
                    .filter((entry) => entry.name.indexOf('/completion') !== -1);
                const last = entries[entries.length - 1];
                return last ? last.duration : null;
            }
            """
        )

        page.screenshot(path="docs/screenshots/perf-100-tasks.png", full_page=False)
        browser.close()

    print(
        json.dumps(
            {
                "day": day,
                "cards": 100,
                "screenshot": "docs/screenshots/perf-100-tasks.png",
                "login_to_render_ms": round(render_ms, 1),
                "checkbox_feedback_ms": round(feedback_ms, 1),
                "completion_request_ms": round(roundtrip_ms, 1) if roundtrip_ms else None,
                "undo_visible": undo_visible,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
