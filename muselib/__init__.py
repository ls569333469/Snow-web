"""muselib —— Muse 香港通道核心库。

五阶段流水线：
    config    常量与路径
    mail      邮箱（包装 web/mailtd_adapter）
    proxy     代理（包装 web/region_batch_har）
    session   会话：一个号 = 一个 profile + 一个 IP
    register  Stage 2 注册
    activate  Stage 3 激活
    invite    Stage 4 邀请
    store     Stage 5 记账

所有动作只在这里实现一次，其它脚本一律 import 本包。
"""
from .config import (ART, PROFILES, RESULT_FILE, POOL_FILE, REGION, LOC, TZ,
                     UA, DOB, FIRST, LAST, log)
from .session import Sess
from .register import register_only
from .login import login_only
from . import restore as RS
from . import batch
from .activate import activate
from .invite import invite_state, invite_code, invite_redeem, Pool
from . import verify
from .store import save_result, save_cookies, load_results, board

__all__ = [
    'ART', 'PROFILES', 'RESULT_FILE', 'POOL_FILE', 'REGION', 'LOC', 'TZ',
    'UA', 'DOB', 'FIRST', 'LAST', 'log',
    'Sess',
    'register_only', 'login_only',
    'activate',
    'invite_state', 'invite_code', 'invite_redeem', 'Pool',
    'save_result', 'save_cookies', 'load_results', 'board', 'verify',
]
