"""邮箱：包装 web/mailtd_adapter，加域名轮换与废域标记。

为什么需要轮换
--------------
Meta 会对邮箱域名做信誉判定。实测：qabq.com 在 19:41 还能注册成功（200），
20:06 就被拒（403）—— 一个域名被大量使用后会在几十分钟内被拉黑。

所以不能写死一个域名，要：
  ① 从候选域名里挑一个没被标记的
  ② 用完记录结果，被拒的域名进黑名单冷却
  ③ 并发时不同账号尽量用不同域名

标记文件：artifacts/mail_domains.json
    {"qabq.com": {"dead_until": 1797..., "fails": 2, "oks": 1}, ...}
被拒的域名冷却 DEAD_COOLDOWN 秒后可以再试。
"""
import json
import os
import random
import time

from .config import log, ART

from mailtd_adapter import make_mailtd  # noqa: E402

DOMAIN_FILE = os.path.join(ART, 'mail_domains.json')
DEAD_COOLDOWN = 3600          # 被拒域名冷却一小时

# mail.td 提供的免费域名（2026-12-14 通过 API 查得）
KNOWN_DOMAINS = ['qabq.com', 'sugtbt.com', 'end.tw', 'nqmo.com',
                 'uuf.me', '6n9.net']


def _load():
    try:
        with open(DOMAIN_FILE, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def _save(d):
    try:
        os.makedirs(ART, exist_ok=True)
        with open(DOMAIN_FILE, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def candidates():
    """按可用性排序的域名列表。"""
    state = _load()
    env = os.environ.get('MAILTD_DOMAINS') or ''
    pool = ([d.strip() for d in env.split(',') if d.strip()]
            or list(KNOWN_DOMAINS))
    now = time.time()
    alive, cooling = [], []
    for d in pool:
        s = state.get(d) or {}
        if s.get('dead_until', 0) > now:
            cooling.append(d)
        else:
            alive.append((s.get('oks', 0), d))
    alive.sort(key=lambda x: -x[0])          # 成功次数多的优先
    return [d for _, d in alive], cooling


def pick(exclude=()):
    """挑一个可用域名。exclude 是本次已在用的，避免并发撞同一个。"""
    alive, cooling = candidates()
    left = [d for d in alive if d not in exclude] or alive
    if not left:
        log('    ⚠ 所有邮箱域名都在冷却，强制取一个')
        return random.choice(list(KNOWN_DOMAINS))
    return left[0]


def mark(domain, ok):
    """记录域名结果。被拒则进冷却。"""
    if not domain:
        return
    state = _load()
    s = state.setdefault(domain, {})
    if ok:
        s['oks'] = s.get('oks', 0) + 1
        s['fails'] = 0
        s['dead_until'] = 0
    else:
        s['fails'] = s.get('fails', 0) + 1
        s['dead_until'] = time.time() + DEAD_COOLDOWN
        log('    域名 %s 被拒，冷却 %d 分钟' % (domain, DEAD_COOLDOWN // 60))
    state[domain] = s
    _save(state)


class Mailbox:
    """一个邮箱客户端。每个并发任务应各自持有一个实例（共享会串码）。"""

    def __init__(self, domain=None):
        self.domain = domain or os.environ.get('MAILTD_DOMAIN') or None
        self._m = make_mailtd(domain=self.domain)
        self.used_domain = self._m.domain

    def create(self, retries=3, rotate=True):
        """建新箱，返回地址；失败返回空串。

        rotate=True 时每次按候选域名轮换，避免单个域名被快速烧掉。
        """
        tried = set()
        for i in range(retries):
            if rotate:
                dom = pick(exclude=tried)
            else:
                dom = self.domain or pick()
            tried.add(dom)
            try:
                self._m.domain = dom
                st, addr, _ = self._m.create()
            except Exception as e:
                log('    建箱异常 %s' % type(e).__name__)
                st, addr = -1, None
            if addr:
                self.used_domain = addr.split('@')[-1]
                return addr
            log('    建箱失败 [%s] 域名=%s，重试 %d/%d'
                % (st, dom, i + 1, retries))
        return ''

    def report(self, ok):
        """把这个邮箱域名的注册结果记进黑名单表。"""
        mark(self.used_domain, ok)

    def snapshot(self, addr):
        """取基线（已存在邮件的 id 集合）。必须在发码之前调用。"""
        try:
            return self._m.snapshot(addr)
        except Exception:
            return set()

    def wait_code(self, addr, timeout=150, before_ids=None):
        """等验证码。before_ids 必须是发码前的快照。"""
        try:
            code, _ = self._m.wait_code(addr, max_wait=timeout,
                                        before_ids=before_ids)
            return code or ''
        except Exception:
            return ''

    def messages(self, addr):
        """列收件（调试用）。"""
        try:
            st, msgs = self._m.list_messages(addr)
            return st, msgs
        except Exception:
            return -1, []
