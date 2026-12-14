"""Stage 2 · 注册：四步接口把账号建出来。

顺序不能乱：
    restart → (拍快照) → send-otp → confirm-otp → register-completion

三个必须遵守的点：
  ① 快照必须在 send-otp 之前（否则秒到的邮件被当旧邮件跳过 → 超时）
  ② confirm 报 400 是瞬时的，重发新码再试（不要用同一个码死磕）
  ③ register 报 403 是限流，重试无用，直接换环境
"""
import json
import time

from .config import (REGION, DOB, FIRST, LAST, OTP_WAIT,
                     CONFIRM_RETRIES, log)


def register_only(s, addr=None):
    """四步注册。返回 dict：ok / stage / email / tos / ccv / has_sess"""
    r = {'ok': False, 'stage': '', 'email': '', 'tos': '', 'ccv': '',
         'has_sess': False, 'cookie_count': 0}

    # ── 邮箱 ──
    if not addr:
        addr = s.mail.create()
    if not addr:
        r['stage'] = 'mail_create_failed'
        return r
    s.email = addr
    r['email'] = addr
    log(f'  邮箱 = {addr}')

    # ── ① restart ──
    st, t = s.do('POST', '/api/auth/native/restart', {})
    log(f'  [1] restart [{st}]')
    if st not in (200, 201):
        r['stage'] = f'restart_{st}'
        return r

    # ── ② 快照 + send-otp ──
    sn = s.mail.snapshot(addr)
    st, t = s.do('POST', '/api/auth/native/send-otp',
                 {'contact_point': addr, 'region': REGION})
    log(f'  [2] send-otp [{st}]  （基线 {len(sn)} 封）')
    if st not in (200, 201):
        r['stage'] = f'send_otp_{st}'
        return r

    # ── ③ 收码（收不到就重发一次）──
    code = s.mail.wait_code(addr, OTP_WAIT, sn)
    if not code:
        log('      没收到，重发')
        sn = s.mail.snapshot(addr)
        s.do('POST', '/api/auth/native/send-otp',
             {'contact_point': addr, 'region': REGION})
        code = s.mail.wait_code(addr, OTP_WAIT, sn)
    log(f'  [3] 收到码 {code}')
    if not code:
        r['stage'] = 'otp_timeout'
        return r

    # ── ④ confirm-otp（400 是瞬时的，换新码重试）──
    ctos, state = '', None
    for attempt in range(CONFIRM_RETRIES):
        time.sleep(2)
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
        log(f'  [4] confirm [{st}] state={state}  {(t or "")[:66]}')
        if state == 'completion_required':
            break
        if st in (400, 429) and attempt < CONFIRM_RETRIES - 1:
            log('      瞬时失败，重发新码')
            time.sleep(3)
            sn = s.mail.snapshot(addr)
            s.do('POST', '/api/auth/native/send-otp',
                 {'contact_point': addr, 'region': REGION})
            c2 = s.mail.wait_code(addr, OTP_WAIT, sn)
            if not c2:
                break
            code = c2
            log(f'      新码 {c2}')
            continue
        break

    if state != 'completion_required' or not ctos:
        r['stage'] = f'confirm_{state or "failed"}'
        return r
    r['tos'] = ctos

    # ── ⑤ register-completion ──
    st, t = s.do('POST', '/api/auth/native/register-completion',
                 {'date_of_birth': DOB, 'first_name': FIRST,
                  'last_name': LAST, 'tos_content_version': ctos,
                  'remember_device': True})
    log(f'  [5] register [{st}]')
    if st != 200:
        log(f'      {(t or "")[:150]}')
        r['stage'] = f'register_{st}'
        return r

    # ── 记账：登录凭证就是 cookie ──
    ck = s.cookies()
    r['cookie_count'] = len(ck)
    r['has_sess'] = 'hatch_sess' in ck
    log(f'  cookie {len(ck)} 个  hatch_sess={"有" if r["has_sess"] else "无"}')
    r['ok'] = True
    r['stage'] = 'registered'

    # ── 立刻探测是否需要实名验证（需要就别再跑激活，省 40 秒）──
    from . import verify as V
    v = V.probe(s)
    r.update({'ccv': v['ccv'], 'verify_state': v['state'],
              'verify_methods': v['methods'], 'verify_required': v['required'],
              'verify_desc': V.describe(v)})
    log(f'  验证探测: {V.describe(v)}')
    if v['required']:
        r['stage'] = 'ccv_required'
        log('  → 需要实名验证，跳过激活')
    return r
