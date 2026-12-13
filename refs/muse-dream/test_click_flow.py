#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地夹具自测：验证收尾 Continue 真的被点掉、classify_landing 认得出 ready。

不需要比特浏览器，只用 playwright 自带 chromium，直接对 shots/fx_disclosure.html 跑
muse_register 里的 find_continue / click_continue / finish_onboarding / classify_landing。

    python test_click_flow.py
退出码 0 = 全通过。
"""
from __future__ import annotations

import glob
import os
import sys
from pathlib import Path

import muse_register as M
from playwright.sync_api import sync_playwright

HTML = (Path(__file__).parent / "shots" / "fx_disclosure.html").resolve()


def chrome_exe() -> str:
    """用 ms-playwright 里已装的 chromium（headless shell 没装也能跑）。"""
    root = Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
    for pat in ("chromium-*/chrome-win64/chrome.exe", "chromium-*/chrome-win/chrome.exe"):
        hits = sorted(glob.glob(str(root / pat)))
        if hits:
            return hits[-1]
    return ""


def main() -> int:
    fails = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=chrome_exe() or None)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        # 夹具没有 /service/ 框架，把取框架的函数指到主页面上
        M.muse_frame = lambda p: p.main_frame
        page.goto(HTML.as_uri())

        state, _ = M.classify_landing(page)
        print(f"[1] 初始状态 = {state}")
        if state != "onboarding":
            fails.append(f"初始应判 onboarding，实际 {state}")

        clicks = M.finish_onboarding(page, timeout=40, max_clicks=5)
        print(f"[2] finish_onboarding 点击次数 = {clicks}")
        if clicks < 2:
            fails.append(f"应至少点 2 次 Continue，实际 {clicks}")

        state, txt = M.classify_landing(page)
        print(f"[3] 收尾后状态 = {state} | 文字: {txt[:40]}")
        if state != "ready":
            fails.append(f"收尾后应判 ready，实际 {state}")

        left = M.find_continue(page.main_frame)
        print(f"[4] 页面残留 Continue = {bool(left)}")
        if left:
            fails.append("点完还留着 Continue")

        browser.close()

    if fails:
        for f in fails:
            print(f"[FAIL] {f}")
        return 1
    print("[OK] 夹具自测全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
