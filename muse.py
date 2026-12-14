#!/usr/bin/env python3
"""Muse 自动注册流水线 · 唯一入口

一条线：邮箱 → 代理 → profile → 注册 → 验证探测 → 激活 → 记账

命令
    doctor                      环境自检
    run  --target N             自动流水线：跑到凑够 N 个可用号
    register                    单号注册（流水线内部调用，也可手工单个跑）
    activate --profile <名>     续做激活
    board                       结果总览

地区
    --region hk|us|sg|jp|tw|uk|ca|au     默认 hk
    会同时切换：代理出口国家、浏览器语言、系统时区、profile 前缀
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from playwright.sync_api import sync_playwright   # noqa: E402

import muselib as M                              # noqa: E402
from muselib.config import log                    # noqa: E402


# ════════════════════════════════════════════════════════════════════
#  doctor
# ════════════════════════════════════════════════════════════════════

def cmd_doctor(region='hk'):
    log('=' * 90)
    log('环境自检')
    log('=' * 90)

    log('\n[1] 依赖')
    for mod in ('playwright', 'requests', 'urllib3'):
        try:
            __import__(mod)
            log(f'    {mod:<12} 可用')
        except Exception:
            log(f'    {mod:<12} 缺失')

    log('\n[2] 邮箱')
    from muselib import mail as MBOX
    box = MBOX.Mailbox()
    alive, cooling = MBOX.candidates()
    log(f'    可用域名 {len(alive)} 个: {", ".join(alive) or "无"}')
    if cooling:
        log(f'    冷却中   {len(cooling)} 个: {", ".join(cooling)}')
    addr = box.create()
    log(f'    建箱 {"成功：" + addr if addr else "失败"}')

    log(f'\n[3] 代理（{region}）')
    pw = sync_playwright().start()
    s = None
    try:
        s = M.Sess(pw, tag='doctor', headless=True, region=region)
        s.open()
        log(f'    sid = {s.sid}')
        log(f'    出口 IP = {s.ip}')

        log('\n[4] TLS 指纹（必须是 Chrome 栈）')
        try:
            j = json.loads(s.page.evaluate(
                "async () => await (await fetch('https://tls.peet.ws/api/all'))"
                ".text()"))
            t = j.get('tls') or {}
            h2 = j.get('http2') or {}
            ja4 = t.get('ja4') or ''
            log(f'    ja4 = {ja4}')
            log(f'    扩展 {len(t.get("extensions") or [])} 个   '
                f'HTTP2 akamai = {h2.get("akamai_fingerprint_hash")}')
            log(f'    {"✅ 真 Chrome 栈" if ja4.startswith("t13d1518h2") else "⚠ 指纹异常"}')
        except Exception as e:
            log(f'    探测失败 {type(e).__name__}（不影响注册）')
    finally:
        if s:
            s.close()
        pw.stop()

    log('\n[5] 数据')
    rows = M.load_results()
    ok_n = sum(1 for r in rows if r.get('ok'))
    log(f'    账号记录 {len(rows)} 条，可用 {ok_n} 个')
    profs = (len(os.listdir(M.PROFILES))
             if os.path.isdir(M.PROFILES) else 0)
    log(f'    profile {profs} 个')
    arch = len([f for f in os.listdir(M.ART)
                if f.startswith('cookies_')]) if os.path.isdir(M.ART) else 0
    log(f'    cookie 存档 {arch} 份')


# ════════════════════════════════════════════════════════════════════
#  register —— 一个号
# ════════════════════════════════════════════════════════════════════

def register_one(idx=1, total=1, headless=True, out=None, region='hk'):
    """一个号：环境 → 注册 → 验证探测 → 激活 → 记账。"""
    pw = sync_playwright().start()
    s = None
    res = {'idx': idx, 'ok': False, 'stage': '', 'email': '', 'ip': '',
           'profile': '', 'region': region, 'ccv': '', 'waitlist': '',
           'vm': '', 'tos': '', 'has_sess': False, 'cookie_count': 0,
           'verify_state': '', 'verify_methods': [],
           'verify_required': False, 'verify_desc': '',
           'mail_domain': '', 'ts': time.strftime('%Y%m%d_%H%M%S')}

    def emit(x):
        if out:
            try:
                with open(out, 'w', encoding='utf-8') as f:
                    json.dump(x, f, ensure_ascii=False, indent=2,
                              default=str)
            except Exception as e:
                log(f'  写结果文件失败 {type(e).__name__}: {str(e)[:100]}')
        return x

    try:
        tag = f'{region}_{time.strftime("%Y%m%d_%H%M%S")}_{idx}'
        prof = os.path.join(M.PROFILES, tag)
        s = M.Sess(pw, tag=tag, headless=headless, profile=prof,
                   region=region)
        log('=' * 90)
        log(f'[{idx}/{total}] 注册   地区 {region}')
        log('=' * 90)
        s.open()
        res['ip'] = s.ip
        res['profile'] = os.path.basename(s.profile)

        rr = M.register_only(s)
        for k in ('email', 'stage', 'tos', 'has_sess', 'cookie_count',
                  'ccv', 'verify_state', 'verify_methods',
                  'verify_required', 'verify_desc', 'mail_domain'):
            if k in rr:
                res[k] = rr[k]

        if rr.get('ok'):
            if not rr.get('verify_required'):
                ar = M.activate(s)
                res.update({'waitlist': ar.get('waitlist', ''),
                            'vm': ar.get('vm', ''),
                            'stage': ar.get('stage') or rr['stage']})
                if not ar.get('ok'):
                    res['ok'] = False
                else:
                    st = s.state()
                    res['ok'] = s.usable(st)
            else:
                res['ok'] = False

        log('')
        log(f'  结果: ok={res["ok"]} stage={res["stage"]}')
        log(f'  邮箱 {res["email"]}  出口 {res["ip"]}')
        if res.get('verify_desc'):
            log(f'  验证要求 {res["verify_desc"]}')
        log(f'  {"★ 完全可用" if res["ok"] else "未完成"}')

        M.save_result(res)
        M.save_cookies(s)
        return emit(res)
    except Exception as e:
        log(f'  异常 {type(e).__name__}: {str(e)[:150]}')
        res['stage'] = f'err_{type(e).__name__}'
        return emit(res)
    finally:
        try:
            if s:
                s.close()
        except Exception:
            pass
        pw.stop()


def cmd_register(count=1, headless=True, out=None, region='hk'):
    for i in range(1, count + 1):
        register_one(i, count, headless=headless, out=out, region=region)
    rows = M.load_results()
    ok_n = sum(1 for r in rows if r.get('ok'))
    log('')
    log(f'合计 {len(rows)} 条：可用 {ok_n} 个')


# ════════════════════════════════════════════════════════════════════
#  run —— 自动流水线
# ════════════════════════════════════════════════════════════════════

def cmd_run(target, workers, region='hk', budget=None):
    from muselib.flow import ENGINE
    opts = {'region': region}
    if budget:
        opts['budget'] = budget
    ENGINE.start(target, workers=workers, options=opts)

    seen = 0
    while True:
        snap = ENGINE.snapshot(seen)
        for e in snap['events']:
            mark = {'ok': '✅', 'warn': '⚠', 'bad': '❌',
                    'stage': '▶', 'info': '·'}.get(e['kind'], ' ')
            log(f'  {e["ts"]} {mark} {e["text"]}')
            seen = max(seen, e['seq'])
        if snap['status'] in ('done', 'stopped', 'failed'):
            log('')
            st = snap['stats']
            log('=' * 90)
            log(f'  {snap["status"]}  可用 {st["usable"]}/{snap["target"]}   '
                f'尝试 {st["attempts"]}  需实名 {st["verify_blocked"]}   '
                f'失败 {st["failed"]}   耗时 {snap["elapsed"]}s')
            log('=' * 90)
            break
        time.sleep(1.5)


# ════════════════════════════════════════════════════════════════════
#  activate
# ════════════════════════════════════════════════════════════════════

def cmd_activate(profile, region='hk'):
    p = os.path.join(M.PROFILES, profile)
    if not os.path.isdir(p):
        log(f'  profile 不存在: {p}')
        return 1
    pw = sync_playwright().start()
    s = None
    try:
        s = M.Sess(pw, tag=profile, headless=True, profile=p, region=region)
        s.open()
        ar = M.activate(s)
        st = s.state()
        log(f'  结果 {ar}')
        log(f'  状态 {st}')
        log(f'  {"★ 完全可用" if s.usable(st) else "未完成"}')
        M.save_cookies(s)
    finally:
        if s:
            s.close()
        pw.stop()
    return 0


# ════════════════════════════════════════════════════════════════════
#  invite —— 邀请码
# ════════════════════════════════════════════════════════════════════

def _open_profile(profile, region='hk'):
    """打开已有 profile 的会话（复用存档 cookie）。"""
    p = os.path.join(M.PROFILES, profile)
    if not os.path.isdir(p):
        log(f'  profile 不存在: {p}')
        return None, None
    pw = sync_playwright().start()
    s = M.Sess(pw, tag=profile, headless=True, profile=p, region=region)
    s.open()
    return s, pw


def cmd_invite_code(profile, region='hk'):
    """取本号专属邀请码，并入池。"""
    s, pw = _open_profile(profile, region)
    if not s:
        return 1
    try:
        st = M.invite_state(s)
        log(f'  活号判定 GET /api/hatch/invite [{st["status"]}] '
            f'invite_state={st["state"] or "—"}')
        if st['status'] == 403:
            log('  ✗ 未激活的账号不能取码')
            return 1
        ic = M.invite_code(s)
        log(f'  取码 POST /api/hatch/invite [{ic["status"]}] '
            f'code={ic["code"] or "—"} '
            f'{ic["use_count"]}/{ic["max_uses"]}')
        if ic['code']:
            M.Pool().add(ic['code'], owner=s.email or profile,
                         max_uses=ic['max_uses'] or 30)
            log(f'  ✅ 已入池：{ic["code"]}')
        return 0
    finally:
        s.close()
        pw.stop()


def cmd_invite_redeem(profile, code, region='hk'):
    """用某个账号兑换指定邀请码。"""
    s, pw = _open_profile(profile, region)
    if not s:
        return 1
    try:
        r = M.invite_redeem(s, code.strip().upper())
        log(f'  兑换 POST /api/hatch/invite-code/redeem [{r["status"]}] '
            f'ok={r["ok"]} reason={r["reason"] or "—"} '
            f'waitlist={r["waitlist"] or "—"}')
        # 兑换结果回写码池
        try:
            M.Pool().finish(code.strip().upper(), r['ok'], r['reason'])
        except Exception:
            pass
        log(f'  {"✅ 兑换成功" if r["ok"] else "✗ 兑换未成功"}')
        return 0 if r['ok'] else 2
    finally:
        s.close()
        pw.stop()


def cmd_invite_board():
    """看码池。"""
    st = M.Pool().stats()
    log('=' * 90)
    log('邀请码池')
    log('=' * 90)
    log(f'  共 {st["total"]} 个码，可用 {st["available"]} 个，'
        f'剩余额度 {st["remaining"]} 次')
    log('')
    for r in M.Pool().rows():
        log(f'  {r.get("code","?"):<10} '
            f'{r.get("use_count",0)}/{r.get("max_uses",30):<4} '
            f'{r.get("status","?"):<12} {r.get("owner","")}')
    return 0


# ════════════════════════════════════════════════════════════════════
#  入口
# ════════════════════════════════════════════════════════════════════

def main():
    ap = argparse.ArgumentParser(
        prog='muse.py', description='Muse 自动注册流水线')
    sub = ap.add_subparsers(dest='cmd')

    p_doc = sub.add_parser('doctor', help='环境自检')
    p_doc.add_argument('--region', default='hk')

    p_run = sub.add_parser('run', help='自动流水线：跑到凑够目标数量')
    p_run.add_argument('--target', type=int, default=10, help='要几个可用号')
    p_run.add_argument('--workers', type=int, default=5, help='并发路数')
    p_run.add_argument('--region', default='hk')
    p_run.add_argument('--budget', type=int, default=0,
                       help='最多尝试几次（默认目标数×3）')

    p_reg = sub.add_parser('register', help='单号注册')
    p_reg.add_argument('--count', type=int, default=1)
    p_reg.add_argument('--region', default='hk')
    p_reg.add_argument('--headless', action='store_true', default=True)
    p_reg.add_argument('--headful', action='store_true')
    p_reg.add_argument('--out', default=None)

    p_act = sub.add_parser('activate', help='续做激活')
    p_act.add_argument('--profile', required=True)
    p_act.add_argument('--region', default='hk')

    sub.add_parser('board', help='结果总览')

    p_inv = sub.add_parser('invite', help='邀请码：取码 / 兑换 / 码池')
    inv_sub = p_inv.add_subparsers(dest='inv')
    p_ic = inv_sub.add_parser('code', help='取本号专属邀请码并入池')
    p_ic.add_argument('--profile', required=True)
    p_ic.add_argument('--region', default='hk')
    p_ir = inv_sub.add_parser('redeem', help='用某账号兑换指定邀请码')
    p_ir.add_argument('--profile', required=True)
    p_ir.add_argument('code', help='邀请码')
    p_ir.add_argument('--region', default='hk')
    inv_sub.add_parser('board', help='看码池')

    a = ap.parse_args()

    if a.cmd == 'doctor':
        cmd_doctor(a.region)
    elif a.cmd == 'run':
        cmd_run(a.target, a.workers, a.region, a.budget or None)
    elif a.cmd == 'register':
        cmd_register(a.count, headless=not a.headful, out=a.out,
                     region=a.region)
    elif a.cmd == 'activate':
        return cmd_activate(a.profile, a.region)
    elif a.cmd == 'board':
        M.board()
    elif a.cmd == 'invite':
        if a.inv == 'code':
            return cmd_invite_code(a.profile, a.region)
        if a.inv == 'redeem':
            return cmd_invite_redeem(a.profile, a.code, a.region)
        if a.inv == 'board':
            return cmd_invite_board()
        p_inv.print_help()
    else:
        ap.print_help()
    return 0


if __name__ == '__main__':
    sys.exit(main() or 0)
