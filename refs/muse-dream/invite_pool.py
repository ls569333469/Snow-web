#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
invite_pool.py — 邀请码池：兑换别人的码 + 把自己账号的 own_code 回流进池（1 裂变 30）。

协议（来自 kakawaa/muse-JP-Reg，纯 HTTP 版，我们用页面内 fetch 复刻，靠 hatch_sess Cookie 鉴权）：

    GET  /api/hatch/invite               → 200 = 活号；返回本号邀请码
    POST /api/hatch/invite               → 取回/分配本账号专属 own_code（body 空）
    POST /api/hatch/invite-code/redeem   → {"code": "...", "supportsRedemptionStatus": true}
                                           200 且响应含 "success":true 即兑换成功
                                           reason 可能是 used_up / invalid / already_redeemed

前置条件：会话已激活（accept_tos）、VM 已唤醒（app 页自己会 mount），否则有效码也会误报 invalid。

池文件：invite_pool.json
    [{"code": "ABC123", "max_uses": 30, "uses": 0, "owner": "a@b.com",
      "status": "available"|"exhausted"|"invalid", "added": "..."}]
"""

from __future__ import annotations

import json
import time
from pathlib import Path

POOL_FILE = Path("invite_pool.json")
LOCK_FILE = Path("invite_pool.lock")
DEFAULT_MAX_USES = 30


# ------------------------------------------------------------------ 池文件读写

class _Lock:
    """跨进程互斥：多轮并行同时兑换时避免把同一个码发两次。"""

    def __init__(self, path: Path = LOCK_FILE, timeout: float = 20.0):
        self.path = path
        self.timeout = timeout
        self.fd = None

    def __enter__(self):
        deadline = time.time() + self.timeout
        while True:
            try:
                self.fd = self.path.open("x")
                return self
            except FileExistsError:
                if time.time() > deadline:
                    raise TimeoutError(f"等锁超时: {self.path}")
                time.sleep(0.1)

    def __exit__(self, *exc):
        try:
            if self.fd:
                self.fd.close()
        finally:
            self.path.unlink(missing_ok=True)


def load() -> list[dict]:
    if not POOL_FILE.exists():
        return []
    try:
        data = json.loads(POOL_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save(rows: list[dict]) -> None:
    POOL_FILE.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


def add(code: str, owner: str = "", max_uses: int = DEFAULT_MAX_USES) -> bool:
    """把 own_code 收进池。重复码不重复计。"""
    code = (code or "").strip()
    if not code:
        return False
    with _Lock():
        rows = load()
        if any(r.get("code") == code for r in rows):
            return False
        rows.append({
            "code": code, "max_uses": max_uses, "uses": 0, "owner": owner,
            "status": "available", "added": time.strftime("%Y-%m-%d %H:%M:%S"),
        })
        save(rows)
        return True


def claim() -> str:
    """取一个还能用的码（uses 未满、状态 available）。"""
    with _Lock():
        rows = load()
        for r in rows:
            if r.get("status") != "available":
                continue
            if int(r.get("uses") or 0) >= int(r.get("max_uses") or DEFAULT_MAX_USES):
                r["status"] = "exhausted"
                continue
            r["uses"] = int(r.get("uses") or 0) + 1
            code = r["code"]
            save(rows)
            return code
        save(rows)
        return ""


def finish(code: str, ok: bool, reason: str = "") -> None:
    """兑换结果回写：失败就还给池（不扣次数），码本身失效则淘汰。"""
    code = (code or "").strip()
    if not code:
        return
    with _Lock():
        rows = load()
        for r in rows:
            if r.get("code") != code:
                continue
            if ok:
                r["last_result"] = f"{time.strftime('%H:%M:%S')} ok"
            else:
                r["uses"] = max(0, int(r.get("uses") or 1) - 1)   # 没换成，次数退回去
                r["last_result"] = f"{time.strftime('%H:%M:%S')} {reason}"
                if reason in ("invalid", "used_up", "exhausted"):
                    r["status"] = "invalid" if reason == "invalid" else "exhausted"
            break
        save(rows)


def stats() -> str:
    rows = load()
    avail = sum(1 for r in rows
                if r.get("status") == "available"
                and int(r.get("uses") or 0) < int(r.get("max_uses") or DEFAULT_MAX_USES))
    return f"池内 {len(rows)} 个码，可用 {avail} 个"


# ------------------------------------------------------------------ 页面内调用

FETCH_JS = """
async ({method, path, body}) => {
  const opt = {method, credentials: 'include', headers: {}};
  if (body !== null && body !== undefined) {
    opt.headers['content-type'] = 'application/json';
    opt.body = JSON.stringify(body);
  }
  const r = await fetch(path, opt);
  const t = await r.text();
  return {status: r.status, text: t.slice(0, 600)};
}
"""


def page_fetch(page, method: str, path: str, body=None) -> dict:
    return page.evaluate(FETCH_JS, {"method": method, "path": path, "body": body})


def is_live(page) -> bool:
    try:
        return page_fetch(page, "GET", "/api/hatch/invite").get("status") == 200
    except Exception:
        return False


def own_code(page) -> str:
    """POST /api/hatch/invite：取回本账号专属邀请码（有的账号要先兑换过才分配）。"""
    try:
        r = page_fetch(page, "POST", "/api/hatch/invite")
    except Exception:
        return ""
    if r.get("status") != 200:
        return ""
    try:
        return (json.loads(r.get("text") or "{}").get("code") or "").strip()
    except Exception:
        return ""


def redeem(page, code: str) -> tuple[bool, str]:
    """兑换池内邀请码，返回 (成功?, reason)。"""
    try:
        r = page_fetch(page, "POST", "/api/hatch/invite-code/redeem",
                       {"code": code, "supportsRedemptionStatus": True})
    except Exception as e:
        return False, f"network_error:{e}"
    text = r.get("text") or ""
    if r.get("status") == 200 and '"success":true' in text.replace(" ", ""):
        return True, "redeemed"
    try:
        reason = json.loads(text).get("reason") or f"http-{r.get('status')}"
    except Exception:
        reason = f"http-{r.get('status')}"
    return False, reason


PROBE_JS = """
async () => {
  const base = location.pathname.replace(/\\/?$/, '');
  const tries = ['/api/hatch/invite', './api/hatch/invite', base + '/api/hatch/invite'];
  const out = {href: location.href, origin: location.origin,
               cookie: document.cookie.split('; ').map(c => c.split('=')[0]).join(','),
               results: []};
  for (const p of tries) {
    try {
      const r = await fetch(p, {credentials: 'include'});
      out.results.push([p, r.status, (await r.text()).slice(0, 160)]);
    } catch (e) {
      out.results.push([p, 'ERR', String(e).slice(0, 160)]);
    }
  }
  return out;
}
"""


def probe(frame, log=print) -> dict:
    """调试用：看清 muse 子框架里到底哪个路径能打到 /api/hatch/invite。"""
    try:
        info = frame.evaluate(PROBE_JS)
    except Exception as e:
        log(f"[invite] 探测失败: {e}")
        return {}
    log(f"[invite] frame={info.get('href')}")
    log(f"[invite] cookie 名={info.get('cookie')}")
    for path, status, text in info.get("results") or []:
        log(f"[invite] {path} -> {status} {text[:110]}")
    return info


def run_for_page(page, email: str, log=print, probe_only: bool = False) -> dict:
    """一轮收尾：兑换池内码（有的话）→ 取回 own_code → 回流进池。全程不改注册结果。"""
    out = {"live": False, "redeemed_with": "", "own_code": "", "pooled": False, "reason": ""}
    if probe_only:
        probe(page, log)
        return out
    out["live"] = is_live(page)
    log(f"[invite] 活号校验: {'200 有效' if out['live'] else '未就绪（仍会尝试取码）'}  {stats()}")

    code = claim()
    if code:
        ok, reason = redeem(page, code)
        finish(code, ok, reason)
        log(f"[invite] 兑换 {code}: {'成功' if ok else '失败(' + reason + ')'}")
        if ok:
            out["redeemed_with"] = code
        elif reason == "already_redeemed":
            out["redeemed_with"] = code
        out["reason"] = reason
    else:
        log("[invite] 池里没有可用码，跳过兑换（账号本身已激活，直接取 own_code）")

    own = own_code(page)
    if own:
        out["own_code"] = own
        out["pooled"] = add(own, owner=email)
        log(f"[invite] 本号 own_code={own}" + ("，已入池（可用 30 次）" if out["pooled"] else "，池里已有"))
    else:
        log("[invite] 本号还没分配 own_code（多半要先兑换一次邀请码）")
    return out
