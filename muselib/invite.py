"""Stage 4 · 邀请：取自己的码、兑换别人的码、维护码池。

实测规则（2026-12-14 香港线路）：
  ① 每个已激活账号天生就有自己的码，不需要先兑换别人的
  ② 一个码 max_uses=30，use_count 每次兑换 +1
  ③ 自己的码不能给自己用 → {"success":false,"reason":"invalid"}
  ④ 兑换成功 → {"success":true,"redemptionStatus":"redeemed",
                "waitlistStatus":"admitted"}
  ⑤ 兑换不会改变账号状态（本来就是 admitted 的，兑换前后完全一样）
  ⑥ 兑换有时间窗：加入后 48 小时内，在设置里兑换

接口：
  GET  /api/hatch/invite              → 200 = 活号；invite_state
  POST /api/hatch/invite              → 取/分配自己的码
  POST /api/hatch/invite-code/redeem  → 兑换
  GET  /api/hatch/feature-invites/mine→ 邀请统计（can_send_invites 等）
"""
import json
import os
import time

from .config import POOL_FILE, log

DEFAULT_MAX_USES = 30
FATAL_REASONS = ('used_up', 'invalid', 'exhausted')


# ════════════════════════════════════════════════════════════════════
#  单次操作
# ════════════════════════════════════════════════════════════════════

def invite_state(s):
    """活号判定 + 邀请状态。"""
    st, t = s.do('GET', '/api/hatch/invite')
    out = {'status': st, 'state': '', 'raw': t}
    try:
        out['state'] = json.loads(t).get('invite_state') or ''
    except Exception:
        pass
    return out


def redeem_entry(s):
    """兑换入口是否可用。

    官方规则（2026-12-14）：
      网页版路径是 Settings > General > Usage > Redeem invite code，
      前提是「这个账号有兑换入口」。
      能看到 Invite 按钮不代表能兑换 —— 两者资格是分开的。
      Confidential VM 没有邀请按钮，也没有兑换入口（只在 Secure VM 提供）。

    页面内嵌字段 inviteCodeEntryAvailable 就是这个入口的开关。
    """
    st = s.state()
    flag = st.get('inviteCodeEntryAvailable')
    vm = st.get('hasProvisionedVm')
    out = {'available': (str(flag).lower() == 'true'),
           'raw_flag': flag, 'has_vm': vm, 'state': st}
    return out


def redeem_window(s):
    """兑换时间窗是否可能已过（加入后 48 小时）。

    页面没有直接给加入时间，只能从账号记录推断；这里只做提示，不做硬拦截。
    """
    return {'note': '官方规则：加入 Muse 后 48 小时内可兑换'}


def invite_code(s):
    """取本号专属邀请码。返回 code / max_uses / use_count。"""
    st, t = s.do('POST', '/api/hatch/invite', {})
    out = {'status': st, 'code': '', 'max_uses': None, 'use_count': None,
           'raw': t}
    try:
        j = json.loads(t)
        out['code'] = j.get('code') or ''
        out['max_uses'] = j.get('max_uses')
        out['use_count'] = j.get('use_count')
    except Exception:
        pass
    return out


def invite_redeem(s, code):
    """兑换别人的码。返回 ok / reason / waitlist。"""
    st, t = s.do('POST', '/api/hatch/invite-code/redeem',
                 {'code': code, 'supportsRedemptionStatus': True})
    out = {'ok': False, 'status': st, 'reason': '', 'waitlist': '', 'raw': t}
    try:
        j = json.loads(t)
        out['ok'] = bool(j.get('success'))
        out['reason'] = (j.get('reason') or j.get('redemptionStatus')
                         or f'http{st}')
        out['waitlist'] = j.get('waitlistStatus') or ''
    except Exception:
        pass
    return out


def invite_stats(s):
    """邀请统计（发送邀请那套，与邀请码无关）。"""
    st, t = s.do('GET', '/api/hatch/feature-invites/mine')
    out = {'status': st, 'can_send': False, 'raw': t}
    try:
        out['can_send'] = bool(json.loads(t).get('can_send_invites'))
    except Exception:
        pass
    return out


# ════════════════════════════════════════════════════════════════════
#  码池
# ════════════════════════════════════════════════════════════════════

class Pool:
    """邀请码池。

    每条记录：code / max_uses / use_count / owner / status / added

    claim()  取一个还有额度的码（先预扣一次，防并发重复领）
    finish() 回写结果：成功记账，失败退还次数，死码标记
    """

    def __init__(self, path=POOL_FILE):
        self.path = path

    # ── 读写 ──
    def load(self):
        if not os.path.exists(self.path):
            return []
        try:
            data = json.load(open(self.path, encoding='utf-8'))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def save(self, rows):
        try:
            with open(self.path, 'w', encoding='utf-8') as f:
                json.dump(rows, f, ensure_ascii=False, indent=1)
        except Exception:
            pass

    # ── 操作 ──
    def add(self, code, owner='', max_uses=DEFAULT_MAX_USES):
        """收一个码进池。重复不重复计。"""
        code = (code or '').strip()
        if not code:
            return False
        rows = self.load()
        if any(r.get('code') == code for r in rows):
            return False
        rows.append({'code': code, 'max_uses': max_uses, 'use_count': 0,
                     'owner': owner, 'status': 'available',
                     'added': time.strftime('%Y-%m-%d %H:%M:%S')})
        self.save(rows)
        return True

    def claim(self):
        """取一个可用码（预扣一次额度）。"""
        rows = self.load()
        for r in rows:
            if r.get('status') != 'available':
                continue
            if int(r.get('use_count') or 0) >= int(
                    r.get('max_uses') or DEFAULT_MAX_USES):
                r['status'] = 'exhausted'
                continue
            r['use_count'] = int(r.get('use_count') or 0) + 1
            code = r['code']
            self.save(rows)
            return code
        self.save(rows)
        return ''

    def finish(self, code, ok, reason=''):
        """回写结果：失败退还次数，死码淘汰。"""
        code = (code or '').strip()
        if not code:
            return
        rows = self.load()
        for r in rows:
            if r.get('code') != code:
                continue
            ts = time.strftime('%H:%M:%S')
            if ok:
                r['last_result'] = f'{ts} ok'
            else:
                r['use_count'] = max(0, int(r.get('use_count') or 1) - 1)
                r['last_result'] = f'{ts} {reason}'
                if reason in FATAL_REASONS:
                    r['status'] = ('invalid' if reason == 'invalid'
                                   else 'exhausted')
            break
        self.save(rows)

    # ── 概览 ──
    def stats(self):
        rows = self.load()
        avail = 0
        left = 0
        for r in rows:
            if r.get('status') != 'available':
                continue
            used = int(r.get('use_count') or 0)
            cap = int(r.get('max_uses') or DEFAULT_MAX_USES)
            if used < cap:
                avail += 1
                left += cap - used
        return {'total': len(rows), 'available': avail, 'remaining': left}

    def rows(self):
        return self.load()
