"""在库副本上验证旧任务渲染（不触碰真实库）。

用法：python scripts/legacy_render_check.py sqlite:///E:/path/to/copy.db
会将副本中指定账号的密码临时改为 legacy-check，仅用于本地渲染核对。
"""

import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5058"
URI = sys.argv[1] if len(sys.argv) > 1 else ""

from app import create_app  # noqa: E402
from config import Config  # noqa: E402
from extensions import db  # noqa: E402
from models import User  # noqa: E402


class CheckConfig(Config):
    SQLALCHEMY_DATABASE_URI = URI
    AUTO_MIGRATE = False


app = create_app(CheckConfig)
with app.app_context():
    user = User.query.order_by(User.id.asc()).first()
    user.set_password("legacy-check")
    db.session.commit()
    username = user.username

with sync_playwright() as play:
    browser = play.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.goto(BASE + "/login", wait_until="networkidle")
    page.fill("#username", username)
    page.fill("#password", "legacy-check")
    page.click('button[type="submit"]')
    page.wait_for_url("**/tasks**")
    page.goto(BASE + "/tasks?date=2025-09-17", wait_until="networkidle")
    page.wait_for_function(
        "() => document.querySelectorAll('.wb-card').length >= 3", timeout=15000
    )
    titles = page.eval_on_selector_all(".wb-card__title", "nodes => nodes.map(n => n.textContent)")
    page.screenshot(path="docs/screenshots/legacy-tasks.png", full_page=True)
    print("legacy cards:", titles)
    browser.close()
