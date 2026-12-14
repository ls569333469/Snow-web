"""常量、路径、环境加载。"""
import os
import sys

# ── 路径 ──
PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(PROJECT, 'web')
ART = os.path.join(PROJECT, 'artifacts')
PROFILES = os.path.join(ART, 'profiles')
RESULT_FILE = os.path.join(ART, 'hk_accounts.json')
COOKIE_DIR = ART
POOL_FILE = os.path.join(PROJECT, 'invite_pool.json')

# 让 web/ 下的旧模块（邮箱、代理）能被 import
if WEB not in sys.path:
    sys.path.insert(0, WEB)

import envload  # noqa: E402
envload.load()

# ── 地区与身份 ──
REGION = 'HK'          # 默认地区，可被 Sess(region=...) 覆盖

# 地区 → 语言 / 时区（代理国家码用小写）
REGION_META = {
    'hk': ('HK', 'zh-HK', 'Asia/Hong_Kong'),
    'us': ('US', 'en-US', 'America/New_York'),
    'sg': ('SG', 'en-SG', 'Asia/Singapore'),
    'jp': ('JP', 'ja-JP', 'Asia/Tokyo'),
    'tw': ('TW', 'zh-TW', 'Asia/Taipei'),
    'uk': ('GB', 'en-GB', 'Europe/London'),
    'ca': ('CA', 'en-CA', 'America/Toronto'),
    'au': ('AU', 'en-AU', 'Australia/Sydney'),
}


def region_meta(cc):
    """返回 (国家码大写, 语言, 时区)。未知地区按美国处理。"""
    return REGION_META.get((cc or 'hk').lower(), REGION_META['us'])

LOC = 'zh-HK'
TZ = 'Asia/Hong_Kong'
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36')

DOB = '1994-06-18'
FIRST = 'Chi Hang'
LAST = 'Wong'

# ── 行为参数 ──
CONFIRM_RETRIES = 3        # confirm-otp 重试次数（400 是瞬时的）
REGISTER_RETRIES = 0       # register 403 不重试（限流，重试无用）
OTP_WAIT = 150             # 等验证码秒数
ACTIVATE_WAIT = 15000      # 等 vm/wake 毫秒
BATCH_GAP = 30             # 批量时每轮间隔秒数


def log(m=''):
    print(m, flush=True)


def ensure_dirs():
    for d in (ART, PROFILES):
        os.makedirs(d, exist_ok=True)
