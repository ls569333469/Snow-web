#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
shifter_proxy.py — 打开 Shifter 免费网页代理，直达目标站点。

核心：直连 URL
    https://shifter.io/cn/web-proxy/browse?url=<目标>&country=<代码>

首次会遇到 Cloudflare Turnstile（“One quick check / 确认你是真人”）：
脚本会用持久化 profile，先自动尝试点一次；点不过就交给人点，
脚本自己轮询等待，通过后继续（同一 profile 后续跑通常不再弹）。

用法:
    python shifter_proxy.py                             # muse.ai + hk，等人机验证
    python shifter_proxy.py --url https://muse.ai/ --country hk
    python shifter_proxy.py --wait-verify 120           # 最多等 120s 验证
    python shifter_proxy.py --headless --wait-verify 0  # 无头快照
"""

from __future__ import annotations
from common import chrome_path as _chrome_path  # noqa: E402


import os

import argparse
import time
from pathlib import Path
from urllib.parse import quote

from playwright.sync_api import sync_playwright

BASE = "https://shifter.io/cn/web-proxy"
PROFILE = Path(".pw-profile")


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def build_url(target: str, country: str) -> str:
    return f"{BASE}/browse?url={quote(target, safe='')}&country={quote(country)}"


def host_of(url: str) -> str:
    try:
        return url.split("//", 1)[1].split("/", 1)[0]
    except IndexError:
        return ""


def modal_visible(page) -> bool:
    """只认验证弹窗本身：标题在页面上可见才算被拦，别把常驻提示文字当证据。"""
    for sel in ("text=One quick check", "text=Verify you're human", "text=确认你是真人"):
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                return True
        except Exception:
            continue
    return False


def is_blocked(page) -> bool:
    if modal_visible(page):
        return True
    # 语言不认识但能定位到复选框，也算被拦
    return captcha_rect(page) is not None


def target_loaded(page, host: str) -> bool:
    for f in page.frames:
        if host and host in f.url and "shifter.io" not in f.url:
            return True
    return False


def human_click(page, box) -> None:
    """用真实鼠标事件（CDP Input）走一段弯路再按下：比 element.click() 像人。"""
    import random

    x = box["x"] + box["width"] * random.uniform(0.35, 0.65)
    y = box["y"] + box["height"] * random.uniform(0.35, 0.65)
    sx, sy = x - random.uniform(120, 260), y - random.uniform(60, 140)
    page.mouse.move(sx, sy)
    steps = random.randint(12, 22)
    for i in range(1, steps + 1):
        t = i / steps
        # 轻微弧线 + 抖动
        mx = sx + (x - sx) * t + random.uniform(-3, 3)
        my = sy + (y - sy) * t + random.uniform(-3, 3)
        page.mouse.move(mx, my)
        page.wait_for_timeout(random.randint(6, 18))
    page.wait_for_timeout(random.randint(120, 380))
    page.mouse.down()
    page.wait_for_timeout(random.randint(60, 140))
    page.mouse.up()


def dump_captcha(page) -> None:
    """把验证弹层的结构打出来，便于定位真正的可点元素。"""
    try:
        info = page.evaluate(
            """() => {
                const hits = [];
                const walk = (root) => {
                  for (const el of root.querySelectorAll('*')) {
                    const t = (el.childElementCount === 0 ? el.textContent : '') || '';
                    if (t.includes('确认你是真人') || t.includes('进行验证') ||
                        (el.tagName === 'IFRAME')) {
                      hits.push({tag: el.tagName, id: el.id, cls: (el.className||'').toString().slice(0,80),
                                 src: el.getAttribute && el.getAttribute('src') || '',
                                 role: el.getAttribute && el.getAttribute('role') || '',
                                 text: t.trim().slice(0,40)});
                    }
                  }
                };
                walk(document);
                return hits.slice(0, 20);
            }"""
        )
        for h in info:
            log(f"CAPTCHA节点: {h}")
    except Exception as e:
        log(f"dump_captcha 失败: {e}")


def try_turnstile(page, human: bool = True) -> bool:
    """在 Turnstile 的 iframe 里点一下复选框。成功与否看下一轮状态。"""
    clicked = False
    for f in page.frames:
        if "challenges.cloudflare.com" not in f.url:
            continue
        for sel in ['input[type="checkbox"]', "label", "#challenge-stage", "body"]:
            try:
                box = f.locator(sel).first
                if not box.count():
                    continue
                rect = box.bounding_box()
                if human and rect and rect["width"] > 0:
                    human_click(page, rect)
                    log(f"已用真实鼠标点击 Turnstile: {sel}")
                else:
                    box.click(timeout=2500, force=True)
                    log(f"已点击 Turnstile: {sel}")
                clicked = True
                break
            except Exception:
                continue
        if clicked:
            break

    if clicked:
        return True

    # 兜底：不是标准 Turnstile iframe，直接在页面里找“确认你是真人”那块的可点区域
    for sel in [
        'text=确认你是真人',
        'div:has-text("确认你是真人")',
        'input[type="checkbox"]',
    ]:
        try:
            loc = page.locator(sel).first
            if not loc.count() or not loc.is_visible():
                continue
            rect = loc.bounding_box()
            if rect and rect["width"] > 0:
                human_click(page, rect)
                log(f"已用真实鼠标点击页面控件: {sel}")
                return True
        except Exception:
            continue
    return False


CAPTCHA_TEXTS = [
    "Verify you're human", "确认你是真人", "私は人間です", "본인입니다", "사람입니다",
    "Je suis humain", "Ich bin ein Mensch", "Soy humano", "Sono umano",
]

CAPTCHA_JS = """(texts) => {
    const norm = s => (s || '')
        .replace(/[\\u2018\\u2019\\u02BC\\u2032]/g, "'")
        .replace(/\\s+/g, ' ').trim();
    // 1) 能拿到复选框就用它
    const boxes = [...document.querySelectorAll('input[type="checkbox"],[role="checkbox"]')]
        .filter(e => { const r = e.getBoundingClientRect(); return r.width > 4 && r.height > 4; });
    if (boxes.length) {
        const r = boxes[0].getBoundingClientRect();
        return {x: r.x + r.width / 2, y: r.y + r.height / 2, width: r.width, height: r.height, kind: 'box'};
    }
    // 2) 退回到文案那一行（忽略弯引号差异）
    const want = texts.map(norm);
    for (const el of document.querySelectorAll('label,div,span,p')) {
        if (!el.childElementCount && want.includes(norm(el.innerText))) {
            const r = el.getBoundingClientRect();
            if (r.width > 4) {
                return {x: r.x - 22, y: r.y + r.height / 2, width: r.width, height: r.height, kind: 'row'};
            }
        }
    }
    // 3) 再退一步：整块文字里含验证文案的容器
    for (const el of document.querySelectorAll('label,div,span,p')) {
        const t = norm(el.innerText);
        if (t && want.some(w => t.includes(w))) {
            const r = el.getBoundingClientRect();
            if (r.width > 4 && r.height < 200) {
                return {x: r.x + 20, y: r.y + r.height / 2, width: r.width, height: r.height, kind: 'container'};
            }
        }
    }
    return null;
}"""


def captcha_rect(page):
    """返回复选框中心坐标。先用文案元素精确定位（多语言），再退回 JS 探测。"""
    for t in CAPTCHA_TEXTS:
        try:
            loc = page.get_by_text(t, exact=True).first
            if not loc.count():
                continue
            box = loc.bounding_box()
            if box and box.get("width", 0) > 4:
                return {"x": box["x"] - 22, "y": box["y"] + box["height"] / 2,
                        "width": box["width"], "height": box["height"], "kind": "text"}
        except Exception:
            continue
    try:
        return page.evaluate(CAPTCHA_JS, CAPTCHA_TEXTS)
    except Exception:
        return None


def click_captcha(page, rect) -> None:
    """直接点在复选框中心。"""
    import random

    x = rect["x"] + random.uniform(-2, 2)
    y = rect["y"] + random.uniform(-2, 2)
    page.mouse.move(x - random.uniform(80, 160), y - random.uniform(40, 90))
    steps = random.randint(10, 18)
    page.mouse.move(x, y, steps=steps)
    page.wait_for_timeout(random.randint(120, 320))
    page.mouse.down()
    page.wait_for_timeout(random.randint(60, 140))
    page.mouse.up()


def turnstile_ready(page) -> bool:
    """Cloudflare 的小 iframe 是否已经挂上（有就说明组件起来了）。"""
    try:
        return bool(page.evaluate(
            "() => !!document.querySelector('iframe[src*=\"challenges.cloudflare.com\"],"
            " iframe[src*=\"turnstile\"]')"))
    except Exception:
        return False


def wait_captcha_ready(page, timeout: int = 25, min_delay: float = 3.0):
    """等验证框渲染完成：位置连续两次不变 + 组件已加载，再返回坐标。"""
    t0 = time.time()
    last = None
    stable = 0
    while time.time() - t0 < timeout:
        if time.time() - t0 < min_delay:
            page.wait_for_timeout(400)
            continue
        rect = captcha_rect(page)
        if rect:
            if last and abs(rect["x"] - last["x"]) < 1 and abs(rect["y"] - last["y"]) < 1:
                stable += 1
            else:
                stable = 0
            last = rect
            if stable >= 2 and (turnstile_ready(page) or stable >= 4):
                log(f"验证框已就绪（稳定 {stable} 次，组件={'有' if turnstile_ready(page) else '无'}）")
                return rect
        page.wait_for_timeout(500)
    log("WARN: 验证框 25s 内没稳定出现，按当前状态尝试一次")
    return last


def launch_detached(port: int) -> None:
    """独立启动 Chrome（不随脚本退出而死），并开 CDP 端口。"""
    import subprocess

    chrome = _chrome_path()
    prof = PROFILE.resolve()
    prof.mkdir(parents=True, exist_ok=True)
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    log(f"独立启动 Chrome: profile={prof} port={port}")
    subprocess.Popen(
        [
            chrome,
            f"--user-data-dir={prof}",
            f"--remote-debugging-port={port}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-blink-features=AutomationControlled",
            "--start-maximized",
            "--lang=zh-CN",
            "about:blank",
        ],
        creationflags=flags,
        close_fds=True,
    )
    import urllib.request

    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1).read()
            log("CDP 端口就绪")
            return
        except Exception:
            time.sleep(0.5)
    raise RuntimeError("Chrome CDP 端口没起来")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="https://muse.ai/")
    ap.add_argument("--country", default="hk")
    ap.add_argument("--wait-verify", type=int, default=90, help="等待人机验证完成的秒数")
    ap.add_argument("--hold", type=int, default=0, help="通过后再保持窗口的秒数")
    ap.add_argument("--settle", type=int, default=8, help="通过后等待页面加载的秒数")
    ap.add_argument("--max-clicks", type=int, default=3, help="自动点击验证的最大次数")
    ap.add_argument("--load-timeout", type=int, default=45, help="等目标站点渲染的秒数")
    ap.add_argument("--detach", action="store_true", help="独立启动 Chrome，脚本退出后浏览器保持打开")
    ap.add_argument("--port", type=int, default=9222, help="--detach 时的 CDP 端口")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--shot", default="")
    args = ap.parse_args()

    browse_url = build_url(args.url, args.country)
    host = host_of(args.url)
    shot = Path(args.shot) if args.shot else Path(f"shots/proxy_{time.strftime('%H%M%S')}.png")
    PROFILE.mkdir(exist_ok=True)

    with sync_playwright() as pw:
        if args.detach:
            launch_detached(args.port)
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{args.port}")
            ctx = browser.contexts[0] if browser.contexts else browser.new_context()
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
        else:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(PROFILE),
                channel="chrome",
                headless=args.headless,
                args=["--start-maximized", "--disable-blink-features=AutomationControlled"],
                no_viewport=True,
                locale="zh-CN",
            )
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(20000)

        log(f"打开 -> {browse_url}")
        page.goto(browse_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)

        deadline = time.time() + args.wait_verify
        clicks = 0
        ok = not is_blocked(page)
        if not ok:
            dump_captcha(page)
            wait_captcha_ready(page, timeout=min(30, args.wait_verify))

        while time.time() < deadline:
            body = ""
            try:
                body = page.inner_text("body") or ""
            except Exception:
                pass
            blocked = is_blocked(page)
            connecting = "正在通过Shifter连接" in body or "正在加载您的网站" in body
            ok = (not blocked) and (connecting or target_loaded(page, host))
            if ok:
                log("验证已过，正在加载目标站点")
                break

            if blocked and clicks < args.max_clicks:
                rect = captcha_rect(page)
                if rect and rect.get("width", 0) > 4:
                    human_click(page, rect)
                    clicks += 1
                    log(f"第 {clicks}/{args.max_clicks} 次点击（坐标 {rect['x']:.0f},{rect['y']:.0f}）")
                    page.wait_for_timeout(3000)
                    continue
            page.wait_for_timeout(1200)

        # 过验证后，轮询等目标站点真正渲染出来
        load_deadline = time.time() + args.load_timeout
        loaded = target_loaded(page, host)
        while time.time() < load_deadline:
            if target_loaded(page, host):
                loaded = True
                break
            if is_blocked(page):
                ok = False
                log("验证回退了（风控重弹）")
                break
            page.wait_for_timeout(1500)

        page.wait_for_timeout(2000)
        if not loaded:
            log(f"目标站点 {args.load_timeout}s 内未渲染出 frame，可能被代理挡了")
        log(f"状态  = {'已通过/已加载' if ok else '仍被验证拦住'}")
        log(f"URL   = {page.url}")
        log(f"TITLE = {page.title()!r}")
        for i, f in enumerate(page.frames[:8]):
            log(f"FRAME[{i}] = {f.url[:140]}")
        try:
            body = (page.inner_text("body") or "").strip().replace("\n", " ")
            log(f"BODY  = {body[:260]}")
        except Exception:
            pass

        shot.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(shot))
        log(f"截图  = {shot}")

        if args.hold:
            log(f"保持窗口 {args.hold}s ...")
            page.wait_for_timeout(args.hold * 1000)

        if args.detach:
            log("浏览器保持打开（脚本退出不影响）")
            return 0 if ok else 3

        ctx.close()
    return 0 if ok else 3


if __name__ == "__main__":
    raise SystemExit(main())