"""极简 .env 读取器（不依赖 python-dotenv）。

查找顺序：脚本所在目录 → 上一级目录 → 再上一级目录 中的 .env
支持 KEY=VALUE、# 注释、单/双引号、行尾注释。
读到的值只在缺失时才写入 os.environ（真实环境变量优先）。
"""
import os
import re

_ENV_CACHE = None


def _candidates():
    here = os.path.dirname(os.path.abspath(__file__))
    ups = [here, os.path.dirname(here), os.path.dirname(os.path.dirname(here))]
    return [os.path.join(d, '.env') for d in ups]


def parse_env(path):
    out = {}
    try:
        lines = open(path, encoding='utf-8-sig', errors='ignore').read().splitlines()
    except OSError:
        return out
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith('#') or line.startswith(';'):
            continue
        if line.startswith('export '):
            line = line[7:].strip()
        if '=' not in line:
            continue
        k, v = line.split('=', 1)
        k = k.strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
            v = v[1:-1]
        else:
            # 去掉值后面紧跟的空白+注释
            v = re.sub(r'\s+#.*$', '', v).strip()
        if k:
            out[k] = v
    return out


def load():
    global _ENV_CACHE
    if _ENV_CACHE is not None:
        return _ENV_CACHE
    merged = {}
    used = None
    for p in _candidates():
        if os.path.exists(p):
            merged.update(parse_env(p))
            used = p
            break
    for k, v in merged.items():
        if k not in os.environ or os.environ[k] == '':
            os.environ[k] = v
    _ENV_CACHE = merged
    if used:
        print(f'[env] loaded {used} ({len(merged)} keys)')
    else:
        print('[env] 未找到 .env，使用命令行参数/空值')
    return merged


def get(name, default=None):
    load()
    v = os.environ.get(name)
    if v is None or v == '':
        return default
    return v


def get_int(name, default=0):
    try:
        return int(str(get(name, default)).strip())
    except Exception:
        return default


def get_bool(name, default=False):
    v = str(get(name, '')).strip().lower()
    if v in ('1', 'true', 'yes', 'on', 'y'):
        return True
    if v in ('0', 'false', 'no', 'off', 'n', ''):
        return default if v == '' else False
    return default
