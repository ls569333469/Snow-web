#!/usr/bin/env python3
"""muse.py —— Muse 香港通道唯一入口。

子命令：
    doctor                              环境自检
    register --count 3                  注册 N 个（每个独立 profile + 独立 IP）
    activate --profile <名字>           给半成品续做激活（用 cookie，不重收码）
    invite code --profile <名字>        看这个号自己的码与剩余额度
    invite redeem --profile <名> <码>   用这个号兑换别人的码
    invite board                        号池 + 码池总览

示例：
    python muse.py doctor
    python muse.py register --count 2 --headless
    python muse.py activate --profile hk_20261214_103156_2
    python muse.py invite code --profile hk_20261214_103156_2
    python muse.py invite redeem --profile hk_20261214_103156_2 UOYNBA
    python muse.py invite board
"""
import argparse
import json
import os
import sys
import time

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import muselib as M
from muselib import log
from muselib.proxy import new_proxy
from muselib.mail import Mailbox
from muselib.invite import Pool

from playwright.sync_api import sync_playwright


# ════════════════════════════════════════════════════════════════════
#  通用：打开已有 profile
# ════════════════════════════════════════════════════════════════════

def open_profile(name, headless=True):
    """用已有 profile 开会话。

    hatch_sess 是会话 cookie，Chrome 不写盘，所以每次打开都要从
    cookies_<profile>.json 重新注入，否则会话是空的。
    """
    p = os.path.join(M.PROFILES, name)
    if not os.path.isdir(p):
        log(f'profile 不存在: {p}')
        return None, None
    pw = sync_playwright().start()
    s = M.Sess(pw, tag=name, headless=headless, profile=p)
    s.open(goto=False)

    # 自动注入存档 cookie
    data, path = M.RS.load_cookie_file(name)
    injected = 0
    if data:
        ck = data.get('cookies_full') or data.get('cookies') or {}
        injected = M.RS.restore(s, ck)
        if not s.email:
            s.email = data.get('email') or ''
    if injected:
        log(f'  注入存档 cookie {injected} 条（{os.path.basename(path)}）')

    s.goto_home()
    s.page.wait_for_timeout(3000)
    return pw, s


def close(pw, s):
    try:
        if s:
            s.close()
    except Exception:
        pass
    try:
        if pw:
            pw.stop()
    except Exception:
        pass


# ════════════════════════════════════════════════════════════════════
#  doctor
# ════════════════════════════════════════════════════════════════════

def cmd_doctor():
    log('=' * 90)
    log('环境自检')
    log('=' * 90)

    # ① 依赖
    log('\n[1] 依赖')
    for mod in ('playwright', 'requests', 'curl_cffi'):
        try:
            __import__(mod)
            log(f'    {mod:<12} 可用')
        except ImportError:
            log(f'    {mod:<12} 缺失')

    # ② 邮箱
    log('\n[2] 邮箱（mail.td）')
    try:
        mb = Mailbox()
        addr = mb.create()
        log(f'    建箱 {"成功：" + addr if addr else "失败"}')
    except Exception as e:
        log(f'    异常 {type(e).__name__}: {str(e)[:70]}')

    # ③ 代理
    log('\n[3] 代理（Shifter 香港）')
    try:
        proxy, sid, ip = new_proxy('hk')
        log(f'    sid = {sid}')
        log(f'    出口 IP = {ip}')
    except Exception as e:
        log(f'    异常 {type(e).__name__}: {str(e)[:70]}')

    # ④ TLS 指纹
    log('\n[4] TLS 指纹（必须像 Chrome）')
    pw = sync_playwright().start()
    try:
        br = pw.chromium.launch(channel='chrome', headless=True)
        page = br.new_page()
        page.goto('https://tls.peet.ws/', timeout=60000,
                  wait_until='domcontentloaded')
        page.wait_for_timeout(1500)
        import json as _json
        j = _json.loads(page.evaluate(
            "async () => await (await fetch('/api/all')).text()"))
        t = j.get('tls') or {}
        h2 = j.get('http2') or {}
        log(f'    ja4 = {t.get("ja4")}')
        log(f'    HTTP2 akamai = {str(h2.get("akamai_fingerprint_hash"))[:32]}')
        log(f'    TLS 扩展数 = {len(t.get("extensions") or [])}')
        ok = 't13d15' in str(t.get('ja4')) and h2.get('akamai_fingerprint_hash')
        log(f'    → {"✅ 浏览器栈正常" if ok else "⚠ 指纹异常"}')
        br.close()
    except Exception as e:
        log(f'    异常 {type(e).__name__}: {str(e)[:70]}')
    finally:
        try:
            pw.stop()
        except Exception:
            pass

    # ⑤ 数据
    log('\n[5] 数据')
    rows = M.load_results()
    ok_n = sum(1 for r in rows if r.get('ok'))
    log(f'    账号记录 {len(rows)} 条，可用 {ok_n} 个')
    st = Pool().stats()
    log(f'    码池 {st["total"]} 个码，可用 {st["available"]} 个，'
        f'剩余额度 {st["remaining"]} 次')
    log(f'    profile 目录 {len(os.listdir(M.PROFILES)) if os.path.isdir(M.PROFILES) else 0} 个')


# ════════════════════════════════════════════════════════════════════
#  register
# ════════════════════════════════════════════════════════════════════

def register_one(idx, total, headless, out=None):
    """一个号完整走完：环境 → 注册 → 激活 → 记账。

    out 给定时把结果写成 JSON（批量引擎靠它拿结构化结果）。
    """
    pw = sync_playwright().start()
    s = None
    res = {'idx': idx, 'ok': False, 'stage': '', 'email': '', 'ip': '',
           'profile': '', 'ccv': '', 'waitlist': '', 'vm': '',
           'tos': '', 'has_sess': False, 'cookie_count': 0,
           'verify_state': '', 'verify_methods': [], 'verify_required': False,
           'verify_desc': '', 'ts': time.strftime('%Y%m%d_%H%M%S')}

    def emit(x):
        if out:
            try:
                with open(out, 'w', encoding='utf-8') as f:
                    json.dump(x, f, ensure_ascii=False, indent=2,
                              default=str)
            except Exception as e:
                log(f'  写结果文件失败 {type(e).__name__}: {str(e)[:120]}')
                log(f'    字段类型: '
                    f'{ {k: type(v).__name__ for k, v in x.items()} }')
        return x

    try:
        tag = f'hk_{time.strftime("%Y%m%d_%H%M%S")}_{idx}'
        prof = os.path.join(M.PROFILES, tag)
        s = M.Sess(pw, tag=tag, headless=headless, profile=prof)
        log('=' * 90)
        log(f'[{idx}/{total}] 注册')
        log('=' * 90)
        s.open()
        res['ip'] = s.ip
        res['profile'] = os.path.basename(s.profile)

        rr = M.register_only(s)
        res.update({k: rr.get(k) for k in
                    ('email', 'stage', 'tos', 'has_sess', 'cookie_count',
                     'ccv', 'verify_state', 'verify_methods',
                     'verify_required', 'verify_desc')})
        if not rr['ok']:
            M.save_result(res)
            M.save_cookies(s)
            return emit(res)

        # 需要实名验证：注册本身成功，激活无意义，直接记账
        if rr.get('verify_required'):
            res['stage'] = 'ccv_required'
            res['ok'] = False
            desc = rr.get('verify_desc') or '需实名验证'
            log(f'  账号已注册，但{desc}')
            n = M.save_result(res)
            M.save_cookies(s)
            log(f'  已写入结果（累计 {n} 条）')
            return emit(res)

        st = M.activate(s)
        res['ccv'] = st.get('ccvStatus', '')
        res['waitlist'] = st.get('waitlistStatus', '')
        res['vm'] = st.get('hasProvisionedVm', '')
        res['ok'] = s.usable(st)
        res['stage'] = 'success' if res['ok'] else 'not_activated'

        log(f'  结果 ccv={res["ccv"]} waitlist={res["waitlist"]} '
            f'vm={res["vm"]}')
        log(f'  {"★★★ 完全可用 ★★★" if res["ok"] else "⚠ 未完成"}')

        # 先记账，再存 cookie
        n = M.save_result(res)
        cp = M.save_cookies(s)
        log(f'  已写入结果（累计 {n} 条）'
            f'{"，cookie 已存" if cp else ""}')
        return emit(res)
    except Exception as e:
        res['stage'] = f'err:{type(e).__name__}'
        log(f'  异常 {type(e).__name__}: {str(e)[:120]}')
        M.save_result(res)
        return emit(res)
    finally:
        close(pw, s)


def cmd_register(count, headless, out=None):
    ok = 0
    for i in range(1, count + 1):
        r = register_one(i, count, headless, out=out)
        if r.get('ok'):
            ok += 1
        if i < count:
            log('\n  等 30s 再跑下一个…\n')
            time.sleep(30)
    log(f'\n  本轮可用 {ok}/{count}')
    if not out:
        M.board()


def cmd_batch(count, workers, headless, retries=0):
    """批量注册：多子进程并行。"""
    return M.batch.run(count, workers=workers, headless=headless,
                       retries=retries)


# ════════════════════════════════════════════════════════════════════
#  activate
# ════════════════════════════════════════════════════════════════════

def cmd_activate(name):
    pw, s = open_profile(name, headless=True)
    if not s:
        return
    try:
        log('=' * 90)
        log(f'续做激活  {name}')
        log('=' * 90)
        log(f'  URL = {s.url_path()}')
        cks = s.cookies()
        log(f'  cookie {len(cks)} 个  '
            f'hatch_sess={"有" if "hatch_sess" in cks else "无"}  '
            f'（免收码复用）')
        st0 = s.state()
        log(f'  前: {st0}')

        st = M.activate(s)
        log(f'  后: {st}')
        log(f'  {"★★★ 完全可用 ★★★" if s.usable(st) else "⚠ 未完成"}')
        M.save_cookies(s, {'state': st})
    finally:
        close(pw, s)


# ════════════════════════════════════════════════════════════════════
#  invite
# ════════════════════════════════════════════════════════════════════

def cmd_invite_code(name):
    pw, s = open_profile(name, headless=True)
    if not s:
        return
    try:
        log('=' * 90)
        log(f'取本号邀请码  {name}')
        log('=' * 90)
        iv = M.invite_state(s)
        log(f'  活号判定 [{iv["status"]}] state={iv["state"]}'
            f'{"  ✅ 活号" if iv["status"] == 200 else ""}')
        r = M.invite_code(s)
        log(f'  自己的码 [{r["status"]}]')
        log(f'    code      = {r["code"]}')
        log(f'    已用/上限 = {r["use_count"]}/{r["max_uses"]}')
        if r['code']:
            added = Pool().add(r['code'], owner=s.email,
                               max_uses=r['max_uses'] or 30)
            log(f'    入池: {"✅ 新增" if added else "已存在"}')
    finally:
        close(pw, s)


def cmd_invite_redeem(name, code):
    pw, s = open_profile(name, headless=True)
    if not s:
        return
    try:
        log('=' * 90)
        log(f'兑换邀请码  {name}  →  {code}')
        log('=' * 90)
        log(f'  前: {s.state()}')
        r = M.invite_redeem(s, code)
        log(f'  [{r["status"]}] ok={r["ok"]} reason={r["reason"]} '
            f'waitlist={r["waitlist"]}')
        log(f'  {r["raw"][:280]}')
        if r['ok']:
            log('  ★★★ 兑换成功 ★★★')
            log(f'  后: {s.state()}')
            ic = M.invite_code(s)
            log(f'  本号自己的码 = {ic["code"]} '
                f'（{ic["use_count"]}/{ic["max_uses"]}）')
            if ic['code']:
                Pool().add(ic['code'], owner=s.email,
                           max_uses=ic['max_uses'] or 30)
    finally:
        close(pw, s)


def cmd_login(email, headless=True):
    """用邮箱验证码登录已有账号，新建 profile 并保存 cookie。"""
    pw = sync_playwright().start()
    s = None
    try:
        tag = f'login_{time.strftime("%Y%m%d_%H%M%S")}'
        prof = os.path.join(M.PROFILES, tag)
        s = M.Sess(pw, tag=tag, headless=headless, profile=prof)
        log('=' * 90)
        log(f'登录已有账号  {email}')
        log('=' * 90)
        s.open()
        r = M.login_only(s, email)
        log(f'  结果: ok={r["ok"]} stage={r["stage"]}')

        if r['ok']:
            s.page.goto('https://muse.ai/', timeout=90000,
                        wait_until='domcontentloaded')
            s.page.wait_for_timeout(8000)
            st = s.state()
            log(f'  页面状态: {st}')
            v = M.verify.probe(s)
            log(f'  验证要求: {M.verify.describe(v)}')
            log(f'  可用: {"★ 是" if s.usable(st) else "否"}')
            M.save_result({'idx': 0, 'ok': s.usable(st), 'stage': 'login',
                           'email': email, 'ip': s.ip,
                           'profile': os.path.basename(prof),
                           'ccv': st.get('ccvStatus', ''),
                           'waitlist': st.get('waitlistStatus', ''),
                           'vm': st.get('hasProvisionedVm', ''),
                           'verify_required': v['required'],
                           'verify_desc': M.verify.describe(v),
                           'has_sess': True,
                           'ts': time.strftime('%Y%m%d_%H%M%S')})
            M.save_cookies(s)
            log(f'  profile = {os.path.basename(prof)}')
        return r
    finally:
        close(pw, s)


def cmd_restore(cookie_file, headless=True):
    """用 cookie 存档重建会话。"""
    data, path = M.RS.load_cookie_file(cookie_file)
    if not data:
        log('找不到 cookie 存档: %s' % cookie_file)
        return
    ck = data.get('cookies_full') or data.get('cookies') or {}
    email = data.get('email') or ''
    log('=' * 90)
    log('用 cookie 重建会话  存档=%s' % os.path.basename(path or cookie_file))
    log('=' * 90)
    log('  原账号 = %s' % (email or '(未知)'))
    log('  原出口 = %s' % (data.get('ip') or '?'))

    pw = sync_playwright().start()
    s = None
    try:
        tag = 'restore_%s' % time.strftime('%Y%m%d_%H%M%S')
        prof = os.path.join(M.PROFILES, tag)
        s = M.Sess(pw, tag=tag, headless=headless, profile=prof)
        s.email = email
        s.open(goto=False)

        n = M.RS.restore(s, ck)
        log('  注入 cookie %d 条' % n)

        ok = s.goto_home()
        s.page.wait_for_timeout(6000)
        log('  打开首页 %s  %s' % ('成功' if ok else '失败', s.url_path()))

        cks = s.cookies()
        has = 'hatch_sess' in cks
        log('  cookie %d 个  hatch_sess=%s' % (len(cks), '有' if has else '无'))
        st = s.state()
        log('  页面状态 %s' % st)
        log('  可用: %s' % ('★ 是' if s.usable(st) else '否'))

        if has:
            v = M.verify.probe(s)
            log('  验证要求 %s' % M.verify.describe(v))
            M.save_result({'idx': 0, 'ok': s.usable(st), 'stage': 'restored',
                           'email': email, 'ip': s.ip,
                           'profile': os.path.basename(prof),
                           'ccv': st.get('ccvStatus', ''),
                           'waitlist': st.get('waitlistStatus', ''),
                           'vm': st.get('hasProvisionedVm', ''),
                           'verify_required': v['required'],
                           'verify_desc': M.verify.describe(v),
                           'has_sess': True,
                           'ts': time.strftime('%Y%m%d_%H%M%S')})
            M.save_cookies(s)
            log('  新 profile = %s' % os.path.basename(prof))
    finally:
        close(pw, s)


def cmd_verify(name):
    """查某个账号的实名验证要求。"""
    pw, s = open_profile(name, headless=True)
    if not s:
        return
    try:
        log('=' * 90)
        log(f'验证状态  {name}')
        log('=' * 90)
        ck = s.cookies()
        log(f'  cookie {len(ck)} 个  '
            f'hatch_sess={"有" if "hatch_sess" in ck else "无"}（免收码复用）')
        v = M.verify.probe(s)
        log(f'  ccv_status  = {v["ccv"]}   [HTTP {v["ccv_http"]}]')
        log(f'  age state   = {v["state"]}  [HTTP {v["age_http"]}]')
        log(f'  验证方式    = {v["methods"] or "无"}')
        log(f'  可接受证件  = {v["id_types"] or "无"}')
        log(f'  结论        = {M.verify.describe(v)}')
        log(f'  页面状态    = {s.state()}')
    finally:
        close(pw, s)


def cmd_invite_board():
    log('=' * 90)
    log('账号 + 码池总览')
    log('=' * 90)
    M.board()
    log('')
    pool = Pool()
    st = pool.stats()
    log(f'  码池: {st["total"]} 个码  可用 {st["available"]} 个  '
        f'剩余额度 {st["remaining"]} 次')
    for r in pool.rows():
        log(f'    {r.get("code", ""):<10} '
            f'{r.get("use_count", 0)}/{r.get("max_uses", 30)}  '
            f'{r.get("status", ""):<10} {r.get("owner", "")[:26]}')


# ════════════════════════════════════════════════════════════════════
#  入口
# ════════════════════════════════════════════════════════════════════

def main():
    ap = argparse.ArgumentParser(
        description='Muse 香港通道工具', formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    sub = ap.add_subparsers(dest='cmd')

    sub.add_parser('doctor', help='环境自检')

    p_reg = sub.add_parser('register', help='注册 N 个账号（串行）')
    p_reg.add_argument('--count', type=int, default=1)
    p_reg.add_argument('--headless', action='store_true')
    p_reg.add_argument('--retries', type=int, default=0,
                       help='单个号失败后换 IP 重试次数')
    p_reg.add_argument('--out', default=None,
                       help='把结果写成 JSON（批量引擎用）')
    p_reg.add_argument('--tag-idx', type=int, default=0,
                       help='批量引擎传入的序号')

    p_bat = sub.add_parser('batch', help='批量注册（多子进程并行）')
    p_bat.add_argument('--count', type=int, required=True)
    p_bat.add_argument('--workers', type=int, default=5)
    p_bat.add_argument('--headless', action='store_true')
    p_bat.add_argument('--retries', type=int, default=0)
    p_bat.add_argument('--timeout', type=int, default=600)

    p_act = sub.add_parser('activate', help='给半成品续做激活')
    p_act.add_argument('--profile', required=True)

    p_ver = sub.add_parser('verify', help='查某账号的实名验证要求')
    p_ver.add_argument('--profile', required=True)

    p_rst = sub.add_parser('restore', help='用 cookie 存档重建会话')
    p_rst.add_argument('cookie', help='cookies_xxx.json 或 profile 名')
    p_rst.add_argument('--headful', action='store_true')

    p_log = sub.add_parser('login', help='用验证码登录已有账号')
    p_log.add_argument('--email', required=True)
    p_log.add_argument('--headful', action='store_true')

    p_inv = sub.add_parser('invite', help='邀请相关')
    inv_sub = p_inv.add_subparsers(dest='inv_cmd')
    p_c = inv_sub.add_parser('code', help='取本号邀请码')
    p_c.add_argument('--profile', required=True)
    p_r = inv_sub.add_parser('redeem', help='兑换别人的码')
    p_r.add_argument('--profile', required=True)
    p_r.add_argument('code')
    inv_sub.add_parser('board', help='号池 + 码池总览')

    sub.add_parser('board', help='号池总览')

    args = ap.parse_args()

    if args.cmd == 'doctor':
        return cmd_doctor()
    if args.cmd == 'register':
        return cmd_register(args.count, args.headless, out=args.out)
    if args.cmd == 'batch':
        return cmd_batch(args.count, args.workers, args.headless,
                         args.retries)
    if args.cmd == 'activate':
        return cmd_activate(args.profile)
    if args.cmd == 'verify':
        return cmd_verify(args.profile)
    if args.cmd == 'restore':
        return cmd_restore(args.cookie, headless=not args.headful)
    if args.cmd == 'login':
        return cmd_login(args.email, headless=not args.headful)
    if args.cmd == 'board':
        return cmd_invite_board()
    if args.cmd == 'invite':
        if args.inv_cmd == 'code':
            return cmd_invite_code(args.profile)
        if args.inv_cmd == 'redeem':
            return cmd_invite_redeem(args.profile, args.code)
        if args.inv_cmd == 'board':
            return cmd_invite_board()
    ap.print_help()


if __name__ == '__main__':
    main()
