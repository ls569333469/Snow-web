#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_new.py — 为每一轮准备一个干净的浏览器环境，然后跑完整注册。

两种引擎（默认 local，比特留作备用）：

    python run_new.py                      # local：自建 Chrome + 独立 user-data-dir，零额度
    python run_new.py --times 3 --par      # 3 轮并行
    python run_new.py --engine bit         # 走比特指纹浏览器（免费版每天最多新建 20 个窗口）
    python run_new.py --keep               # 跑完不关窗口 / 不删目录（方便你看）

local 引擎要点：每轮新建 profiles/<国家>_<时间戳>/，Chrome 用 --user-data-dir 指向它，
时区/语言/自动化标记由 muse_register.apply_fp() 用 CDP 覆盖；跑完杀 Chrome 并删目录。
流量仍然走 shifter 网页代理，所以不需要给浏览器配代理。

bit 引擎要点：时区 Asia/Hong_Kong、语言 zh-HK、randomFingerprint 开、
启动前清 cookie/缓存，保证每个 profile 都是新的；跑完删 profile 释放免费额度。
"""

from __future__ import annotations
from common import chrome_path as _chrome_path  # noqa: E402


import os

import json
import shutil
import socket
import sys
import time
import urllib.request
from pathlib import Path

API = "http://127.0.0.1:54345"
PROFILES = Path("profiles")

ENGINE: str | None = None


def engine() -> str:
    """bit = 比特指纹浏览器；local = 自建 Chrome。命令行优先，其次环境变量 ENGINE。"""
    global ENGINE
    if ENGINE is None:
        val = ""
        if "--engine" in sys.argv:
            val = sys.argv[sys.argv.index("--engine") + 1]
        if not val:
            val = os.environ.get("ENGINE", "")
        ENGINE = val.strip().lower()
        if ENGINE not in ("bit", "local"):
            ENGINE = "local"
    return ENGINE


def post(path: str, payload: dict) -> dict:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(API + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode())


GEO = {
    "hk": ("Asia/Hong_Kong", "zh-HK"),
    "jp": ("Asia/Tokyo", "ja-JP"),
    "tw": ("Asia/Taipei", "zh-TW"),
    "sg": ("Asia/Singapore", "en-SG"),
    "kr": ("Asia/Seoul", "ko-KR"),
    "us": ("America/New_York", "en-US"),
    "uk": ("Europe/London", "en-GB"),
    "mo": ("Asia/Macau", "zh-MO"),
}


def geo(country: str) -> tuple[str, str]:
    return GEO.get(country.lower(), ("Asia/Hong_Kong", "zh-HK"))


# ---------------------------------------------------------------- 比特引擎

def create_profile(tag: str, country: str = "hk") -> str:
    tz, locale = geo(country)
    fp = {
        "coreVersion": "124",
        "ostype": "PC",
        "os": "Win32",
        "isIpCreateTimeZone": False,
        "timeZone": tz,
        "isIpCreateLanguage": False,
        "languages": locale,
        "isIpCreateDisplayLanguage": False,
        "displayLanguages": locale,
        "isIpCreatePosition": False,
        "webRTC": "disabled",
        "randomFingerprint": True,
        "clearCookiesBeforeLaunch": True,
        "clearCacheFilesBeforeLaunch": True,
        "clearHistoriesBeforeLaunch": True,
    }
    res = post("/browser/update", {
        "name": f"muse_{country}_{tag}",
        "proxyMethod": 2,
        "proxyType": "noproxy",
        "browserFingerPrint": fp,
    })
    if not res.get("success"):
        raise RuntimeError(f"建 profile 失败: {res}")
    pid = res["data"]["id"]
    print(f"[profile] {res['data']['name']} {pid} tz={tz} locale={locale}", flush=True)
    return pid


def open_profile(pid: str) -> str:
    res = post("/browser/open", {"id": pid})
    if not res.get("success"):
        raise RuntimeError(f"打开失败: {res}")
    ws = res["data"]["ws"]
    print(f"[ws] {ws}", flush=True)
    return ws


def close_profile(pid: str) -> None:
    try:
        post("/browser/close", {"id": pid})
    except Exception:
        pass


def delete_profile(pid: str) -> None:
    """窗口和 profile 都清掉，释放免费额度。"""
    try:
        res = post("/browser/delete", {"id": pid})
        print(f"[clean] 删除 {pid}: {res.get('success')}", flush=True)
    except Exception as e:
        print(f"[clean] 删除 {pid} 失败: {e}", flush=True)


def cleanup_bit() -> None:
    """清掉所有旧 profile，释放免费额度（开跑前调用）。"""
    try:
        rows = post("/browser/list", {"page": 0, "pageSize": 100})["data"]["list"]
    except Exception as e:
        print(f"[clean] 读取列表失败: {e}", flush=True)
        return
    for r in rows:
        try:
            post("/browser/close", {"id": r["id"]})
        except Exception:
            pass
        try:
            post("/browser/delete", {"id": r["id"]})
        except Exception:
            pass
    if rows:
        print(f"[clean] 清掉 {len(rows)} 个旧 profile", flush=True)


# ---------------------------------------------------------------- 自建引擎

def pick_port(start: int = 9300) -> int:
    """找一个没被占用的本地端口给这一轮的 Chrome 用。"""
    for port in range(start, start + 200):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise RuntimeError("9300-9499 没有空闲端口")


def new_local_dir(country: str, tag: str) -> Path:
    PROFILES.mkdir(parents=True, exist_ok=True)
    d = PROFILES / f"{country}_{tag}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def stop_local(prof_dir: Path, keep: bool) -> None:
    """按 .chrome.pid 收掉这一轮的 Chrome，再把目录删掉。"""
    pidf = prof_dir / ".chrome.pid"
    if pidf.exists():
        try:
            pid = int(pidf.read_text(encoding="utf-8").strip())
            import subprocess
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, timeout=20)
        except Exception:
            pass
    if keep:
        return
    for _ in range(3):
        try:
            shutil.rmtree(prof_dir, ignore_errors=False)
            return
        except Exception:
            time.sleep(1.5)
    shutil.rmtree(prof_dir, ignore_errors=True)


def cleanup_local() -> None:
    """删掉上次没清干净的 profile 目录。"""
    if not PROFILES.exists():
        return
    n = 0
    for d in PROFILES.iterdir():
        if d.is_dir():
            stop_local(d, keep=False)
            n += 1
    if n:
        print(f"[clean] 清掉 {n} 个旧环境目录", flush=True)


# ---------------------------------------------------------------- 轮次调度

def build_round(i: int, country: str, script: str, keep: bool, extra: list[str] | None = None):
    """准备第 i 轮：返回 (key, close_fn, cmd)。两种引擎的差异都收在这里。"""
    tag = time.strftime("%m%d%H%M%S") + f"_{i+1}"

    if engine() == "bit":
        pid = create_profile(tag, country)
        ws = open_profile(pid)

        def close_bit():
            close_profile(pid)
            if not keep:
                delete_profile(pid)

        cmd = [sys.executable, "-u", script, "--ws", ws, "--fresh"]
        if script == "muse_register.py":
            cmd += ["--country", country]
        cmd += extra or []
        print(f"[run] 第{i+1}轮 引擎=bit 国家={country} pid={pid}", flush=True)
        return pid, close_bit, cmd

    tz, locale = geo(country)
    prof_dir = new_local_dir(country, tag)
    port = pick_port()

    def close_local():
        stop_local(prof_dir, keep)

    cmd = [sys.executable, "-u", script,
           "--profile", str(prof_dir), "--port", str(port), "--fresh"]
    if script == "muse_register.py":
        cmd += ["--country", country, "--tz", tz, "--locale", locale]
    cmd += extra or []
    print(f"[run] 第{i+1}轮 引擎=local 国家={country} dir={prof_dir} port={port}", flush=True)
    return str(prof_dir), close_local, cmd


def run_parallel(times: int, keep: bool, countries: list[str], script: str = "muse_register.py",
                 extra: list[str] | None = None) -> int:
    """同时为每一轮准备环境，并并行跑各自的注册进程（可按国家分配）。"""
    import subprocess

    shots = Path("shots")
    shots.mkdir(parents=True, exist_ok=True)      # 没有 shots 目录时 open() 会直接 FileNotFoundError

    jobs = []
    for i in range(times):
        country = countries[i % len(countries)]
        try:
            key, close_fn, cmd = build_round(i, country, script, keep, extra)
        except Exception as e:
            # 单轮起不来不影响其他轮
            print(f"[run] 第{i+1}轮启动失败: {e}", flush=True)
            continue
        log_name = f"shots/{country}_{time.strftime('%H%M%S')}_{i+1}.log"
        logf = open(log_name, "w", encoding="utf-8")
        proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT)
        print(f"[run] 第{i+1}轮 进程={proc.pid} 日志={log_name}", flush=True)
        jobs.append((i + 1, key, proc, logf, country, close_fn))
        if engine() == "bit":
            time.sleep(2)

    if not jobs:
        print("[summary] 一轮都没起来，先看上面 [run] 报的错", flush=True)
        return 1

    results = []
    try:
        round_timeout = int(os.environ.get("ROUND_TIMEOUT", "900"))
    except ValueError:
        round_timeout = 900
    for idx, key, proc, logf, country, close_fn in jobs:
        deadline = time.time() + round_timeout
        code = None
        while True:
            try:
                code = proc.wait(timeout=15)
                break
            except subprocess.TimeoutExpired:
                if time.time() > deadline:
                    print(f"[round {idx}] 超过 {round_timeout}s 没结束，直接杀掉", flush=True)
                    try:
                        proc.kill()
                        code = -9
                    except Exception:
                        code = -9
                    break
        logf.close()
        print(f"[round {idx}] 国家={country} 结束 exit={code} env={key}", flush=True)
        results.append((idx, country, code))
        # 跑完就收掉窗口、删环境（--keep 才保留）
        try:
            close_fn()
        except Exception as e:
            print(f"[clean] 第{idx}轮清理失败: {e}", flush=True)

    ok = sum(1 for _, _, c in results if c == 0)
    wl = sum(1 for _, _, c in results if c == 13)
    print(f"[summary] 引擎={engine()} 可用 {ok}/{len(results)}，waitlist {wl}，其余失败 {len(results)-ok-wl}",
          flush=True)
    return 0 if ok else 1


def cleanup_all() -> None:
    """开跑前清场：比特删旧 profile（释放额度），本地删旧目录。"""
    if engine() == "bit":
        cleanup_bit()
    else:
        cleanup_local()


def main() -> int:
    eng = engine()
    times = 1
    keep = "--keep" in sys.argv
    parallel = "--parallel" in sys.argv or "--par" in sys.argv
    countries = ["hk"]
    if "--countries" in sys.argv:
        countries = sys.argv[sys.argv.index("--countries") + 1].split(",")
    if "--times" in sys.argv:
        times = int(sys.argv[sys.argv.index("--times") + 1])

    extra = ["--invite"] if "--invite" in sys.argv else []
    print(f"[engine] {eng}  附加={extra or '无'}", flush=True)
    cleanup_all()

    if parallel:
        return run_parallel(times, keep, countries, extra=extra)

    for i in range(times):
        print(f"===== 第 {i+1}/{times} 轮 =====", flush=True)
        if run_parallel(1, keep, countries, extra=extra) == 0:
            print("[done] 注册成功，停止后续轮次", flush=True)
            return 0
        time.sleep(3)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
