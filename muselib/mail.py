"""邮箱：包装 web/mailtd_adapter，不重写。

mailtd_adapter 的 create() 返回 tuple (status, address, json_str)。
快照必须在发码之前拍，否则秒到的邮件会被当成旧邮件跳过。
"""
from .config import log

from mailtd_adapter import make_mailtd  # noqa: E402


class Mailbox:
    """一个邮箱客户端。每个并发任务应各自持有一个实例（共享会串码）。"""

    def __init__(self):
        self._m = make_mailtd()

    def create(self, retries=3):
        """建新箱，返回地址；失败返回空串。"""
        for i in range(retries):
            try:
                st, addr, _ = self._m.create()
            except Exception as e:
                log(f'    建箱异常 {type(e).__name__}')
                st, addr = -1, None
            if addr:
                return addr
            log(f'    建箱失败 [{st}]，重试 {i + 1}/{retries}')
        return ''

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
