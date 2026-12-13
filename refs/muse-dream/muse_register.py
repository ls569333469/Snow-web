#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
muse_register.py — 全自动跑一遍 muse.ai 注册（验证流程是否稳定）。

    python muse_register.py                      # 新 profile + 端口 9223
    python muse_register.py --profile .pw-profile2 --port 9223

流程：开代理 -> 过人机验证 -> 等 muse -> 填随机邮箱 -> 收邮箱验证码 ->
      填码 -> 填资料(姓名/生日) -> Confirm -> 点完最后一步的 Continue ->
      点代理返回 -> 落到欢迎页 -> 截图

注意：资料页 Confirm 之后还有一步 Continue，必须点；不点直接跳到 muse 首页
会被服务端判定成「等候（waitlist）」，账号白跑。

结果追加到 accounts.json。
"""

from __future__ import annotations
from common import chrome_path as _chrome_path  # noqa: E402


import os

import atexit
import base64
import json
import random
import re
import string
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import unquote

from playwright.sync_api import sync_playwright

import mail_watch
from shifter_proxy import (
    build_url,
    captcha_rect,
    click_captcha,
    human_click,
    is_blocked,
    log,
    target_loaded,
    wait_captcha_ready,
)

CHROME = _chrome_path()
mail_watch.load_env()          # 先吃 .env，否则下面算出来的收件域名会退回 example.com


def mail_domain() -> str:
    """收件域名：每次现读环境变量，不缓存（.env 可能比 import 晚加载）。"""
    d = (os.environ.get("MAIL_DOMAIN") or "").strip() or "example.com"
    return "@" + d.lstrip("@").rstrip(".")


DOMAIN = mail_domain()
ACCOUNTS = Path("accounts.json")
MONTHS = {
    "January": "01", "February": "02", "March": "03", "April": "04",
    "May": "05", "June": "06", "July": "07", "August": "08",
    "September": "09", "October": "10", "November": "11", "December": "12",
}

EMAIL_JS = """() => {
    const i = document.querySelector('input[placeholder*="Mobile number or email"]');
    const b = [...document.querySelectorAll('button')]
        .some(e => (e.innerText||'').trim() === 'Continue' && e.getBoundingClientRect().width > 0);
    return !!(i && b);
}"""
CODE_JS = """() => {
    const t = document.body ? document.body.innerText : '';
    const i = [...document.querySelectorAll('input')].find(e => e.getBoundingClientRect().width > 0 &&
        (/code/i.test(e.getAttribute('aria-label') || '') || /code/i.test(e.placeholder || '') || e.inputMode === 'numeric'));
    return (/Enter your code|6-digit/i.test(t) && !!i);
}"""
PROFILE_JS = """() => {
    const t = document.body ? document.body.innerText : '';
    const i = document.querySelector('input[aria-label="First name"], input[placeholder="First name"]');
    return /Finish creating your account/i.test(t) && !!i;
}"""


def rand_email() -> str:
    head = random.choice(string.ascii_lowercase) + "".join(
        random.choice(string.ascii_lowercase + string.digits) for _ in range(9))
    return head + mail_domain()


def _used_emails() -> set[str]:
    used: set[str] = set()
    for f in Path(".").glob("accounts_*.json"):
        try:
            rows = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(rows, list):
            for r in rows:
                if isinstance(r, dict):
                    mail = r.get("email") or r.get("邮箱") or ""
                    if mail:
                        used.add(str(mail).lower())
    return used


def fission_email() -> str:
    """裂变主号：3 个大写字母 + 2 位数字，如 GFR18@example.com。"""
    used = _used_emails()
    for _ in range(2000):
        cand = "".join(random.choice(string.ascii_uppercase) for _ in range(3))
        cand += f"{random.randint(0, 99):02d}"
        email = cand + mail_domain()
        if email.lower() not in used:
            return email
    raise RuntimeError("裂变邮箱连续 2000 次都撞车，检查 accounts_*.json")


def rand_identity():
    first = random.choice(["Daniel", "Emily", "Michael", "Sarah", "James", "Olivia",
                           "Ethan", "Chloe", "Ryan", "Grace", "Kevin", "Alice", "Noah", "Sophie"])
    last = random.choice(["Hayes", "Carter", "Miller", "Bennett", "Collins", "Foster",
                          "Reed", "Walker", "Brooks", "Turner", "Parker", "Bailey"])
    month = random.choice(["January", "February", "March", "April", "May", "June",
                           "July", "August", "September", "October", "November"])
    return first, last, month, str(random.randint(3, 27)), str(random.randint(1988, 2003))


FP_TZ = {
    "hk": "Asia/Hong_Kong", "mo": "Asia/Macau", "tw": "Asia/Taipei",
    "jp": "Asia/Tokyo", "kr": "Asia/Seoul", "sg": "Asia/Singapore",
    "us": "America/New_York", "uk": "Europe/London",
}

FP_INIT = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'languages', {get: () => %s});
"""


def apply_fp(page, tz: str, locale: str) -> None:
    """本地引擎的指纹补丁：时区/语言/自动化标记（比特引擎自带这些，不会走到这里）。"""
    langs = [locale, locale.split("-")[0], "en"]
    try:
        page.add_init_script(FP_INIT % (langs,))
    except Exception as e:
        log(f"注入初始化脚本失败: {e}")
    try:
        cdp = page.context.new_cdp_session(page)
        cdp.send("Emulation.setTimezoneOverride", {"timezoneId": tz})
        try:
            cdp.send("Emulation.setLocaleOverride", {"locale": locale})
        except Exception:
            cdp.send("Emulation.setLocaleOverride", {"locale": locale.split("-")[0]})
        log(f"指纹: tz={tz} locale={locale}")
    except Exception as e:
        log(f"指纹时区设置跳过: {e}")


def launch(profile: Path, port: int, locale: str = "zh-HK") -> subprocess.Popen:
    profile.mkdir(parents=True, exist_ok=True)
    log(f"启动 Chrome: {profile} port={port} lang={locale}")
    proc = subprocess.Popen(
        [CHROME, f"--user-data-dir={profile.resolve()}", f"--remote-debugging-port={port}",
         "--no-first-run", "--no-default-browser-check", "--start-maximized",
         "--window-size=1280,900", f"--lang={locale}",
         "--disable-blink-features=AutomationControlled",
         "--disable-features=IsolateOrigins,site-per-process",
         "about:blank"],
        creationflags=0x00000008 | 0x00000200, close_fds=True)
    # 记下 pid：万一本轮被强杀，run_new 还能按这个把 Chrome 收掉
    try:
        (profile / ".chrome.pid").write_text(str(proc.pid), encoding="utf-8")
    except Exception:
        pass
    atexit.register(lambda: proc.poll() is None and proc.terminate())
    t0 = time.time()
    while time.time() - t0 < 30:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1).read()
            return
        except Exception:
            time.sleep(0.5)
    raise RuntimeError("CDP 未就绪")


def muse_frame(page):
    return next((f for f in page.frames if "/service/" in f.url and "muse.ai" in f.url), None)


def wait_frame(page, js: str, label: str, timeout: int = 180):
    t0 = time.time()
    hits = 0
    while time.time() - t0 < timeout:
        f = muse_frame(page)
        if f:
            try:
                ok = f.evaluate(js)
            except Exception:
                ok = False
            if ok:
                hits += 1
                if hits >= 2:
                    log(f"[{label}] 就绪（{time.time()-t0:.0f}s）")
                    return f
            else:
                hits = 0
        page.wait_for_timeout(1500)
    raise TimeoutError(f"[{label}] 超时未出现")


def safe_fill(page, loc, text: str, tries: int = 3) -> bool:
    """一次性写入并校验。逐字输入会被页面的格式化逻辑打乱字符顺序。"""
    for attempt in range(tries):
        try:
            loc.click()
            page.wait_for_timeout(200)
            page.keyboard.press("Control+A")
            page.keyboard.press("Delete")
            page.wait_for_timeout(150)
            loc.fill(text)
            page.wait_for_timeout(350)
            got = loc.input_value()
            if got == text:
                return True
            log(f"WARN 第{attempt+1}次写入不一致: {got!r}")
            # 兜底：原生 setter + input 事件
            try:
                loc.evaluate(
                    """(el, v) => {
                        const s = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                        s.call(el, v);
                        el.dispatchEvent(new Event('input', {bubbles: true}));
                        el.dispatchEvent(new Event('change', {bubbles: true}));
                    }""", text)
                page.wait_for_timeout(300)
                if loc.input_value() == text:
                    log("setter 兜底成功")
                    return True
            except Exception:
                pass
        except Exception as e:
            log(f"写入异常: {e}")
    return False


def type_slow(page, loc, text: str, tries: int = 3) -> bool:
    """用真实键盘事件输入，并逐轮校验 React 是否真的收下了值。"""
    for attempt in range(tries):
        try:
            loc.click()
            page.wait_for_timeout(250)
            page.keyboard.press("Control+A")
            page.keyboard.press("Delete")
            page.wait_for_timeout(150)
            page.keyboard.type(text, delay=random.randint(70, 130))
            page.wait_for_timeout(400)
            got = loc.input_value()
            if got == text:
                return True
            log(f"WARN 第{attempt+1}次输入不一致: {got!r}")
            # 兜底：直接派发 input 事件让 React 同步
            try:
                loc.evaluate(
                    """(el, v) => {
                        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                        setter.call(el, v);
                        el.dispatchEvent(new Event('input', {bubbles: true}));
                        el.dispatchEvent(new Event('change', {bubbles: true}));
                    }""", text)
                page.wait_for_timeout(300)
                if loc.input_value() == text:
                    log("用 input 事件兜底成功")
                    return True
            except Exception:
                pass
        except Exception as e:
            log(f"输入异常: {e}")
    return False


def pick_option(page, frame, combo, value: str, scroll: bool = False) -> bool:
    """开下拉 -> 找精确选项点掉。scroll=True 时会在虚拟列表里滚动查找（年份用）。"""
    try:
        combo.click()
    except Exception:
        return False
    page.wait_for_timeout(300)

    js = """(v) => {
        const opts = [...document.querySelectorAll('[role="option"],[role="menuitem"],li')];
        const el = opts.find(e => (e.innerText || '').trim() === v);
        if (el) { el.scrollIntoView({block: 'center'}); el.click(); return 'clicked'; }
        const lb = [...document.querySelectorAll('[role="listbox"],div,ul')]
            .find(e => e.scrollHeight > e.clientHeight + 30 && e.querySelector('[role="option"]'));
        if (lb) { lb.scrollTop += Math.max(120, lb.clientHeight * 0.8); return 'scrolled'; }
        return 'none';
    }"""

    rounds = 30 if scroll else 3
    for _ in range(rounds):
        try:
            r = frame.evaluate(js, value)
        except Exception:
            r = "none"
        if r == "clicked":
            page.wait_for_timeout(300)
            return True
        page.wait_for_timeout(200)

    # 兜底：键盘 typeahead + 回车（结果交给调用方回读校验）
    try:
        page.keyboard.type(value, delay=80)
        page.wait_for_timeout(400)
        page.keyboard.press("Enter")
        page.wait_for_timeout(300)
        page.keyboard.press("Escape")
        return True
    except Exception:
        page.keyboard.press("Escape")
        return False


def read_combos(frame):
    return frame.evaluate("""() => ['Month','Day','Year'].map(a => {
        const e = document.querySelector(`[aria-label="${a}"]`);
        return e ? (e.innerText || '').trim() : null;
    })""")


def wait_code(email: str, timeout: int = 180) -> str | None:
    """按收件地址等待验证码（优先 cloudflare_temp_email，否则走 Gmail IMAP）。"""
    if mail_watch.provider() == "cf_temp_email":
        return mail_watch.wait_code_cf(email, timeout=timeout, log=log)
    log(f"等验证码邮件 -> {email}（最多 {timeout}s）")
    conn = mail_watch.connect()
    conn.select("INBOX", readonly=True)
    t0 = time.time()
    last_err = ""
    seen_tos: list[str] = []
    while time.time() - t0 < timeout:
        uids = []
        try:
            # 必须用 UID SEARCH：普通 SEARCH 返回的是序号，后面 UID FETCH 会取错信
            typ, data = conn.uid("SEARCH", None, "TO", f'"{email}"')
            uids = (data[0] or b"").split()[-6:]
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"[:120]
            if msg != last_err:
                log(f"IMAP 搜索异常: {msg}")
                last_err = msg
            # 连接可能坏了，重连一次
            try:
                conn.logout()
            except Exception:
                pass
            try:
                conn = mail_watch.connect()
                conn.select("INBOX", readonly=True)
            except Exception as e2:
                log(f"重连失败: {e2}")

        if not uids and time.time() - t0 > 20:
            # 兜底：直接扫最近 15 封按 To 匹配（Gmail 的 TO 检索偶尔不含转发信）
            try:
                typ, data = conn.uid("SEARCH", None, "ALL")
                uids = (data[0] or b"").split()[-15:]
            except Exception:
                uids = []

        for uid in reversed(uids):
            try:
                m = mail_watch.fetch(conn, uid)
            except Exception:
                continue
            if not m:
                continue
            to = (m.get("to") or "").lower()
            if email.lower() not in to:
                continue
            code = mail_watch.extract_code(m["body"])
            if code:
                conn.logout()
                log(f"收到验证码 {code}（{(m['subject'] or '')[:40]}）")
                return code
        if time.time() - t0 > 45 and not seen_tos:
            # 排障：把邮箱里最新几封的收件人打出来，方便看是不是别名对不上
            try:
                typ, data = conn.uid("SEARCH", None, "ALL")
                for uid in (data[0] or b"").split()[-3:]:
                    mm = mail_watch.fetch(conn, uid)
                    if mm:
                        seen_tos.append(f"{mm.get('to', '')[:40]}")
                log(f"收件箱最近 3 封收件人: {seen_tos}")
            except Exception:
                pass
        time.sleep(3)
    conn.logout()
    log("收码超时")
    return None


def cdp_shot(page, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # 优先用 Playwright 自己的截图：它带超时，不会像 CDP 那样在代理页上无限挂住
    try:
        page.screenshot(path=str(path), timeout=20000, animations="disabled")
        log(f"截图 {path}")
        return
    except Exception as e:
        log(f"page.screenshot 失败 {str(e)[:90]}，改用 CDP")
    try:
        c = page.context.new_cdp_session(page)
        path.write_bytes(base64.b64decode(c.send("Page.captureScreenshot", {"format": "png"})["data"]))
        c.detach()
        log(f"截图 {path}")
    except Exception as e:
        log(f"截图失败 {e}")


def frame_url(page, needle: str):
    return next((f for f in page.frames if needle in unquote(f.url)), None)


def body_text(page) -> str:
    try:
        return page.inner_text("body") or ""
    except Exception:
        return ""


def click_back(page) -> bool:
    """只有返回键可用时才点。"""
    btn = page.locator('button[aria-label="后退"]').first
    if not btn.count():
        return False
    try:
        if btn.is_disabled():
            log("返回键不可用，跳过")
            return False
    except Exception:
        pass
    btn.click()
    return True


CONTINUE_TXT = re.compile(
    r"^(continue|continue to muse|get started|get started with muse|"
    r"agree and continue|accept and continue|next)$", re.I)


def frame_offset(frame):
    """iframe 在顶层页面里的位置：frame 内坐标 + 这个偏移才是 page.mouse 的坐标。"""
    try:
        el = frame.frame_element()
        box = el.bounding_box()
        if box:
            return box["x"], box["y"]
    except Exception:
        pass
    return 0.0, 0.0


def find_continue(root, offset=(0.0, 0.0)):
    """在 frame/页面里找可见、可点的收尾按钮。返回 (locator, 文案, 顶层坐标 box) 或 None。"""
    try:
        btns = root.locator('button, [role="button"], a[role="button"], a')
        n = min(btns.count(), 80)
    except Exception:
        return None
    for i in range(n):
        b = btns.nth(i)
        try:
            if not b.is_visible():
                continue
            txt = (b.inner_text() or "").strip()
            if not CONTINUE_TXT.match(txt):
                continue
            if b.is_disabled():
                continue
            box = b.bounding_box()
            if box and box["width"] > 2 and box["height"] > 2:
                return b, txt, {"x": offset[0] + box["x"], "y": offset[1] + box["y"],
                                "width": box["width"], "height": box["height"]}
        except Exception:
            continue
    return None


def page_sig(page):
    """轻量页面签名：框架 URL + 可见文本长度 + Continue 按钮数，用来判断点击是否真生效。"""
    try:
        f = muse_frame(page)
        url = f.url if f else page.url
    except Exception:
        url = ""
    try:
        root = muse_frame(page) or page
        body = root.locator("body").first
        n = len(body.inner_text(timeout=3000))
    except Exception:
        n = -1
    cnt = 0
    try:
        if find_continue(muse_frame(page) or page):
            cnt = 1
    except Exception:
        cnt = 0
    return (url, n, cnt)


def click_continue(page, loc, txt: str, box: dict) -> bool:
    """点一次 Continue，返回页面是否发生变化。

    human_click 走坐标点击，嵌套 iframe 时坐标可能算偏且不抛异常，
    所以先用 Playwright 自己的 locator.click（它自己算框架位置和滚动），
    再用坐标点击补，最后看签名有没有变化判断是否真的点到了。
    """
    before = page_sig(page)
    ok = False
    how = ""
    try:
        loc.scroll_into_view_if_needed(timeout=3000)
    except Exception:
        pass
    try:
        loc.click(force=True, timeout=5000)
        ok = True
        how = "locator"
    except Exception as e:
        log(f"收尾 locator.click 失败 {txt!r}: {str(e)[:90]}")
    if not ok:
        try:
            human_click(page, box)
            ok = True
            how = "坐标"
        except Exception as e:
            log(f"收尾 坐标点击失败 {txt!r}: {str(e)[:90]}")
    page.wait_for_timeout(2500)
    after = page_sig(page)
    if after != before:
        log(f"收尾 {txt!r} 点击生效（{how}）")
        return True
    # 签名没变：locator 可能被遮罩吃掉，补一次真人坐标点击再校验
    log(f"收尾 {txt!r} 点击后页面没变化，换坐标点击重试")
    try:
        human_click(page, box)
    except Exception as e:
        log(f"收尾 二次坐标点击失败 {txt!r}: {str(e)[:90]}")
    page.wait_for_timeout(2500)
    changed = page_sig(page) != before
    log(f"收尾 {txt!r} 二次点击{'生效' if changed else '仍无效'}")
    return changed


def finish_onboarding(page, timeout: int = 150, max_clicks: int = 8) -> int:
    """把最后一步的 Continue 点干净再走。

    直接跳到 muse 首页（不点 Continue）时，服务端会把账号挂成「等候」；
    所以收尾必须一步步点完，直到连续几次都找不到按钮才算结束。
    每次点击都校验页面是否真的变了，点空不会白白消耗次数。
    """
    t0 = time.time()
    clicks = 0
    quiet = 0
    while time.time() - t0 < timeout and clicks < max_clicks:
        hit = None
        for root, off in ((muse_frame(page), None), (page, (0.0, 0.0))):
            if root is None:
                continue
            if off is None:
                off = frame_offset(root)
            hit = find_continue(root, off)
            if hit:
                break
        if not hit:
            quiet += 1
            if quiet >= 4:                       # 连续 4 次（约 10s）没按钮 = 点完了
                log(f"收尾完成：共点 Continue {clicks} 次（{time.time()-t0:.0f}s）")
                return clicks
            if quiet == 2:
                # 排障：把当前看得见的按钮文案打出来，下次一看就知道是不是文案没匹配上
                try:
                    root = muse_frame(page) or page
                    texts = []
                    for el in root.locator("button, [role='button'], a").all()[:10]:
                        try:
                            t = (el.inner_text(timeout=1000) or "").strip().replace("\n", " ")
                            if t:
                                texts.append(t[:20])
                        except Exception:
                            continue
                    if texts:
                        log(f"收尾：当前可见按钮 {texts}")
                except Exception:
                    pass
            page.wait_for_timeout(2500)
            continue
        quiet = 0
        loc, txt, box = hit
        x = box["x"] + box["width"] / 2
        y = box["y"] + box["height"] / 2
        log(f"收尾：点 {txt!r} @ ({x:.0f},{y:.0f})")
        if click_continue(page, loc, txt, box):
            clicks += 1
        else:
            # 点了但页面没动：可能是同一屏的第二个按钮，继续找；累计 3 次没效果就放弃
            clicks += 1
            if clicks >= max_clicks:
                break
        page.wait_for_timeout(1200)
    left = False
    try:
        left = bool(find_continue(muse_frame(page) or page))
    except Exception:
        pass
    if left:
        log("警告：收尾结束但页面上还留着 Continue 没点掉，账号可能仍被判成「等候」")
    log(f"收尾结束：clicks={clicks}，用时 {time.time()-t0:.0f}s")
    return clicks


def ensure_landed(page, timeout: int = 120) -> bool:
    """决定要不要点返回：按当前 frame 状态判断，而不是盲点。"""
    t0 = time.time()
    backs = 0
    while time.time() - t0 < timeout:
        f = muse_frame(page)
        if f and "access/disclosure" in unquote(f.url):
            log("已落地 disclosure 页")
            return True

        callback = frame_url(page, "auth.meta.com")
        if callback:
            txt = ""
            try:
                txt = callback.inner_text("body")
            except Exception:
                pass
            if "something went wrong" in txt.lower() or "Sorry" in txt:
                if backs < 2:
                    log("检测到 OIDC 回调死页面 -> 点返回")
                    if click_back(page):
                        backs += 1
                        page.wait_for_timeout(6000)
                        continue
            else:
                log("OIDC 回调页还在加载，等待")
            page.wait_for_timeout(3000)
            continue

        text = body_text(page)
        if "正在加载您的网站" in text or "正在通过Shifter" in text:
            log("代理正在切换页面，等待")
            page.wait_for_timeout(3000)
            continue

        if f and "muse.ai" in f.url:
            log(f"muse 页面: {f.url[:70]}")
            return True

        # 状态不明，等满 60 秒再点一次返回
        if time.time() - t0 > 60 and backs < 2:
            log("状态不明 -> 点一次返回")
            if click_back(page):
                backs += 1
                page.wait_for_timeout(6000)
                continue
        page.wait_for_timeout(3000)
    log("ensure_landed 超时")
    return False


def handle_gate(page, timeout: int = 150) -> bool:
    """守门：验证弹窗就点、报错页就重载、加载中就等，直到 muse 表单真的出来。"""
    t0 = time.time()
    clicks = 0
    reloads = 0
    while time.time() - t0 < timeout:
        f = muse_frame(page)
        if f:
            try:
                if f.evaluate(EMAIL_JS):
                    log(f"登录表单已就绪（{time.time()-t0:.0f}s）")
                    return True
            except Exception:
                pass

        # Shifter 报错页：The connection could not be established -> 点重新加载
        try:
            body = page.inner_text("body")
        except Exception:
            body = ""
        if "could not be established" in body or "Select Reload" in body:
            if reloads < 3:
                reloads += 1
                btn = page.locator('button[aria-label="重新加载"]').first
                log(f"代理报连接失败，点重新加载 第{reloads}次")
                if btn.count():
                    btn.click()
                page.wait_for_timeout(8000)
                continue

        if is_blocked(page):
            r = captcha_rect(page)
            if r and clicks < 3:
                log(f"弹窗可见，验证行 {r['x']:.0f},{r['y']:.0f} -> 点一次")
                click_captcha(page, r)
                clicks += 1
                page.wait_for_timeout(5000)
                continue
            if clicks >= 3:
                log("点了 3 次仍未过")
                return False
        page.wait_for_timeout(1500)
    log(f"守门超时（{timeout}s）")
    return False


def type_email_verified(page, inp, email: str, tries: int = 4) -> bool:
    """真实按键逐字输入（React 认这个），每次校验，不对就整体重来。"""
    for attempt in range(tries):
        try:
            inp.click()
            page.wait_for_timeout(300)
            page.keyboard.press("Control+A")
            page.keyboard.press("Delete")
            page.wait_for_timeout(250)
            page.keyboard.type(email, delay=140)
            page.wait_for_timeout(500)
            got = inp.input_value()
            if got == email:
                log(f"输入成功（第{attempt+1}次）")
                return True
            log(f"WARN 第{attempt+1}次得到 {got!r}，重来")
            page.wait_for_timeout(600)
        except Exception as e:
            log(f"输入异常: {e}")
    return False


def type_exact(page, loc, target: str, rounds: int = 3) -> bool:
    """逐字输入并逐字校验。清空用 Esc + 退格，兼容日文页面的输入法合成状态。"""
    for r in range(rounds):
        try:
            loc.click()
            page.wait_for_timeout(250)
            page.keyboard.press("Escape")
            page.wait_for_timeout(120)
            page.keyboard.press("Control+A")
            page.keyboard.press("Delete")
            page.wait_for_timeout(120)
            for _ in range(3):
                if loc.input_value() == "":
                    break
                page.keyboard.press("Backspace")
                page.wait_for_timeout(40)
            if loc.input_value() != "":
                try:
                    loc.fill("")
                except Exception:
                    pass
                page.wait_for_timeout(120)
        except Exception:
            pass

        bad = False
        for i, ch in enumerate(target):
            page.keyboard.type(ch, delay=0)
            page.wait_for_timeout(70)
            v = loc.input_value()
            if v != target[: i + 1]:
                log(f"WARN 第{r+1}轮第{i+1}字符后变成 {v!r}")
                bad = True
                break
        if bad:
            page.wait_for_timeout(400)
            continue
        if loc.input_value() == target:
            log(f"逐字校验通过（第{r+1}轮）")
            return True
    return False


def continue_disabled(frame) -> bool:
    try:
        btn = frame.get_by_role("button", name="Continue", exact=True).first
        if not btn.count():
            return True
        return not btn.is_enabled()
    except Exception:
        return True


def fill_email_until_ready(page, frame, email: str, rounds: int = 6) -> bool:
    """填邮箱后等 Continue 变蓝（页面初始化要时间）；掉了就重填，直到按钮可用。"""
    inp = frame.locator('input[placeholder*="Mobile number or email"]').first
    for r in range(rounds):
        if not type_exact(page, inp, email):
            log(f"第{r+1}轮：输入没成功")
            page.wait_for_timeout(1500)
            continue
        for i in range(15):
            if not continue_disabled(frame):
                log(f"Continue 已可用（第{r+1}轮，等待 {i*2}s）")
                return True
            page.wait_for_timeout(2000)
            if inp.input_value() != email:
                log(f"第{r+1}轮：等待期间输入被清空，重填")
                break
        else:
            log(f"第{r+1}轮：等了 30s 仍是禁用")
    return False


def wait_input_ready(page, frame, timeout: int = 60) -> bool:
    """页面刚出来时能打字但会被初始化清空。反复试打一个字符并确认它留得住。"""
    inp = frame.locator('input[placeholder*="Mobile number or email"]').first
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            inp.click()
            page.wait_for_timeout(200)
            page.keyboard.press("Control+A")
            page.keyboard.press("Delete")
            page.keyboard.type("a", delay=0)
            page.wait_for_timeout(700)
            v1 = inp.input_value()
            page.wait_for_timeout(900)
            v2 = inp.input_value()
            if v1 == "a" and v2 == "a":
                page.keyboard.press("Control+A")
                page.keyboard.press("Delete")
                page.wait_for_timeout(200)
                log(f"输入框就绪（{time.time()-t0:.0f}s）")
                return True
        except Exception:
            pass
        page.wait_for_timeout(1500)
    log("输入框一直不自稳定")
    return False


def get_exit_ip(page):
    """在代理会话里查出口 IP（走同一会话，反映真实出口）。"""
    f = muse_frame(page)
    if f is None:
        for cand in page.frames:
            if "/service/" in cand.url:
                f = cand
                break
    if f is None:
        return None
    try:
        raw = f.evaluate(
            """async () => {
                const r = await fetch('https://ipinfo.io/json', {cache: 'no-store'});
                return await r.text();
            }""")
        return json.loads(raw)
    except Exception as e:
        log(f"查 IP 失败: {e}")
        return None


def rotate_to_unique_ip(page, url: str, country: str, tries: int = 4) -> dict | None:
    """确保当前会话的出口 IP 没用过：撞了就结束会话、重开、再过验证。"""
    used_file = Path("ips.json")
    used = json.loads(used_file.read_text(encoding="utf-8")) if used_file.exists() else []

    for i in range(tries):
        info = get_exit_ip(page)
        ip = (info or {}).get("ip")
        if not ip:
            log("拿不到出口 IP，跳过查重")
            return None
        if ip not in [u.get("ip") for u in used]:
            entry = {"ip": ip, "country": (info or {}).get("country"),
                     "city": (info or {}).get("city"), "org": (info or {}).get("org"),
                     "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
            used.append(entry)
            used_file.write_text(json.dumps(used, ensure_ascii=False, indent=1), encoding="utf-8")
            log(f"出口 IP 新: {ip} {entry['org']}")
            return entry

        log(f"出口 IP 重复（{ip}），换会话 第{i+1}次")
        btn = page.locator('button[aria-label="结束会话"]').first
        if btn.count():
            btn.click()
            page.wait_for_timeout(2500)
        page.goto(url, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(2500)
        handle_gate(page, timeout=60)
    return None


def classify_landing(page) -> tuple[str, str]:
    """看当前页面判断状态：ready / waitlist / login / unknown。"""
    f = muse_frame(page)
    if not f:
        return "unknown", ""
    try:
        txt = re.sub(r"\s+", " ", f.inner_text("body"))
    except Exception:
        txt = ""
    url = unquote(f.url)
    low = txt.lower()
    if "join the waitlist" in low or "isn't available in your country" in low:
        return "waitlist", txt
    if "log in or create an account" in low or "mobile number or email" in low:
        return "login", txt
    if find_continue(f):
        return "onboarding", txt      # 还有 Continue 没点：账号还在半路，点完再判
    if "access/disclosure" in url or "get started with muse" in low:
        return "ready", txt
    # 已进入 Muse 应用本体（左侧 Chats 栏 / 输入框），说明权限已经批下来
    if "open chat" in low or "new chat" in low or "search chats" in low:
        return "ready", txt
    return "unknown", txt


def recheck_access(page, country: str, timeout: int = 180) -> tuple[str, str]:
    """落地不明时，直接去 /access 复核一次登录态。"""
    finish_onboarding(page, timeout=45, max_clicks=3)   # 先点掉半路的 Continue，别带着没走完的流程跳走
    state, txt = classify_landing(page)                 # 已经落地就别再折腾跳转（省 3 分钟守门等待）
    if state in ("ready", "waitlist"):
        log(f"当前页已是 {state}，无需再跳 /access")
        return state, txt
    log("落地未知，复核 /access …")
    try:
        page.goto(build_url("https://muse.ai/access", country),
                  wait_until="domcontentloaded", timeout=90000)
    except Exception as e:
        log(f"复核跳转失败: {e}")
    state, txt = classify_landing(page)
    if state in ("ready", "waitlist"):
        log(f"复核结果: {state}")
        return state, txt
    handle_gate(page, timeout=timeout)
    t0 = time.time()
    while time.time() - t0 < 90:
        state, txt = classify_landing(page)
        if state == "onboarding":
            log("复核页还有 Continue 没点，补点")
            finish_onboarding(page, timeout=45, max_clicks=3)
            continue
        if state in ("ready", "waitlist", "login"):
            log(f"复核结果: {state}")
            return state, txt
        page.wait_for_timeout(3000)
    return "unknown", ""


def cdp_alive(port: int) -> bool:
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1).read()
        return True
    except Exception:
        return False


def main() -> int:
    profile = Path(sys.argv[sys.argv.index("--profile") + 1]) if "--profile" in sys.argv else Path(".pw-profile2")
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 9223
    ws = sys.argv[sys.argv.index("--ws") + 1] if "--ws" in sys.argv else ""
    fresh = "--fresh" in sys.argv
    country = sys.argv[sys.argv.index("--country") + 1] if "--country" in sys.argv else "hk"
    tz = sys.argv[sys.argv.index("--tz") + 1] if "--tz" in sys.argv else FP_TZ.get(country, "Asia/Hong_Kong")
    locale = sys.argv[sys.argv.index("--locale") + 1] if "--locale" in sys.argv else "zh-HK"

    target = "https://muse.ai/"
    url = build_url(target, country)
    style = sys.argv[sys.argv.index("--email") + 1] if "--email" in sys.argv else ""
    redeem_code = sys.argv[sys.argv.index("--redeem-code") + 1] if "--redeem-code" in sys.argv else ""
    result_path = Path(sys.argv[sys.argv.index("--result") + 1]) if "--result" in sys.argv else None
    mail_watch.load_env()
    email = fission_email() if style == "fission" else rand_email()
    email = mail_watch.prepare_mailbox(email, log=log)
    first, last, month, day, year = rand_identity()
    log(f"本次账号: {email} / {first} {last} / {month} {day}, {year}")
    if not ws:
        if cdp_alive(port):
            log(f"复用已开着的浏览器 port={port}")
        else:
            launch(profile, port, locale)

    with sync_playwright() as pw:
        ep = ws if ws else f"http://127.0.0.1:{port}"
        log(f"连接 {(ep[:60])}")
        browser = pw.chromium.connect_over_cdp(ep)
        ctx = browser.contexts[0]
        page = next((p for p in ctx.pages if "shifter.io" in p.url), None)
        if page is None:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(60000)
        if not ws:                       # 本地 Chrome：自己补时区/语言/自动化标记
            apply_fp(page, tz, locale)

        # 1. 打开代理（--fresh 强制重载；已在代理页且没要求刷新就保留现场）
        if fresh or "shifter.io" not in page.url:
            log(f"打开 {url[:80]}…")
            page.goto(url, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(3000)
        else:
            log(f"沿用当前页面: {page.url[:80]}")

        # 2. 验证 + 等表单（守门循环，避免验证框晚弹导致空等）
        if not handle_gate(page, timeout=180):
            cdp_shot(page, Path("shots/reg_fail_gate.png"))
            log("ERROR: 没进到登录表单")
            return 8

        # 3. 记录出口 IP（默认只记录不换会话；加 --unique-ip 才查重换）
        info = get_exit_ip(page)
        if info and info.get("ip"):
            log(f"出口 IP: {info.get('ip')} / {info.get('city')} / {info.get('org')}")
            ips_file = Path("ips.json")
            hist = json.loads(ips_file.read_text(encoding="utf-8")) if ips_file.exists() else []
            hist.append({"ip": info.get("ip"), "city": info.get("city"), "org": info.get("org"),
                         "ts": time.strftime("%Y-%m-%d %H:%M:%S")})
            ips_file.write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")
            if "--unique-ip" in sys.argv:
                rotate_to_unique_ip(page, url, "hk")

        frame = wait_frame(page, EMAIL_JS, "email-form", 60)

        # 4. 填邮箱，并等到 Continue 真的可用（页面初始化需要时间）
        if not fill_email_until_ready(page, frame, email):
            log("ERROR: Continue 一直不可用")
            cdp_shot(page, Path("shots/reg_fail_disabled.png"))
            return 10
        inp = frame.locator('input[placeholder*="Mobile number or email"]').first
        log(f"已填邮箱: {inp.input_value()!r}")
        page.wait_for_timeout(500)
        # 提交：先回车（表单原生 submit），不行再按坐标点可见的 Continue
        submitted = False
        try:
            inp.press("Enter")
            log("已按回车提交")
            for _ in range(12):
                page.wait_for_timeout(1000)
                f = muse_frame(page)
                if f:
                    try:
                        if f.evaluate(CODE_JS):
                            submitted = True
                            break
                    except Exception:
                        pass
        except Exception as e:
            log(f"回车失败: {e}")

        if not submitted:
            btn = frame.get_by_role("button", name="Continue", exact=True).first
            try:
                box = btn.bounding_box()
                if box:
                    log(f"回车没进验证码页，改点按钮 ({box['x']+box['width']/2:.0f},{box['y']+box['height']/2:.0f})")
                    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                else:
                    btn.click(force=True)
                    log("没有坐标，直接 click(force)")
            except Exception as e:
                log(f"点 Continue 失败: {e}")
            for _ in range(12):
                page.wait_for_timeout(1000)
                f = muse_frame(page)
                if f:
                    try:
                        if f.evaluate(CODE_JS):
                            submitted = True
                            break
                    except Exception:
                        pass
        log(f"提交结果 submitted={submitted}")
        if not submitted:
            cdp_shot(page, Path("shots/reg_fail_submit.png"))
            return 9

        # 5. 等验证码页 + 收码
        frame = wait_frame(page, CODE_JS, "code-form", 30)
        code = wait_code(email, 180)
        if not code:
            log("ERROR: 没收到验证码")
            return 4
        cinp = frame.locator('input[aria-label*="code" i], input[inputmode="numeric"]').first
        type_slow(page, cinp, code)
        log(f"已填验证码 {code} -> {cinp.input_value()!r}")
        page.wait_for_timeout(800)
        frame.locator('button:has-text("Confirm")').first.click(force=True)
        log("已点 Confirm（验证码）")

        # 6. 资料页（姓名 + 生日，选完必须回读校验，年份常被默认值顶掉）
        frame = wait_frame(page, PROFILE_JS, "profile-form", 120)
        type_slow(page, frame.locator('input[aria-label="First name"]').first, first)
        type_slow(page, frame.locator('input[aria-label="Last name"]').first, last)

        want = {"Month": month, "Day": day, "Year": year}
        for attempt in range(3):
            for key, idx in (("Month", 0), ("Day", 1), ("Year", 2)):
                combos = frame.locator('[aria-label="Month"], [aria-label="Day"], [aria-label="Year"]')
                if idx < combos.count():
                    pick_option(page, frame, combos.nth(idx), want[key], scroll=True)
            page.wait_for_timeout(700)
            got = read_combos(frame)
            log(f"回读 {got} (第{attempt+1}次)")
            if got == [month, day, year]:
                break
        else:
            log("ERROR: 生日三项没选对，不点 Confirm")
            cdp_shot(page, Path("shots/reg_fail_birthday.png"))
            return 12

        conf = frame.locator('button:has-text("Confirm")').first
        log(f"Confirm enabled={conf.is_enabled()}")
        if not conf.is_enabled():
            log("ERROR: Confirm 未启用")
            cdp_shot(page, Path("shots/reg_fail_profile.png"))
            return 5
        conf.click()
        log("已点 Confirm（资料）")

        # 7. 收尾：最后一步的 Continue 必须点掉——不点直接跳 muse 会被判成「等候」
        page.wait_for_timeout(5000)
        finish_onboarding(page, timeout=180)
        landed = ensure_landed(page, timeout=150)
        finish_onboarding(page, timeout=60)     # 落地后若还冒出 Continue 再补点

        # 8. 落地页判定：必须区分「可用」和「waitlist 等候区」，waitlist 不算成功
        state = "unknown"
        page_text = ""
        t0 = time.time()
        while time.time() - t0 < 60:
            state, page_text = classify_landing(page)
            if state == "onboarding":
                log("落地页还有 Continue 没点，补点")
                finish_onboarding(page, timeout=60, max_clicks=3)
                continue
            if state in ("ready", "waitlist"):
                break
            page.wait_for_timeout(3000)

        # 落地不明：直接去 /access 复核一次登录态，别把好号丢了
        if state not in ("ready", "waitlist"):
            state, page_text = recheck_access(page, country)
            if state == "login":
                log("复核后是登录页 ⇒ 账号未建成")
                state = "failed"

        log(f"落地判定: {state} | 文字: {page_text[:120]}")

        # 邀请码：兑换池内码 + 取回 own_code 入池（--invite）；--invite-probe 只探测路径
        inv = {}
        want_invite = (redeem_code or "--invite" in sys.argv
                       or "--invite-probe" in sys.argv or "--own-code-only" in sys.argv)
        if state == "ready" and want_invite:
            fr = muse_frame(page)
            if fr is None:
                log("[invite] 没找到 muse 子框架，跳过")
            else:
                try:
                    import invite_pool
                    if "--own-code-only" in sys.argv and not redeem_code:
                        own = invite_pool.own_code(fr)
                        log(f"[invite] 只取本号邀请码: {own or '拿不到'}")
                        if own:
                            inv["own_code"] = own
                    elif redeem_code:
                        if not invite_pool.is_live(fr):
                            log("[invite] 账号不是活号，跳过兑换")
                            inv["redeem_reason"] = "not_live"
                        else:
                            ok, reason = invite_pool.redeem(fr, redeem_code)
                            log(f"[invite] 兑换指定码 {redeem_code}: "
                                f"{'成功' if ok else '失败 ' + str(reason)}")
                            inv["redeem_reason"] = str(reason)
                            if ok:
                                inv["redeemed_with"] = redeem_code
                    else:
                        inv = invite_pool.run_for_page(
                            fr, email, log, probe_only="--invite-probe" in sys.argv)
                except Exception as e:
                    log(f"[invite] 出错（不影响账号）: {e}")

        rec = {
            "email": email, "first": first, "last": last,
            "birthday": f"{year}-{MONTHS.get(month, '00')}-{int(day):02d}", "code": code,
            "country": country,
            "status": "registered" if state == "ready" else state,
            "page": page_text[:80],
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        for k in ("own_code", "redeemed_with"):
            if inv.get(k):
                rec[k] = inv[k]
        # 先落盘再截图：截图在某些代理页上会卡住，别让它把结果一起拖没了
        target_file = (Path(f"accounts_{country}.json") if state == "ready"
                       else Path(f"waitlist_{country}.json"))
        data = json.loads(target_file.read_text(encoding="utf-8")) if target_file.exists() else []
        data.append(rec)
        target_file.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"已写入 {target_file}（{len(data)} 条）")
        if result_path:
            result_path.parent.mkdir(parents=True, exist_ok=True)
            result_path.write_text(json.dumps({
                "email": email, "state": state, "status": rec["status"],
                "first": first, "last": last, "birthday": rec["birthday"],
                "country": country, "code": code, "ts": rec["ts"],
                "own_code": inv.get("own_code", ""),
                "redeemed_with": inv.get("redeemed_with", ""),
                "redeem_reason": inv.get("redeem_reason", ""),
            }, ensure_ascii=False), encoding="utf-8")
        cdp_shot(page, Path(f"shots/landing_{state}.png"))

        if state == "ready":
            return 0
        if state == "waitlist":
            log("结果: 进了 waitlist 等候区，不算成功，留给人工处理")
            return 13
        log("结果: 落地页未知，看截图")
        return 6


if __name__ == "__main__":
    raise SystemExit(main())