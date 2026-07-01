/* cortex_panel.js — «Мыслительный процесс» Среды (Improvement Pack v1)
 *
 * Самодостаточная панель в стиле JARVIS: показывает живой поток мыслей
 * (cortex_trace), где сейчас мозг (облако/сервер/локально) и задержку.
 * Своё socket.io-соединение — не вмешивается в app.js.
 */
(() => {
  'use strict';
  if (window.__sredaCortexPanel) return;
  window.__sredaCortexPanel = true;

  const PHASE = {
    perceive: { icon: '👁', label: 'воспринял', color: '#4fc3f7' },
    recall:   { icon: '🧩', label: 'вспомнил',  color: '#9ccfd8' },
    reason:   { icon: '🧠', label: 'думаю',     color: '#ffd27a' },
    act:      { icon: '⚙',  label: 'действую',  color: '#8ce8a0' },
    reflect:  { icon: '🔍', label: 'проверяю',  color: '#ff9ff3' },
    remember: { icon: '💾', label: 'запоминаю', color: '#c0c4cc' },
    respond:  { icon: '✓',  label: 'готово',    color: '#5eea9c' },
  };
  const LOC = {
    'cloud':          '☁ облако (Groq)',
    'remote-server':  '🛰 сервер (Ollama)',
    'local':          '💻 локально',
    'local-shortcut': '⚡ локальный шорткат',
    'other':          '• другой',
    'unknown':        '• ?',
  };

  // ── styles ──
  const css = document.createElement('style');
  css.textContent = `
    #cortex-panel{position:fixed;right:16px;bottom:16px;width:330px;max-height:46vh;
      z-index:9990;background:rgba(8,14,24,.92);border:1px solid rgba(76,214,255,.3);
      border-radius:12px;font-family:'JetBrains Mono',monospace;color:#cfe7ff;
      box-shadow:0 8px 30px rgba(0,0,0,.55);display:flex;flex-direction:column;overflow:hidden;
      transition:transform .25s ease}
    #cortex-panel.collapsed{transform:translateY(calc(100% - 42px))}
    #cortex-head{display:flex;align-items:center;gap:8px;padding:10px 12px;cursor:pointer;
      border-bottom:1px solid rgba(76,214,255,.15)}
    #cortex-head .t{font-size:11px;letter-spacing:.18em;text-transform:uppercase;color:#4dd2ff;font-weight:700}
    #cortex-badge{margin-left:auto;font-size:10px;color:#ffd27a;white-space:nowrap}
    #cortex-body{padding:8px 10px;overflow-y:auto;font-size:11.5px;line-height:1.5}
    .cx-step{padding:3px 0;border-left:2px solid #2a3140;padding-left:8px;margin:2px 0;
      animation:cxin .25s ease}
    .cx-step .ph{font-weight:700}
    .cx-meta{font-size:10px;color:#6a7a8a;margin-top:6px;border-top:1px dashed rgba(255,255,255,.08);padding-top:6px}
    @keyframes cxin{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
  `;
  document.head.appendChild(css);

  const panel = document.createElement('div');
  panel.id = 'cortex-panel';
  panel.innerHTML = `
    <div id="cortex-head">
      <span class="t">🧠 Мысли Среды</span>
      <span id="cortex-badge">…</span>
    </div>
    <div id="cortex-body"><div class="cx-meta">Жду первый запрос…</div></div>`;
  document.body.appendChild(panel);

  const head = panel.querySelector('#cortex-head');
  const body = panel.querySelector('#cortex-body');
  const badge = panel.querySelector('#cortex-badge');
  head.addEventListener('click', () => panel.classList.toggle('collapsed'));

  let currentRun = null;
  function startRun() {
    body.innerHTML = '';
    currentRun = document.createElement('div');
    body.appendChild(currentRun);
  }
  function addStep(item) {
    if (!currentRun) startRun();
    const p = PHASE[item.phase] || { icon: '•', label: item.phase, color: '#9ab' };
    const el = document.createElement('div');
    el.className = 'cx-step';
    el.style.borderLeftColor = p.color;
    el.innerHTML = `<span class="ph" style="color:${p.color}">${p.icon} ${p.label}</span> ` +
      `<span class="tx"></span>`;
    el.querySelector('.tx').textContent = item.text || '';
    currentRun.appendChild(el);
    body.scrollTop = body.scrollHeight;
  }
  function finish(meta) {
    const el = document.createElement('div');
    el.className = 'cx-meta';
    const loc = LOC[meta.brain_location] || meta.brain_location || '?';
    el.textContent = `Мозг: ${loc} · ${meta.engine || '?'} · ${meta.latency_ms ?? '?'} мс`;
    (currentRun || body).appendChild(el);
    badge.textContent = loc + (meta.latency_ms ? ` · ${meta.latency_ms}мс` : '');
  }

  // ── socket ──
  let socket;
  try { socket = io({ transports: ['polling', 'websocket'] }); }
  catch (e) { console.warn('[cortex] socket init failed', e); return; }

  socket.on('msg_status', (d) => { if (d && d.status === 'typing') startRun(); });
  socket.on('cortex_trace', (item) => { if (item && item.phase) addStep(item); });
  socket.on('assistant_message', (d) => {
    if (!d) return;
    finish({ brain_location: d.brain_location, engine: d.engine, latency_ms: d.latency_ms });
  });
  socket.on('proactive_message', () => { badge.textContent = '🔮 проактив'; });

  // ── brain badge from status (initial + periodic) ──
  async function refreshBadge() {
    try {
      const r = await fetch('/api/sreda_status');
      const s = await r.json();
      const c = s.cortex || {};
      if (c.active_location) {
        badge.textContent = (LOC[c.active_location] || c.active_location);
      }
    } catch (_) {}
  }
  refreshBadge();
  setInterval(refreshBadge, 30000);
})();
