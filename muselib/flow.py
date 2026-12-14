"""流水线引擎：给一个目标数字，自动跑到凑够或预算耗尽。

设计原则
--------
1. 只描述目标，不描述步骤
     目标：可用账号 100 个
     引擎自己决定：跑几轮、几路并发、谁失败了怎么补、被拦怎么处理

2. 自动补位
     只有三条件全部达成的才算数；被实名拦下、建号被拒的都不算，
     引擎继续开到凑够或预算耗尽（预算默认目标数 × 3）

3. 状态可中断可恢复
     暂停 / 继续 / 停止立即生效；状态可落盘

4. 结构化事件
     「第 7 个可用」「第 12 个被实名拦下，已补位」
     不是一堆带时间戳的原始日志

并发模型
--------
Playwright 同步接口绑定线程，跨线程会报 greenlet error。同进程并发要把整条
链路改写成异步，等于把注册逻辑抄一遍。所以改多子进程：每个 worker 跑同一份
`muse.py register --count 1`，逻辑只有一份，失败天然隔离，指纹各自独立。
子进程错开 2.5 秒启动，避免多个 Chrome 同时拉起抢资源崩溃。
"""
import json
import os
import subprocess
import sys
import threading
import time
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENTRY = os.path.join(ROOT, 'muse.py')
ART = os.path.join(ROOT, 'artifacts')
STATE_FILE = os.path.join(ART, 'flow_state.json')
PY = sys.executable

BUDGET_FACTOR = 3          # 预算 = 目标数 × 这个系数
ROUND_TIMEOUT = 900        # 单轮最长等待秒数
SPAWN_STAGGER = 2.5        # 子进程错开启动秒数


def _now():
    return time.time()


def _ts():
    return time.strftime('%H:%M:%S')


class Event:
    __slots__ = ('seq', 'ts', 'kind', 'text', 'data')

    def __init__(self, seq, kind, text, data=None):
        self.seq = seq
        self.ts = _ts()
        self.kind = kind          # info / ok / warn / bad / stage
        self.text = text
        self.data = data or {}

    def as_dict(self):
        return {'seq': self.seq, 'ts': self.ts, 'kind': self.kind,
                'text': self.text, 'data': self.data}


class FlowEngine:
    """单实例流程引擎。全局只有一个在跑。"""

    def __init__(self):
        self.lock = threading.RLock()
        self.reset()

    def reset(self):
        self.target = 0
        self.budget = 0
        self.workers = 1
        self.options = {}
        self.status = 'idle'      # idle running paused done stopped failed
        self.started = 0.0
        self.finished = 0.0
        self.attempts = 0
        self.usable = 0
        self.registered = 0
        self.verify_blocked = 0
        self.failed = 0
        self.events = []
        self.seq = 0
        self.products = []
        self._stop = threading.Event()
        self._pause = threading.Event()
        self._thread = None
        self._running = {}

    # ── 事件 ──
    def emit(self, kind, text, **data):
        with self.lock:
            self.seq += 1
            ev = Event(self.seq, kind, text, data)
            self.events.append(ev)
            if len(self.events) > 2000:
                del self.events[:800]
            return ev

    def snapshot(self, since=0):
        with self.lock:
            elapsed = ((self.finished or _now()) - self.started) \
                if self.started else 0
            speed = (self.usable / elapsed * 3600) if elapsed > 0 else 0
            remain = max(0, self.target - self.usable)
            eta = (remain / (self.usable / elapsed)) if \
                (elapsed > 0 and self.usable > 0) else 0
            return {
                'target': self.target,
                'budget': self.budget,
                'workers': self.workers,
                'region': self.options.get('region', 'hk'),
                'status': self.status,
                'started': self.started,
                'finished': self.finished,
                'elapsed': round(elapsed, 1),
                'stats': {
                    'attempts': self.attempts,
                    'registered': self.registered,
                    'usable': self.usable,
                    'verify_blocked': self.verify_blocked,
                    'failed': self.failed,
                },
                'progress': round(min(100, self.usable / self.target * 100),
                                  1) if self.target else 0,
                'speed_per_hour': round(speed, 1),
                'eta_sec': round(eta, 0),
                'events': [e.as_dict() for e in self.events if e.seq > since],
                'event_seq': self.seq,
                'products': self.products[-200:],
            }

    def save(self):
        try:
            os.makedirs(ART, exist_ok=True)
            d = self.snapshot(0)
            d['events'] = d['events'][-200:]
            with open(STATE_FILE, 'w', encoding='utf-8') as f:
                json.dump(d, f, ensure_ascii=False, indent=1)
        except Exception:
            pass

    # ── 控制 ──
    def start(self, target, workers=5, options=None):
        with self.lock:
            if self.status == 'running':
                raise RuntimeError('已有流程在跑，先停掉')
            self.reset()
            self.target = int(target)
            self.workers = max(1, min(int(workers), 16))
            self.options = options or {}
            self.budget = int(self.options.get('budget')
                              or self.target * BUDGET_FACTOR)
            self.status = 'running'
            self.started = _now()
            self._stop.clear()
            self._pause.clear()

        region = self.options.get('region', 'hk')
        self.emit('stage', '流程启动：目标 %d 个可用号，并发 %d，'
                  '地区 %s，预算 %d 次'
                  % (self.target, self.workers, region, self.budget))
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def pause(self):
        with self.lock:
            if self.status != 'running':
                return False
            self.status = 'paused'
            self._pause.set()
        self.emit('warn', '已暂停（跑完当前这轮就停）')
        return True

    def resume(self):
        with self.lock:
            if self.status != 'paused':
                return False
            self.status = 'running'
            self._pause.clear()
        self.emit('info', '已继续')
        return True

    def stop(self):
        with self.lock:
            if self.status not in ('running', 'paused'):
                return False
            self.status = 'stopped'
            self._stop.set()
            self._pause.clear()
            for p in list(self._running.values())[:]:
                try:
                    p.kill()
                except Exception:
                    pass
        self.emit('warn', '已停止')
        return True

    # ── 执行 ──
    def _run(self):
        try:
            self._loop()
        except Exception as e:
            self.emit('bad', '流程异常 %s: %s' % (type(e).__name__, e))
            self._finish('failed')
            return
        if self.status != 'stopped':
            self._finish('done')

    def _finish(self, status):
        with self.lock:
            self.status = status
            self.finished = _now()
        if status == 'done':
            self.emit('ok', '流程结束：可用 %d / 目标 %d，耗时 %.1f 秒'
                      % (self.usable, self.target,
                         self.finished - self.started))
        self.save()

    def _gate(self):
        """暂停/停止闸门。返回 False 表示应当退出。"""
        if self._stop.is_set():
            return False
        while self._pause.is_set():
            if self._stop.is_set():
                return False
            time.sleep(0.4)
        return True

    def _need_more(self):
        with self.lock:
            if self.usable >= self.target:
                return False
            if self.attempts >= self.budget:
                self.emit('warn', '预算耗尽（%d 次尝试），停止补位'
                          % self.attempts)
                return False
            return True

    def _spawn(self, stagger=0.0):
        """起一个子进程跑单号，返回 (进程, 结果文件)。"""
        if stagger:
            time.sleep(stagger)
        out = os.path.join(ART, 'flow_runs',
                           'r%s.json' % uuid.uuid4().hex[:10])
        os.makedirs(os.path.dirname(out), exist_ok=True)
        cmd = [PY, '-u', ENTRY, 'register', '--count', '1',
               '--headless', '--region', self.options.get('region', 'hk'),
               '--out', out]
        p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        with self.lock:
            self._running[out] = p
        return p, out

    def _read(self, path):
        try:
            with open(path, encoding='utf-8') as f:
                d = json.load(f)
            if isinstance(d, list):
                return d[-1] if d else None
            return d if isinstance(d, dict) else None
        except Exception:
            return None

    def _loop(self):
        region = self.options.get('region', 'hk')
        self.emit('stage', '开始补位：每轮最多 %d 路并发，地区 %s'
                  % (self.workers, region))
        rnd = 0

        while self._need_more() and self._gate():
            rnd += 1
            slots = min(self.workers,
                        self.budget - self.attempts,
                        max(1, self.target - self.usable))
            if slots <= 0:
                break
            with self.lock:
                self.attempts += slots

            self.emit('info', '第 %d 轮：启动 %d 路' % (rnd, slots))
            batch = [self._spawn(stagger=SPAWN_STAGGER if i else 0)
                     for i in range(slots)]

            deadline = _now() + ROUND_TIMEOUT
            pending = list(batch)
            while pending and self._gate():
                alive = []
                for p, out in pending:
                    if p.poll() is not None:
                        self._harvest(self._read(out), out)
                    else:
                        alive.append((p, out))
                pending = alive
                if not pending:
                    break
                if _now() > deadline:
                    for p, _ in pending:
                        try:
                            p.kill()
                        except Exception:
                            pass
                    self.emit('warn', '本轮超时，已终止剩余子进程')
                    for _, out in pending:
                        self._harvest(self._read(out), out)
                    break
                time.sleep(0.6)
            self.save()

        if self.usable >= self.target:
            self.emit('ok', '已凑够 %d 个可用账号' % self.usable)

    def _harvest(self, res, out):
        """收割一个子进程的结果。"""
        with self.lock:
            self._running.pop(out, None)

        if not res:
            with self.lock:
                self.failed += 1
            self.emit('bad', '一路没有产出结果')
            return

        email = res.get('email') or '(无邮箱)'
        dom = res.get('mail_domain') or ''

        with self.lock:
            self.registered += 1
            if res.get('ok'):
                self.usable += 1
                n = self.usable
            else:
                n = 0
                if res.get('verify_required'):
                    self.verify_blocked += 1
                else:
                    self.failed += 1

        if res.get('ok'):
            self.emit('ok', '第 %d 个可用：%s（%s，%s）'
                      % (n, email, dom or '?', res.get('ip') or '?'),
                      email=email, profile=res.get('profile'),
                      ip=res.get('ip'), slot=n, domain=dom)
            with self.lock:
                self.products.append({'email': email,
                                      'profile': res.get('profile'),
                                      'ip': res.get('ip'),
                                      'domain': dom,
                                      'ts': res.get('ts')})
        elif res.get('verify_required'):
            self.emit('warn', '%s 被要求实名，跳过并补位（%s）'
                      % (email, res.get('verify_desc') or '—'), email=email)
        else:
            self.emit('bad', '%s 失败：%s（域名 %s）'
                      % (email, res.get('stage') or '未知', dom or '?'),
                      email=email)


ENGINE = FlowEngine()
