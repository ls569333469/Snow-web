"""登录已有账号（邮箱验证码），为它新建一个 profile 并保存 cookie。

用途：profile 被删了、或者要在别的机器上接管账号时，不必重新注册。
登录成功后 cookie 落在 profile 里，之后所有命令都能直接复用（免收码）。

注意：同一个账号短时间内反复走登录会触发 400 "Enter the security code"，
     所以失败要换新码重试，不要用同一个码死磕。
"""
import json
import time

from . import config as C
from .config import REGION, OTP_WAIT, CONFIRM_RETRIES, log


def login_only(s, email):
    """在当前会话里用邮箱验证码登录。返回 dict：ok / stage / email"""
    r = {'ok': False, 'stage': '', 'email': email}
    s.email = email

    st, t = s.do('POST', '/api/auth/native/restart', {})
    log(f'  [1] restart [{st}]')
    if st not in (200, 201):
        r['stage'] = f'restart_{st}'
        return r

    sn = s.mail.snapshot(email)
    st, t = s.do('POST', '/api/auth/native/send-otp',
                 {'contact_point': email, 'region': REGION})
    log(f'  [2] send-otp [{st}]  （基线 {len(sn)} 封）')
    if st not in (200, 201):
        r['stage'] = f'send_otp_{st}'
        return r
    # 看服务端怎么判定这个邮箱
    try:
        j = json.loads(t)
        log(f'      flow={j.get("flow")}  '
            f'has_muse_account={j.get("has_muse_account")}')
    except Exception:
        pass

    code = s.mail.wait_code(email, OTP_WAIT, sn)
    if not code:
        log('      没收到，重发')
        sn = s.mail.snapshot(email)
        s.do('POST', '/api/auth/native/send-otp',
             {'contact_point': email, 'region': REGION})
        code = s.mail.wait_code(email, OTP_WAIT, sn)
    log(f'  [3] 收到码 {code}')
    if not code:
        r['stage'] = 'otp_timeout'
        return r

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
        has_token = 'frl_access_token' in (t or '')
        log(f'  [4] confirm [{st}] state={state} token={has_token}  '
            f'{(t or "")[:70]}')
        if st == 200 and (has_token or state is None):
            r['ok'] = True
            r['stage'] = 'logged_in'
            break
        if state == 'completion_required':
            # 这个号还没走完注册
            r['stage'] = 'need_completion'
            r['ctos'] = (j.get('tos') or {}).get('content_version') or ''
            return r
        # 400/429：换新码再试
        if st in (400, 429) and attempt < CONFIRM_RETRIES - 1:
            log('      瞬时失败，重发新码')
            time.sleep(3)
            sn = s.mail.snapshot(email)
            s.do('POST', '/api/auth/native/send-otp',
                 {'contact_point': email, 'region': REGION})
            c2 = s.mail.wait_code(email, OTP_WAIT, sn)
            if not c2:
                break
            code = c2
            log(f'      新码 {c2}')
            continue
        r['stage'] = f'confirm_{state or st}'
        return r

    if r['ok']:
        ck = s.cookies()
        r['has_sess'] = 'hatch_sess' in ck
        r['cookie_count'] = len(ck)
        log(f'  cookie {len(ck)} 个  '
            f'hatch_sess={"有" if r["has_sess"] else "无"}')
    return r
