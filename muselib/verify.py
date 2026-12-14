"""账号验证状态探测（ccv / age-verification）。

2026-12-14 起 Muse 对新账号强制实名验证，返回形如：
    {"state":"REQUIRED",
     "methods":["SELFIE","ID"],
     "id_document_types":["DRIVER_LICENSE","PASSPORT"],
     "selfie_head_movements":["RIGHT","UP","LEFT","UP","RIGHT"]}

早上注册的旧账号仍是：
    {"state":"NOT_REQUIRED","methods":[],"id_document_types":null}

所以注册后应立刻探测，判定为 REQUIRED 就不要再去跑激活流程（白耗 40 秒）。
"""
from . import config as C
from .config import log


def ccv_status(s):
    """GET /api/hatch/ccv-status → {'status': http, 'ccv': 'not_required'|...}"""
    code, j = s.json_do('GET', '/api/hatch/ccv-status')
    return {'status': code, 'ccv': (j or {}).get('ccv_status') or '',
            'raw': j}


def age_verification(s):
    """GET /api/hatch/age-verification/status → 完整验证要求。"""
    code, j = s.json_do('GET', '/api/hatch/age-verification/status')
    j = j or {}
    return {'status': code,
            'state': j.get('state') or '',
            'methods': j.get('methods') or [],
            'id_types': j.get('id_document_types') or [],
            'selfie_moves': j.get('selfie_head_movements') or [],
            'raw': j}


def probe(s):
    """一次拿到两方面信息，返回汇总 dict。

    required=True 表示这个号必须实名验证才能用，激活流程无意义。
    """
    c = ccv_status(s)
    a = age_verification(s)

    # CSRF 被删导致 403 时，用页面状态兜底
    if c['status'] == 403 and not c['ccv']:
        st = s.state()
        c['ccv'] = st.get('ccvStatus') or 'unknown(403)'
    if a['status'] == 403 and not a['state']:
        st = s.state()
        a['state'] = st.get('ccvStatus') or 'unknown(403)'

    required = (c['ccv'] == 'ccv_required'
                or a['state'] in ('REQUIRED', 'PENDING'))
    out = {'ccv': c['ccv'], 'state': a['state'],
           'methods': a['methods'], 'id_types': a['id_types'],
           'required': required,
           'ccv_http': c['status'], 'age_http': a['status']}
    return out


def describe(v):
    """把探测结果翻成一行中文。"""
    if v.get('required'):
        ms = '/'.join(v.get('methods') or []) or '未知方式'
        ids = '/'.join(v.get('id_types') or []) or '任意证件'
        return f'需实名验证（{ms}，证件 {ids}）'
    if v.get('ccv') == 'not_required':
        return '无需验证'
    return f'状态不明（ccv={v.get("ccv")} state={v.get("state")}）'
