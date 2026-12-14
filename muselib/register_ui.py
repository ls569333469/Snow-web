"""界面驱动注册：点真实网页元素，不用 fetch 调接口。

为什么留这条路
--------------
接口驱动更快、更抗文案变化，但会跳过前端自己的请求序列（埋点、checkpoint
探测等）。如果服务端依据这些信号判定账号资格，纯接口调用就会拿到不同结果。

所以用真实浏览器点完整流程，作为接口驱动的对照与兜底。

标签要同时覆盖英文与繁体中文 —— Muse 按出口 IP 决定界面语言，
不是按浏览器 locale。
"""
import json
import time

from .config import DOB, FIRST, LAST, OTP_WAIT, log


def _try_click(page, labels, exact=True, timeout=3000):
    """按标签依次尝试点击，返回点到的标签。"""
    for label in labels:
        try:
            el = page.get_by_role('button', name=label, exact=exact)
            if el.count() and el.first.is_visible():
                el.first.click(timeout=timeout)
                return label
        except Exception:
            continue
    return ''


def _try_fill(page, labels, value, timeout=3000):
    """按标签依次尝试填充输入框，返回用到的标签。"""
    for label in labels:
        try:
            el = page.get_by_role('textbox', name=label, exact=True)
            if el.count() and el.first.is_visible():
                el.first.fill(value, timeout=timeout)
                return label
        except Exception:
            continue
    return ''


# 邮箱输入框
L_EMAIL = ['Mobile number or email', '手機號碼或電郵地址', '手机号码或邮箱',
           'Email', '電郵地址', '邮箱']
# 继续按钮
L_CONTINUE = ['Continue', '繼續', '继续', 'Next', '下一步']
# 验证码输入框
L_CODE = ['6-digit security code', '6 位數安全碼', '6 位数安全码',
          'Security code', '安全碼', '安全码']
# 姓 / 名
L_FIRST = ['First name', '名字', '名']
L_LAST = ['Last name', '姓氏', '姓']
# 提交建号
L_SUBMIT = ['Confirm', '確認', '确认', 'Create account', '建立帳戶', '创建账户']
# 加入候补
L_WAITLIST = ['Join waitlist', 'Join the waitlist', '加入等候名單',
              '加入等候名单']
# 条款
L_TOS = ['Continue', '繼續', '继续', 'Accept', 'Agree', 'I agree', '同意',
         '接受', '確認', '确认']


def register_ui(s):
    """用真实界面走完整注册。返回结果 dict（与 register_only 同结构）。

    调用前 s.open() 已打开首页。
    """
    r = {'ok': False, 'stage': '', 'email': '', 'ip': s.ip,
         'profile': '', 'tos': '', 'has_sess': False, 'cookie_count': 0,
         'verify_required': False, 'verify_desc': '', 'verify_methods': [],
         'verify_state': '', 'ccv': '', 'mail_domain': '',
         'mode': 'ui', 'ts': time.strftime('%Y%m%d_%H%M%S')}

    page = s.page

    # ① 领邮箱并拍基线（必须在发码前）
    addr = s.mail.create()
    if not addr:
        r['stage'] = 'no_email'
        return r
    s.email = addr
    r['email'] = addr
    r['mail_domain'] = addr.split('@')[-1]
    log(f'  邮箱 = {addr}')
    snap = s.mail.snapshot(addr)

    # ② 打开登录入口
    for label in ('Log in or create an account', '登入或建立帳戶',
                  '登入或建立账户', 'Log in', '登入'):
        try:
            el = page.get_by_text(label, exact=False)
            if el.count() and el.first.is_visible():
                el.first.click()
                log(f'  点入口「{label}」')
                break
        except Exception:
            continue
    page.wait_for_timeout(3500)

    # ③ 填邮箱
    got = _try_fill(page, L_EMAIL, addr)
    if not got:
        # 兜底：第一个可见 input
        try:
            first = None
            for e in page.query_selector_all('input'):
                if e.is_visible():
                    first = e
                    break
            if first:
                first.click()
                first.fill(addr)
                got = '(第一个输入框)'
        except Exception:
            pass
    if not got:
        r['stage'] = 'no_email_field'
        log('  ✗ 找不到邮箱输入框')
        return r
    log(f'  填邮箱 → 「{got}」')

    # ④ 点继续（发码）
    t = _try_click(page, L_CONTINUE)
    log(f'  点继续 → 「{t or "回车"}」')
    if not t:
        try:
            page.keyboard.press('Enter')
        except Exception:
            pass
    page.wait_for_timeout(4000)

    # ⑤ 等验证码
    code = s.mail.wait_code(addr, OTP_WAIT, snap)
    log(f'  验证码 = {code}')
    if not code:
        r['stage'] = 'otp_timeout'
        return r

    # ⑥ 填验证码
    got = _try_fill(page, L_CODE, code)
    if not got:
        try:
            for e in page.query_selector_all('input'):
                if e.is_visible() and (e.get_attribute('inputmode') ==
                                       'numeric' or
                                       e.get_attribute('type') == 'tel'):
                    e.click()
                    e.fill(code)
                    got = '(数字输入框)'
                    break
        except Exception:
            pass
    log(f'  填验证码 → 「{got or "失败"}」')
    if not got:
        r['stage'] = 'no_code_field'
        return r
    page.wait_for_timeout(1200)
    _try_click(page, L_CONTINUE)
    page.wait_for_timeout(6500)
    log(f'  验证后 URL = {s.url_path()}')

    # ⑦ 填姓名
    got_f = _try_fill(page, L_FIRST, FIRST)
    got_l = _try_fill(page, L_LAST, LAST)
    if not got_f and not got_l:
        # 兜底：前两个可见文本框依次填
        try:
            vis = [e for e in page.query_selector_all('input')
                   if e.is_visible()]
            if len(vis) >= 2:
                vis[0].click()
                vis[0].fill(FIRST)
                vis[1].click()
                vis[1].fill(LAST)
                got_f, got_l = '(第1个)', '(第2个)'
        except Exception:
            pass
    log(f'  填姓名 → 名「{got_f or "-"}」姓「{got_l or "-"}」')

    # ⑧ 选生日
    # 三个 select 顺序不固定（实测有 月/日/年、日/月/年 两种），
    # 且选完一个页面会重渲染导致句柄失效。
    # 做法：每次重新查可见 select → 读它的 option(value/text) →
    #       Python 侧判断是年/月/日 → 用 Playwright 按 value 或 index 选。
    y, m, d = DOB.split('-')
    want = {'year': y, 'month': str(int(m)), 'day': str(int(d))}
    picked = []

    READ_OPTS = ("el => Array.from(el.options).map("
                 "o => [String(o.value), String(o.textContent).trim()])")

    def _field_of(opts):
        """按选项的数值范围判断这个下拉是年 / 月 / 日。"""
        nums = []
        for v, t in opts:
            digits = ''.join(ch for ch in (v or '') if ch.isdigit())
            if not digits:
                digits = ''.join(ch for ch in (t or '') if ch.isdigit())
            if digits:
                try:
                    nums.append(int(digits))
                except Exception:
                    pass
        if not nums:
            return None, None
        lo, hi = min(nums), max(nums)
        # 年份下拉实测是 2026 down to 1877（150 项），
        # 所以用「最大值 >= 1900」判断年，不能用最小值。
        if hi >= 1900:
            return 'year', nums
        if hi <= 12 and lo >= 1 and len(nums) <= 13:
            return 'month', nums
        if hi <= 31 and lo >= 1:
            return 'day', nums
        return None, nums

    # 顺序很重要：年列表可能依赖月/日先选好（联动下拉），
    # 所以按 月 → 日 → 年 的顺序选。
    # 诊断：把三个下拉的真实内容打出来
    try:
        for i, el in enumerate([e for e in page.query_selector_all('select')
                                if e.is_visible()]):
            info = el.evaluate(
                "el => ({n: el.options.length, v: el.value, "
                "t: el.getAttribute('aria-label') || '', "
                "head: Array.from(el.options).slice(0,3).map("
                "o => o.value + '|' + o.textContent.trim()), "
                "tail: Array.from(el.options).slice(-3).map("
                "o => o.value + '|' + o.textContent.trim())})")
            log('    下拉[%d] 项数=%s 当前值=%s label=%s 头=%s 尾=%s'
                % (i, info.get('n'), info.get('v'), info.get('t'),
                   info.get('head'), info.get('tail')))
    except Exception as e:
        log('    下拉诊断失败 %s' % type(e).__name__)

    for field in ('month', 'day', 'year'):
        val = want[field]
        done = False
        for _ in range(4):
            try:
                sels = [e for e in page.query_selector_all('select')
                        if e.is_visible()]
            except Exception:
                sels = []
            target, opts, idx = None, [], -1
            for el in sels:
                try:
                    opts = el.evaluate(READ_OPTS)
                except Exception:
                    continue
                f, nums = _field_of(opts)
                if f == field:
                    target = el
                    # 找出匹配项的序号与 value
                    for i, (v, t) in enumerate(opts):
                        cand = ''.join(ch for ch in (v or '')
                                       if ch.isdigit()) or \
                               ''.join(ch for ch in (t or '')
                                       if ch.isdigit())
                        if cand and int(cand) == int(val):
                            idx = i
                            break
                    break
            if target is None:
                page.wait_for_timeout(400)
                continue
            if idx < 0:
                log('    %s 里找不到 %s（共 %d 项）'
                    % (field, val, len(opts)))
                break
            for how in ('index', 'value'):
                try:
                    if how == 'index':
                        target.select_option(index=idx)
                    else:
                        target.select_option(value=opts[idx][0])
                    picked.append(f'{field}={val}')
                    done = True
                    break
                except Exception as e:
                    last_err = type(e).__name__
            if done:
                break
            page.wait_for_timeout(400)
        if not done:
            picked.append(f'!{field}')

    try:
        actual = [e.evaluate('el => el.value') for e in
                  page.query_selector_all('select') if e.is_visible()]
        log(f'  生日回读 = {actual[:3]}')
    except Exception:
        pass
    log(f'  选生日 → {picked}')

    page.wait_for_timeout(900)

    # ⑨ 提交建号
    t = _try_click(page, L_SUBMIT)
    log(f'  点提交 → 「{t or "回车"}」')
    if not t:
        try:
            page.keyboard.press('Enter')
        except Exception:
            pass
    page.wait_for_timeout(10000)
    log(f'  提交后 URL = {s.url_path()}')

    # ⑩ 记账
    ck = s.cookies()
    r['has_sess'] = 'hatch_sess' in ck
    r['cookie_count'] = len(ck)
    st = s.state()
    log(f'  页面状态 = {st}')

    if r['has_sess'] and st.get('ccvStatus'):
        r['ok'] = True
        r['stage'] = 'registered'
    else:
        r['stage'] = 'ui_unknown'
    return r
