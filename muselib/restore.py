"""用已保存的 cookie 重建会话（绕过登录接口）。

场景：profile 被删了、或登录接口挂了（2026-12-14 Muse 的 send-otp 对已有账号
      返回 500 authenticationFailed），但 cookie 存档还在。

做法：新建 profile → 注入 cookie → 打开 muse.ai → 验证会话是否有效。

cookie 域的处理：
  hatch_* / 应用相关  → .muse.ai
  datr / fr / _fbp 等 → .facebook.com（Meta 体系）
"""
import json
import os
import time

from .config import ART, PROFILES, log

# 属于 facebook 域的 cookie 名
FB_COOKIES = {
    'datr', 'fr', 'sb', 'wd', 'dpr', 'dpi', 'locale', '_fbp', '_fbc',
    'datr_', 'm_pixel_ratio', 'presence', '_js_datr', 'jo_',
    'MUID', 'MR', 'X-AB', 'bcookie', 'bscookie', 'lidc', 'li_sugr',
    '_gcl_au', '_ttp', 'sc_at', 'rbu', 'muc_ads', 'personalization_id',
    'IDE', 'UserMatchHistory', 'AnalyticsSyncHistory', 'guest_id',
    'guest_id_ads', 'guest_id_marketing', 'ig_did', 'ps_l', 'ps_n',
    '__cf_bm', 'wd', 'NID',
}

FB_DOMAINS = ('.facebook.com', '.www.facebook.com')
MUSE_DOMAIN = '.muse.ai'


def load_cookie_file(path_or_name):
    """读 cookie 存档。可传完整路径或 artifacts 下的文件名。"""
    p = path_or_name
    if not os.path.exists(p):
        p = os.path.join(ART, path_or_name)
        if not os.path.exists(p):
            p = os.path.join(ART, f'cookies_{path_or_name}.json')
    if not os.path.exists(p):
        return None, None
    try:
        d = json.load(open(p, encoding='utf-8'))
        return d, p
    except Exception as e:
        log(f'  读 cookie 失败 {type(e).__name__}: {e}')
        return None, p


def to_playwright(cookies):
    """把 {name: value} 或完整 cookie 列表转成 Playwright add_cookies 格式。"""
    if isinstance(cookies, list):
        out = []
        for c in cookies:
            if not isinstance(c, dict) or not c.get('name'):
                continue
            item = {
                'name': c['name'],
                'value': str(c.get('value') or ''),
                'domain': c.get('domain') or MUSE_DOMAIN,
                'path': c.get('path') or '/',
            }
            # 会话 cookie（expires 为空/-1）补一个远期有效期，
            # 否则 Chrome 不写盘，下次打开 profile 就丢了
            if c.get('expires') and float(c['expires']) > 0:
                item['expires'] = float(c['expires'])
            else:
                item['expires'] = time.time() + 7 * 86400
            if 'httpOnly' in c:
                item['httpOnly'] = bool(c['httpOnly'])
            if 'secure' in c:
                item['secure'] = bool(c['secure'])
            out.append(item)
        return out

    out = []
    for name, value in (cookies or {}).items():
        dom = (FB_DOMAINS[0] if name in FB_COOKIES else MUSE_DOMAIN)
        out.append({'name': name, 'value': str(value), 'domain': dom,
                    'path': '/', 'secure': True,
                    'expires': time.time() + 7 * 86400})
        # 同名 cookie 也补一份 muse 域的副本，避免域判断错误导致会话不全
        if dom != MUSE_DOMAIN and name.startswith('hatch'):
            out.append({'name': name, 'value': str(value),
                        'domain': MUSE_DOMAIN, 'path': '/', 'secure': True})
    return out


def restore(sess, cookies):
    """把 cookie 注入到已打开的上下文。返回注入条数。"""
    items = to_playwright(cookies)
    if not items:
        return 0
    try:
        sess.ctx.add_cookies(items)
        return len(items)
    except Exception as e:
        log(f'  注入失败 {type(e).__name__}: {str(e)[:100]}')
        # 逐个注入，跳过失败的
        ok = 0
        for it in items:
            try:
                sess.ctx.add_cookies([it])
                ok += 1
            except Exception:
                continue
        return ok
