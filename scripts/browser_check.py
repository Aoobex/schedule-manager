"""浏览器验收脚本（Playwright Chromium）。

用法：
    python scripts/browser_check.py http://127.0.0.1:5057

覆盖：登录进入今天、只填标题新增、勾选与撤销、刷新后状态一致、编辑改期入口、
月历弹层、删除确认、键盘打开弹层、减少动态效果可用性，并检查控制台错误。
截图输出到 docs/screenshots/。
"""

import os
import re
import sys
import time
import uuid

import requests
from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:5057"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(ROOT, "docs", "screenshots")
os.makedirs(SHOTS, exist_ok=True)

results = []


def check(name, condition, detail=""):
    results.append((name, bool(condition), detail))
    if not condition:
        raise SystemExit("失败：%s %s" % (name, detail))
    print("  [ok] %s" % name)


def create_account():
    session = requests.Session()
    username = "ui_%d" % int(time.time())
    password = "ui-pass-1"
    page = session.get(BASE + "/login", timeout=10)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    session.post(
        BASE + "/register",
        data={"username": username, "password": password, "csrf_token": token},
        timeout=10,
    )
    return username, password


def new_task_title():
    return "验收任务 %s" % uuid.uuid4().hex[:6]


def main():
    username, password = create_account()

    with sync_playwright() as play:
        browser = play.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 390, "height": 844},
            device_scale_factor=2,
            is_mobile=True,
            has_touch=True,
            locale="zh-CN",
        )
        page = context.new_page()
        console_errors = []
        page_errors = []
        page.on(
            "console",
            lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
        )
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        # 登录进入今天
        page.goto(BASE + "/login", wait_until="networkidle")
        page.fill("#username", username)
        page.fill("#password", password)
        page.click('button[type="submit"]')
        page.wait_for_url(re.compile(r".*/tasks$"))
        page.wait_for_selector("#pending-list", state="attached")
        page.wait_for_function(
            "() => document.querySelector('#progress-text').textContent.indexOf('正在加载') === -1"
        )
        check("登录后进入今天", page.url.endswith("/tasks"))
        check("今日标题显示", "今天" in page.inner_text("#date-title"))
        check(
            "移动端导航为横向",
            page.eval_on_selector("#app-nav-list", "el => getComputedStyle(el).flexDirection") == "row",
        )
        check(
            "移动端当前导航项可见",
            page.locator('.app-nav__item[aria-current="page"]').is_visible(),
        )

        # 只填标题新增
        title = new_task_title()
        page.click("#add-btn")
        page.wait_for_selector("#task-dialog[open]")
        check(
            "打开弹层后聚焦标题",
            page.evaluate("document.activeElement && document.activeElement.id") == "f-title",
        )
        page.wait_for_timeout(400)
        page.screenshot(path=os.path.join(SHOTS, "mobile-dialog.png"))
        page.fill("#f-title", title)
        page.click("#dialog-save")
        page.wait_for_selector(".wb-card__title:text('%s')" % title)
        check("只填标题即可保存", page.locator(".wb-card", has_text=title).count() == 1)
        page.screenshot(path=os.path.join(SHOTS, "mobile-workbench.png"), full_page=True)

        # 勾选完成 + 撤销
        card = page.locator(".wb-card", has_text=title).first
        card.locator(".wb-check").click()
        page.wait_for_selector("#completed-list .wb-card")
        check(
            "勾选后移入已完成",
            page.locator("#completed-list .wb-card", has_text=title).count() == 1,
        )
        check("撤销入口出现", page.is_visible("#undo-toast"))
        page.click("#undo-btn")
        page.wait_for_selector("#pending-list .wb-card")
        check(
            "撤销后回到待办",
            page.locator("#pending-list .wb-card", has_text=title).count() == 1,
        )

        # 再次完成并刷新，状态一致
        page.locator("#pending-list .wb-card", has_text=title).first.locator(".wb-check").click()
        page.wait_for_selector("#completed-list .wb-card")
        page.reload(wait_until="networkidle")
        page.wait_for_function(
            "() => document.querySelector('#progress-text').textContent.indexOf('正在加载') === -1"
        )
        check(
            "刷新后完成状态一致",
            page.locator("#completed-list .wb-card", has_text=title).count() == 1,
        )

        # 编辑：改标题与日期
        page.locator("#completed-list .wb-card", has_text=title).first.locator(
            ".wb-card__body"
        ).click()
        page.wait_for_selector("#task-dialog[open]")
        check("编辑弹层回填标题", page.input_value("#f-title") == title)
        page.fill("#f-title", title + "（改）")
        page.click("#dialog-save")
        page.wait_for_selector(".wb-card__title:text('%s（改）')" % title)
        check("编辑保存生效", page.locator(".wb-card", has_text=title + "（改）").count() == 1)

        # 月历弹层
        page.click("#month-btn")
        page.wait_for_selector("#month-dialog[open]")
        page.wait_for_function(
            "() => document.querySelectorAll('#month-grid .wb-month__day[data-date]').length >= 28"
        )
        check(
            "月历可打开并渲染",
            page.locator("#month-grid .wb-month__day[data-date]").count() >= 28,
        )
        page.wait_for_timeout(400)
        page.screenshot(path=os.path.join(SHOTS, "mobile-month.png"))
        page.click("#month-close")
        page.wait_for_function("() => !document.querySelector('#month-dialog').open")
        check("月历关闭后恢复操作", page.locator("#month-dialog[open]").count() == 0)

        # 日期条切换（同一周内另一天）
        days = page.locator("#week-strip .wb-day")
        target = None
        for index in range(days.count()):
            node = days.nth(index)
            if "is-selected" not in (node.get_attribute("class") or ""):
                target = node
                break
        if target is not None:
            target.click()
            page.wait_for_function(
                "() => document.querySelector('#progress-text').textContent.indexOf('正在加载') === -1"
            )
            check("日期切换后视图更新", page.locator("#week-strip .wb-day.is-selected").count() == 1)

        # 回到今天并删除
        page.click("#today-link")
        page.wait_for_function(
            "() => document.querySelector('#progress-text').textContent.indexOf('正在加载') === -1"
        )
        card = page.locator(".wb-card", has_text=title + "（改）").first
        card.locator(".wb-card__menu").click()
        page.click('.wb-card__popover [data-action="delete"]')
        page.wait_for_selector("#confirm-dialog[open]")
        check("删除确认显示任务名", title + "（改）" in page.inner_text("#confirm-name"))
        page.click("#confirm-ok")
        page.wait_for_function(
            "() => document.querySelectorAll('.wb-card').length === 0",
        )
        check("删除后卡片移除", page.locator(".wb-card").count() == 0)

        # 键盘操作：Enter 打开新增，Esc 触发放弃确认
        page.keyboard.press("Tab")
        page.focus("#add-btn")
        page.keyboard.press("Enter")
        page.wait_for_selector("#task-dialog[open]")
        page.fill("#f-title", "键盘任务")
        page.keyboard.press("Escape")
        check("Esc 后提示放弃修改", page.is_visible("#discard-bar"))
        page.click("#discard-drop")
        check("放弃后弹层关闭", page.locator("#task-dialog[open]").count() == 0)

        # 桌面宽度
        desktop = browser.new_context(viewport={"width": 1366, "height": 900}, locale="zh-CN")
        dpage = desktop.new_page()
        dpage.goto(BASE + "/login", wait_until="networkidle")
        dpage.fill("#username", username)
        dpage.fill("#password", password)
        dpage.click('button[type="submit"]')
        dpage.wait_for_url(re.compile(r".*/tasks$"))
        dpage.wait_for_selector("#pending-list", state="attached")
        dpage.wait_for_selector("#app-nav")

        # 侧栏导航：当前项、滑动指示器、悬停动画
        active = dpage.locator('.app-nav__item[aria-current="page"]')
        check("侧栏导航出现", dpage.locator("#app-nav").is_visible())
        check("当前导航项标记", active.count() == 1 and "日期工作台" in active.inner_text())
        slider_box = dpage.locator("#app-nav-slider").bounding_box()
        active_box = active.bounding_box()
        check(
            "选中指示器对齐当前项",
            abs(slider_box["y"] - active_box["y"]) <= 1
            and abs(slider_box["height"] - active_box["height"]) <= 1,
            "%s vs %s" % (slider_box, active_box),
        )
        dpage.locator(".app-nav__item", has_text="仪表盘").hover()
        dpage.wait_for_timeout(380)
        hover_box = dpage.locator("#app-nav-slider").bounding_box()
        check(
            "悬停时指示器滑动",
            hover_box["y"] > active_box["y"] + 20,
            "%s -> %s" % (active_box["y"], hover_box["y"]),
        )
        dpage.mouse.move(700, 700)
        dpage.wait_for_timeout(380)
        back_box = dpage.locator("#app-nav-slider").bounding_box()
        check("移出后指示器回到当前项", abs(back_box["y"] - active_box["y"]) <= 1)

        # 各模块共用同一套侧栏
        dpage.locator(".app-nav__item", has_text="月历").click()
        dpage.wait_for_url(re.compile(r".*/calendar.*"))
        dpage.wait_for_timeout(300)
        check("切换到月历后高亮正确", "月历" in dpage.locator('.app-nav__item[aria-current="page"]').inner_text())
        check("月历页沿用侧栏", dpage.locator("#app-nav").is_visible())
        check("旧顶部导航已移除", dpage.locator("nav.navbar").count() == 0)
        dpage.screenshot(path=os.path.join(SHOTS, "desktop-calendar.png"), full_page=True)

        dpage.locator(".app-nav__item", has_text="循环任务").click()
        dpage.wait_for_url(re.compile(r".*/recurring$"))
        check("切换到循环任务后高亮正确", "循环任务" in dpage.locator('.app-nav__item[aria-current="page"]').inner_text())

        dpage.locator(".app-nav__item", has_text="仪表盘").click()
        dpage.wait_for_url(re.compile(r".*/dashboard$"))
        check("切换到仪表盘后高亮正确", "仪表盘" in dpage.locator('.app-nav__item[aria-current="page"]').inner_text())

        dpage.locator(".app-nav__item", has_text="日期工作台").click()
        dpage.wait_for_url(re.compile(r".*/tasks.*"))
        dpage.wait_for_selector("#pending-list", state="attached")
        check("回到工作台后高亮正确", "日期工作台" in dpage.locator('.app-nav__item[aria-current="page"]').inner_text())

        dpage.click("#add-btn")
        dpage.wait_for_selector("#task-dialog[open]")
        dpage.fill("#f-title", "桌面新增")
        dpage.click("#dialog-save")
        dpage.wait_for_selector(".wb-card__title:text('桌面新增')")
        dpage.screenshot(path=os.path.join(SHOTS, "desktop-workbench.png"), full_page=True)
        check("桌面布局可用", dpage.locator(".wb-dates").is_visible())

        # 卡片菜单不能被下面的卡片遮住
        dpage.click("#add-btn")
        dpage.wait_for_selector("#task-dialog[open]")
        dpage.fill("#f-title", "菜单遮挡回归")
        dpage.click("#dialog-save")
        dpage.wait_for_selector(".wb-card__title:text('菜单遮挡回归')")
        dpage.locator("#pending-list .wb-card").first.locator(".wb-card__menu").click()
        dpage.wait_for_timeout(250)
        menu_state = dpage.evaluate(
            """
            () => {
                const pop = document.querySelector('.wb-card__popover:not([hidden])');
                if (!pop) return { visible: false };
                const btn = pop.querySelector('[data-action="delete"]');
                const rect = btn.getBoundingClientRect();
                const el = document.elementFromPoint(
                    rect.left + rect.width / 2, rect.top + rect.height / 2
                );
                return {
                    visible: true,
                    insidePopover: !!(el && el.closest('.wb-card__popover')),
                    text: btn.textContent.trim()
                };
            }
            """
        )
        check(
            "任务菜单不被下一张卡片遮挡",
            menu_state.get("visible") and menu_state.get("insidePopover"),
            menu_state,
        )
        dpage.keyboard.press("Escape")
        dpage.wait_for_timeout(200)
        check(
            "Esc 收起任务菜单",
            dpage.locator(".wb-card__popover:not([hidden])").count() == 0,
        )

        # 减少动态效果
        reduced = browser.new_context(
            viewport={"width": 390, "height": 844}, reduced_motion="reduce", locale="zh-CN"
        )
        rpage = reduced.new_page()
        rpage.goto(BASE + "/login", wait_until="networkidle")
        rpage.fill("#username", username)
        rpage.fill("#password", password)
        rpage.click('button[type="submit"]')
        rpage.wait_for_url(re.compile(r".*/tasks$"))
        rpage.wait_for_selector("#pending-list", state="attached")
        rpage.locator(".wb-card", has_text="桌面新增").first.locator(".wb-check").click()
        rpage.wait_for_selector("#completed-list .wb-card")
        check("减少动态效果下仍可完成", rpage.locator("#completed-list .wb-card").count() >= 1)

        check("无页面脚本异常", not page_errors, "; ".join(page_errors[:3]))
        check("无控制台错误", not console_errors, "; ".join(console_errors[:3]))

        browser.close()

    print("browser check ok: %s" % username)
    return results


if __name__ == "__main__":
    main()
