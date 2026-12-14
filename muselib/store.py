"""Stage 5 · 记账：账号结果、cookie 存档、报表。

cookie 存两份：
  cookies        {名字: 值}          —— 给人工看、给快速注入用
  cookies_full   [完整对象]          —— 含 domain / path / expires / httpOnly
                                        恢复时以它为准，避免猜域

会话 cookie（如 hatch_sess）没有 expires，Chrome 不写盘，所以注入时
统一补一个远期有效期，保证跨进程可用。
"""
import json
import os
import time

from .config import ART, RESULT_FILE, log

SESSION_TTL = 7 * 86400     # 会话 cookie 补的远期有效期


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


def _full_cookies(sess):
    """取完整 cookie 对象，会话 cookie 补远期有效期。"""
    out = []
    try:
        for c in sess.ctx.cookies():
            item = {
                'name': c.get('name'),
                'value': c.get('value'),
                'domain': c.get('domain'),
                'path': c.get('path') or '/',
                'secure': bool(c.get('secure')),
                'httpOnly': bool(c.get('httpOnly')),
            }
            exp = c.get('expires')
            # expires 为 -1 / 0 / 缺失 = 会话 cookie
            if exp and float(exp) > 0:
                item['expires'] = float(exp)
            else:
                item['expires'] = time.time() + SESSION_TTL
            out.append(item)
    except Exception:
        pass
    return out


def save_cookies(sess, extra=None):
    """把会话 cookie 存成独立文件（登录凭证）。"""
    try:
        name = os.path.basename(sess.profile)
        p = os.path.join(ART, f'cookies_{name}.json')
        payload = {
            'email': sess.email,
            'profile': name,
            'region': getattr(sess, 'region', ''),
            'ip': sess.ip,
            'state': sess.state() if sess.ctx else {},
            'cookies': sess.cookies(),
            'cookies_full': _full_cookies(sess),
            'saved_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
        }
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
        d = json.load(open(p, encoding='utf-8'))
        return d.get('cookies_full') or d.get('cookies') or {}
    except Exception:
        return {}


def archive_names():
    """所有 cookie 存档对应的 profile 名（用于批量盘点）。"""
    out = []
    if not os.path.isdir(ART):
        return out
    for f in os.listdir(ART):
        if f.startswith('cookies_') and f.endswith('.json'):
            out.append(f[len('cookies_'):-len('.json')])
    return sorted(out)


def board(show=40):
    """一屏总览：所有账号状态 + 汇总。"""
    rows = load_results()
    if not rows:
        log('  还没有账号记录')
        return

    log(f'  {"地区":<4}{"邮箱":<24}{"ccv":<14}{"验证要求":<16}{"profile":<30}结果')
    for r in rows[-show:]:
        mark = '★' if r.get('ok') else ' '
        vd = r.get('verify_desc') or ''
        if len(vd) > 17:
            vd = vd[:16] + '…'
        log(f' {mark}{str(r.get("region") or "?"):<4}'
            f'{r.get("email", "")[:23]:<24}'
            f'{r.get("ccv", ""):<14}{vd:<16}'
            f'{r.get("profile", "")[:29]:<30}'
            f'{"可用" if r.get("ok") else r.get("stage", "")}')

    ok = sum(1 for r in rows if r.get('ok'))
    needv = sum(1 for r in rows if r.get('verify_required'))
    sess = sum(1 for r in rows if r.get('has_sess'))
    arch = archive_names()
    log('')
    log(f'  合计 {len(rows)} 条：可用 {ok} 个，需实名 {needv} 个，'
        f'有会话 {sess} 个，cookie 存档 {len(arch)} 份')
    if arch:
        log(f'  cookie 存档: {", ".join(arch[-6:])}'
            f'{" …" if len(arch) > 6 else ""}')
