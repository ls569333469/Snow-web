"""Stage 3 · 激活：接受条款 + 触发虚拟机唤醒。

两步都必须做，否则账号是半成品（能登录但 waitlistStatus 还是 waitlisted，
hasProvisionedVm 是 false）。

  ① 打开 /access，点「繼續」 → 触发 POST /api/hatch/accept-tos
  ② 回首页 → 页面自己发 POST /api/hatch/vm/wake

注意：注册收尾会删掉 CSRF cookie，所以不要用 /api/hatch/* 的返回码判断状态，
      一律读页面内嵌字段（ccvStatus / waitlistStatus / hasProvisionedVm）。
"""
from .config import log, ACTIVATE_WAIT


def accept_tos(s, tries=3):
    """打开 /access 并点掉披露页的「繼續」。"""
    s.page.goto('https://muse.ai/access', timeout=90000,
                wait_until='domcontentloaded')
    s.page.wait_for_timeout(8000)
    st = s.state()
    log(f'  [6] /access → {s.url_path()}  {st}')

    # 先处理「加入等候名单」：
    # Muse 对未开放地区的账号显示
    #   "Muse isn't available in your country or region yet"
    # 并给一个 Join waitlist 按钮；不点它就一直是 waitlistStatus=null。
    for _ in range(3):
        if st.get('waitlistStatus') not in (None, 'null', ''):
            break
        txt = s.click_text(r'Join waitlist|加入等候名單|加入等候名单|'
                           r'waitlist|等候名单|等候名單')
        if not txt:
            break
        log(f'      点「{txt}」（加入等候名单）')
        s.page.wait_for_timeout(8000)
        st = s.state()
        log(f'      → {st}')

    if st.get('isTosAccepted') == 'true':
        log('      TOS 已接受')
        return st

    for i in range(tries):
        txt = s.click_text(r'繼續|继续|continue|Continue|accept|agree|'
                           r'確認|确认|Confirm')
        if not txt:
            log(f'      没有可点的推进按钮: '
                f'{[b["txt"] for b in s.buttons()[:6]]}')
            break
        log(f'      点「{txt}」')
        s.page.wait_for_timeout(8000)
        st = s.state()
        log(f'      → {st}')
        if st.get('isTosAccepted') == 'true':
            break
    return st


def trigger_vm(s, wait_ms=ACTIVATE_WAIT):
    """回首页触发 vm/wake，等 admitted + VM 分配。"""
    s.page.goto('https://muse.ai/', timeout=90000,
                wait_until='domcontentloaded')
    s.page.wait_for_timeout(wait_ms)
    st = s.state()
    log(f'  [7] 落地 → {st}')

    if st.get('waitlistStatus') != 'admitted':
        log('      仍未 admitted，重载一次')
        s.page.reload(wait_until='domcontentloaded')
        s.page.wait_for_timeout(wait_ms)
        st = s.state()
        log(f'      → {st}')
    return st


def activate(s, skip_if_verify=False):
    """完整激活：accept-tos + vm/wake。返回最终页面状态。

    skip_if_verify=True 时，先探测是否要求实名验证，要求就直接返回当前状态，
    不浪费时间去点一个点不通的流程。
    """
    if skip_if_verify:
        from . import verify as V
        v = V.probe(s)
        if v['required']:
            log(f'  ⚠ {V.describe(v)}，跳过激活')
            st = s.state()
            st['verify_desc'] = V.describe(v)
            return st

    st = accept_tos(s)
    if st.get('isTosAccepted') != 'true':
        log('      ⚠ TOS 未接受，仍尝试触发 vm/wake')
    return trigger_vm(s)
