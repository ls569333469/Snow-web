"""注册主程序（最终版）。

核心机制（来自历史成功经验）：
  1. 一个邮箱，同一个国家，失败就换新 IP 重试，最多 3 次
     —— proxy_for(cc) 每次生成新 sid，等于每次全新出口 IP
  2. 每个邮箱域名只能用 1~3 次，用满即冷却（实测规律）
  3. 邮箱池复用，池空才按小批新建（避免限流）
  4. 注册成功当场抓 hatch_sess 落盘

统计口径：2026-12-06 20:00 之后注册成功

用法：
  python run.py                 # 跑到 100
  python run.py 120 --tries 3   # 指定目标与每邮箱尝试次数
"""
import argparse
import json
import os
import random
import sys
import time

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

WEB = r'D:\Axiangmu\muse网页端\web'
sys.path.insert(0, WEB)
os.chdir(WEB)

import envload  # noqa: E402
envload.load()

from region_batch_har import (HarFlow, proxy_for, pw_proxy, new_sid,  # noqa: E402
                              ip_via, HAR_DIR)
from mailtd_adapter import make_mailtd  # noqa: E402

CUT = '2026-12-06T20:00:00'

# 国家：均按美洲为主（历史成功集中在这 5 个），IP 与 region 实测一一匹配
CCS = ['US', 'CA', 'BR', 'MX', 'AR']

# 三方对齐配置（文档 10-web端-自动注册修复对照.md 卡点2，已实证）：
#   region 由前端从 new Intl.Locale(navigator.language).region 推导，
#   服务端同时看出口 IP 归属 —— 二者不一致就 403。
# 因此 出口IP国家 = locale = Accept-Language 主语言 = 时区，四者必须同源。
CC_PROFILE = {
    'US': {'locale': 'en-US', 'tz': 'America/New_York',
           'lang': 'en-US,en;q=0.9'},
    'CA': {'locale': 'en-CA', 'tz': 'America/Toronto',
           'lang': 'en-CA,en;q=0.9'},
    'BR': {'locale': 'pt-BR', 'tz': 'America/Sao_Paulo',
           'lang': 'pt-BR,pt;q=0.9,en;q=0.8'},
    'MX': {'locale': 'es-MX', 'tz': 'America/Mexico_City',
           'lang': 'es-MX,es;q=0.9,en;q=0.8'},
    'AR': {'locale': 'es-AR', 'tz': 'America/Argentina/Buenos_Aires',
           'lang': 'es-AR,es;q=0.9,en;q=0.8'},
    'NL': {'locale': 'nl-NL', 'tz': 'Europe/Amsterdam',
           'lang': 'nl-NL,nl;q=0.9,en;q=0.8'},
    'DE': {'locale': 'de-DE', 'tz': 'Europe/Berlin',
           'lang': 'de-DE,de;q=0.9,en;q=0.8'},
    # 官方开放区域：JP / SG。这两个一直没测过。
    'JP': {'locale': 'ja-JP', 'tz': 'Asia/Tokyo',
           'lang': 'ja-JP,ja;q=0.9,en;q=0.8'},
    'SG': {'locale': 'en-SG', 'tz': 'Asia/Singapore',
           'lang': 'en-SG,en;q=0.9'},
    'GB': {'locale': 'en-GB', 'tz': 'Europe/London',
           'lang': 'en-GB,en;q=0.9'},
}
DEFAULT_PROFILE = {'locale': 'en-US', 'tz': 'America/New_York',
                   'lang': 'en-US,en;q=0.9'}
AMERICAS = {'US', 'CA', 'BR', 'MX', 'AR'}
EUROPE = {'DE', 'FR', 'ES', 'PL', 'SE', 'IT', 'GB', 'NL'}
TOS_AM = 'ntm_create_account:default_v1_meta_account_v3+docs_v2'
TOS_UK = 'ntm_create_account:muse_ntm_v1_uk+docs_v2'
TOS_EU = 'ntm_create_account:muse_ntm_v1_eu+docs_v2'

DATA_FILES = ['region_v2.jsonl', 'region_v2_td.jsonl', 'region_s4.jsonl',
              'region_batch.jsonl', 'region_batch_har.jsonl']
OUT = os.path.join(WEB, 'region_v2.jsonl')
CRED = os.path.join(WEB, 'login_creds.jsonl')

DOB = envload.get('MUSE_DOB', '1990-06-15')



def os_age_range_for(dob):
    """按生日推算「操作系统年龄区间」，模拟 APK 的 os_age_range。

    文档 09 记录的服务端期望格式：
      {"source":"os","age_range_type":"VERIFIED","age_lower":35,
       "age_upper":44,"significant_change_status":"approved"}
    含义：APK 从操作系统拿到年龄证明，与自填生日自洽时无需二次年龄验证。
    """
    try:
        y, m, d = [int(x) for x in dob.split('-')]
    except Exception:
        return None
    import datetime as _dt
    today = _dt.date.today()
    age = today.year - y - ((today.month, today.day) < (m, d))
    lower = (age // 10) * 10
    if lower < 13:
        lower = 13
    return {'source': 'os', 'age_range_type': 'VERIFIED',
            'age_lower': lower, 'age_upper': lower + 9,
            'significant_change_status': 'approved'}


def random_dob():
    """生成一个看起来真实的生日：22-40 岁，随机月日，避开 1 月 1 日这种典型假生日。"""
    import random as _r
    import datetime as _dt
    today = _dt.date.today()
    age = _r.randint(22, 40)
    year = today.year - age
    month = _r.randint(1, 12)
    # 各月天数不同，用 1..28 最安全，再加随机偏移避免集中在 1 号
    day = _r.randint(2, 28)
    return f'{year:04d}-{month:02d}-{day:02d}'
FIRST = envload.get('MUSE_FIRST', 'Yuki')
LAST = envload.get('MUSE_LAST', 'Tanaka')
ENTRY = envload.get('MUSE_ENTRY', 'login_home')

# ── IP 历史与黑名单（S2 经验第 5 条：记录每个 IP 的结果，被 403 的下次直接跳过）──
IPLOG = os.path.join(WEB, 'ip_history.jsonl')
BLOCKED_IPS = set()


def load_ip_blacklist():
    """把历史上出现 registrationBlocked 的 IP 加载进黑名单。"""
    if not os.path.exists(IPLOG):
        return
    for line in open(IPLOG, encoding='utf-8'):
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except Exception:
            continue
        if r.get('result') == 'registrationBlocked' and r.get('ip'):
            BLOCKED_IPS.add(r['ip'])


def pick_route(cc, rolls=4, ttl=600, use_sid=True):
    """为一次注册选一条代理，返回 (proxy_url, ip, sid)。

    官方规则：sid + ttl 把同一会话固定到同一个出口 IP；不加 sid 则每个新连接换 IP。

    use_sid=True  → 固定 IP（整次注册 6 个请求走同一出口）
    use_sid=False → 轮换 IP（每个连接新 IP）
    """
    if not use_sid:
        proxy = proxy_for(cc)
        return proxy, 'rotating', None
    sid = None
    proxy = None
    ip = None
    for _ in range(rolls):
        sid = new_sid()
        proxy = proxy_for(cc, sid=sid, ttl=ttl)
        ip = ip_via(proxy)
        if ip and ip != '?' and ip not in BLOCKED_IPS:
            return proxy, ip, sid
    return proxy, ip, sid


def record_ip(ip, cc, addr, result):
    if not ip:
        return
    try:
        with open(IPLOG, 'a', encoding='utf-8') as f:
            f.write(json.dumps({'ip': ip, 'cc': cc, 'addr': addr, 'result': result,
                                'ts': time.strftime('%Y-%m-%dT%H:%M:%S')},
                               ensure_ascii=False) + '\n')
    except Exception:
        pass
    if result == 'registrationBlocked':
        BLOCKED_IPS.add(ip)


# ─────────────────────────── 统计 ───────────────────────────
def load_rows():
    rows = []
    for name in DATA_FILES:
        p = os.path.join(WEB, name)
        if not os.path.exists(p):
            continue
        for line in open(p, encoding='utf-8'):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
    return rows


def count_after_cut(rows=None):
    rows = rows if rows is not None else load_rows()
    return len({r['addr'] for r in rows
                if r.get('result') in ('OK', 'OK_GATED') and r.get('addr')
                and (r.get('ts') or '') >= CUT})


def count_usable(rows=None):
    """真正可用的账号数：建号成功 + 状态查询判定无门。"""
    rows = rows if rows is not None else load_rows()
    return len({r['addr'] for r in rows
                if r.get('result') == 'OK' and r.get('usable') is True
                and r.get('addr') and (r.get('ts') or '') >= CUT})


def count_gated(rows=None):
    """建号成功但被年龄门/其它门的账号数。"""
    rows = rows if rows is not None else load_rows()
    return len({r['addr'] for r in rows
                if r.get('result') == 'OK_GATED' and r.get('addr')
                and (r.get('ts') or '') >= CUT})


def count_creds():
    seen = set()
    if not os.path.exists(CRED):
        return 0
    for line in open(CRED, encoding='utf-8'):
        line = line.strip()
        if not line:
            continue
        try:
            c = json.loads(line)
        except Exception:
            continue
        if c.get('result') in ('OK', 'OK_GATED') and c.get('cookies', {}).get('hatch_sess'):
            seen.add(c.get('email'))
    return len(seen)


# ─────────────────────────── 单次注册 ───────────────────────────
def check_account_state(ctx, cc, timeout=45000):
    """注册后查询账号真实状态——注册成功 ≠ 账号可用。

    【权威判据】GET /api/hatch/age-verification/status 直接返回 state：
        NOT_REQUIRED  → 无年龄门，账号可用
        REQUIRED      → 年龄门（ccv_required），不可用
    注意路径是连字符 age-verification（下划线会 403）。
    同时读 landing 页做交叉验证。

    返回 dict：state / landing / usable / gate / methods
    """
    import re as _re
    out = {'state': None, 'landing': None, 'usable': False,
           'gate': None, 'methods': None}
    # ① 权威接口
    try:
        r = ctx.request.get(
            'https://muse.ai/api/hatch/age-verification/status', timeout=timeout)
        if r.ok:
            j = r.json()
            out['state'] = j.get('state')
            out['methods'] = j.get('methods')
    except Exception as e:
        out['api_error'] = type(e).__name__

    # ② 落地页交叉验证
    page = None
    try:
        page = ctx.new_page()
        page.goto('https://muse.ai/access', timeout=timeout,
                  wait_until='domcontentloaded')
        page.wait_for_timeout(2000)
        out['landing'] = page.url.replace('https://muse.ai', '') or '/'
    except Exception:
        pass
    finally:
        if page is not None:
            try:
                page.close()
            except Exception:
                pass

    # ③ 判定：以权威接口为准，落地页做佐证
    st = out['state']
    land = out['landing'] or ''
    if st == 'NOT_REQUIRED':
        out['usable'] = True
    elif st == 'REQUIRED':
        out['gate'] = 'age_verification'
        out['usable'] = False
    elif st is None:
        # 接口读不到时退化为落地页判断
        if '/access/verification' in land:
            out['gate'] = 'age_verification'
            out['usable'] = False
            out['state'] = 'REQUIRED(byLanding)'
        elif land.rstrip('/') == '' or land.startswith('/?'):
            out['usable'] = True
            out['state'] = 'UNKNOWN(byLanding)'
        else:
            out['gate'] = land
            out['usable'] = False
    else:
        out['gate'] = st
        out['usable'] = False
    return out


def register_once(mail, addr, cc, idx, attempt, use_sid=True, dob=None,
                  os_age=False, force_tos=None, force_region=None):
    """用指定邮箱和指定国家（新 IP）完成一次注册。"""
    region = cc.upper()
    # send_region 是发给服务端的 region 字段；region 仍是本地配置用的国家
    send_region = (force_region or region).upper()
    dob = dob or DOB
    prof = CC_PROFILE.get(region, DEFAULT_PROFILE)
    proxy_url, ip, sid = pick_route(cc, use_sid=use_sid)
    row = {'cc': region, 'i': idx, 'attempt': attempt, 'ip': ip, 'sid': sid,
           'ts': time.strftime('%Y-%m-%dT%H:%M:%S'), 'addr': addr, 'mail': 'reuse',
           'locale': prof['locale'], 'tz': prof['tz'], 'dob': dob,
           'send_region': send_region}
    # 关键 1：context 级代理（带 sid），保证整个注册流程走同一个出口 IP
    # 关键 2：locale / timezone 必须与出口 IP 国家同源（三方对齐）
    ctx = mail.browser.new_context(locale=prof['locale'], timezone_id=prof['tz'],
                                   viewport={'width': 1366, 'height': 900},
                                   proxy=pw_proxy(proxy_url))
    flow = None
    t0 = time.time()
    try:
        flow = HarFlow(ctx, region)
        flow.lang = prof['lang']          # Accept-Language 跟随国家
        if not flow.bootstrap():
            row['result'] = 'restart_fail'
            row['fail_class'] = 'server'
            return row
        row['tos_restart'] = flow.tos_version

        # 【关键】先快照已有邮件 ID，再发验证码；否则新邮件会被当旧邮件忽略 → mailTimeout
        before_ids = mail.snapshot(addr)

        st, _ = flow._do('POST', '/api/auth/native/send-otp',
                         {'contact_point': addr, 'region': send_region}, ENTRY)
        if st not in (200, 201):
            row['result'] = f'send {st}'
            row['fail_class'] = 'server'
            return row

        code, _ = mail.wait_code(addr, max_wait=70, before_ids=before_ids)
        row['code'] = code
        if not code:
            row['result'] = 'mailTimeout'
            row['fail_class'] = 'mailTimeout'
            return row

        st, txt = flow._do('POST', '/api/auth/native/confirm-otp',
                           {'otp_code': code, 'remember_device': True,
                            'supports_muse_link_transparency': True,
                            'security_key_related_origins': True}, ENTRY)
        if st not in (200, 201):
            row['result'] = f'confirm {st}'
            row['fail_class'] = 'server'
            return row
        try:
            j = json.loads(txt)
        except Exception:
            j = {}
        row['tos_confirm'] = (j.get('tos') or {}).get('content_version')
        state = j.get('registration_state')

        # 【关键】只有 completion_required 才该调 register-completion。
        # account_selection_required 表示这个邮箱已经有账号（历史残留），
        # 此时强行提交会得到 400 invalidRequest「Check the account details」。
        # 处理：放弃该邮箱，换新邮箱重来。
        if state != 'completion_required':
            row['result'] = f'state:{state}'
            row['fail_class'] = 'state'
            row['registration_state'] = state
            return row

        # TOS 版本必须用 confirm-otp 返回的 ntm_* 值；
        # 绝不能用 restart 的 ntp_welcome:*（格式不对，会 400）。
        tos = row['tos_confirm']
        # 【关键】confirm-otp 会返回区域变体（如 muse_ntm_v1_br），
        # 实测该变体 100% 触发年龄门；default_v1 仅 5%。强制覆盖。
        if force_tos:
            row['tos_forced'] = force_tos
            tos = force_tos
        if not tos:
            tos = TOS_AM if region in AMERICAS else (TOS_EU if region in EUROPE else TOS_UK)

        # 【核心经验】confirm 返回 tx_il_v2 = 实验组，成功率 0%（S2 实测 0/5）
        # 立即放弃本次、换 IP 重走；不提交建号，邮箱仍可复用。
        if 'tx_il_v2' in tos:
            row['result'] = 'tx_il_abort'
            row['fail_class'] = 'expGroup'
            row['tos_used'] = tos
            return row

        _oar = os_age_range_for(dob) if os_age else None
        row['os_age_range'] = _oar
        row['tos_used'] = tos
        st, txt = flow._do('POST', '/api/auth/native/register-completion',
                           {'date_of_birth': dob, 'first_name': FIRST, 'last_name': LAST,
                            'tos_content_version': tos, 'remember_device': True,
                            **({'os_age_range': _oar} if _oar else {})}, ENTRY)
        if st == 409 and 'tosContentVersionMismatch' in txt:
            if region in AMERICAS:
                first, second = TOS_AM, TOS_UK
            elif region in EUROPE:
                first, second = TOS_EU, TOS_UK
            else:
                first, second = TOS_UK, TOS_EU
            for alt in (first, second, TOS_AM,
                        'ntm_create_account:default_v1_meta_account_v3+docs_v3',
                        'ntm_create_account:muse_ntm_v1_uk+docs_v3',
                        'ntm_create_account:muse_ntm_v1_eu+docs_v3'):
                if alt == tos or 'tx_il_v2' in alt:
                    continue
                row['tos_retry'] = alt
                st, txt = flow._do('POST', '/api/auth/native/register-completion',
                                   {'date_of_birth': dob, 'first_name': FIRST, 'last_name': LAST,
                                    'tos_content_version': alt, 'remember_device': True,
                                    **({'os_age_range': _oar} if _oar else {})}, ENTRY)
                if st in (200, 201):
                    row['tos_used'] = alt
                    break
                if 'tosContentVersionMismatch' not in txt:
                    break

        row['register'] = st
        if st in (200, 201):
            # 【核心】注册 200 ≠ 账号可用。必须查真实状态。
            # 权威判据：/api/hatch/age-verification/status 的 state
            state = check_account_state(ctx, region)
            row['state'] = state
            row['landing'] = state.get('landing')
            row['ccv'] = state.get('state')
            row['av_state'] = state.get('state')
            row['methods'] = state.get('methods')
            row['usable'] = bool(state.get('usable'))
            if state.get('gate'):
                row['result'] = 'OK_GATED'
                row['fail_class'] = 'ageGate' if state['gate'] == 'age_verification' else 'gated'
            else:
                row['result'] = 'OK'
                row['fail_class'] = 'ok'
            try:
                row['acct'] = json.loads(txt).get('auth_meta_session', {}).get('frl_account_id')
            except Exception:
                pass
            try:
                cks = {c['name']: c['value'] for c in ctx.cookies()
                       if 'muse.ai' in (c.get('domain') or '')}
                row['has_sess'] = bool(cks.get('hatch_sess'))
                if cks.get('hatch_sess'):
                    with open(CRED, 'a', encoding='utf-8') as f:
                        f.write(json.dumps({'email': addr, 'result': row['result'],
                                            'cookies': cks,
                                            'acct': row.get('acct'), 'cc': region,
                                            'ts': row['ts'], 'source': 'register',
                                            'usable': row['usable'],
                                            'gate': state.get('gate'),
                                            'ccv': state.get('state'), 'av_state': state.get('state')},
                                           ensure_ascii=False) + '\n')
                    row['cred_saved'] = True
            except Exception:
                pass
        else:
            try:
                t = json.loads(txt).get('type', f'HTTP{st}')
            except Exception:
                t = f'HTTP{st}'
            row['result'] = t
            row['fail_class'] = ('blocked' if t == 'registrationBlocked'
                                 else ('tosMismatch' if t == 'tosContentVersionMismatch'
                                       else 'other'))
        return row
    except Exception as e:
        row['result'] = f'EXC {type(e).__name__}'
        row['fail_class'] = 'exception'
        return row
    finally:
        try:
            row['sec'] = round(time.time() - t0, 1)
            record_ip(row.get('ip'), region, addr, row.get('result'))
            if flow is not None:
                # 归因头：同一 check_id 批量失败 = 同一根因（IP/指纹），换号无用
                row['check_id'] = getattr(flow, 'check_id', None)
                row['vercel_id'] = getattr(flow, 'vercel_id', None)
                if flow.entries:
                    fn = os.path.join(HAR_DIR,
                                      f'{region}_r{idx}_{attempt}_{row.get("result","x")}.har')
                    json.dump(flow.to_har(), open(fn, 'w', encoding='utf-8'),
                              ensure_ascii=False, indent=1)
                    row['har'] = os.path.basename(fn)
        except Exception:
            pass
        try:
            ctx.close()
        except Exception:
            pass


# ─────────────────────────── 主循环 ───────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('target', nargs='?', type=int, default=100)
    ap.add_argument('--tries', type=int, default=3, help='每邮箱最多换几个 IP')
    ap.add_argument('--gap', type=int, default=60, help='两次尝试最小间隔秒（文档建议 60~120）')
    ap.add_argument('--gap-max', type=int, default=120, help='间隔上限秒')
    ap.add_argument('--cool429', type=int, default=300,
                    help='撞 429 后冷却秒数（对齐服务端 next_check_after_s:300）')
    ap.add_argument('--domains',
                    default='end.tw,qabq.com,uuf.me,6n9.net,sugtbt.com,dbker.com')
    ap.add_argument('--force-region', default=None,
                    help='send-otp 里发送的 region 字段（与代理国家解耦），如 US')
    ap.add_argument('--force-tos', default=None,
                    help='强制指定 tos_content_version（default: 用 confirm-otp 返回值）')
    ap.add_argument('--os-age-range', action='store_true',
                    help='register-completion 附带 os_age_range（模拟 APK 设备年龄证明）')
    ap.add_argument('--random-dob', action='store_true',
                    help='每个账号生成随机生日（避开 1990-01-01 这类假生日）')
    ap.add_argument('--dob', default=None, help='指定固定生日 YYYY-MM-DD')
    ap.add_argument('--no-sid', action='store_true',
                    help='不加 sid：出口 IP 轮换（对照实验用）')
    ap.add_argument('--countries', default=','.join(CCS),
                    help='参与轮换的国家，逗号分隔。例：--countries BR 或 --countries BR,US '
                         '（默认五国全轮）')
    args = ap.parse_args()

    domains = [d.strip() for d in args.domains.split(',') if d.strip()]
    # 本次参与轮换的国家（可多选，逗号分隔）
    ccs = [c.strip().upper() for c in args.countries.split(',') if c.strip()]
    if not ccs:
        print('❌ --countries 为空', flush=True)
        return
    unknown = [c for c in ccs if c not in CC_PROFILE]
    if unknown:
        print(f'❌ 不支持的国家: {unknown}（可用: {list(CC_PROFILE.keys())}）', flush=True)
        return
    load_ip_blacklist()
    print('=' * 82)
    print(f'目标 {args.target}（20:00 后）  建号 {count_after_cut()}  '
          f'可用 {count_usable()}  被门 {count_gated()}  有凭证 {count_creds()}')
    print(f'机制：每账号新申请 1 个邮箱（不复用）+ 每账号固定 1 个出口 IP；'
          f'域名 {len(domains)} 个按顺序轮换')
    print(f'本次国家({len(ccs)}): ' + ' → '.join(ccs) + '  （循环）')
    for c in ccs:
        p = CC_PROFILE[c]
        print(f'  {c}: locale={p["locale"]}  tz={p["tz"]}  lang={p["lang"]}')
    print('=' * 82, flush=True)

    dom_idx = 0
    idx = 0
    ccs_i = 0

    with make_mailtd(domain=domains[0]) as mail:
        while count_after_cut() < args.target:
            ok = False
            # 域名不做计数与冷却：按顺序轮换，某个域名不好用自然会被下一个顶替
            dom = domains[dom_idx % len(domains)]
            dom_idx += 1

            cc = ccs[ccs_i % len(ccs)]
            ccs_i += 1

            # ── 每号最多 tries 次尝试；每次失败立即换「新邮箱 + 新 IP」 ──
            # 依据（历史 7 份文档口径一致）：
            #   16:112 同一账号最多 3 次；每次换国家内轮换 IP；全部失败才记失败
            #   21:78  每号默认 3 次重试，失败即换 IP
            #   21:80  403 直接换 IP（不要重试同 IP）
            #   13:210 S2 换 IP 重试 → 63% → 96%（平均 1.6 IP/号）
            #   14:136 重试 R 次：2 次≈86%，3 次≈95%（实测 96%）
            # 每次都新建邮箱：旧邮箱有历史 OTP 邮件，会挑到旧码 → 429 tooManyAttempts
            row = None
            res = None
            cur = count_after_cut()
            for attempt in range(1, args.tries + 1):
                st, addr, raw = mail.create(domain=dom)
                if not addr:
                    print(f'  [建箱失败] @{dom} {str(raw)[:60]}', flush=True)
                    time.sleep(3)
                    continue
                mail.domain = dom
                idx += 1

                _dob = args.dob or (random_dob() if args.random_dob else None)
                row = register_once(mail, addr, cc, idx, attempt,
                                    use_sid=not args.no_sid, dob=_dob,
                                    os_age=args.os_age_range,
                                    force_tos=args.force_tos,
                                    force_region=args.force_region)
                res = row.get('result')

                if res in ('OK', 'OK_GATED'):
                    ok = True
                    row['attempts'] = attempt
                    with open(OUT, 'a', encoding='utf-8') as f:
                        f.write(json.dumps(row, ensure_ascii=False) + '\n')
                    if res == 'OK':
                        print(f'[{cur:>3}/{args.target}] ✅ 可用 @{dom:<12} {cc:<3} {addr} '
                              f'(第 {attempt} 次) acct={row.get("acct")} '
                              f'落地={row.get("landing")}', flush=True)
                    else:
                        # 注册成功但被门：如实标注，不算可用账号
                        print(f'[{cur:>3}/{args.target}] ⚠️ 已建号但被门 @{dom:<12} {cc:<3} {addr} '
                              f'(第 {attempt} 次) acct={row.get("acct")} '
                              f'av={row.get("av_state")} 落地={row.get("landing")}', flush=True)
                    break

                if res == 'tx_il_abort':
                    # 实验组：未提交建号、邮箱未消耗，换 IP + 换邮箱重来（占用一次尝试名额）
                    print(f'[{cur:>3}/{args.target}] ⚡ @{dom:<12} {cc:<3} '
                          f'实验组tx_il，换IP+换邮箱', flush=True)
                    continue

                # 429：错码累积锁定 → 冷却后再试
                if '429' in str(res) or 'tooManyAttempts' in str(res):
                    print(f'[{cur:>3}/{args.target}] ❌ @{dom:<12} {cc:<3} {res} '
                          f'(第 {attempt}/{args.tries} 次) → 冷却 {args.cool429} 秒', flush=True)
                    time.sleep(args.cool429)
                    continue

                print(f'[{cur:>3}/{args.target}] ❌ @{dom:<12} {cc:<3} {res} '
                      f'(第 {attempt}/{args.tries} 次)', flush=True)
                if attempt < args.tries:
                    time.sleep(random.randint(args.gap, args.gap_max))

            if not ok and row:
                row['attempts'] = args.tries
                with open(OUT, 'a', encoding='utf-8') as f:
                    f.write(json.dumps(row, ensure_ascii=False) + '\n')

            if count_after_cut() >= args.target:
                break
            time.sleep(random.randint(args.gap, args.gap_max))

    print('\n' + '=' * 82)
    print(f'完成：20:00 后 建号 {count_after_cut()}/{args.target}   '
          f'可用 {count_usable()}   被门 {count_gated()}   有凭证 {count_creds()}')
    print('=' * 82, flush=True)


if __name__ == '__main__':
    main()
