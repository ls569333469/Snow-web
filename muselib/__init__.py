"""muselib —— Muse 自动注册流水线核心库。

一条线，六个环节：

    mail       邮箱：建箱、快照、收码（带域名轮换与废域冷却）
    proxy      代理：一个号一个 sid，粘性出口 IP
    session    会话：一个号一个 Chrome profile，请求走浏览器网络栈
    register   注册：restart → login-options → send-otp → confirm-otp
                      → register-completion
    verify     验证探测：判断这个号是否需要实名（决定要不要继续激活）
    activate   激活：条款 / 等候名单 / 虚拟机唤醒
    store      记账：账号记录、cookie 全量存档
    flow       流水线引擎：给目标数字，自动补位到凑够或预算耗尽

除此之外的能力（登录老号、邀请兑换、cookie 恢复）已移除，
只保留这一条注册线。
"""
from .config import (ART, PROFILES, RESULT_FILE, POOL_FILE, REGION, LOC, TZ,
                     UA, DOB, FIRST, LAST, log, region_meta)
from .session import Sess
from .register import register_only
from .register_ui import register_ui
from .activate import activate
from . import verify
from .invite import (invite_state, invite_code, invite_redeem,
                     redeem_entry, Pool)
from .store import save_result, save_cookies, load_results, board

__all__ = [
    'ART', 'PROFILES', 'RESULT_FILE', 'POOL_FILE', 'REGION', 'LOC', 'TZ',
    'UA', 'DOB', 'FIRST', 'LAST', 'log', 'region_meta',
    'Sess',
    'register_only', 'register_ui',
    'activate',
    'verify',
    'invite_state', 'invite_code', 'invite_redeem', 'redeem_entry',
    'Pool',
    'save_result', 'save_cookies', 'load_results', 'board',
]
