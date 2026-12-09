"""生成站点图标。

产物：
    static/favicon.svg         浏览器标签用（圆角 + 渐变）
    static/favicon.ico         16/32/48 多尺寸，兼容旧浏览器
    static/apple-touch-icon.png 180×180，iOS 添加到主屏（不透明方形，圆角由系统裁）
    static/icon-192.png        站点清单图标
    static/icon-512.png        站点清单图标

用法：python scripts/make_icons.py
依赖：Pillow、Playwright（见 requirements-dev.txt）
"""

import io
import os

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "static")

ROUNDED_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64" role="img">
  <title>日程</title>
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="0.35" y2="1">
      <stop offset="0" stop-color="#4a94ff"/>
      <stop offset="1" stop-color="#0b56c8"/>
    </linearGradient>
  </defs>
  <rect x="1.5" y="1.5" width="61" height="61" rx="15" fill="url(#bg)"/>
  <rect x="14" y="18" width="36" height="32" rx="8" fill="#ffffff"/>
  <rect x="22" y="14.5" width="4" height="9" rx="2" fill="#ffffff"/>
  <rect x="38" y="14.5" width="4" height="9" rx="2" fill="#ffffff"/>
  <path d="M22.5 34.5l6.5 6.5 13-13.5" fill="none" stroke="#0b56c8" stroke-width="5.2"
        stroke-linecap="round" stroke-linejoin="round"/>
</svg>"""

SQUARE_SVG = ROUNDED_SVG.replace(
    '<rect x="1.5" y="1.5" width="61" height="61" rx="15" fill="url(#bg)"/>',
    '<rect x="0" y="0" width="64" height="64" fill="url(#bg)"/>',
).replace("<title>日程</title>", "<title>日程</title>")


def render(svg, size=512):
    html = (
        "<!doctype html><html><head><meta charset=\"utf-8\">"
        "<style>html,body{margin:0;background:transparent}"
        "svg{display:block;width:%dpx;height:%dpx}</style></head><body>%s</body></html>"
        % (size, size, svg)
    )
    with sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(viewport={"width": size, "height": size})
        page.set_content(html)
        data = page.screenshot(omit_background=True)
        browser.close()
    return Image.open(io.BytesIO(data)).convert("RGBA")


def save_icon(image, name, size):
    image.resize((size, size), Image.LANCZOS).save(os.path.join(STATIC, name), optimize=True)
    print("wrote", name, size)


def main():
    os.makedirs(STATIC, exist_ok=True)

    with open(os.path.join(STATIC, "favicon.svg"), "w", encoding="utf-8") as handle:
        handle.write(ROUNDED_SVG)
    print("wrote favicon.svg")

    rounded = render(ROUNDED_SVG, 512)
    square = render(SQUARE_SVG, 512)

    save_icon(square, "icon-512.png", 512)
    save_icon(square, "icon-192.png", 192)
    save_icon(square, "apple-touch-icon.png", 180)

    ico_base = rounded.resize((256, 256), Image.LANCZOS)
    ico_base.save(
        os.path.join(STATIC, "favicon.ico"),
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48)],
    )
    print("wrote favicon.ico 16/32/48")

    # 预览图：不同尺寸并排放大，便于人工核对小尺寸可辨识度
    preview_path = os.path.join(ROOT, "_icon_preview.png")
    stages = [(16, 8), (32, 4), (48, 3), (96, 2), (180, 1)]
    width = sum(size * scale + 24 for size, scale in stages) + 24
    height = max(size * scale for size, scale in stages) + 48
    sheet = Image.new("RGB", (width, height), (242, 242, 247))
    x = 24
    for size, scale in stages:
        icon = rounded.resize((size, size), Image.LANCZOS)
        scaled = icon.resize((size * scale, size * scale), Image.NEAREST)
        sheet.paste(scaled, (x, 24), scaled)
        x += size * scale + 24
    sheet.save(preview_path)
    print("wrote preview", preview_path)


if __name__ == "__main__":
    main()
