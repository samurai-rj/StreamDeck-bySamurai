/* STREAM DECK · cliente do celular */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const MASTER = "__master__", MIC = "__mic__", SYSTEM = "__system__";
const METER_SEGS = 18;

const buzz = (ms = 8) => { try { navigator.vibrate && navigator.vibrate(ms); } catch {} };

/* ============================================================ conexão */
let ws = null, retry = 0;
function connect() {
  ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.onopen = () => { retry = 0; document.body.classList.add("online"); $("#link span").textContent = "CONECTADO"; };
  ws.onclose = () => {
    document.body.classList.remove("online");
    $("#link span").textContent = "OFFLINE";
    setTimeout(connect, Math.min(4000, 300 * 2 ** retry++));
  };
  ws.onmessage = (e) => {
    const msg = JSON.parse(e.data);
    if (msg.t === "state") applyState(msg);
    else if (msg.t === "m") { applyMeters(msg.v); applyPlayback(msg.p || {}, msg.out || {}); applyVoiceLevels(msg.out || {}, msg.bl || 0); }
    else if (msg.t === "sb") applySb(msg);
    else if (msg.t === "voice") applyVoice(msg);
    else if (msg.t === "sys") applySys(msg);
    else if (msg.t === "hist") applyHist(msg.v);
    else if (msg.t === "fps") applyFps(msg);
    else if (msg.t === "ver") checkVersion(msg.v);
  };
}
function send(obj) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj)); }

/* tela atualizada no PC → recarrega sozinho (o deck vive em tela cheia, sem botão de recarregar).
   Espera você terminar o que está fazendo: gravação aberta, ESTOURAR segurado. */
let pageVer = null, pendingVer = null;
function checkVersion(v) {
  if (pageVer === null) { pageVer = v; return; }
  if (v === pageVer) return;
  pendingVer = v;
  tryReload();
}
function busyNow() {
  return (typeof rec !== "undefined" && (!rec.sheet.hidden || rec.micT0 || rec.phone)) ||
         (typeof blastPointers !== "undefined" && blastPointers.size > 0) ||
         document.activeElement?.tagName === "INPUT";
}
function tryReload() {
  if (!pendingVer) return;
  if (busyNow()) return setTimeout(tryReload, 2000);
  sessionStorage.setItem("autoReload", "1");
  location.reload();
}

/* ============================================================ boot */
/* tela sempre acesa (só funciona em HTTPS) */
let wakeLock = null;
async function keepAwake() {
  try { if ("wakeLock" in navigator && !wakeLock) { wakeLock = await navigator.wakeLock.request("screen"); wakeLock.onrelease = () => (wakeLock = null); } } catch {}
}
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && document.body.classList.contains("started")) keepAwake();
});

if (sessionStorage.getItem("autoReload")) {  // voltou de uma atualização automática
  sessionStorage.removeItem("autoReload");
  $(".boot-sub").textContent = "ATUALIZADO ✓ · TOQUE PARA VOLTAR";
}

let wasFullscreen = false;
$("#boot-btn").addEventListener("click", () => {
  buzz(30);
  $("#boot").classList.add("gone");
  document.body.classList.add("started");
  keepAwake();
  const el = document.documentElement;
  if (el.requestFullscreen) {
    el.requestFullscreen({ navigationUI: "hide" })
      .then(() => screen.orientation && screen.orientation.lock && screen.orientation.lock("landscape"))
      .catch(() => {});
  }
});
// se o Android tirar da tela cheia (gesto de voltar), oferece voltar
document.addEventListener("fullscreenchange", () => {
  if (document.fullscreenElement) { wasFullscreen = true; return; }
  if (wasFullscreen) {
    wasFullscreen = false;
    $("#boot").classList.remove("gone");
    $("#boot-btn").textContent = "VOLTAR À TELA CHEIA";
  }
});

/* ============================================================ abas */
document.querySelectorAll("#tabs button").forEach((b) =>
  b.addEventListener("click", () => {
    buzz();
    document.querySelectorAll("#tabs button").forEach((x) => x.classList.toggle("on", x === b));
    document.querySelectorAll(".page").forEach((p) => p.classList.toggle("on", p.id === "page-" + b.dataset.page));
  })
);

/* ============================================================ mic */
const micBtn = $("#mic");
micBtn.addEventListener("click", () => {
  buzz(micBtn.classList.contains("muted") ? [10, 40, 10] : 35);
  micBtn.classList.toggle("muted");           // resposta imediata; o servidor confirma em seguida
  micBtn._hold = performance.now() + 600;
  updateMicLabel();
  send({ t: "micmute" });
});
function updateMicLabel() {
  $(".mic-label", micBtn).textContent = micBtn.classList.contains("muted") ? "MUTADO" : "AO VIVO";
}

/* ============================================================ mixer */
const strips = new Map(); // key -> {el, fader, meter, ...}
const ICONS = {
  [MASTER]: '<svg viewBox="0 0 24 24"><path d="M3 9v6h4l5 5V4L7 9H3Zm13.5 3A4.5 4.5 0 0 0 14 8v8a4.47 4.47 0 0 0 2.5-4ZM14 3.23v2.06a7 7 0 0 1 0 13.42v2.06A9 9 0 0 0 14 3.23Z"/></svg>',
  [MIC]: '<svg viewBox="0 0 24 24"><path d="M12 14a3 3 0 0 0 3-3V5a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3Zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V21h2v-3.08A7 7 0 0 0 19 11h-2Z"/></svg>',
  [SYSTEM]: '<svg viewBox="0 0 24 24"><path d="M4 5h16a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1h-6v2h3v2H7v-2h3v-2H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Zm1 2v8h14V7H5Z"/></svg>',
};

function makeStrip(key, cls = "") {
  const el = $("#strip-tpl").content.firstElementChild.cloneNode(true);
  if (cls) el.classList.add(...cls.split(" "));
  const icon = $(".strip-icon", el);
  if (ICONS[key]) icon.innerHTML = ICONS[key];
  const meter = $(".meter", el);
  for (let i = 0; i < METER_SEGS; i++) {
    const seg = document.createElement("i");
    if (i >= METER_SEGS - 2) seg.className = "r";
    else if (i >= METER_SEGS - 6) seg.className = "a";
    meter.appendChild(seg);
  }
  const s = {
    key, el, icon,
    segs: [...meter.children],
    fader: $(".fader", el),
    val: $(".strip-val", el),
    name: $(".strip-name", el),
    volume: 1, muted: false, dragging: false,
    level: 0, peak: 0, peakHold: 0, iconSet: !!ICONS[key],
  };
  bindFader(s);
  if (key !== MASTER && key !== MIC) bindStripMenu(s);
  $(".strip-mute", el).addEventListener("click", () => {
    if (s.offline) { buzz([5, 30, 5]); return; } // app fechado: não faz nada
    buzz(15);
    s.muted = !s.muted;
    s.holdUntil = performance.now() + 600;
    render(s);
    send({ t: "mute", key, v: s.muted });
  });
  return s;
}

function setIcon(s, app) {
  if (s.iconSet) return;
  s.iconSet = true;
  const letter = () => { s.icon.classList.add("mono"); s.icon.textContent = (app.name || "?")[0].toUpperCase(); };
  if (!app.icon) return letter();
  const img = new Image();
  img.onload = () => { s.icon.replaceChildren(img); };
  img.onerror = letter;
  img.src = "/icon/" + encodeURIComponent(app.key);
}

function render(s) {
  s.fader.style.setProperty("--v", s.volume);
  s.val.textContent = s.muted ? "MUTE" : Math.round(s.volume * 100);
  s.el.classList.toggle("muted", s.muted);
}

/* arrastar relativo: o fader não pula para onde você encosta */
function bindFader(s) {
  const f = s.fader;
  let startY = 0, startV = 0, lastSend = 0, lastTick = 0, pid = null;
  const track = () => f.getBoundingClientRect().height - 30;
  f.addEventListener("pointerdown", (e) => {
    if (s.offline) return;
    pid = e.pointerId; try { f.setPointerCapture(pid); } catch {}
    startY = e.clientY; startV = s.volume; s.dragging = true;
    lastTick = Math.round(s.volume * 10);
    f.classList.add("drag"); buzz(6);
  });
  f.addEventListener("pointermove", (e) => {
    if (!s.dragging || e.pointerId !== pid) return;
    const v = Math.max(0, Math.min(1, startV + (startY - e.clientY) / track()));
    s.volume = v; render(s);
    const tick = Math.round(v * 10);
    if (tick !== lastTick) { lastTick = tick; buzz(tick === 0 || tick === 10 ? 18 : 4); }
    const now = performance.now();
    if (now - lastSend > 35) { lastSend = now; send({ t: "vol", key: s.key, v: +v.toFixed(3) }); }
  });
  const end = (e) => {
    if (!s.dragging || e.pointerId !== pid) return;
    s.dragging = false; f.classList.remove("drag");
    send({ t: "vol", key: s.key, v: +s.volume.toFixed(3) });
    s.holdUntil = performance.now() + 600; // ignora o eco do servidor por um instante
  };
  f.addEventListener("pointerup", end);
  f.addEventListener("pointercancel", end);
  // duplo toque no fader: alterna entre 0 e 100
  let lastTap = 0;
  f.addEventListener("pointerup", (e) => {
    const now = performance.now();
    if (!s.offline && Math.abs(e.clientY - startY) < 4) {
      if (now - lastTap < 300) {
        s.volume = s.volume > 0.5 ? 0 : 1; render(s); buzz(20);
        send({ t: "vol", key: s.key, v: s.volume });
        s.holdUntil = now + 600;
      }
      lastTap = now;
    }
  });
}

function upsert(key, data, cls, order) {
  let s = strips.get(key);
  if (!s) { s = makeStrip(key, cls); strips.set(key, s); }
  s.name.textContent = data.name;
  s.el.classList.toggle("idle", data.active === false);
  s.offline = !!data.offline;
  s.pinned = !!data.pinned;
  s.el.classList.toggle("offline", s.offline);
  s.el.classList.toggle("pinned", s.pinned);
  if (s.offline) {
    s.val.textContent = "OFF";
  } else if (!s.dragging && !(s.holdUntil > performance.now())) {
    s.volume = data.volume; s.muted = data.muted; render(s);
  }
  s.order = order;
  return s;
}

/* ---- segurar o nome/ícone do canal: fixar e reordenar */
const stripMenu = (() => {
  const m = document.createElement("div");
  m.className = "strip-menu";
  m.hidden = true;
  m.innerHTML = `<b></b>
    <button data-a="pin"></button>
    <div class="sm-row"><button data-a="left">◀</button><button data-a="right">▶</button></div>
    <button data-a="close">FECHAR</button>`;
  document.body.appendChild(m);
  let cur = null;
  m.addEventListener("click", (e) => {
    const a = e.target.dataset.a;
    if (!a || !cur) return;
    buzz(12);
    if (a === "pin") { send({ t: "pin", key: cur.key, on: !cur.pinned }); cur.pinned = !cur.pinned; fill(); }
    if (a === "left") send({ t: "pinmove", key: cur.key, step: -1 });
    if (a === "right") send({ t: "pinmove", key: cur.key, step: 1 });
    if (a === "close") close();
  });
  document.addEventListener("pointerdown", (e) => { if (!m.hidden && !m.contains(e.target)) close(); }, true);
  function fill() {
    $("b", m).textContent = cur.name.textContent;
    $('[data-a="pin"]', m).textContent = cur.pinned ? "📌 SOLTAR" : "📌 FIXAR AQUI";
    $(".sm-row", m).style.display = cur.pinned ? "" : "none";
  }
  function close() { m.hidden = true; cur = null; }
  return {
    open(s) {
      cur = s; fill(); m.hidden = false;
      const r = s.el.getBoundingClientRect();
      m.style.left = Math.min(window.innerWidth - 170, Math.max(4, r.left + r.width / 2 - 80)) + "px";
      m.style.top = Math.max(4, r.top + 40) + "px";
    },
  };
})();

function bindStripMenu(s) {
  const head = $(".strip-head", s.el);
  let t = null;
  head.addEventListener("pointerdown", () => { t = setTimeout(() => { buzz([10, 30, 10]); stripMenu.open(s); }, 500); });
  const cancel = () => clearTimeout(t);
  head.addEventListener("pointerup", cancel);
  head.addEventListener("pointerleave", cancel);
  head.addEventListener("pointercancel", cancel);
  head.addEventListener("contextmenu", (e) => e.preventDefault());
}

function applyState(st) {
  const seen = new Set();
  let order = 0;
  if (st.master) { upsert(MASTER, { ...st.master, name: "Master" }, "master", order++); seen.add(MASTER); }
  if (st.mic) {
    upsert(MIC, { ...st.mic, name: "Mic" }, "mic-strip sep", order++); seen.add(MIC);
    micBtn.classList.remove("unknown");
    if (!(micBtn._hold > performance.now())) {
      micBtn.classList.toggle("muted", st.mic.muted);
      updateMicLabel();
    }
  } else micBtn.classList.add("unknown");
  for (const app of st.apps) {
    const s = upsert(app.key, app, "", order++);
    setIcon(s, app);
    seen.add(app.key);
  }
  for (const [k, s] of strips) if (!seen.has(k)) { s.el.remove(); strips.delete(k); }
  // ordem estável sem recriar nós
  const box = $("#strips");
  [...strips.values()].sort((a, b) => a.order - b.order).forEach((s, i) => {
    if (box.children[i] !== s.el) box.insertBefore(s.el, box.children[i] || null);
  });
}

/* ============================================================ meters */
const toMeter = (p) => (p <= 0.0001 ? 0 : Math.max(0, Math.min(1, (20 * Math.log10(p) + 54) / 54)));
let micLevel = 0;
function applyMeters(v) {
  for (const [k, p] of Object.entries(v)) {
    const s = strips.get(k);
    if (s) s.target = toMeter(p);
  }
  micLevel = toMeter(v[MIC] || 0);
}
function frame() {
  const now = performance.now();
  for (const s of strips.values()) {
    const t = s.muted ? 0 : s.target || 0;
    s.level = t > s.level ? t : s.level * 0.86;
    if (s.level >= s.peak) { s.peak = s.level; s.peakHold = now + 700; }
    else if (now > s.peakHold) s.peak = Math.max(s.level, s.peak - 0.012);
    const lit = Math.round(s.level * METER_SEGS);
    const pk = Math.min(METER_SEGS - 1, Math.round(s.peak * METER_SEGS) - 1);
    for (let i = 0; i < METER_SEGS; i++) {
      const seg = s.segs[i];
      const on = i < lit;
      if (seg._on !== on) { seg.classList.toggle("on", on); seg._on = on; }
      const isPk = i === pk && !on && s.peak > 0.05;
      if (seg._pk !== isPk) { seg.classList.toggle("peak", isPk); seg._pk = isPk; }
    }
  }
  const ml = micBtn.classList.contains("muted") ? 0 : micLevel;
  micBtn._lvl = ml > (micBtn._lvl || 0) ? ml : (micBtn._lvl || 0) * 0.85;
  micBtn.style.setProperty("--lvl", micBtn._lvl.toFixed(3));
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);

/* ============================================================ soundboard */
const COLORS = ["#ff4d1a", "#ffb020", "#c6f432", "#3ddc84", "#28d7e6", "#4d8dff", "#a874ff", "#ff5fa2"];
const pads = new Map(); // id -> {el, data}
let padOrder = [];

/* slider horizontal genérico (posição absoluta: toca e arrasta) */
function makeSlider(el, { get, set, max = 1, onEnd }) {
  let pid = null, lastSend = 0, lastTick = -1;
  const apply = (e) => {
    const r = el.getBoundingClientRect();
    const v = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
    el.style.setProperty("--v", v);
    const tick = Math.round(v * 10);
    if (tick !== lastTick) { lastTick = tick; buzz(tick === 0 || tick === 10 ? 14 : 3); }
    const now = performance.now();
    if (now - lastSend > 40) { lastSend = now; set(v * max, false); }
    return v;
  };
  el.addEventListener("pointerdown", (e) => { pid = e.pointerId; el.setPointerCapture(pid); el._drag = true; lastTick = -1; apply(e); });
  el.addEventListener("pointermove", (e) => { if (e.pointerId === pid) apply(e); });
  const end = (e) => { if (e.pointerId !== pid) return; pid = null; el._drag = false; set(apply(e) * max, true); onEnd && onEnd(); };
  el.addEventListener("pointerup", end);
  el.addEventListener("pointercancel", end);
  return { update: () => { if (!el._drag) el.style.setProperty("--v", Math.min(1, get() / max)); } };
}

const gains = { cable: 0.8, monitor: 0.6 };
const gainUI = {};
document.querySelectorAll(".sb-gain[data-which]").forEach((box) => {
  const which = box.dataset.which;
  const em = $("em", box);
  const sl = $(".slider", box);
  gainUI[which] = {
    lvl: $(".slider-lvl", box),
    em,
    s: makeSlider(sl, {
      get: () => gains[which],
      set: (v, final) => { gains[which] = v; em.textContent = Math.round(v * 100); send({ t: "sbgain", which, v: +v.toFixed(3) }); },
    }),
  };
});

$("#sb-stop").addEventListener("click", () => { buzz([20, 30, 20]); send({ t: "stopall" }); });

function applySb(st) {
  gains.cable = st.gain_cable; gains.monitor = st.gain_monitor;
  for (const w of ["cable", "monitor"]) { gainUI[w].s.update(); if (!$(".slider", gainUI[w].em.parentNode)._drag) gainUI[w].em.textContent = Math.round(gains[w] * 100); }
  const eng = $("#sb-engine");
  eng.classList.toggle("ok", !!st.engine.ok);
  eng.title = st.engine.ok ? `Mic → ${st.engine.devices.cable}\nFone: ${st.engine.devices.mon}` : st.engine.status;

  const box = $("#pads");
  const seen = new Set();
  st.pads.forEach((p, i) => {
    seen.add(p.id);
    let x = pads.get(p.id);
    if (!x) { x = makePad(p); pads.set(p.id, x); }
    x.data = p;
    $(".pad-name", x.el).textContent = p.name;
    $(".pad-d", x.el).textContent = p.dur.toFixed(1) + "s";
    $(".pad-n", x.el).textContent = String(i + 1).padStart(2, "0");
    x.el.style.setProperty("--c", p.color);
    if (box.children[i] !== x.el) box.insertBefore(x.el, box.children[i] || null);
  });
  for (const [id, x] of pads) if (!seen.has(id)) { x.el.remove(); pads.delete(id); }
  padOrder = st.pads.map((p) => p.id);
  $("#sb-empty").hidden = st.pads.length > 0;
  box.hidden = st.pads.length === 0;
  if (sheetId && pads.has(sheetId)) fillSheet(pads.get(sheetId).data);
  else if (sheetId) closeSheet();
}

function makePad(p) {
  const el = document.createElement("button");
  el.className = "pad";
  el.innerHTML = '<span class="pad-n"></span><span class="pad-name"></span><span class="pad-d"></span>';
  let timer = null, long = false, sx = 0, sy = 0;
  el.addEventListener("pointerdown", (e) => {
    long = false; sx = e.clientX; sy = e.clientY;
    el.classList.add("press");
    timer = setTimeout(() => { long = true; el.classList.remove("press"); buzz([10, 30, 10]); openSheet(p.id); }, 520);
  });
  el.addEventListener("pointermove", (e) => {
    if (timer && Math.hypot(e.clientX - sx, e.clientY - sy) > 10) { clearTimeout(timer); timer = null; el.classList.remove("press"); }
  });
  const up = (fire) => {
    el.classList.remove("press");
    if (timer) { clearTimeout(timer); timer = null; if (fire && !long) { buzz(12); send({ t: "play", id: p.id }); } }
  };
  el.addEventListener("pointerup", () => up(true));
  el.addEventListener("pointercancel", () => up(false));
  el.addEventListener("pointerleave", () => up(false));
  el.addEventListener("contextmenu", (e) => e.preventDefault());
  return { el, data: p };
}

function applyPlayback(p, out) {
  for (const [id, x] of pads) {
    const v = p[id];
    const on = v !== undefined;
    if (x._on !== on) { x.el.classList.toggle("playing", on); x._on = on; }
    if (on) x.el.style.setProperty("--p", v);
  }
  // nível que sai para o Discord e para o fone
  if (out.cable !== undefined) gainUI.cable.lvl.style.width = toMeter(out.cable) * 100 + "%";
  if (out.mon !== undefined) gainUI.monitor.lvl.style.width = toMeter(out.mon) * 100 + "%";
}

/* ---- editor do pad */
let sheetId = null;
const sheet = $("#pad-sheet");
const psGain = makeSlider($("#ps-gain"), {
  max: 2,
  get: () => (pads.get(sheetId)?.data.gain ?? 1),
  set: (v, final) => {
    $("#ps-gain-v").textContent = Math.round(v * 100);
    const x = pads.get(sheetId); if (x) x.data.gain = v;
    if (final) send({ t: "padcfg", id: sheetId, gain: +v.toFixed(3) });
  },
});
COLORS.forEach((c) => {
  const b = document.createElement("button");
  b.style.background = c; b.style.color = c; b.dataset.c = c;
  b.addEventListener("click", () => { buzz(); send({ t: "padcfg", id: sheetId, color: c }); });
  $("#ps-colors").appendChild(b);
});
function fillSheet(p) {
  if (document.activeElement !== $("#ps-name")) $("#ps-name").value = p.name;
  document.querySelectorAll("#ps-colors button").forEach((b) => b.classList.toggle("on", b.dataset.c === p.color));
  psGain.update();
  $("#ps-gain-v").textContent = Math.round(p.gain * 100);
}
function openSheet(id) { sheetId = id; fillSheet(pads.get(id).data); sheet.hidden = false; $("#ps-remove").textContent = "REMOVER"; }
function closeSheet() {
  const name = $("#ps-name").value.trim();
  const x = pads.get(sheetId);
  if (x && name && name !== x.data.name) send({ t: "padcfg", id: sheetId, name });
  $("#ps-name").blur();
  sheet.hidden = true; sheetId = null;
}
$("#ps-close").addEventListener("click", closeSheet);
sheet.addEventListener("click", (e) => { if (e.target === sheet) closeSheet(); });
$("#ps-name").addEventListener("keydown", (e) => { if (e.key === "Enter") closeSheet(); });
$("#ps-left").addEventListener("click", () => { buzz(); send({ t: "padmove", id: sheetId, index: Math.max(0, padOrder.indexOf(sheetId) - 1) }); });
$("#ps-right").addEventListener("click", () => { buzz(); send({ t: "padmove", id: sheetId, index: padOrder.indexOf(sheetId) + 1 }); });
$("#ps-remove").addEventListener("click", (e) => {
  const b = e.currentTarget;
  if (b.textContent !== "CONFIRMA?") { b.textContent = "CONFIRMA?"; buzz(20); return; }
  buzz([20, 40, 20]);
  send({ t: "padremove", id: sheetId });
  sheet.hidden = true; sheetId = null;
  toast("Som movido para sounds\\_removidos");
});

/* ---- envio de arquivos do celular */
$("#sb-add").addEventListener("click", () => { buzz(); $("#sb-file").click(); });
$("#sb-file").addEventListener("change", async (e) => {
  const files = [...e.target.files];
  e.target.value = "";
  for (const f of files) {
    toast(`Enviando ${f.name}…`);
    const fd = new FormData(); fd.append("file", f, f.name);
    try {
      const r = await fetch("/upload", { method: "POST", body: fd });
      const j = await r.json();
      if (!j.ok) throw new Error(j.error);
      toast(`✓ ${f.name}`);
    } catch (err) { toast(`Erro: ${err.message}`, true); }
  }
});

/* ============================================================ gravar um som */
const rec = {
  sheet: $("#rec-sheet"), pick: $("#rec-pick"), edit: $("#rec-edit"),
  draft: null, a: 0, b: 0, voice: true, busy: false,
  phone: null,      // {ctx, stream, node, chunks, t0}
  micT0: 0, timer: null,
  actx: null, buf: null, src: null, raf: 0,
};
const MAX_REC = 90;
const fmtT = (s) => (s < 60 ? s.toFixed(1) + "s" : `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`);
const postJSON = async (url, body) => {
  const r = await fetch(url, { method: "POST", headers: body instanceof Blob ? {} : { "Content-Type": "application/json" },
                               body: body instanceof Blob ? body : JSON.stringify(body || {}) });
  const j = await r.json();
  if (!j.ok) throw new Error(j.error || "falhou");
  return j;
};

function recOpen() {
  buzz(12);
  rec.sheet.hidden = false;
  rec.pick.hidden = false; rec.edit.hidden = true;
}
async function recClose() {
  if (rec.phone) phoneStop(true);
  if (rec.micT0) { rec.micT0 = 0; clearInterval(rec.timer); try { await postJSON("/rec/mic/stop"); } catch {} renderRecButtons(); }
  stopPreview();
  if (rec.draft) { postJSON("/rec/discard", { id: rec.draft.id }).catch(() => {}); rec.draft = null; }
  rec.sheet.hidden = true;
}
$("#sb-rec").addEventListener("click", recOpen);
$("#rec-close").addEventListener("click", recClose);
rec.sheet.addEventListener("click", (e) => { if (e.target === rec.sheet && !rec.micT0 && !rec.phone) recClose(); });

$("#rec-voice").addEventListener("click", (e) => {
  rec.voice = !rec.voice; buzz(8);
  e.currentTarget.classList.toggle("on", rec.voice);
  e.currentTarget.textContent = (rec.voice ? "✓" : "✕") + " + MINHA VOZ";
});

/* replay do PC */
document.querySelectorAll("[data-replay]").forEach((b) => b.addEventListener("click", async () => {
  if (rec.busy) return;
  rec.busy = true; b.classList.add("busy"); buzz(20);
  try { showDraft(await postJSON(`/rec/replay?secs=${b.dataset.replay}&voice=${rec.voice ? 1 : 0}`)); }
  catch (err) { toast("Replay: " + err.message, true); }
  finally { rec.busy = false; b.classList.remove("busy"); }
}));

/* meu mic (no PC) */
function renderRecButtons() {
  const now = performance.now();
  const set = (btn, on, t0) => {
    btn.classList.toggle("on", on);
    $("span", btn).textContent = on ? `PARAR ${fmtT((now - t0) / 1000)}` : "GRAVAR";
  };
  set($("#rec-mic"), !!rec.micT0, rec.micT0);
  set($("#rec-phone"), !!rec.phone, rec.phone?.t0);
  // enquanto uma fonte grava, as outras ficam apagadas
  const boxes = document.querySelectorAll(".rec-box");
  boxes[0].classList.toggle("off", !!(rec.micT0 || rec.phone));
  boxes[1].classList.toggle("off", !!rec.phone);
  boxes[2].classList.toggle("off", !!rec.micT0);
}
function tick() {
  renderRecButtons();
  const t0 = rec.micT0 || rec.phone?.t0;
  if (t0 && performance.now() - t0 > MAX_REC * 1000) (rec.micT0 ? $("#rec-mic") : $("#rec-phone")).click();
}
$("#rec-mic").addEventListener("click", async () => {
  if (rec.busy) return;
  rec.busy = true;
  try {
    if (!rec.micT0) {
      await postJSON("/rec/mic/start");
      rec.micT0 = performance.now(); buzz([10, 40, 10]);
      rec.timer = setInterval(tick, 200);
    } else {
      rec.micT0 = 0; clearInterval(rec.timer); buzz(20);
      showDraft(await postJSON("/rec/mic/stop"));
    }
  } catch (err) { toast("Mic: " + err.message, true); }
  finally { rec.busy = false; renderRecButtons(); }
});

/* microfone do celular: captura PCM direto (wav), sem compressão */
$("#rec-phone").addEventListener("click", async () => {
  if (rec.phone) return phoneStop(false);
  if (!navigator.mediaDevices?.getUserMedia) return toast("Este navegador não libera o microfone (precisa ser https)", true);
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
    const ctx = new AudioContext();
    const srcN = ctx.createMediaStreamSource(stream);
    const node = ctx.createScriptProcessor(4096, 1, 1);
    const chunks = [];
    node.onaudioprocess = (e) => chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
    srcN.connect(node); node.connect(ctx.destination);
    rec.phone = { ctx, stream, node, chunks, t0: performance.now() };
    buzz([10, 40, 10]);
    rec.timer = setInterval(tick, 200);
    renderRecButtons();
  } catch (err) { toast("Sem acesso ao microfone: " + err.message, true); }
});
async function phoneStop(discard) {
  const p = rec.phone; if (!p) return;
  rec.phone = null; clearInterval(rec.timer);
  p.node.disconnect(); p.stream.getTracks().forEach((t) => t.stop());
  const sr = p.ctx.sampleRate; p.ctx.close();
  renderRecButtons();
  if (discard) return;
  buzz(20);
  const n = p.chunks.reduce((s, c) => s + c.length, 0);
  const pcm = new Int16Array(n);
  let o = 0;
  for (const c of p.chunks) for (let i = 0; i < c.length; i++) pcm[o++] = Math.max(-1, Math.min(1, c[i])) * 32767;
  const head = new DataView(new ArrayBuffer(44));
  const str = (off, s) => [...s].forEach((ch, i) => head.setUint8(off + i, ch.charCodeAt(0)));
  str(0, "RIFF"); head.setUint32(4, 36 + n * 2, true); str(8, "WAVE"); str(12, "fmt ");
  head.setUint32(16, 16, true); head.setUint16(20, 1, true); head.setUint16(22, 1, true);
  head.setUint32(24, sr, true); head.setUint32(28, sr * 2, true); head.setUint16(32, 2, true); head.setUint16(34, 16, true);
  str(36, "data"); head.setUint32(40, n * 2, true);
  try { showDraft(await postJSON("/rec/phone", new Blob([head, pcm], { type: "audio/wav" }))); }
  catch (err) { toast("Celular: " + err.message, true); }
}

/* ---- editor: forma de onda + cortar */
const wave = $("#rec-wave"), cv = $("#rec-canvas");
function showDraft(d) {
  rec.draft = d; rec.buf = null;
  // sugere o corte: tira o silêncio do começo e do fim
  const pk = d.peaks, mx = Math.max(...pk, 1e-6), thr = mx * 0.06;
  let i0 = pk.findIndex((v) => v > thr), i1 = pk.length - 1 - [...pk].reverse().findIndex((v) => v > thr);
  if (i0 < 0) { i0 = 0; i1 = pk.length - 1; }
  const per = d.dur / pk.length;
  rec.a = Math.max(0, (i0 - 1) * per); rec.b = Math.min(d.dur, (i1 + 2) * per);
  $("#rec-name").value = "";
  rec.pick.hidden = true; rec.edit.hidden = false;
  requestAnimationFrame(drawWave);
  // já baixa o áudio para o OUVIR responder na hora
  fetch(`/rec/draft/${d.id}`).then((r) => r.arrayBuffer()).then((ab) => {
    rec.actx = rec.actx || new AudioContext();
    return rec.actx.decodeAudioData(ab);
  }).then((b) => { if (rec.draft === d) rec.buf = b; }).catch(() => {});
}
function drawWave() {
  const d = rec.draft; if (!d) return;
  const r = wave.getBoundingClientRect(), dpr = devicePixelRatio || 1;
  cv.width = r.width * dpr; cv.height = r.height * dpr;
  const g = cv.getContext("2d"), W = cv.width, H = cv.height, pk = d.peaks, mx = Math.max(...pk, 1e-6);
  g.clearRect(0, 0, W, H);
  const xa = (rec.a / d.dur) * W, xb = (rec.b / d.dur) * W, bw = W / pk.length;
  pk.forEach((v, i) => {
    const x = i * bw, h = Math.max(1 * dpr, (v / mx) * (H * 0.9));
    const inside = x + bw >= xa && x <= xb;
    g.fillStyle = inside ? "#ffb020" : "#3a3d42";
    g.fillRect(x, (H - h) / 2, Math.max(1, bw - 0.6 * dpr), h);
  });
  g.fillStyle = "rgba(0,0,0,.55)";
  g.fillRect(0, 0, xa, H); g.fillRect(xb, 0, W - xb, H);
  $("#rec-h1").style.left = (rec.a / d.dur) * 100 + "%";
  $("#rec-h2").style.left = (rec.b / d.dur) * 100 + "%";
  $("#rec-info").textContent = `${fmtT(rec.a)} → ${fmtT(rec.b)}  ·  ${fmtT(rec.b - rec.a)}`;
}
addEventListener("resize", () => { if (rec.draft && !rec.edit.hidden) drawWave(); });
{
  let which = null, pid = null;
  const tAt = (e) => { const r = wave.getBoundingClientRect(); return Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * rec.draft.dur; };
  wave.addEventListener("pointerdown", (e) => {
    if (!rec.draft) return;
    const t = tAt(e);
    which = Math.abs(t - rec.a) <= Math.abs(t - rec.b) ? "a" : "b"; // pega a barra mais perto
    pid = e.pointerId; try { wave.setPointerCapture(pid); } catch {}
    stopPreview(); move(e); buzz(6);
  });
  const move = (e) => {
    if (e.pointerId !== pid) return;
    const t = tAt(e), gap = 0.15;
    if (which === "a") rec.a = Math.min(t, rec.b - gap); else rec.b = Math.max(t, rec.a + gap);
    drawWave();
  };
  wave.addEventListener("pointermove", move);
  const end = (e) => { if (e.pointerId === pid) { pid = null; which = null; } };
  wave.addEventListener("pointerup", end);
  wave.addEventListener("pointercancel", end);
}
function stopPreview() {
  if (rec.src) { try { rec.src.stop(); } catch {} rec.src = null; }
  cancelAnimationFrame(rec.raf);
  $("#rec-ph").classList.remove("on");
  $("#rec-listen").textContent = "▶ OUVIR";
}
$("#rec-listen").addEventListener("click", () => {
  if (rec.src) return stopPreview();
  if (!rec.buf) return toast("Carregando o áudio…");
  buzz(8);
  rec.actx.resume();
  const s = rec.actx.createBufferSource();
  s.buffer = rec.buf; s.connect(rec.actx.destination);
  const a = rec.a, len = rec.b - rec.a, t0 = rec.actx.currentTime;
  s.start(0, a, len);
  s.onended = () => { if (rec.src === s) stopPreview(); };
  rec.src = s;
  $("#rec-listen").textContent = "■ PARAR";
  const ph = $("#rec-ph"); ph.classList.add("on");
  const step = () => {
    const t = a + Math.min(len, rec.actx.currentTime - t0);
    ph.style.left = (t / rec.draft.dur) * 100 + "%";
    rec.raf = requestAnimationFrame(step);
  };
  step();
});
$("#rec-discard").addEventListener("click", () => {
  buzz(15); stopPreview();
  if (rec.draft) postJSON("/rec/discard", { id: rec.draft.id }).catch(() => {});
  rec.draft = null;
  rec.pick.hidden = false; rec.edit.hidden = true;
});
$("#rec-save").addEventListener("click", async (e) => {
  if (!rec.draft || rec.busy) return;
  rec.busy = true; stopPreview();
  const name = $("#rec-name").value.trim();
  const color = COLORS[Math.floor(Math.random() * COLORS.length)];
  try {
    const j = await postJSON("/rec/save", { id: rec.draft.id, start: +rec.a.toFixed(3), end: +rec.b.toFixed(3), name, color });
    rec.draft = null; buzz([15, 40, 15]);
    rec.sheet.hidden = true;
    toast(`✓ Pad criado: ${name || j.saved.replace(/\.wav$/, "")}`);
  } catch (err) { toast("Salvar: " + err.message, true); }
  finally { rec.busy = false; }
});
$("#rec-name").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("#rec-name").blur(); } });

let toastT = null;
function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg; t.classList.toggle("err", err); t.classList.add("on");
  clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove("on"), 2600);
}

/* ============================================================ voz */
const vs = { mode: "normal", blast: false, latched: false, intensity: 0.7, monitor: false, monitor_gain: 0.7, mic_gain: 1 };
const blastBtn = $("#blast");

function sliderBox(id, key, max, cmd) {
  const box = $("#" + id), em = $("em", box);
  const s = makeSlider($(".slider", box), {
    max,
    get: () => vs[key],
    set: (v) => { vs[key] = v; em.textContent = Math.round(v * 100); send({ t: cmd, v: +v.toFixed(3) }); },
  });
  return { box, em, s, lvl: $(".slider-lvl", box) };
}
const vIntensity = sliderBox("blast-int", "intensity", 1, "blastint");
const vMic = sliderBox("mic-gain", "mic_gain", 2, "micgain");
const vMon = sliderBox("mon-gain", "monitor_gain", 1.5, "monvoicegain");

/* AJUSTE: o 'botão de afinação' do efeito atual (o nome e a unidade mudam com o modo) */
const sign = (n) => (n > 0 ? "+" : n < 0 ? "−" : "") + Math.abs(n);
const TUNE = {
  robo:    { label: "METAL",   fmt: (v) => Math.round(30 + 110 * v) + "Hz", sub: (v) => `metal ${Math.round(30 + 110 * v)} Hz` },
  grave:   { label: "TOM",     fmt: (v) => sign(-Math.round(2 + 10 * v)), sub: (v) => `${sign(-Math.round(2 + 10 * v))} semitons` },
  esquilo: { label: "TOM",     fmt: (v) => sign(Math.round(3 + 9 * v)), sub: (v) => `${sign(Math.round(3 + 9 * v))} semitons` },
  demonio: { label: "ABISMO",  fmt: (v) => Math.round(v * 100), sub: () => "abismo" },
  radio:   { label: "CHIADO",  fmt: (v) => Math.round(v * 100), sub: () => "polícia · bipe" },
  eco:     { label: "DISTÂNC", fmt: (v) => Math.round(120 + 480 * v) + "ms", sub: (v) => `caverna ${Math.round(120 + 480 * v)} ms` },
};
vs.tunes = {};
const tuneBox = $("#mode-tune");
const vTune = makeSlider($(".slider", tuneBox), {
  get: () => vs.tunes[vs.mode] ?? 0,
  set: (v, final) => {
    if (!TUNE[vs.mode]) return;
    vs.tunes[vs.mode] = v;
    renderTune();
    send({ t: "voicetune", mode: vs.mode, v: +v.toFixed(3) });
  },
});
function renderTune() {
  const t = TUNE[vs.mode];
  tuneBox.classList.toggle("off", !t);
  $("span", tuneBox).textContent = t ? t.label : "AJUSTE";
  $("em", tuneBox).textContent = t ? t.fmt(vs.tunes[vs.mode] ?? 0) : "—";
  vTune.update();
  for (const [m, tt] of Object.entries(TUNE)) {
    const b = $(`#modes [data-mode="${m}"] small`);
    if (b && vs.tunes[m] !== undefined) b.textContent = tt.sub(vs.tunes[m]);
  }
}

/* ESTOURAR: segura = liga, solta = desliga. Funciona com vários dedos sem travar. */
let blastPointers = new Set();
const setBlastUI = (on) => {
  blastBtn.classList.toggle("on", on);
  document.body.classList.toggle("blasting", on);
  $(".blast-sub", blastBtn).textContent = vs.latched ? "TRAVADO" : on ? "ESTOURANDO" : "SEGURE";
};
blastBtn.addEventListener("pointerdown", (e) => {
  e.preventDefault();
  try { blastBtn.setPointerCapture(e.pointerId); } catch {}
  if (vs.latched) return;
  if (blastPointers.size === 0) { send({ t: "blast", on: true }); setBlastUI(true); buzz([60, 20, 60, 20, 200]); }
  blastPointers.add(e.pointerId);
});
const blastUp = (e) => {
  if (!blastPointers.delete(e.pointerId)) return;
  if (blastPointers.size === 0 && !vs.latched) { send({ t: "blast", on: false }); setBlastUI(false); buzz(0); }
};
blastBtn.addEventListener("pointerup", blastUp);
blastBtn.addEventListener("pointercancel", blastUp);
blastBtn.addEventListener("contextmenu", (e) => e.preventDefault());
// se a página perder o foco segurando o botão, solta
document.addEventListener("visibilitychange", () => {
  if (document.hidden && blastPointers.size) { blastPointers.clear(); if (!vs.latched) { send({ t: "blast", on: false }); setBlastUI(false); } }
});
$("#blast-lock").addEventListener("click", () => { buzz(vs.latched ? 15 : [40, 30, 40]); send({ t: "blast", latch: true }); });

document.querySelectorAll("#modes [data-mode]").forEach((b) =>
  b.addEventListener("click", () => {
    buzz(14);
    vs.mode = b.dataset.mode; renderModes(); renderTune();
    send({ t: "voicemode", mode: b.dataset.mode });
  })
);
$("#mon-voice").addEventListener("click", () => { buzz(14); send({ t: "monvoice", on: !vs.monitor }); });

function renderModes() {
  document.querySelectorAll("#modes [data-mode]").forEach((b) => b.classList.toggle("on", b.dataset.mode === vs.mode));
  const mv = $("#mon-voice");
  mv.classList.toggle("on", vs.monitor);
  $("small", mv).textContent = vs.monitor ? "no seu fone" : "desligado";
}

function applyVoice(st) {
  Object.assign(vs, st);
  renderModes();
  blastBtn.classList.toggle("locked", st.latched);
  $("#blast-lock").classList.toggle("on", st.latched);
  if (blastPointers.size === 0 || st.latched) setBlastUI(st.blast);
  for (const x of [vIntensity, vMic, vMon]) x.s.update();
  vIntensity.em.textContent = Math.round(vs.intensity * 100);
  vMic.em.textContent = Math.round(vs.mic_gain * 100);
  vMon.em.textContent = Math.round(vs.monitor_gain * 100);
  if (!$(".slider", tuneBox)._drag) renderTune();
}

function applyVoiceLevels(out, bl) {
  if (out.voice !== undefined) {
    const lv = toMeter(out.voice);
    vMic.lvl.style.width = lv * 100 + "%";
    blastBtn.style.setProperty("--lvl", lv.toFixed(3));
  }
  blastBtn.style.setProperty("--bl", bl);
  document.body.style.setProperty("--bl", bl);
}

/* ============================================================ espelho do Discord */
const mir = {
  ws: null, canvas: $("#mir-canvas"), status: $("#mir-status"), box: $("#mirror"),
  frames: 0, bytes: 0, fitted: false, wanted: false, retry: null,
};
const mctx = mir.canvas.getContext("2d");

function mirrorWanted(on) {
  mir.wanted = on;
  if (on && !mir.ws) mirrorConnect();
  if (!on && mir.ws) { mir.ws.onclose = null; mir.ws.close(); mir.ws = null; }
}
function mirrorConnect() {
  clearTimeout(mir.retry);
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/screen`);
  ws.binaryType = "blob";
  mir.ws = ws;
  ws.onopen = () => sendHello();
  ws.onclose = () => { mir.ws = null; if (mir.wanted) { showMirStatus("RECONECTANDO…", ""); mir.retry = setTimeout(mirrorConnect, 1200); } };
  ws.onmessage = async (e) => {
    if (typeof e.data === "string") {
      const m = JSON.parse(e.data);
      if (m.t === "status") applyMirStatus(m);
      return;
    }
    try {
      const bmp = await createImageBitmap(e.data);
      if (mir.canvas.width !== bmp.width || mir.canvas.height !== bmp.height) {
        mir.canvas.width = bmp.width; mir.canvas.height = bmp.height;
      }
      mctx.drawImage(bmp, 0, 0);
      bmp.close();
      mir.frames++; mir.bytes += e.data.size;
    } catch {}
    if (ws.readyState === 1) ws.send('{"t":"ack"}');
  };
}
function msend(o) { if (mir.ws && mir.ws.readyState === 1) mir.ws.send(JSON.stringify(o)); }
function sendHello() {
  const r = mir.box.getBoundingClientRect(), dpr = Math.min(2, window.devicePixelRatio || 1);
  msend({ t: "hello", w: Math.round(r.width * dpr), h: Math.round(r.height * dpr) });
}
new ResizeObserver(() => sendHello()).observe(mir.box);

function showMirStatus(title, msg) { mir.status.hidden = false; $("b", mir.status).textContent = title; $("p", mir.status).textContent = msg; }
function applyMirStatus(m) {
  if (m.ok) { mir.status.hidden = true; mir.fitted = !!m.fitted; $("#mir-fit").classList.toggle("on", mir.fitted); return; }
  if (m.why === "minimizado") showMirStatus("DISCORD MINIMIZADO", "Restaure a janela do Discord no PC — minimizada o Windows não deixa capturar.");
  else showMirStatus("DISCORD NÃO ENCONTRADO", "Abra o Discord no PC. Ele aparece aqui sozinho.");
}
setInterval(() => {
  if (!mir.wanted) return;
  $("#mir-hud").textContent = `${mir.frames} fps · ${Math.round(mir.bytes / 1024)} KB/s`;
  mir.frames = 0; mir.bytes = 0;
}, 1000);

/* gestos: toque = clique · segurar = clique direito · arrastar = rolar */
(() => {
  const cv = mir.canvas;
  let p = null, longT = null, wheelAcc = 0, wheelT = 0;
  const norm = (e) => { const r = cv.getBoundingClientRect(); return { x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height, r }; };
  const ripple = (e, right) => {
    const r = mir.box.getBoundingClientRect(), d = document.createElement("i");
    d.className = "mir-ripple" + (right ? " r" : "");
    d.style.left = e.clientX - r.left + "px"; d.style.top = e.clientY - r.top + "px";
    mir.box.appendChild(d); setTimeout(() => d.remove(), 450);
  };
  cv.addEventListener("pointerdown", (e) => {
    try { cv.setPointerCapture(e.pointerId); } catch {}
    p = { id: e.pointerId, x0: e.clientX, y0: e.clientY, ly: e.clientY, mode: "tap", n: norm(e) };
    longT = setTimeout(() => {
      if (p && p.mode === "tap") { p.mode = "done"; buzz([10, 30, 10]); ripple(e, true); msend({ t: "rclick", x: p.n.x, y: p.n.y }); }
    }, 550);
  });
  cv.addEventListener("pointermove", (e) => {
    if (!p || e.pointerId !== p.id) return;
    if (p.mode === "tap" && Math.hypot(e.clientX - p.x0, e.clientY - p.y0) > 9) { p.mode = "scroll"; clearTimeout(longT); }
    if (p.mode !== "scroll") return;
    const n = norm(e);
    // arrasto como fração da altura da imagem; o PC converte para pixels reais da janela
    wheelAcc += (e.clientY - p.ly) / n.r.height;
    p.ly = e.clientY;
    const now = performance.now();
    if (now - wheelT > 30 && Math.abs(wheelAcc) > 0.002) {
      msend({ t: "wheel", x: p.n.x, y: p.n.y, ny: +wheelAcc.toFixed(4) });
      wheelAcc = 0; wheelT = now;
    }
  });
  const up = (e) => {
    if (!p || e.pointerId !== p.id) return;
    clearTimeout(longT);
    if (p.mode === "tap") { buzz(8); ripple(e, false); msend({ t: "tap", x: p.n.x, y: p.n.y }); }
    if (p.mode === "scroll" && Math.abs(wheelAcc) > 0.002) msend({ t: "wheel", x: p.n.x, y: p.n.y, ny: +wheelAcc.toFixed(4) });
    wheelAcc = 0; p = null;
  };
  cv.addEventListener("pointerup", up);
  cv.addEventListener("pointercancel", (e) => { clearTimeout(longT); p = null; });
  cv.addEventListener("contextmenu", (e) => e.preventDefault());
})();

/* ferramentas */
$("#mir-focus").addEventListener("click", () => {
  buzz(); document.body.classList.toggle("focus");
  $("#mir-focus").classList.toggle("on", document.body.classList.contains("focus"));
});
$("#mir-fit").addEventListener("click", () => { buzz(15); msend({ t: "fit", on: !mir.fitted }); });

const kbSheet = $("#kb-sheet"), kbInput = $("#kb-input");
$("#mir-kb").addEventListener("click", () => { buzz(); kbSheet.hidden = false; setTimeout(() => kbInput.focus(), 50); });
$("#kb-close").addEventListener("click", () => { kbInput.blur(); kbSheet.hidden = true; });
const kbSend = () => {
  const s = kbInput.value;
  if (!s) { msend({ t: "key", k: "enter" }); return; }
  buzz(12); msend({ t: "text", s, enter: true }); kbInput.value = "";
};
$("#kb-send").addEventListener("click", kbSend);
kbInput.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); kbSend(); } });
kbSheet.querySelectorAll("[data-key]").forEach((b) => b.addEventListener("click", () => { buzz(); msend({ t: "key", k: b.dataset.key }); }));

// liga o espelho só com a aba DISC aberta (poupa CPU do PC e bateria do celular)
document.querySelectorAll("#tabs button").forEach((b) =>
  b.addEventListener("click", () => {
    const on = b.dataset.page === "dsc";
    mirrorWanted(on);
    if (!on && document.body.classList.contains("focus")) { document.body.classList.remove("focus"); $("#mir-focus").classList.remove("on"); }
  })
);

/* ============================================================ sistema */
const fmtRate = (b) => (b > 1e6 ? (b / 1e6).toFixed(1) + "M" : b > 1e3 ? Math.round(b / 1e3) + "K" : b + "B");
const heat = (p) => (p > 85 ? "var(--red)" : p > 65 ? "var(--amber)" : "var(--live)");
function applySys(s) {
  $("#cpu").textContent = Math.round(s.cpu) + "%";
  $("#ram").textContent = Math.round(s.ram) + "%";
  Object.assign($("#cpu-bar").style, { width: s.cpu + "%", background: heat(s.cpu) });
  Object.assign($("#ram-bar").style, { width: s.ram + "%", background: heat(s.ram) });
  $("#down").textContent = fmtRate(s.down);
  $("#up").textContent = fmtRate(s.up);
  last_sys = s;
  pushHist(s);
  renderTelemetry(s);
}
let last_sys = null;

/* ============================================================ telemetria */
const HIST_MAX = 120;
let hist = [];
const tempHeat = (t) => (t == null ? "var(--engrave)" : t >= 85 ? "var(--red)" : t >= 70 ? "var(--amber)" : "var(--live)");
const fpsHeat = (f) => (f >= 100 ? "var(--live)" : f >= 55 ? "var(--text)" : f >= 30 ? "var(--amber)" : "var(--red)");

function applyHist(v) { hist = v.slice(-HIST_MAX); }
function pushHist(s) {
  const g = s.gpu || {}, f = s.fps || {};
  hist.push({ cpu: s.cpu, ct: s.cpu_temp, gpu: g.load, gt: g.temp, ram: s.ram, fps: f.fps });
  if (hist.length > HIST_MAX) hist.shift();
}

const inst = (id) => {
  const root = $("#inst-" + id);
  const f = {};
  root.querySelectorAll("[data-f]").forEach((el) => (f[el.dataset.f] = el));
  return { root, f };
};
const I = { cpu: inst("cpu"), gpu: inst("gpu"), fps: inst("fps") };

/* marcas do mostrador (desenhadas uma vez) */
document.querySelectorAll(".gauge .ticks").forEach((g) => {
  const cx = 60, cy = 58;
  for (let i = 0; i <= 20; i++) {
    const a = ((150 + (240 * i) / 20) * Math.PI) / 180;
    const major = i % 5 === 0;
    const r1 = 52, r2 = major ? 57 : 55;
    const l = document.createElementNS("http://www.w3.org/2000/svg", "line");
    l.setAttribute("x1", cx + r1 * Math.cos(a)); l.setAttribute("y1", cy + r1 * Math.sin(a));
    l.setAttribute("x2", cx + r2 * Math.cos(a)); l.setAttribute("y2", cy + r2 * Math.sin(a));
    if (major) l.classList.add("major");
    g.appendChild(l);
  }
});

function setGauge(x, load, temp) {
  const r = x.root;
  r.style.setProperty("--heat", tempHeat(temp));
  $(".arc-load", r).style.strokeDasharray = `${Math.max(0, Math.min(100, load || 0))} 100`;
  const at = $(".arc-temp", r), al = $(".arc-load", r);
  at.style.strokeDasharray = `${temp == null ? 0 : Math.max(0, Math.min(100, temp))} 100`;
  at.style.opacity = temp == null ? 0 : 1;           // sem isso a ponta arredondada vira um pontinho
  al.style.opacity = load ? 1 : 0;
  x.f.load.textContent = load == null ? "--" : Math.round(load);
  x.f.temp.classList.toggle("off", temp == null);
}

function renderTelemetry(s) {
  if (!$("#page-pc").classList.contains("on")) return; // economiza bateria fora da aba
  /* CPU */
  const c = I.cpu;
  c.f.model.textContent = s.cpu_name || "CPU";
  setGauge(c, s.cpu, s.cpu_temp);
  c.f.temp.textContent = s.cpu_temp != null ? Math.round(s.cpu_temp) + "°C" : s.lhm ? "--°" : "SEM SENSOR";
  if (s.cpu_clock) {
    c.f.clock.textContent = (s.cpu_clock / 1000).toFixed(2) + " GHz";
    c.f["clock-l"].textContent = s.cpu_clock_est ? "CLOCK BASE" : "CLOCK";
  }
  c.f.ram.textContent = `${s.ram_used}/${Math.round(s.ram_total)} GB`;
  const cores = c.f.cores;
  if (cores.children.length !== (s.cores || []).length) {
    cores.replaceChildren(...(s.cores || []).map(() => { const i = document.createElement("i"); i.appendChild(document.createElement("b")); return i; }));
  }
  (s.cores || []).forEach((v, i) => { const b = cores.children[i].firstChild; b.style.height = v + "%"; b.classList.toggle("hi", v > 80); });
  drawSpark(c.f.spark, "cpu", "ct");

  /* GPU */
  const g = I.gpu, gd = s.gpu;
  if (gd) {
    g.f.model.textContent = gd.name;
    setGauge(g, gd.load, gd.temp);
    g.f.temp.textContent = gd.temp != null ? gd.temp + "°C" : "--°";
    g.f.vram.textContent = `${gd.vram?.toFixed(1)}/${gd.vram_total} GB`;
    g.f["vram-bar"].style.width = (100 * gd.vram) / gd.vram_total + "%";
    const unit = (v, u) => (v != null ? `${v}<small>${u}</small>` : "--");
    g.f.power.innerHTML = unit(gd.power, "W");
    g.f.clock.innerHTML = unit(gd.clock, "MHz");
    g.f.fan.innerHTML = unit(gd.fan, "%");
  } else g.f.model.textContent = "NÃO DETECTADA";
  drawSpark(g.f.spark, "gpu", "gt");

  /* FPS (estado vem junto; números rápidos vêm em msg 'fps') */
  applyFps(s.fps || {}, true);
  drawSpark(I.fps.f.spark, "fps", null, 165);
}

const FPS_MSG = {
  missing: ["FPS DESLIGADO", "Coloque o PresentMon na pasta tools do deck"],
  admin: ["SEM PERMISSÃO", "Libere o grupo de log de desempenho e saia/entre no Windows"],
  starting: ["INICIANDO…", "Conectando ao PresentMon"],
  error: ["ERRO NO PRESENTMON", ""],
  ok: ["SEM JOGO", "Abra um jogo — o FPS aparece sozinho"],
};
function applyFps(f, fromSys = false) {
  const x = I.fps;
  const live = f.status === "ok" && f.fps != null;
  if (fromSys && live) return; // os números rápidos chegam pela msg 'fps'
  x.root.classList.toggle("live", live);
  if (!live) {
    const [t, m] = FPS_MSG[f.status] || FPS_MSG.error;
    x.f["off-title"].textContent = t;
    x.f["off-msg"].textContent = f.status === "error" ? (f.error || "").slice(0, 90) : m;
    x.f.app.textContent = "—";
    return;
  }
  if (!$("#page-pc").classList.contains("on")) return;
  x.root.style.setProperty("--heat", fpsHeat(f.fps));
  x.f.fps.textContent = f.fps;
  x.f.app.textContent = f.app || "";
  x.f.low1.textContent = f.low1;
  x.f.ft.textContent = f.frametime != null ? f.frametime.toFixed(1) + " ms" : "--";
  drawFrames(x.f.frames, f.recent || []);
}

/* ---- canvas */
function fitCanvas(cv) {
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth, h = cv.clientHeight;
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
    cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
  }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return [ctx, w, h];
}

function drawSpark(cv, key, tempKey, max = 100) {
  const [ctx, w, h] = fitCanvas(cv);
  if (!w || !h) return;
  const pad = 3, H = h - pad * 2;
  const xAt = (i) => w - ((HIST_MAX - 1 - i - (HIST_MAX - hist.length)) * w) / (HIST_MAX - 1);
  const y = (v) => pad + H - (Math.min(max, Math.max(0, v)) / max) * H;
  // grade
  ctx.strokeStyle = "#1d2024"; ctx.lineWidth = 1;
  for (const g of [0.25, 0.5, 0.75]) { ctx.beginPath(); ctx.moveTo(0, pad + H * g + 0.5); ctx.lineTo(w, pad + H * g + 0.5); ctx.stroke(); }
  const line = (k, color, fill) => {
    const pts = hist.map((p, i) => [xAt(i), p[k]]).filter((p) => p[1] != null);
    if (pts.length < 2) return;
    ctx.beginPath();
    pts.forEach(([x, v], i) => (i ? ctx.lineTo(x, y(v)) : ctx.moveTo(x, y(v))));
    ctx.strokeStyle = color; ctx.lineWidth = 1.5; ctx.lineJoin = "round"; ctx.stroke();
    if (fill) {
      ctx.lineTo(pts[pts.length - 1][0], h); ctx.lineTo(pts[0][0], h); ctx.closePath();
      const gr = ctx.createLinearGradient(0, 0, 0, h);
      gr.addColorStop(0, fill); gr.addColorStop(1, "transparent");
      ctx.fillStyle = gr; ctx.fill();
    }
  };
  if (tempKey) {
    const lastT = [...hist].reverse().find((p) => p[tempKey] != null)?.[tempKey];
    line(tempKey, lastT >= 85 ? "#ff3b30" : lastT >= 70 ? "#ffb020" : "#3ddc84", null);
  }
  line(key, "#d8dce2", "rgba(216,220,226,.16)");
}

function drawFrames(cv, frames) {
  const [ctx, w, h] = fitCanvas(cv);
  if (!w || !frames.length) return;
  const n = frames.length, bw = w / 90;
  const sorted = [...frames].sort((a, b) => a - b);
  const median = sorted[Math.floor(n / 2)] || 16;
  const top = Math.max(median * 2.5, 20);
  frames.forEach((ft, i) => {
    const bh = Math.max(1, (Math.min(ft, top) / top) * (h - 2));
    const spike = ft > median * 1.6;
    ctx.fillStyle = spike ? "#ff4d1a" : "rgba(216,220,226,.55)";
    ctx.fillRect(w - (n - i) * bw, h - bh, Math.max(1, bw - 1), bh);
  });
  // linha da mediana
  const my = h - (median / top) * (h - 2);
  ctx.strokeStyle = "rgba(61,220,132,.6)"; ctx.setLineDash([3, 3]);
  ctx.beginPath(); ctx.moveTo(0, my); ctx.lineTo(w, my); ctx.stroke(); ctx.setLineDash([]);
}

// ao entrar na aba PC, redesenha na hora
document.querySelector('#tabs [data-page="pc"]').addEventListener("click", () => {
  requestAnimationFrame(() => last_sys && renderTelemetry(last_sys));
});
function tickClock() {
  const d = new Date();
  $("#clock").textContent = d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
}
setInterval(tickClock, 5000); tickClock();

connect();
