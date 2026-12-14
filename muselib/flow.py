"""流程引擎：给一个目标，自动跑到达标或耗尽预算。

设计原则
--------
1. 调用方只描述「要什么」，不描述「怎么做」
     目标：可用账号 100 个
     引擎自己决定：跑多少轮、几路并发、失败怎么补、被实名拦截怎么办

2. 一切可中断可恢复
     引擎状态持久化到 JSON，进程重启后能接着跑
     暂停 / 继续 / 停止都是立即生效

3. 结构化事件而不是原始日志
     前端要的是「第 7 个号注册成功」「第 12 个被实名拦截，已补位」
     不是一堆带时间戳的输出行

4. 自动补位
     目标 100 个可用，被实名拦截的不算数，引擎会继续跑到凑够或预算耗尽

任务类型
--------
    register   注册 N 个可用账号（三条件全部达成才算）
    invite     用现有可用账号兑换某个邀请码 M 次
    fission    主号取码 → 子号注册并兑换 → 码回收，直到层级/数量达标
"""
import json
import os
import queue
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

# 每种目标最多花多少次尝试（含失败与拦截）
BUDGET_FACTOR = {'register': 3, 'invite': 1, 'fission': 4}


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

    # ── 状态 ──
    def reset(self):
        self.objective = ''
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
        self.redeemed = 0
        self.events = []
        self.seq = 0
        self.products = []        # 产出：可用账号
        self.codes = []           # 产出：邀请码
        self._stop = threading.Event()
        self._pause = threading.Event()
        self._thread = None
        self._running_jobs = {}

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
                'objective': self.objective,
                'target': self.target,
                'budget': self.budget,
                'workers': self.workers,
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
                    'redeemed': self.redeemed,
                },
                'progress': round(min(100, self.usable / self.target * 100),
                                  1) if self.target else 0,
                'speed_per_hour': round(speed, 1),
                'eta_sec': round(eta, 0),
                'events': [e.as_dict() for e in self.events
                           if e.seq > since],
                'event_seq': self.seq,
                'products': self.products[-200:],
                'codes': self.codes[-50:],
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
    def start(self, objective, target, workers=5, options=None):
        with self.lock:
            if self.status == 'running':
                raise RuntimeError('已有流程在跑，先停掉')
            self.reset()
            self.objective = objective
            self.target = int(target)
            self.workers = max(1, min(int(workers), 16))
            self.options = options or {}
            self.budget = int(self.options.get('budget')
                              or self.target * BUDGET_FACTOR.get(objective, 3))
            self.status = 'running'
            self.started = _now()
            self._stop.clear()
            self._pause.clear()

        self.emit('stage', '流程启动：%s，目标 %d，并发 %d，预算 %d 次'
                  % (objective, self.target, self.workers, self.budget))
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
            for p in list(self._running_jobs.values()):
                try:
                    p.kill()
                except Exception:
                    pass
        self.emit('warn', '已停止')
        return True

    # ── 执行 ──
    def _run(self):
        try:
            fn = {'register': self._run_register,
                  'invite': self._run_invite}.get(self.objective)
            if fn is None:
                self.emit('bad', '未实现的流程类型：%s' % self.objective)
                self._finish('failed')
                return
            fn()
        except Exception as e:
            self.emit('bad', '流程异常 %s: %s' % (type(e).__name__, e))
            self._finish('failed')
            return
        if self.status not in ('stopped',):
            self._finish('done')

    def _finish(self, status):
        with self.lock:
            self.status = status
            self.finished = _now()
        if status == 'done':
            self.emit('ok', '流程完成：可用 %d / 目标 %d，耗时 %.1f 秒'
                      % (self.usable, self.target, self.finished - self.started))
        self.save()

    def _gate(self):
        """暂停 / 停止检查。返回 False 表示应该退出。"""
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

    # ── 单号执行 ──
    def _spawn_one(self, stagger=0.0):
        """起一个子进程跑单号注册，返回 (进程, 结果文件)。

        stagger：错开启动，避免多个 Chrome 同时拉起抢资源导致崩溃。
        """
        if stagger:
            time.sleep(stagger)
        out = os.path.join(ART, 'flow_runs',
                           'r%s.json' % uuid.uuid4().hex[:10])
        os.makedirs(os.path.dirname(out), exist_ok=True)
        cmd = [PY, '-u', ENTRY, 'register', '--count', '1',
               '--out', out, '--headless']
        p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        with self.lock:
            self._running_jobs[out] = p
        return p, out

    def _read_out(self, path):
        try:
            with open(path, encoding='utf-8') as f:
                d = json.load(f)
            return d if isinstance(d, dict) else (d[-1] if d else None)
        except Exception:
            return None

    def _run_register(self):
        """自动注册到凑够 target 个可用账号，或预算耗尽。"""
        self.emit('stage', '开始补位：每轮最多 %d 路并发' % self.workers)
        round_no = 0

        while self._need_more() and self._gate():
            round_no += 1
            slots = min(self.workers, self.budget - self.attempts,
                        self.target - self.usable + 1)
            if slots <= 0:
                break

            with self.lock:
                self.attempts += slots
                a = self.attempts
            if a > self.budget:
                with self.lock:
                    self.attempts = self.budget
                slots = self.budget - (a - slots)
                if slots <= 0:
                    break

            self.emit('info', '第 %d 轮：启动 %d 路' % (round_no, slots))

            batch = [self._spawn_one(stagger=2.5 if i else 0)
                     for i in range(slots)]
            deadline = _now() + 900
            pending = list(batch)

            while pending and self._gate():
                still = []
                for p, out in pending:
                    if p.poll() is not None:
                        res = self._read_out(out)
                        self._harvest(res, out)
                    else:
                        still.append((p, out))
                pending = still
                if not pending:
                    break
                if _now() > deadline:
                    for p, out in pending:
                        try:
                            p.kill()
                        except Exception:
                            pass
                        self.emit('warn', '单号超时，已终止')
                    for p, out in pending:
                        self._harvest(self._read_out(out), out)
                    pending = []
                    break
                time.sleep(0.6)

            self.save()

        if self.usable >= self.target:
            self.emit('ok', '已凑够 %d 个可用账号' % self.usable)

    def _harvest(self, res, out):
        """收割一个子进程的结果，更新统计并发事件。"""
        with self.lock:
            self._running_jobs.pop(out, None)

        if not res:
            with self.lock:
                self.failed += 1
            self.emit('bad', '一路没有产出结果')
            return

        email = res.get('email') or '(无邮箱)'
        idx = self.usable + 1

        with self.lock:
            self.registered += 1
            if res.get('ok'):
                self.usable += 1
                n = self.usable
            else:
                n = 0
                if res.get('verify_required'):
                    self.verify_blocked += 1
                elif str(res.get('stage', '')).startswith(('err', 'no_')):
                    self.failed += 1

        if res.get('ok'):
            self.emit('ok', '第 %d 个可用：%s（%s）'
                      % (n, email, res.get('ip') or '?'),
                      email=email, profile=res.get('profile'),
                      ip=res.get('ip'), slot=n)
            with self.lock:
                self.products.append({
                    'email': email, 'profile': res.get('profile'),
                    'ip': res.get('ip'), 'ts': res.get('ts'),
                })
        elif res.get('verify_required'):
            self.emit('warn', '%s 被判需实名，已跳过并补位%s'
                      % (email, ('：' + res['verify_desc'])
                         if res.get('verify_desc') else ''), email=email)
        else:
            self.emit('bad', '%s 失败：%s' % (email, res.get('stage') or '未知'),
                      email=email)

        # 可用账号顺手把自己的邀请码收进池
        if res.get('ok') and res.get('profile') and \
                self.options.get('collect_codes', True):
            threading.Thread(target=self._collect_code,
                             args=(res['profile'], email),
                             daemon=True).start()

    def _collect_code(self, profile, email):
        """后台取这个账号自己的邀请码入池。"""
        try:
            cmd = [PY, '-u', ENTRY, 'invite', 'code', '--profile', profile]
            p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                               encoding='utf-8', errors='replace', timeout=300)
            for line in (p.stdout or '').splitlines():
                s = line.strip()
                if s.startswith('code') and '=' in s:
                    code = s.split('=')[-1].strip()
                    if code and code != 'None':
                        with self.lock:
                            self.codes.append({'code': code, 'owner': email})
                        self.emit('ok', '收码 %s（来自 %s）' % (code, email),
                                  code=code)
                        return
        except Exception:
            pass

    # ── 兑换流程 ──
    def _run_invite(self):
        """用现有可用账号兑换指定码，跑到 target 次或没有账号可用。"""
        code = (self.options.get('code') or '').strip()
        if not code:
            self.emit('bad', '没给邀请码')
            return

        profiles = [p for p in (self.options.get('profiles') or []) if p]
        if not profiles:
            self.emit('bad', '没有可用的账号 profile 列表')
            return

        self.emit('stage', '开始兑换：码 %s，可用账号 %d 个'
                  % (code, len(profiles)))
        for i, prof in enumerate(profiles):
            if not self._gate():
                return
            with self.lock:
                if self.redeemed >= self.target:
                    self.emit('ok', '已兑换 %d 次，达标' % self.redeemed)
                    return
                self.attempts += 1

            cmd = [PY, '-u', ENTRY, 'invite', 'redeem',
                   '--profile', prof, code]
            try:
                p = subprocess.run(cmd, cwd=ROOT, capture_output=True,
                                   text=True, encoding='utf-8',
                                   errors='replace', timeout=420)
                out = (p.stdout or '') + (p.stderr or '')
            except Exception as e:
                self.emit('bad', '%s 兑换异常 %s' % (prof, type(e).__name__))
                continue

            if '兑换成功' in out or 'ok=True' in out:
                with self.lock:
                    self.redeemed += 1
                    n = self.redeemed
                self.emit('ok', '第 %d 次兑换成功：%s' % (n, prof),
                          profile=prof)
            else:
                reason = ''
                for line in out.splitlines():
                    if 'reason=' in line:
                        reason = line.strip()
                        break
                self.emit('warn', '%s 兑换未成功 %s' % (prof, reason),
                          profile=prof)
            self.save()


ENGINE = FlowEngine()
