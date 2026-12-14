"""Stage 5 · 记账：账号结果、cookie 存档、邀请码池索引。

原则：先写文件，再做别的（截图之类的动作可能卡住，别把结果一起拖没）。
"""
import json
import os

from .config import ART, RESULT_FILE, log


def load_results():
    if not os.path.exists(RESULT_FILE):
        return []
    try:
        data = json.load(open(RESULT_FILE, encoding='utf-8'))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_result(res):
    """追加一条账号结果，返回累计条数。"""
    rows = load_results()
    rows.append(res)
    try:
        with open(RESULT_FILE, 'w', encoding='utf-8') as f:
            json.dump(rows, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log(f'    写结果失败 {type(e).__name__}')
    return len(rows)


def save_cookies(sess, extra=None):
    """把会话 cookie 存成独立文件（登录凭证）。"""
    try:
        name = os.path.basename(sess.profile)
        p = os.path.join(ART, f'cookies_{name}.json')
        payload = {'email': sess.email, 'profile': name, 'ip': sess.ip,
                   'cookies': sess.cookies()}
        if extra:
            payload.update(extra)
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        return p
    except Exception:
        return ''


def load_cookies(profile_name):
    p = os.path.join(ART, f'cookies_{profile_name}.json')
    if not os.path.exists(p):
        return {}
    try:
        return json.load(open(p, encoding='utf-8')).get('cookies') or {}
    except Exception:
        return {}


def board():
    """一屏总览：所有账号状态 + 码池。"""
    rows = load_results()
    if not rows:
        log('  还没有账号记录')
        return
    log(f'  {"邮箱":<24}{"ccv":<14}{"验证要求":<18}{"profile":<26}结果')
    for r in rows:
        mark = '★' if r.get('ok') else ' '
        vd = r.get('verify_desc') or ''
        if len(vd) > 17:
            vd = vd[:16] + '…'
        log(f' {mark}{r.get("email", "")[:23]:<24}'
            f'{r.get("ccv", ""):<14}{vd:<18}'
            f'{r.get("profile", "")[:25]:<26}'
            f'{"可用" if r.get("ok") else r.get("stage", "")}')
    ok = sum(1 for r in rows if r.get('ok'))
    needv = sum(1 for r in rows if r.get('verify_required'))
    log(f'\n  合计 {len(rows)} 条：可用 {ok} 个，需实名验证 {needv} 个')
