"""变体对照实验：验证 403 是否由我加的两个「变体」导致。

三组，各自独立 Sess（独立 IP），都走 Shifter 香港：
  A 现状        带 X-Hatch-Waterfall-Id + 调 login-options
  B 去 waterfall 不带 X-Hatch-Waterfall-Id
  C 去 login-options  不调 login-options

判定：看 register-completion 的状态码。
"""
import os
import sys
import time

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import muselib as M
from muselib.session import Sess
from playwright.sync_api import sync_playwright

ORIG_DO = Sess.do


def make_do(drop_waterfall=False, skip_login_options=False):
    def do(self, method, path, body=None, entry='login_home'):
        if skip_login_options and path.endswith('/login-options'):
            return 200, '{"registration_state":"passkey_discoverable"}'
        if drop_waterfall:
            h = {'X-Hatch-Caa-Reg-Entry-Point': entry}
            csrf = self.csrf()
            if csrf:
                h['X-Hatch-CSRF-Token'] = csrf
            from muselib import session as S
            try:
                r = self.page.evaluate(S.JS, [path, method, body, h])
            except Exception as e:
                return -1, 'EVAL:%s' % type(e).__name__
            return r.get('status'), r.get('text') or ''
        return ORIG_DO(self, method, path, body, entry)
    return do


def run(label, **flags):
    Sess.do = make_do(**flags)
    pw = sync_playwright().start()
    s = Sess(pw, tag='var_%s' % label, headless=True, region='hk')
    try:
        s.open()
        print('=' * 80)
        print('  %s   出口 %s' % (label, s.ip))
        print('=' * 80)
        r = M.register_only(s)
        print('  结果 ok=%s stage=%s' % (r['ok'], r['stage']))
        return r.get('stage'), s.ip
    except Exception as e:
        print('  异常 %s: %s' % (type(e).__name__, str(e)[:80]))
        return 'EXC', s.ip
    finally:
        try:
            s.close()
        except Exception:
            pass
        pw.stop()
        Sess.do = ORIG_DO
        time.sleep(2)


out = []
out.append(('A 现状（有 waterfall + login-options）',
            *run('A', drop_waterfall=False, skip_login_options=False)))
out.append(('B 去掉 waterfall',
            *run('B', drop_waterfall=True, skip_login_options=False)))
out.append(('C 去掉 login-options',
            *run('C', drop_waterfall=False, skip_login_options=True)))

print('')
print('=' * 80)
print('  汇总')
print('=' * 80)
for label, stage, ip in out:
    print('  %-34s %-16s %s' % (label, stage, ip))
