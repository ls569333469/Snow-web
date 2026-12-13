#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_fission.py — 30 次裂变流水线（支持自动主号循环 / 指定邀请码注册子号）

模式一：指定邀请码模式（--code）
  跳过注册主号，直接为指定邀请码顺序注册子号并兑换，撞上 waitlist 自动补跑，
  凑满目标数量或邀请码用完/无效时自动结束。

    python run_fission.py --code ABC123                 # 给 ABC123 注册 30 个子号
    python run_fission.py --code ABC123 --subs 10       # 给 ABC123 注册 10 个子号
    python run_fission.py --code ABC123,DEF456          # 依次给多个邀请码各注册 30 个子号
    python run_fission.py --code ABC123 --max-attempts 50

模式二：自动主号循环模式（不传 --code）
  每一轮：
    1. 注册 1 个「裂变主号」，邮箱是 3 个大写字母 + 2 位数字，如 GFR18@example.com
    2. 取它的专属邀请码
    3. 顺序注册 30 个「无裂变号」，每个都用主号的邀请码注册
    4. 30 个全成功后，把主号记进 accounts_fission.json（中文字段，注明 30 次裂变）
  然后自动进入下一轮，直到按 Ctrl+C、关掉黑窗口，或在工作目录放 STOP 文件。

    python run_fission.py                 # 无限循环
    python run_fission.py --rounds 1      # 只跑 1 轮（1 个主号 + 30 个子号）
    python run_fission.py --subs 5        # 调试用：每轮只拉 5 个子号
    python run_fission.py --keep          # 保留窗口和 profile（默认跑完删掉）

产出：
    accounts_hk.json        全部可用账号（无裂变号 + 主号）
    accounts_fission.json   完成裂变的记录（中文记录）
    fission_attempts.jsonl  每次裂变尝试的过程记录（含未满额的）
    shots/f*.log            每轮日志
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import run_new as core

SCRIPT = "muse_register.py"
COUNTRY = "hk"
SUBS_DEFAULT = 30
CN_COUNTRY = {"hk": "香港", "mo": "澳门", "tw": "台湾", "jp": "日本",
              "kr": "韩国", "sg": "新加坡", "us": "美国", "uk": "英国"}
FISSION_FILE = Path("accounts_fission.json")
ATTEMPT_FILE = Path("fission_attempts.jsonl")
STOP_FILE = Path("STOP")
SHOTS = Path("shots")


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def save_json(path: Path, rows: list[dict]) -> None:
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


def append_fission(rec: dict) -> int:
    rows = json.loads(FISSION_FILE.read_text(encoding="utf-8")) if FISSION_FILE.exists() else []
    rows.append(rec)
    save_json(FISSION_FILE, rows)
    return len(rows)


def run_round(i: int, extra: list[str], tag: str, keep: bool) -> tuple[int, dict]:
    """跑一轮 muse_register，返回 (returncode, 结果 JSON)。超时 900s。"""
    SHOTS.mkdir(parents=True, exist_ok=True)
    result = SHOTS / f"result_{tag}.json"
    if result.exists():
        result.unlink()
    key, close_fn, cmd = core.build_round(i, COUNTRY, SCRIPT, keep,
                                          extra + ["--result", str(result)])
    log_name = SHOTS / f"f{time.strftime('%m%d%H%M%S')}_{tag}.log"
    with open(log_name, "w", encoding="utf-8") as logf:
        proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT)
        timeout = int(os.environ.get("ROUND_TIMEOUT", "900"))
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            log(f"超时 {timeout}s，收掉这一轮")
            proc.kill()
            rc = -9
    close_fn()                       # 关窗口 / 删 profile
    data = {}
    if result.exists():
        try:
            data = json.loads(result.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    log(f"  {tag} 结束 exit={rc} 状态={data.get('state', '?')} 邮箱={data.get('email', '?')}")
    return rc, data


def record_attempt(main: dict, subs_ok: int, subs_total: int, child_emails: list[str],
                   status: str) -> None:
    row = {
        "时间": now(),
        "主号": main.get("email", ""),
        "邀请码": main.get("own_code", ""),
        "子号成功": subs_ok,
        "子号目标": subs_total,
        "状态": status,
        "子账号": child_emails,
    }
    with open(ATTEMPT_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def fission_record(main: dict, children: list[str]) -> dict:
    country = main.get("country", COUNTRY)
    return {
        "类型": "30次裂变账号",
        "邮箱": main.get("email", ""),
        "姓名": f"{main.get('first', '')} {main.get('last', '')}".strip(),
        "出生日期": main.get("birthday", ""),
        "国家": CN_COUNTRY.get(country, country),
        "注册时间": main.get("ts", ""),
        "邀请码": main.get("own_code", ""),
        "裂变次数": len(children),
        "状态": f"已完成 {len(children)} 次裂变",
        "完成时间": now(),
        "子账号": children,
    }


FATAL_REDEEM_REASONS = ("used_up", "invalid")


def register_subs(code: str, subs_target: int, keep: bool, stamp: str,
                  max_attempts: int = 0) -> tuple[list[str], str]:
    """顺序为指定邀请码注册 subs_target 个子号，返回 (成功子号邮箱列表, 结束原因)。"""
    children: list[str] = []
    attempts = 0
    limit = max_attempts if max_attempts > 0 else subs_target * 2
    stop_reason = ""
    while len(children) < subs_target and attempts < limit:
        if STOP_FILE.exists():
            log("发现 STOP 文件，停止本轮子号注册")
            stop_reason = "stopped"
            break
        attempts += 1
        log(f"--- 子号 第 {attempts}/{limit} 次尝试（目标 {subs_target}，已有 {len(children)}）用 {code} ---")
        rc, sub = run_round(attempts, ["--redeem-code", code], f"{stamp}_s{attempts:02d}", keep)
        if sub.get("state") == "ready" and sub.get("redeemed_with") == code:
            children.append(sub.get("email", ""))
            log(f"  子号成功（累计 {len(children)}/{subs_target}）")
            continue
        reason = sub.get("redeem_reason") or ""
        if reason in FATAL_REDEEM_REASONS:
            log(f"  邀请码 {code} 返回 {reason}，无法继续兑换，提前结束")
            stop_reason = reason
            break
        log(f"  这次没成（state={sub.get('state')}，"
            f"redeemed={sub.get('redeemed_with') or '无'}，"
            f"reason={reason or '无'}），补跑一个")

    if not stop_reason:
        stop_reason = "done" if len(children) >= subs_target else "max_attempts"
    return children, stop_reason


def code_fission_record(code: str, children: list[str], status: str) -> dict:
    return {
        "类型": "指定邀请码裂变",
        "邀请码": code,
        "国家": CN_COUNTRY.get(COUNTRY, COUNTRY),
        "裂变次数": len(children),
        "状态": status,
        "完成时间": now(),
        "子账号": children,
    }


def run_for_code(code: str, subs_target: int, keep: bool, max_attempts: int = 0) -> bool:
    """跳过注册主号，直接给指定邀请码注册 subs_target 个子号。"""
    stamp = time.strftime("%m%d%H%M%S")
    log(f"===== 指定邀请码 {code}：开始顺序注册 {subs_target} 个子号 =====")
    children, stop_reason = register_subs(code, subs_target, keep, stamp, max_attempts)
    done = len(children) >= subs_target
    if done:
        status = f"{len(children)}次裂变完成"
    elif stop_reason in FATAL_REDEEM_REASONS:
        status = f"提前结束:{stop_reason}({len(children)}/{subs_target})"
    elif stop_reason == "stopped":
        status = f"手动停止({len(children)}/{subs_target})"
    else:
        status = f"未完成({len(children)}/{subs_target})"

    main_stub = {"email": "(指定邀请码)", "own_code": code, "country": COUNTRY}
    record_attempt(main_stub, len(children), subs_target, children, status)
    if done:
        n = append_fission(code_fission_record(code, children, status))
        log(f"✅ 邀请码 {code} 完成 {len(children)} 个子号注册，已写入 {FISSION_FILE}（共 {n} 条）")
    else:
        log(f"⚠ 邀请码 {code} 成功 {len(children)}/{subs_target} 个（{status}），已记录到 {ATTEMPT_FILE}，成功子号均在 accounts_{COUNTRY}.json")
    return done


def one_cycle(round_no: int, subs_target: int, keep: bool, max_attempts: int = 0) -> bool:
    """1 个主号 + subs_target 个子号。返回主号是否凑满目标次数。"""
    stamp = time.strftime("%m%d%H%M%S")
    log(f"===== 第 {round_no} 轮裂变：先注册主号（3字母+2数字）=====")

    rc, main = run_round(0, ["--email", "fission", "--own-code-only"], f"{stamp}_main", keep)
    if main.get("state") != "ready" or not main.get("own_code"):
        log(f"主号没拿到邀请码（state={main.get('state')}），本轮作废，等 20 秒再试")
        record_attempt(main, 0, subs_target, [], "主号失败")
        time.sleep(20)
        return False

    code = main["own_code"]
    log(f"主号 {main['email']} 邀请码 = {code}，开始顺序注册 {subs_target} 个子号")
    children, stop_reason = register_subs(code, subs_target, keep, stamp, max_attempts)

    done = len(children) >= subs_target
    status = (f"{len(children)}次裂变完成" if done
              else f"提前结束:{stop_reason}({len(children)}/{subs_target})" if stop_reason in FATAL_REDEEM_REASONS
              else f"未完成({len(children)}/{subs_target})")
    record_attempt(main, len(children), subs_target, children, status)
    if done:
        n = append_fission(fission_record(main, children))
        log(f"✅ 主号 {main['email']} 完成 {len(children)} 次裂变，已写入 {FISSION_FILE}（共 {n} 条）")
    else:
        log(f"⚠ 主号 {main['email']} 只成功 {len(children)}/{subs_target} 次，未记入 {FISSION_FILE}")
    return done


def _arg_value(flag: str) -> str:
    if flag not in sys.argv:
        return ""
    idx = sys.argv.index(flag)
    if idx + 1 >= len(sys.argv):
        raise SystemExit(f"参数 {flag} 缺少值")
    return sys.argv[idx + 1]


def parse_codes() -> list[str]:
    raw_list: list[str] = []
    for i, arg in enumerate(sys.argv):
        if arg in ("--code", "--redeem-code"):
            if i + 1 >= len(sys.argv):
                raise SystemExit(f"参数 {arg} 缺少邀请码")
            raw_list.append(sys.argv[i + 1])
    if not raw_list and os.environ.get("INVITE_CODE"):
        raw_list.append(os.environ["INVITE_CODE"])
    codes: list[str] = []
    for raw in raw_list:
        for part in raw.replace("，", ",").split(","):
            c = part.strip().upper()
            if c and c not in codes:
                codes.append(c)
    return codes


def main() -> int:
    subs = SUBS_DEFAULT
    rounds = 0                        # 0 = 无限
    max_attempts = 0                  # 0 = 默认 subs * 2
    keep = "--keep" in sys.argv
    if "--subs" in sys.argv:
        subs = int(_arg_value("--subs"))
    if "--rounds" in sys.argv:
        rounds = int(_arg_value("--rounds"))
    if "--max-attempts" in sys.argv:
        max_attempts = int(_arg_value("--max-attempts"))
    if subs <= 0:
        raise SystemExit("--subs 必须大于 0")
    codes = parse_codes()

    if STOP_FILE.exists():
        STOP_FILE.unlink()

    if codes:
        log(f"模式=指定邀请码 引擎={core.engine()} 国家={COUNTRY} 邀请码={','.join(codes)} "
            f"每码目标子号={subs} 最大尝试={max_attempts or subs * 2} "
            f"跑完{'保留' if keep else '关窗并删 profile'}")
        core.cleanup_all()
        ok_codes = 0
        t_all = time.time()
        try:
            for idx, code in enumerate(codes, 1):
                if STOP_FILE.exists():
                    log("发现 STOP 文件，收工")
                    break
                log(f"[{idx}/{len(codes)}] 处理邀请码 {code}")
                if run_for_code(code, subs, keep, max_attempts):
                    ok_codes += 1
        except KeyboardInterrupt:
            log("收到 Ctrl+C，正在收尾（关窗口、删临时 profile）")
        finally:
            core.cleanup_all()
        log(f"指定邀请码模式结束：{ok_codes}/{len(codes)} 个码达标，累计用时 {int(time.time() - t_all)} 秒")
        return 0 if ok_codes == len(codes) else 1

    log(f"模式=自动主号循环 引擎={core.engine()} 国家={COUNTRY} 每轮子号={subs} "
        f"轮数={'无限（Ctrl+C 或放 STOP 文件停）' if rounds == 0 else rounds} "
        f"跑完{'保留' if keep else '关窗并删 profile'}")
    core.cleanup_all()

    n = 0
    t_all = time.time()
    try:
        while True:
            if rounds and n >= rounds:
                log(f"跑满 {rounds} 轮，结束")
                break
            if STOP_FILE.exists():
                log("发现 STOP 文件，收工")
                break
            n += 1
            one_cycle(n, subs, keep, max_attempts)
            log(f"第 {n} 轮结束，累计用时 {int(time.time() - t_all)} 秒；"
                f"接着下一轮（Ctrl+C 停）")
    except KeyboardInterrupt:
        log("收到 Ctrl+C，正在收尾（关窗口、删临时 profile）")
    finally:
        core.cleanup_all()
    log(f"共 {n} 轮，{len(json.loads(FISSION_FILE.read_text(encoding='utf-8')) if FISSION_FILE.exists() else [])} 条记录写进 {FISSION_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
