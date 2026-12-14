"""批量引擎：多个子进程并行跑单号流程。

为什么用子进程而不是同进程并发：
  Playwright 的同步接口跨线程会报 greenlet 错误，同进程并发必须重写成异步，
  那等于把注册链路再抄一遍 —— 正是要避免的。
  子进程各自跑同一份 sync 代码，逻辑只有一份，失败天然隔离，
  而且每个进程一个独立浏览器，指纹更干净。

调度：
  · 固定 N 个 worker，从任务队列里取号，跑完一个补一个
  · 每个 worker 调 `muse.py register --count 1 --out <临时文件>`
  · 父进程读临时文件拿结构化结果，失效就解析 stdout 兜底

用法（一般通过 muse.py batch 调用）：
    python -m muselib.batch --count 10 --workers 5 --headless
"""
import argparse
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time

from .config import PROFILES, log

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENTRY = os.path.join(HERE, 'muse.py')


class Job:
    __slots__ = ('idx', 'out', 'proc', 't0', 'res')

    def __init__(self, idx, out):
        self.idx = idx
        self.out = out
        self.proc = None
        self.t0 = 0.0
        self.res = None


def _child_cmd(idx, out, headless, retries):
    cmd = [sys.executable, ENTRY, 'register', '--count', '1',
           '--out', out, '--tag-idx', str(idx)]
    if headless:
        cmd.append('--headless')
    if retries:
        cmd += ['--retries', str(retries)]
    return cmd


def _read_out(path):
    if not path or not os.path.exists(path):
        return None
    try:
        d = json.load(open(path, encoding='utf-8'))
        if isinstance(d, dict):
            return d
        if isinstance(d, list) and d:
            return d[-1]
    except Exception:
        pass
    return None


def run(count, workers=5, headless=True, retries=0, timeout=600,
        on_done=None):
    """跑 count 个号，最多 workers 个并行。返回结果列表。"""
    workers = max(1, min(workers, count))
    log('=' * 90)
    log(f'批量注册  目标 {count} 个  并发 {workers}  超时 {timeout}s/号')
    log('=' * 90)

    todo = queue.Queue()
    for i in range(1, count + 1):
        todo.put(i)

    results = []
    lock = threading.Lock()
    tmpdir = tempfile.mkdtemp(prefix='muse_batch_')
    t_all = time.time()

    def worker(wid):
        while True:
            try:
                idx = todo.get_nowait()
            except queue.Empty:
                return

            res = _run_child(idx, wid, headless, retries, timeout, tmpdir)
            # 启动期崩溃（TargetClosedError / no_result）重跑一次
            if (not res.get('ok')
                    and str(res.get('stage', '')).startswith(('err:', 'no_'))) \
                    and not res.get('retried'):
                log(f'  [{idx}] 启动期失败，重跑一次')
                r2 = _run_child(idx, wid, headless, retries, timeout,
                                tmpdir, suffix='_retry')
                r2['retried'] = True
                if r2.get('ok') or r2.get('email'):
                    res = r2

            with lock:
                results.append(res)
                if on_done:
                    try:
                        on_done(res)
                    except Exception:
                        pass
                log(f'  [{idx}] {res.get("sec")}s  '
                    f'{res.get("email") or "(无邮箱)"}  '
                    f'{res.get("ccv") or "-"}  '
                    f'{"★ 可用" if res.get("ok") else res.get("stage")}')

    def _run_child(idx, wid, headless, retries, timeout, tmpdir,
                   suffix=''):
        out = os.path.join(tmpdir, f'r{idx}{suffix}.json')
        job = Job(idx, out)
        cmd = _child_cmd(idx, out, headless, retries)
        job.t0 = time.time()
        tail = []
        try:
            job.proc = subprocess.Popen(
                cmd, cwd=HERE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True,
                encoding='utf-8', errors='replace')
            for line in job.proc.stdout:
                tail.append(line.rstrip())
                if len(tail) > 400:
                    tail = tail[-400:]
            job.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                job.proc.kill()
            except Exception:
                pass
            log(f'  [{idx}] 超时 {timeout}s，已终止')
        except Exception as e:
            log(f'  [{idx}] 启动失败 {type(e).__name__}: {str(e)[:60]}')

        res = _read_out(out)
        if res is None:
            log(f'  [{idx}] 未产出结果（末 4 行）：')
            for ln in tail[-4:]:
                log(f'      {ln[:140]}')
            res = {'idx': idx, 'ok': False, 'stage': 'no_result',
                   'email': '', 'profile': '', 'ccv': '',
                   'verify_required': False, 'verify_desc': ''}
        res['sec'] = round(time.time() - job.t0, 1)
        res['worker'] = wid
        return res

    threads = [threading.Thread(target=worker, args=(w + 1,), daemon=True)
               for w in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    total = round(time.time() - t_all, 1)
    ok = sum(1 for r in results if r.get('ok'))
    needv = sum(1 for r in results if r.get('verify_required'))

    log('')
    log('=' * 90)
    log('批量结果')
    log('=' * 90)
    log(f'  目标 {count}  完成 {len(results)}  可用 {ok}  '
        f'需实名 {needv}  总耗时 {total}s')
    if total > 0 and results:
        log(f'  实际吞吐 ≈ {round(len(results) / total * 60, 1)} 个/分钟')
    for r in sorted(results, key=lambda x: x.get('idx') or 0):
        log(f'    {r.get("idx"):>3}. '
            f'{r.get("email", "")[:23]:<24}'
            f'{r.get("ccv", ""):<14}'
            f'{"★" if r.get("ok") else r.get("stage", "")}')
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--count', type=int, required=True)
    ap.add_argument('--workers', type=int, default=5)
    ap.add_argument('--headless', action='store_true')
    ap.add_argument('--retries', type=int, default=0)
    ap.add_argument('--timeout', type=int, default=600)
    a = ap.parse_args()
    run(a.count, a.workers, a.headless, a.retries, a.timeout)


if __name__ == '__main__':
    main()
