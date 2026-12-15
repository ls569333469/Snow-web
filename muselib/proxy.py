"""代理：包装 web/region_batch_har。

Shifter 住宅代理的语义：
    带 sid + ttl  → 粘性 IP（同一 sid 全程不变）
    不带 sid      → 每次连接换 IP

一个账号必须一个 sid，才能保证全程一个出口 IP。
"""
from .config import log

from region_batch_har import (  # noqa: E402
    proxy_for, new_sid, pw_proxy, ip_via,
)

def ip_check(proxy_url=None, timeout=25):
    """查出口 IP。proxy_url 为 None 时走系统网络查真实出口。

    注意：本机若有 TUN 网卡（如 VPN 的 Meta Tunnel），
    proxy_url=None 查到的也是 VPN 出口，不是家宽 IP。
    """
    import requests
    import urllib3
    urllib3.disable_warnings()
    px = ({'http': proxy_url, 'https': proxy_url}
          if proxy_url else None)
    sources = [
        ('https://api.ipify.org?format=json', 'ip'),
        ('https://api64.ipify.org?format=json', 'ip'),
        ('https://ipinfo.io/json', 'ip'),
    ]
    for url, key in sources:
        try:
            r = requests.get(url, proxies=px, timeout=timeout, verify=False)
            if r.status_code != 200:
                continue
            ip = (r.json() or {}).get(key) or ''
            if ip:
                return str(ip)
        except Exception:
            continue
    return '?'


__all__ = ['proxy_for', 'new_sid', 'pw_proxy', 'ip_via', 'ip_check',
           'new_proxy']


def new_proxy(region='hk', ttl=2400):
    """要一个新代理（新 sid = 新出口 IP），返回 (proxy_url, sid, ip)。

    注意：新 sid 的**第一次**读取会拿到一个过渡 IP，等在第二次读取时就
    已经切到真正的粘性 IP 了。实测：
        创建瞬间 ip_check → 116.66.214.179
        之后所有读取      → 123.202.50.35（稳定）
    若把过渡值当成「发码时的 IP」记下来，后面每次比对都会误报「IP 变了」，
    进而让人误判成代理失效。所以这里读两次，取稳定的那个。
    """
    import time as _t

    sid = new_sid()
    proxy = proxy_for(region, sid=sid, ttl=ttl)
    first = ip_check(proxy)
    _t.sleep(1.5)
    second = ip_check(proxy)
    if second and second != '?' and second != first:
        log('    代理首次读取为过渡值 %s，稳定值 %s' % (first, second))
        return proxy, sid, second
    return proxy, sid, second or first
