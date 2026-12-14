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

ENTRY = os.path.abspath(__file__)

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

def register_one(idx=1, total=1, headless=True, out=None, region='hk',
                 mode='api'):
    """一个号：环境 → 注册 → 验证探测 → 激活 → 记账。"""
    pw = sync_playwright().start()
    s = None
    res = {'idx': idx, 'ok': False, 'stage': '', 'email': '', 'ip': '',
           'profile': '', 'region': region, 'ccv': '', 'waitlist': '',
           'vm': '', 'tos': '', 'has_sess': False, 'cookie_count': 0,
           'verify_state': '', 'verify_methods': [],
           'verify_required': False, 'verify_desc': '',
           'mail_domain': '', 'mode': mode,
           'ts': time.strftime('%Y%m%d_%H%M%S')}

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

        rr = (M.register_ui(s) if mode == 'ui' else M.register_only(s))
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


def cmd_register(count=1, headless=True, out=None, region='hk',
                 mode='api'):
    for i in range(1, count + 1):
        register_one(i, count, headless=headless, out=out, region=region,
                     mode=mode)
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



# ── 兑换账本：记录哪些号兑过哪些码 ──────────────────────────
# 用途：避免同一批任务反复消耗同一批号。
# 实测：同一个号对同一个码可以兑第二次（返回 redeemed），
#       但不同号会出现 invalid / already_redeemed，原因未确认，
#       所以账本只用于跳过已兑过的组合，不做因果推断。
LEDGER = os.path.join(M.ART, 'invite_ledger.json')


def _ledger_load():
    try:
        return json.load(open(LEDGER, encoding='utf-8'))
    except Exception:
        return {}


def _ledger_save(d):
    try:
        os.makedirs(M.ART, exist_ok=True)
        json.dump(d, open(LEDGER, 'w', encoding='utf-8'),
                  ensure_ascii=False, indent=1)
    except Exception:
        pass


def _ledger_used(code, email):
    d = _ledger_load()
    return email in (d.get(code) or [])


def _ledger_add(code, email):
    d = _ledger_load()
    lst = d.setdefault(code, [])
    if email not in lst:
        lst.append(email)
    _ledger_save(d)


# ── 刷邀请：两种模式 ─────────────────────────────────────────────

def _fill_candidates():
    """能拿来兑换的账号：可用 + 有带 hatch_sess 的 cookie 存档。

    返回 [(email, 存档名)]，按存档时间倒序。
    """
    import glob
    rows = M.load_results()
    ok_emails = set()
    for r in rows:
        if r.get('ok') and r.get('email'):
            ok_emails.add(r['email'])
    out, seen = [], set()
    for f in sorted(glob.glob(os.path.join(M.ART, 'cookies_*.json')),
                    reverse=True):
        try:
            d = json.load(open(f, encoding='utf-8'))
        except Exception:
            continue
        em = (d.get('email') or '').strip()
        if not em or em not in ok_emails or em in seen:
            continue
        jar = d.get('cookies_full') or d.get('cookies') or []
        names = {c.get('name') for c in jar if isinstance(c, dict)} \
            if isinstance(jar, list) else set(jar)
        if 'hatch_sess' not in names:
            continue
        seen.add(em)
        out.append((em, os.path.basename(f)[len('cookies_'):-len('.json')]))
    return out


def cmd_invite_accounts():
    """列出可以拿来刷邀请的账号。"""
    cands = _fill_candidates()
    log('=' * 90)
    log('可用于兑换邀请的账号')
    log('=' * 90)
    log(f'  共 {len(cands)} 个（条件：可用 + cookie 存档含 hatch_sess）')
    log('')
    for i, (em, arch) in enumerate(cands, 1):
        log(f'  {i:>2}. {em:<28} 存档 {arch}')
    return 0


def _revive_session(arch, region='hk'):
    """从 cookie 存档复活一个会话。返回 (Sess, playwright) 或 (None, None)。"""
    from muselib import restore as RS
    data, path = RS.load_cookie_file(arch)
    if not data:
        log(f'    读不到存档 {arch}')
        return None, None
    jar = data.get('cookies_full') or data.get('cookies') or []
    pw = sync_playwright().start()
    s = M.Sess(pw, tag='rv_%s' % arch[-14:], headless=True, region=region)
    s.open(goto=False)
    n = RS.restore(s, jar)
    s.email = data.get('email') or ''
    try:
        s.page.goto('https://muse.ai/', timeout=90000,
                    wait_until='domcontentloaded')
        s.page.wait_for_timeout(8000)
    except Exception as e:
        log(f'    开页失败 {type(e).__name__}')
    return s, pw


def _redeem_once(arch, code, region='hk', idx=0, total=0):
    """用一个账号兑换一次。返回 dict。"""
    s, pw = _revive_session(arch, region)
    if not s:
        return {'ok': False, 'reason': 'no_session', 'email': '', 'arch': arch}
    try:
        st = s.state()
        # 兑换不要求三条件全达成：候补号（waitlisted）也可能有兑换入口，
        # 兑成功也许能把状态顶上去。这里只拦「要实名」和「未激活」两种。
        if st.get('ccvStatus') != 'not_required':
            return {'ok': False, 'reason': 'ccv_required',
                    'email': s.email, 'arch': arch}
        if st.get('isTosAccepted') != 'true' and \
                st.get('waitlistStatus') in (None, 'null', ''):
            return {'ok': False, 'reason': 'not_activated',
                    'email': s.email, 'arch': arch}
        # 官方规则：有 Invite 按钮 ≠ 有兑换入口，两者资格分开。
        # 兑换前先看页面里的 inviteCodeEntryAvailable。
        ent = M.redeem_entry(s)
        if not ent['available']:
            log('    [%d/%d] %-28s 无兑换入口（inviteCodeEntryAvailable=%s）'
                % (idx, total, (s.email or '')[:28], ent['raw_flag']))
            return {'ok': False, 'reason': 'no_redeem_entry',
                    'email': s.email, 'arch': arch}
        r = M.invite_redeem(s, code)
        log('    [%d/%d] %-28s ok=%-5s reason=%s'
            % (idx, total, s.email[:28], r['ok'], r['reason'] or '—'))
        # 账本：成功后记下，之后不再用这个号兑这个码
        if r['ok']:
            _ledger_add(code, s.email)
        # 服务端兑换成功后，本地码池的 use_count 要跟着 +1
        if r['ok']:
            try:
                pool = M.Pool()
                rows = pool.load()
                for row in rows:
                    if row.get('code') == code:
                        row['use_count'] = min(
                            int(row.get('max_uses') or 30),
                            int(row.get('use_count') or 0) + 1)
                        row['last_result'] = 'fill ok'
                        if row['use_count'] >= int(row.get('max_uses') or 30):
                            row['status'] = 'exhausted'
                        break
                pool.save(rows)
            except Exception:
                pass
        else:
            # 失败只记录，不改码的状态 —— 已证实 invalid 是账号维度，
            # 不能凭一次失败就把整批号都不能用了。
            pass
        return {'ok': r['ok'], 'reason': r['reason'], 'email': s.email,
                'arch': arch, 'waitlist': r['waitlist']}
    finally:
        s.close()
        pw.stop()


def cmd_invite_fill(code, limit=30, workers=1, region='hk'):
    """把某个邀请码刷到指定次数。

    两种模式：
      --workers 1   一个一个刷（顺序，每个号兑一次，稳）
      --workers N   并发刷（N 个号同时兑，快）
    """
    code = (code or '').strip().upper()
    if not code:
        log('  没给邀请码')
        return 1
    cands = _fill_candidates()
    log('=' * 90)
    log(f'  刷邀请   码 {code}   目标 {limit} 次   '
        f'并发 {workers}   候选账号 {len(cands)} 个')
    log('=' * 90)
    if not cands:
        log('  ✗ 没有可用账号（需要：账号可用 + cookie 存档含 hatch_sess）')
        return 1

    # 排除已经对这个码兑过的账号（避免重复消耗）
    fresh = [(em, a) for em, a in cands if not _ledger_used(code, em)]
    skipped = len(cands) - len(fresh)
    if skipped:
        log(f'  ⚠ 跳过 {skipped} 个已对该码兑过的账号')
    cands = fresh
    if not cands:
        log('  ✗ 没有还没兑过这个码的账号了')
        return 1

    need = min(limit, len(cands))
    if need < limit:
        log(f'  ⚠ 可用账号只有 {len(cands)} 个，最多刷 {need} 次')

    done_ok = 0
    failures = []

    if workers <= 1:
        # 模式一：一个一个刷
        for i, (em, arch) in enumerate(cands[:need], 1):
            r = _redeem_once(arch, code, region, i, need)
            if r['ok']:
                done_ok += 1
            else:
                failures.append(r)
            log('    进度 %d/%d  成功 %d' % (i, need, done_ok))
        else:
            pass
    else:
        # 模式二：并发刷
        import subprocess
        import uuid
        jobs = []
        for em, arch in cands[:need]:
            out = os.path.join(M.ART, 'invite_runs',
                               'r%s.json' % uuid.uuid4().hex[:10])
            os.makedirs(os.path.dirname(out), exist_ok=True)
            cmd = [sys.executable, '-u', ENTRY, 'invite', 'one',
                   '--archive', arch, '--code', code,
                   '--region', region, '--out', out]
            jobs.append((subprocess.Popen(cmd, cwd=os.path.dirname(ENTRY),
                                          stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL), out, em))
        pending = list(jobs)
        while pending:
            alive = []
            for p, out, em in pending:
                if p.poll() is not None:
                    r = {}
                    try:
                        r = json.load(open(out, encoding='utf-8'))
                    except Exception:
                        pass
                    if r.get('ok'):
                        done_ok += 1
                        log('    ✅ %s' % em)
                    else:
                        failures.append({'email': em,
                                         'reason': r.get('reason') or 'unknown'})
                        log('    ✗ %s  %s' % (em, r.get('reason') or 'unknown'))
                else:
                    alive.append((p, out, em))
            pending = alive
            if pending:
                time.sleep(0.5)

    log('')
    log('=' * 90)
    log(f'  完成：成功 {done_ok} 次，失败 {len(failures)} 次')
    if failures:
        from collections import Counter
        c = Counter(f.get('reason') or 'unknown' for f in failures)
        for k, n in c.most_common():
            log(f'    {k}: {n}')
    log('=' * 90)
    return 0 if done_ok else 2


def cmd_invite_one(arch, code, region='hk', out=None):
    """单次兑换（供并发模式子进程调用）。"""
    r = _redeem_once(arch, code, region)
    if out:
        try:
            with open(out, 'w', encoding='utf-8') as f:
                json.dump(r, f, ensure_ascii=False, default=str)
        except Exception:
            pass
    else:
        log('  %s' % r)
    return 0 if r.get('ok') else 2


# ════════════════════════════════════════════════════════════════════
#  domains —— 邮箱域名状态
# ════════════════════════════════════════════════════════════════════

def cmd_domains():
    """看邮箱域名的可用 / 冷却状态。

    状态含义：
      可用     没被拒过，或冷却已到期，下次建箱会优先用它
      冷却中   建号被拒（403）后进冷却，冷却期内不会再被选中
    冷却时长由 muselib/mail.py 的 DEAD_COOLDOWN 控制（默认 3600 秒）。
    """
    import time
    from muselib import mail as MB

    state = MB._load()
    alive, cooling = MB.candidates()
    now = time.time()

    log('=' * 78)
    log('邮箱域名状态')
    log('=' * 78)
    log(f'  {"域名":<16}{"成功":<6}{"失败":<6}{"状态":<10}说明')
    log('  ' + '-' * 72)

    env = os.environ.get('MAILTD_DOMAINS') or ''
    pool = ([d.strip() for d in env.split(',') if d.strip()]
            or list(MB.KNOWN_DOMAINS))

    for d in pool:
        s = state.get(d) or {}
        du = s.get('dead_until', 0) or 0
        oks = s.get('oks', 0)
        fails = s.get('fails', 0)
        if du > now:
            left = int((du - now) / 60) + 1
            st, note = '冷却中', f'还剩 {left} 分钟'
        elif fails and not oks:
            st, note = '可用', '未成功过，但冷却已到期'
        elif oks:
            st, note = '可用', f'成功过 {oks} 次'
        else:
            st, note = '未使用', '—'
        log(f'  {d:<16}{oks:<6}{fails:<6}{st:<10}{note}')

    log('')
    log(f'  当前会优先使用：{alive[0] if alive else "（无，全部冷却中）"}')
    log(f'  冷却中的域名：{", ".join(cooling) if cooling else "（无）"}')
    log(f'  冷却时长：{MB.DEAD_COOLDOWN // 60} 分钟')
    log(f'  状态文件：{MB.DOMAIN_FILE}')
    return 0


# ════════════════════════════════════════════════════════════════════
#  manual —— 真实邮箱：发码 / 凭验证码完成注册
# ════════════════════════════════════════════════════════════════════
#
# 真实邮箱拿不到验证码（在用户手上），所以拆成两步：
#
#   python muse.py manual send --email X          发码，记住 profile 与代理
#   python muse.py manual finish --code 123456    用同一 profile、同一代理完成
#
# 三条隔离保证：
#   ① 一个号一个 profile 目录（launch_persistent_context 独立 user_data_dir）
#   ② 一个号一个代理 sid（新建 sid，对应一个粘性出口 IP）
#   ③ 建号阶段 IP 不变 —— 发码时的代理 URL 存进状态文件，完成阶段原样复用
#
# 第 ③ 条是必须的：实测过重开 profile 换 IP 会让服务端作废验证码（返回 400）。

MANUAL_STATE = os.path.join(M.ART, 'manual_state.json')


def _manual_load():
    try:
        return json.load(open(MANUAL_STATE, encoding='utf-8'))
    except Exception:
        return {}


def _manual_save(d):
    try:
        os.makedirs(M.ART, exist_ok=True)
        json.dump(d, open(MANUAL_STATE, 'w', encoding='utf-8'),
                  ensure_ascii=False, indent=1)
    except Exception:
        pass


def cmd_manual_send(email, region='hk'):
    """发验证码。建立独立 profile 与独立代理，并把两者记下来。"""
    email = (email or '').strip()
    if '@' not in email:
        log('  邮箱格式不对')
        return 1

    pw = sync_playwright().start()
    tag = 'manual_%s_%s' % (region, time.strftime('%Y%m%d_%H%M%S'))
    s = M.Sess(pw, tag=tag, headless=True, region=region)
    try:
        log('=' * 90)
        log('  发码   邮箱 %s   地区 %s' % (email, region))
        log('=' * 90)
        s.open()
        s.email = email
        log(f'  profile = {os.path.basename(s.profile)}   ← 独立目录')
        log(f'  代理 sid = {s.sid}                        ← 独立 sid')
        log(f'  出口 IP  = {s.ip}                          ← 全程固定这个 IP')

        st, _ = s.do('POST', '/api/auth/native/restart', {})
        log(f'  [1] restart [{st}]')
        if st not in (200, 201):
            log('  ✗ restart 失败')
            return 1

        st, _ = s.do('POST', '/api/auth/native/login-options', {})
        log(f'  [2] login-options [{st}]')

        st, t = s.do('POST', '/api/auth/native/send-otp',
                     {'contact_point': email,
                      'region': getattr(s, 'region_code', 'HK')})
        log(f'  [3] send-otp [{st}]  {(t or "")[:160]}')
        if st not in (200, 201):
            log('  ✗ 发码失败')
            return 1

        _manual_save({
            'email': email,
            'profile': os.path.basename(s.profile),
            'region': region,
            'proxy': s.proxy,          # ← 建号阶段必须复用这条
            'sid': s.sid,
            'ip': s.ip,
            'waterfall': getattr(s, 'waterfall', ''),
            'sent_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        })
        log('')
        log('  ✅ 验证码已发出')
        log('')
        log('  拿到码后执行：')
        log('    python muse.py manual finish --code <验证码>')
        log('')
        log('  ⚠ 完成阶段会自动复用上面这条代理（同一出口 IP），'
            '不要中途换 IP')
        return 0
    finally:
        s.close()
        pw.stop()


def cmd_manual_finish(code, region_override=None):
    """用同一个 profile + 同一条代理，凭验证码完成建号并激活。"""
    info = _manual_load()
    prof = info.get('profile')
    email = info.get('email') or ''
    region = region_override or info.get('region') or 'hk'
    proxy = info.get('proxy')
    ip0 = info.get('ip') or '?'

    if not prof:
        log('  没有待完成的账号，先跑 manual send')
        return 1
    p = os.path.join(M.PROFILES, prof)
    if not os.path.isdir(p):
        log(f'  profile 目录不存在: {p}')
        return 1
    code = str(code or '').strip()
    if not code:
        log('  没给验证码')
        return 1

    log('=' * 90)
    log('  完成建号   邮箱 %s' % email)
    log('=' * 90)
    log(f'  profile  = {prof}')
    log(f'  代理     = {"复用发码那条" if proxy else "（新建，IP 会变！）"}')

    pw = sync_playwright().start()
    s = M.Sess(pw, tag=prof, headless=True, profile=p, region=region,
               proxy=proxy)
    try:
        s.open()
        s.email = email
        log(f'  发码时 IP = {ip0}')
        log(f'  现在 IP   = {s.ip or "未查到"}')
        if not s.ip or s.ip in ('?', 'local'):
            log('  IP 一致   = 无法确认（没查到出口 IP，本次不能保证同一 IP）')
        elif s.ip == ip0:
            log('  IP 一致   = True   ✅ 全程同一出口 IP')
        else:
            log(f'  IP 一致   = False  ⚠ IP 变了，验证码大概率失效')

        # ① confirm-otp（400 是瞬时的，允许重试；但不重发码，码在用户手上）
        ctos, state = '', None
        for i in range(3):
            if i:
                time.sleep(3)
            st, t = s.do('POST', '/api/auth/native/confirm-otp',
                         {'otp_code': code, 'remember_device': True,
                          'supports_muse_link_transparency': True,
                          'security_key_related_origins': True})
            j = {}
            try:
                j = json.loads(t)
            except Exception:
                pass
            state = j.get('registration_state')
            ctos = (j.get('tos') or {}).get('content_version') or ctos
            log(f'  [4] confirm [{st}] state={state}  {(t or "")[:100]}')
            if state == 'completion_required':
                break
            if st not in (400, 429):
                break

        if state != 'completion_required' or not ctos:
            log('  ✗ 验证未通过（码过期？IP 变了？）')
            return 1

        # ② 建号
        st, t = s.do('POST', '/api/auth/native/register-completion',
                     {'date_of_birth': M.DOB, 'first_name': M.FIRST,
                      'last_name': M.LAST, 'tos_content_version': ctos,
                      'remember_device': True})
        log(f'  [5] register [{st}]  {(t or "")[:160]}')

        res = {'email': email, 'profile': prof, 'region': region,
               'ip': ip0, 'ok': False, 'stage': '', 'has_sess': False,
               'cookie_count': 0, 'ccv': '', 'verify_required': False,
               'verify_desc': '', 'mail_domain': email.split('@')[-1],
               'ts': time.strftime('%Y%m%d_%H%M%S')}

        if st != 200:
            res['stage'] = f'register_{st}'
            log('  ✗ 建号失败')
            M.save_result(res)
            M.save_cookies(s)
            return 2

        ck = s.cookies()
        res['has_sess'] = 'hatch_sess' in ck
        res['cookie_count'] = len(ck)
        log(f'  cookie {len(ck)} 个  hatch_sess='
            f'{"有" if res["has_sess"] else "无"}')

        # ③ 验证探测
        v = M.verify.probe(s)
        res.update({'ccv': v['ccv'], 'verify_state': v['state'],
                    'verify_methods': v['methods'],
                    'verify_required': v['required'],
                    'verify_desc': M.verify.describe(v)})
        log(f'  [6] 验证要求: {M.verify.describe(v)}')

        # ④ 激活（不需要实名才做）
        if not v['required']:
            ar = M.activate(s)
            stt = s.state()
            res.update({'waitlist': ar.get('waitlist', ''),
                        'vm': ar.get('vm', '')})
            res['ok'] = s.usable(stt)
            log(f'  [7] 激活后状态 {stt}')
            log(f'  {"★ 完全可用" if res['ok'] else "⚠ 未完成"}')
        else:
            log('  → 需实名，跳过激活')

        M.save_result(res)
        M.save_cookies(s)
        _manual_save({})          # 清掉待完成状态
        log('')
        log(f'  结果 ok={res["ok"]} stage={res["stage"] or "registered"}')
        return 0 if res['ok'] else 2
    finally:
        s.close()
        pw.stop()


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
    p_reg.add_argument('--mode', default='api', choices=['api', 'ui'],
                       help='api=调接口（快）；ui=点真实界面（对照）')

    p_act = sub.add_parser('activate', help='续做激活')
    p_act.add_argument('--profile', required=True)
    p_act.add_argument('--region', default='hk')

    sub.add_parser('board', help='结果总览')
    sub.add_parser('domains', help='邮箱域名：可用 / 冷却状态')
    p_man = sub.add_parser('manual', help='真实邮箱：发码 / 凭码完成注册')
    man_sub = p_man.add_subparsers(dest='man')
    p_ms = man_sub.add_parser('send', help='发验证码，记住 profile 与代理')
    p_ms.add_argument('--email', required=True)
    p_ms.add_argument('--region', default='hk')
    p_mf = man_sub.add_parser('finish', help='用同一 profile 与代理完成建号')
    p_mf.add_argument('--code', required=True)
    p_mf.add_argument('--region', default=None)
    man_sub.add_parser('state', help='看待完成的账号状态')

    p_inv = sub.add_parser('invite', help='邀请码：取码 / 兑换 / 刷满 / 码池')
    inv_sub = p_inv.add_subparsers(dest='inv')
    p_ic = inv_sub.add_parser('code', help='取本号专属邀请码并入池')
    p_ic.add_argument('--profile', required=True)
    p_ic.add_argument('--region', default='hk')
    p_ir = inv_sub.add_parser('redeem', help='用某账号兑换指定邀请码')
    p_ir.add_argument('--profile', required=True)
    p_ir.add_argument('code', help='邀请码')
    p_ir.add_argument('--region', default='hk')
    inv_sub.add_parser('board', help='看码池')
    inv_sub.add_parser('accounts', help='列出可拿来刷邀请的账号')
    p_if = inv_sub.add_parser('fill', help='把某个码刷到指定次数')
    p_if.add_argument('code', help='邀请码')
    p_if.add_argument('--limit', type=int, default=30, help='刷到几次（默认 30）')
    p_if.add_argument('--workers', type=int, default=1,
                      help='1=一个一个刷；>1=并发刷')
    p_if.add_argument('--region', default='hk')
    p_io = inv_sub.add_parser('one', help='单次兑换（并发模式内部调用）')
    p_io.add_argument('--archive', required=True)
    p_io.add_argument('--code', required=True)
    p_io.add_argument('--region', default='hk')
    p_io.add_argument('--out', default=None)

    a = ap.parse_args()

    if a.cmd == 'doctor':
        cmd_doctor(a.region)
    elif a.cmd == 'run':
        cmd_run(a.target, a.workers, a.region, a.budget or None)
    elif a.cmd == 'register':
        cmd_register(a.count, headless=not a.headful, out=a.out,
                     region=a.region, mode=getattr(a, 'mode', 'api'))
    elif a.cmd == 'activate':
        return cmd_activate(a.profile, a.region)
    elif a.cmd == 'board':
        M.board()
    elif a.cmd == 'domains':
        return cmd_domains()
    elif a.cmd == 'manual':
        if a.man == 'send':
            return cmd_manual_send(a.email, a.region)
        if a.man == 'finish':
            return cmd_manual_finish(a.code, a.region)
        if a.man == 'state':
            st = _manual_load()
            log(json.dumps(st, ensure_ascii=False, indent=2)
                if st else '  没有待完成的账号')
            return 0
        p_man.print_help()
    elif a.cmd == 'invite':
        if a.inv == 'code':
            return cmd_invite_code(a.profile, a.region)
        if a.inv == 'redeem':
            return cmd_invite_redeem(a.profile, a.code, a.region)
        if a.inv == 'board':
            return cmd_invite_board()
        if a.inv == 'accounts':
            return cmd_invite_accounts()
        if a.inv == 'fill':
            return cmd_invite_fill(a.code, a.limit, a.workers, a.region)
        if a.inv == 'one':
            return cmd_invite_one(a.archive, a.code, a.region, a.out)
        p_inv.print_help()
    else:
        ap.print_help()
    return 0


if __name__ == '__main__':
    sys.exit(main() or 0)
