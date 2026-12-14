/* ═══════════════════════════════════════════════════════════════
   Muse 自动注册流水线 · 控制台逻辑
   只有一件事：设定目标 → 启动 → 看进度 → 拿到产出
   ═══════════════════════════════════════════════════════════════ */
'use strict';

const $ = s => document.querySelector(s);
const esc = s => String(s ?? '')
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

const api = {
  async get(p) {
    const r = await fetch(p, { cache: 'no-store' });
    if (!r.ok) throw new Error(r.status);
    return r.json();
  },
  async post(p, b) {
    const r = await fetch(p, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(b || {}),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || j.ok === false) throw new Error(j.error || r.status);
    return j;
  },
};

const S = {
  flow: null,
  inv: null,
  seq: 0,
  timer: null,
  lastStatus: null,
};

/* ── 表单联动 ───────────────────────────────────────────────── */
function syncForm() {
  const obj = $('#obj').value;
  const isInvite = obj === 'invite';
  $('#code-field').style.display = isInvite ? '' : 'none';
  $('#target-note').textContent = isInvite
    ? '要完成 ' + ($('#target').value || 0) + ' 次兑换'
    : '要凑够 ' + ($('#target').value || 0) + ' 个可用账号';
}

/* ── 库存 ───────────────────────────────────────────────────── */
async function loadInv() {
  try {
    const d = await api.get('/api/inventory');
    S.inv = d;
    $('#inv-usable').textContent = d.usable;
    $('#inv-arch').textContent = d.archives;
    $('#inv-codes').textContent = d.codes;
    $('#inv-quota').textContent = d.quota_left;
  } catch (e) { /* 忽略 */ }
}

/* ── 启动 / 暂停 / 停止 ─────────────────────────────────────── */
async function start() {
  const obj = $('#obj').value;
  const target = parseInt($('#target').value || '1', 10);
  const workers = parseInt($('#workers').value || '5', 10);
  if (!target || target < 1) return alert('目标数量要大于 0');

  const opts = {};
  if (obj === 'invite') {
    const code = ($('#code').value || '').trim().toUpperCase();
    if (!code) return alert('请填写邀请码');
    opts.code = code;
  }

  const btn = $('#btn-start');
  btn.disabled = true;
  btn.textContent = '启动中…';
  try {
    await api.post('/api/flow/start', {
      objective: obj, target, workers, options: opts,
    });
    S.seq = 0;
    $('#events').innerHTML = '';
    $('#run').classList.remove('hidden');
    $('#setup').classList.add('hidden');
    poll(true);
  } catch (e) {
    alert('启动失败：' + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = '启动';
  }
}

async function pauseOrResume() {
  const st = S.flow?.status;
  try {
    if (st === 'paused') await api.post('/api/flow/resume', {});
    else await api.post('/api/flow/pause', {});
  } catch (e) { /* 忽略 */ }
  poll();
}

async function stop() {
  try { await api.post('/api/flow/stop', {}); } catch (e) { /* 忽略 */ }
  poll();
}

/* ── 渲染 ───────────────────────────────────────────────────── */
const STATUS_TEXT = {
  idle: ['待启动', 'dim'], running: ['运行中', 'run'],
  paused: ['已暂停', 'warn'], done: ['已完成', 'ok'],
  stopped: ['已停止', 'warn'], failed: ['失败', 'bad'],
};

function fmtEta(sec) {
  if (!sec || !isFinite(sec)) return '—';
  if (sec < 60) return '剩余约 ' + Math.round(sec) + ' 秒';
  if (sec < 3600) return '剩余约 ' + Math.round(sec / 60) + ' 分钟';
  return '剩余约 ' + (sec / 3600).toFixed(1) + ' 小时';
}

function renderFlow(f) {
  const st = f.stats;

  // 顶栏副标题
  const [txt] = STATUS_TEXT[f.status] || ['—', 'dim'];
  $('#h-sub').textContent = f.objective
    ? `${txt} · 目标 ${f.target} · 并发 ${f.workers} · 已用 ${f.elapsed}s`
    : '待启动';

  // 进度
  $('#p-cur').textContent = f.objective === 'invite' ? st.redeemed : st.usable;
  $('#p-target').textContent = f.target;
  $('#p-bar').style.width = (f.progress || 0) + '%';

  const [stxt, skind] = STATUS_TEXT[f.status] || ['—', 'dim'];
  $('#p-status').textContent = stxt;
  $('#p-status').className = 'badge ' + skind;

  $('#p-speed').textContent = f.speed_per_hour > 0
    ? `约 ${Math.round(f.speed_per_hour)} 个/小时` : '—';
  $('#p-eta').textContent = f.status === 'running' ? fmtEta(f.eta_sec) : '';

  // 漏斗
  $('#s-attempts').textContent = st.attempts;
  $('#s-registered').textContent = st.registered;
  $('#s-usable').textContent = st.usable;
  $('#s-verify').textContent = st.verify_blocked;
  $('#s-failed').textContent = st.failed;

  // 按钮
  const running = f.status === 'running' || f.status === 'paused';
  $('#btn-pause').textContent = f.status === 'paused' ? '继续' : '暂停';
  $('#btn-pause').disabled = !running;
  $('#btn-stop').disabled = !running;

  // 事件增量
  if (f.events && f.events.length) {
    const box = $('#events');
    const frag = f.events.map(e =>
      `<div class="ev ${e.kind}">
        <span class="ev-t">${esc(e.ts)}</span>
        <span class="ev-d"></span>
        <span class="ev-x">${esc(e.text)}</span>
      </div>`).join('');
    box.insertAdjacentHTML('beforeend', frag);
    box.scrollTop = box.scrollHeight;
    S.seq = f.event_seq;
  }

  // 产出
  const prod = $('#prod');
  const items = [];
  (f.products || []).slice().reverse().forEach(p => {
    items.push(`<div class="pd">
      <div class="pd-1"><span class="pd-email">${esc(p.email)}</span></div>
      <div class="pd-2"><span>${esc(p.ip || '?')}</span>
        <span>${esc((p.profile || '').slice(0, 22))}</span></div>
    </div>`);
  });
  (f.codes || []).slice().reverse().forEach(c => {
    items.unshift(`<div class="pd">
      <div class="pd-1"><span class="pd-code">${esc(c.code)}</span>
        <span class="pd-meta">邀请码 · 30 次</span></div>
      <div class="pd-meta" style="margin-top:2px">来自 ${esc(c.owner)}</div>
    </div>`);
  });
  prod.innerHTML = items.length ? items.join('')
    : '<div class="ev-empty">暂无产出</div>';
}

/* ── 轮询 ───────────────────────────────────────────────────── */
async function poll(restart) {
  if (S.timer) { clearTimeout(S.timer); S.timer = null; }
  if (restart) S.seq = 0;

  const tick = async () => {
    let f;
    try {
      f = await api.get('/api/flow?since=' + S.seq);
    } catch (e) {
      S.timer = setTimeout(tick, 2000);
      return;
    }
    S.flow = f;

    if (f.status === 'idle') {
      $('#run').classList.add('hidden');
      $('#setup').classList.remove('hidden');
    } else {
      $('#run').classList.remove('hidden');
      $('#setup').classList.add('hidden');
    }

    renderFlow(f);

    const finished = ['done', 'stopped', 'failed'].includes(f.status);
    if (finished && S.lastStatus !== f.status) {
      S.lastStatus = f.status;
      loadInv();
    }
    if (!finished) {
      S.lastStatus = f.status;
      S.timer = setTimeout(tick, 1200);
    } else {
      S.timer = null;
    }
  };
  tick();
}

/* ── 启动 ───────────────────────────────────────────────────── */
$('#obj').onchange = syncForm;
$('#target').oninput = syncForm;
$('#btn-start').onclick = start;
$('#btn-pause').onclick = pauseOrResume;
$('#btn-stop').onclick = stop;

setInterval(() => {
  const d = new Date();
  const p = n => String(n).padStart(2, '0');
  $('#h-clock').textContent = `${p(d.getHours())}:${p(d.getMinutes())}:${
    p(d.getSeconds())}`;
}, 1000);

(async function boot() {
  await loadInv();
  syncForm();
  poll();
})();
