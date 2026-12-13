#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mail_watch.py — 收取注册验证码（支持自建 cloudflare_temp_email API 或 Gmail IMAP）。

    python mail_watch.py --test                 # 连通性 + 最近 5 封
    python mail_watch.py --list 10              # 最近 10 封
    python mail_watch.py --wait 120             # 轮询等新邮件（发到 MAIL_DOMAIN）
    python mail_watch.py --wait 120 --code      # 只取验证码

配置从 .env 或环境变量读取（优先使用 cloudflare_temp_email）：
    CF_MAIL_URL / CF_MAIL_ADMIN_PASSWORD / CF_MAIL_CUSTOM_AUTH / MAIL_DOMAIN
    或 GMAIL_USER / GMAIL_APP_PASSWORD / MAIL_DOMAIN
"""

from __future__ import annotations
from common import chrome_path as _chrome_path  # noqa: E402


import argparse
import email
import imaplib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from email.header import decode_header, make_header
from pathlib import Path

HOST = "imap.gmail.com"
PORT = 993
PROXY = os.environ.get("IMAP_HTTP_PROXY", "")
_CF_JWTS: dict[str, str] = {}


def load_env() -> None:
    """.env 先看当前目录，再看本项目目录（从别的目录启动也能读到）。"""
    here = Path(__file__).resolve().parent
    for envf in (Path(".env"), here / ".env"):
        if not envf.exists():
            continue
        for line in envf.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        return


class ProxiedIMAP(imaplib.IMAP4_SSL):
    """经本地 HTTP 代理（CONNECT 隧道）连 IMAP，绕开直连被阻断。"""

    def __init__(self, host: str = HOST, port: int = PORT, proxy: str = PROXY):
        self._proxy = proxy
        super().__init__(host, port)

    def _create_socket(self, timeout=None):
        import socket
        import ssl as _ssl

        ph, _, pp = self._proxy.partition(":")
        s = socket.create_connection((ph, int(pp)), timeout or 25)
        req = f"CONNECT {self.host}:{self.port} HTTP/1.1\r\nHost: {self.host}:{self.port}\r\n\r\n"
        s.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = s.recv(1024)
            if not chunk:
                break
            buf += chunk
        if b" 200 " not in buf.split(b"\r\n")[0]:
            raise OSError(f"proxy CONNECT failed: {buf[:80]!r}")
        ctx = _ssl.create_default_context()
        return ctx.wrap_socket(s, server_hostname=self.host)


def connect():
    test = os.environ.get("IMAP_HTTP_PROXY", "").strip() or PROXY
    user = os.environ["GMAIL_USER"]
    pwd = os.environ["GMAIL_APP_PASSWORD"].replace(" ", "")
    if test:
        try:
            conn = ProxiedIMAP(HOST, PORT, test)
        except Exception as e:
            print(f"[mail] 代理连接失败({e})，改直连", flush=True)
            conn = imaplib.IMAP4_SSL(HOST, PORT, timeout=25)
    else:
        conn = imaplib.IMAP4_SSL(HOST, PORT, timeout=25)
    conn.login(user, pwd)
    return conn


def dec(v: str | None) -> str:
    if not v:
        return ""
    try:
        return str(make_header(decode_header(v)))
    except Exception:
        return v


def _parse_rfc822(raw: bytes | str) -> dict:
    msg = (email.message_from_bytes(raw) if isinstance(raw, bytes)
           else email.message_from_string(raw))
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() in ("text/plain", "text/html"):
                try:
                    payload = part.get_payload(decode=True)
                    if payload is not None:
                        body += payload.decode(part.get_content_charset() or "utf-8", "ignore")
                except Exception:
                    pass
    else:
        try:
            payload = msg.get_payload(decode=True)
            if payload is not None:
                body = payload.decode(msg.get_content_charset() or "utf-8", "ignore")
            else:
                body = str(msg.get_payload())
        except Exception:
            body = str(msg.get_payload())

    return {
        "from": dec(msg.get("From")),
        "to": dec(msg.get("To")),
        "subject": dec(msg.get("Subject")),
        "date": msg.get("Date") or "",
        "body": body,
    }


def fetch(conn, uid: bytes) -> dict:
    typ, data = conn.uid("FETCH", uid, "(RFC822)")
    raw = data[0][1] if data and data[0] else b""
    if not raw:
        return {}
    parsed = _parse_rfc822(raw)
    parsed["uid"] = uid.decode()
    return parsed


# ------------------------------------------------ cloudflare_temp_email API

def cf_base_url() -> str:
    return (os.environ.get("CF_MAIL_URL") or "").strip().rstrip("/")


def provider() -> str:
    return "cf_temp_email" if cf_base_url() else "gmail"


def _http_opener():
    proxy = (os.environ.get("IMAP_HTTP_PROXY") or PROXY or "").strip()
    if proxy:
        if "://" not in proxy:
            proxy = "http://" + proxy
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener()


def _cf_request(method: str, path: str, body: dict | None = None,
                headers: dict[str, str] | None = None) -> dict | list:
    base = cf_base_url()
    if not base:
        raise RuntimeError("未配置 CF_MAIL_URL")
    url = base + path
    hdrs = {
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    }
    custom_auth = (os.environ.get("CF_MAIL_CUSTOM_AUTH") or "").strip()
    if custom_auth:
        hdrs["x-custom-auth"] = custom_auth
    if headers:
        hdrs.update(headers)
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with _http_opener().open(req, timeout=25) as resp:
            raw = resp.read().decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", "ignore")[:200]
        except Exception:
            pass
        raise RuntimeError(f"HTTP {e.code} {path}: {err_body}") from e
    return json.loads(raw) if raw.strip() else {}


def _parse_cf_mail(item: dict) -> dict:
    raw = item.get("raw") or ""
    parsed = _parse_rfc822(raw) if raw else {
        "from": "", "to": "", "subject": "", "date": "", "body": "",
    }
    extra_body = " ".join(str(item.get(k) or "") for k in ("text", "html") if item.get(k))
    body = parsed["body"] or extra_body
    if extra_body and extra_body not in body:
        body = body + "\n" + extra_body
    return {
        "uid": str(item.get("id") or ""),
        "from": parsed["from"] or str(item.get("source") or ""),
        "to": parsed["to"] or str(item.get("address") or ""),
        "address": str(item.get("address") or ""),
        "subject": parsed["subject"] or str(item.get("subject") or ""),
        "date": str(item.get("created_at") or parsed["date"] or ""),
        "body": body,
    }


def prepare_mailbox(email_addr: str, log=print) -> str:
    """需要时调用 /api/new_address 预先创建邮箱并缓存 JWT，返回实际注册地址。"""
    if provider() != "cf_temp_email":
        return email_addr
    admin_pwd = (os.environ.get("CF_MAIL_ADMIN_PASSWORD") or "").strip()
    force_create = (os.environ.get("CF_MAIL_CREATE_ADDRESS") or "").strip().lower() in ("1", "true", "yes")
    if admin_pwd and not force_create:
        return email_addr

    local_part, _, domain = email_addr.partition("@")
    payload = {"name": local_part}
    if domain:
        payload["domain"] = domain
    res = _cf_request("POST", "/api/new_address", body=payload)
    if not isinstance(res, dict) or not res.get("jwt"):
        raise RuntimeError(f"创建临时邮箱失败: {res}")
    actual = (res.get("address") or email_addr).strip()
    _CF_JWTS[actual.lower()] = res["jwt"]
    if actual.lower() != email_addr.lower():
        _CF_JWTS[email_addr.lower()] = res["jwt"]
    log(f"[mail] 已通过 cloudflare_temp_email 创建邮箱: {actual}")
    return actual


def cf_list_mails(address: str = "", limit: int = 10) -> list[dict]:
    admin_pwd = (os.environ.get("CF_MAIL_ADMIN_PASSWORD") or "").strip()
    jwt = _CF_JWTS.get(address.lower(), "") if address else ""
    if admin_pwd:
        qs = f"limit={limit}&offset=0"
        if address:
            qs += "&address=" + urllib.parse.quote(address)
        res = _cf_request("GET", f"/admin/mails?{qs}", headers={"x-admin-auth": admin_pwd})
    elif jwt:
        res = _cf_request("GET", f"/api/mails?limit={limit}&offset=0",
                          headers={"Authorization": f"Bearer {jwt}"})
    else:
        raise RuntimeError("请配置 CF_MAIL_ADMIN_PASSWORD，或先调用 prepare_mailbox 创建地址")
    rows = res.get("results", []) if isinstance(res, dict) else (res if isinstance(res, list) else [])
    return [_parse_cf_mail(r) for r in rows if isinstance(r, dict)]


def wait_code_cf(email_addr: str, timeout: int = 180, log=print) -> str | None:
    """轮询 cloudflare_temp_email 接口等待指定地址的验证码邮件。"""
    log(f"等验证码邮件 (cloudflare_temp_email) -> {email_addr}（最多 {timeout}s）")
    admin_pwd = (os.environ.get("CF_MAIL_ADMIN_PASSWORD") or "").strip()
    t0 = time.time()
    last_err = ""
    seen_tos: list[str] = []
    target = email_addr.lower()
    while time.time() - t0 < timeout:
        mails: list[dict] = []
        try:
            mails = cf_list_mails(address=email_addr, limit=10)
            if not mails and admin_pwd and time.time() - t0 > 20:
                mails = cf_list_mails(address="", limit=15)
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"[:160]
            if msg != last_err:
                log(f"[mail] cloudflare_temp_email 请求异常: {msg}")
                last_err = msg

        for m in mails:
            addr_blob = f"{m.get('address', '')} {m.get('to', '')}".lower()
            if target not in addr_blob:
                continue
            code = extract_code(m["body"])
            if code:
                log(f"收到验证码 {code}（{(m['subject'] or '')[:40]}）")
                return code

        if admin_pwd and time.time() - t0 > 45 and not seen_tos:
            try:
                recent = cf_list_mails(address="", limit=3)
                seen_tos = [f"{(m.get('address') or m.get('to') or '')[:40]}" for m in recent]
                log(f"最近 3 封收件人: {seen_tos}")
            except Exception:
                pass
        time.sleep(3)
    log("收码超时")
    return None


def latest(conn, n: int) -> list[dict]:
    conn.select("INBOX", readonly=True)
    typ, data = conn.uid("SEARCH", None, "ALL")
    uids = (data[0] or b"").split()
    out = []
    for uid in uids[-n:][::-1]:
        out.append(fetch(conn, uid))
    return out


def extract_code(text: str) -> str | None:
    """从正文里挖验证码：优先 4~8 位数字，其次带 code 字样的串。"""
    t = re.sub(r"<[^>]+>", " ", text)
    for pat in (
        r"(?:code|验证码|verification)[^0-9]{0,20}(\d{4,8})",
        r"\b(\d{6})\b",
        r"\b(\d{4,8})\b",
    ):
        m = re.search(pat, t, re.I)
        if m:
            return m.group(1)
    return None


def _main_cf(args, domain: str) -> int:
    base = cf_base_url()
    admin_pwd = (os.environ.get("CF_MAIL_ADMIN_PASSWORD") or "").strip()
    print(f"[OK] 当前收信方式: cloudflare_temp_email ({base})", flush=True)

    if not admin_pwd:
        settings = _cf_request("GET", "/open_api/settings")
        domains = settings.get("domains") if isinstance(settings, dict) else []
        print(f"[OK] 接口连通成功，服务端可用域名: {domains}", flush=True)
        print("[i] 未配置 CF_MAIL_ADMIN_PASSWORD：运行时将自动调用 /api/new_address 创建邮箱并取码", flush=True)
        return 0

    if args.test or args.list:
        mails = cf_list_mails(address=args.address, limit=args.list)
        print(f"[OK] 管理员接口鉴权通过，拉取到 {len(mails)} 封邮件", flush=True)
        for m in mails:
            print(f"\n--- uid={m['uid']} {m['date']}")
            print(f"    From: {m['from'][:70]}")
            print(f"    To  : {(m.get('address') or m['to'])[:70]}")
            print(f"    Subj: {m['subject'][:70]}")
            code = extract_code(m["body"])
            if code:
                print(f"    Code: {code}")
            if domain and domain in (m["to"] + m.get("address", "") + m["from"]):
                print(f"    >>> 命中域名 {domain}")
        return 0

    if args.wait:
        print(f"[..] 轮询 {args.wait}s，等发给 *@{domain} 的新邮件", flush=True)
        seen = {m["uid"] for m in cf_list_mails(address=args.address, limit=5)}
        deadline = time.time() + args.wait
        while time.time() < deadline:
            for m in cf_list_mails(address=args.address, limit=5):
                if m["uid"] in seen:
                    continue
                seen.add(m["uid"])
                hit = (not domain) or (domain in (m["to"] + m.get("address", "") + m["from"]))
                if not hit:
                    continue
                if args.code:
                    c = extract_code(m["body"])
                    print(c or f"[?] 没抽到验证码，Subj={m['subject']}", flush=True)
                else:
                    print(f"\n[NEW] {m['date']} | {m['from'][:60]}")
                    print(f"      To: {(m.get('address') or m['to'])[:60]} | Subj: {m['subject'][:60]}")
                    print(f"      Code: {extract_code(m['body'])}")
                return 0
            time.sleep(3)
        print("[..] 超时，没等到新邮件", flush=True)
        return 4
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--list", type=int, default=5)
    ap.add_argument("--wait", type=int, default=0, help="轮询秒数")
    ap.add_argument("--code", action="store_true", help="只打印验证码")
    ap.add_argument("--domain", default="")
    ap.add_argument("--address", default="", help="按指定收件地址查询（cloudflare_temp_email 管理员模式）")
    args = ap.parse_args()

    load_env()
    domain = args.domain or os.environ.get("MAIL_DOMAIN", "")

    if provider() == "cf_temp_email":
        return _main_cf(args, domain)

    conn = connect()
    print(f"[OK] 已登录 {os.environ['GMAIL_USER']}", flush=True)
    print(f"[OK] 收件箱: {conn.select('INBOX', readonly=True)[1][0].decode()}", flush=True)

    if args.test or args.list:
        for m in latest(conn, args.list):
            print(f"\n--- uid={m['uid']} {m['date']}")
            print(f"    From: {m['from'][:70]}")
            print(f"    To  : {m['to'][:70]}")
            print(f"    Subj: {m['subject'][:70]}")
            code = extract_code(m["body"])
            if code:
                print(f"    Code: {code}")
            if domain and domain in (m["to"] + m["from"]):
                print(f"    >>> 命中转发域名 {domain}")
        conn.logout()
        return 0

    if args.wait:
        print(f"[..] 轮询 {args.wait}s，等发给 *@{domain} 的新邮件", flush=True)
        seen = {m["uid"] for m in latest(conn, 5)}
        deadline = time.time() + args.wait
        while time.time() < deadline:
            for m in latest(conn, 5):
                if m["uid"] in seen:
                    continue
                seen.add(m["uid"])
                hit = (not domain) or (domain in (m["to"] + m["from"]))
                if not hit:
                    continue
                if args.code:
                    c = extract_code(m["body"])
                    print(c or f"[?] 没抽到验证码，Subj={m['subject']}", flush=True)
                else:
                    print(f"\n[NEW] {m['date']} | {m['from'][:60]}")
                    print(f"      To: {m['to'][:60]} | Subj: {m['subject'][:60]}")
                    print(f"      Code: {extract_code(m['body'])}")
                conn.logout()
                return 0
            time.sleep(3)
        print("[..] 超时，没等到新邮件", flush=True)
        conn.logout()
        return 4

    conn.logout()
    return 0


if __name__ == "__main__":
    sys.exit(main())