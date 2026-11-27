/* NirmaanNetra field app — Talati only, offline-first.
 *
 * Each site follows a fixed sequence (14 steps). At every step the Talati takes 3 photos — three sides of the site —
 * at the step's target point and uploads them TOGETHER. The TDO/DDO approves the set (next step unlocks) or asks to
 * re-take only some photos, with an instruction. Sets are queued in IndexedDB when offline and uploaded as one unit.
 */
(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const $$ = (s) => Array.from(document.querySelectorAll(s));
  const SIDES = [1, 2, 3];
  const GOOD_ACC = 50;  // metres: above this the distance is not trustworthy
  const state = { lang: localStorage.getItem("nn_lang") || "gu", works: [], contacts: [], work: null, slots: {}, pos: null,
                  stream: null, syncing: false, gpsState: null, camState: null, watchId: null, history: [], notes: [], lastUnread: -1,
                  histFilter: localStorage.getItem("nn_hist") || "work", demo: new URLSearchParams(location.search).has("demo") };
  const T = (k, a, b) => ((I18N[state.lang] && I18N[state.lang][k]) || I18N.en[k] || k).replace("{a}", a).replace("{b}", b).replace("{n}", a);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  // ---------------------------------------------------------------- IndexedDB (queued sets + cache)
  const DB = { db: null };
  DB.open = () => new Promise((res, rej) => {
    const r = indexedDB.open("nirmaannetra", 3);
    r.onupgradeneeded = () => {
      const d = r.result;
      if (d.objectStoreNames.contains("queue")) d.deleteObjectStore("queue");  // v3: queue holds whole 3-photo sets
      d.createObjectStore("queue", { keyPath: "uuid" });
      if (!d.objectStoreNames.contains("kv")) d.createObjectStore("kv");
    };
    r.onsuccess = () => { DB.db = r.result; res(); };
    r.onerror = () => rej(r.error);
  });
  const tx = (store, mode, fn) => new Promise((res, rej) => {
    const t = DB.db.transaction(store, mode); const out = fn(t.objectStore(store));
    t.oncomplete = () => res(out && out.result !== undefined ? out.result : out); t.onerror = () => rej(t.error);
  });
  const qPut = (i) => tx("queue", "readwrite", (s) => s.put(i));
  const qDel = (u) => tx("queue", "readwrite", (s) => s.delete(u));
  const qMine = async () => (await tx("queue", "readonly", (s) => s.getAll())).filter((i) => !i.owner || i.owner === NN.user);
  const kvSet = (k, v) => tx("kv", "readwrite", (s) => s.put(v, k));
  const kvGet = (k) => tx("kv", "readonly", (s) => s.get(k));

  // ---------------------------------------------------------------- helpers
  function toast(msg, ms = 2800) { const t = $("#toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove("show"), ms); }
  const uuid = () => (crypto.randomUUID && crypto.randomUUID()) || "u" + Date.now() + Math.random().toString(16).slice(2);
  function haversine(a, b, c, d) {
    const R = 6371000, r = Math.PI / 180, dp = (c - a) * r, dl = (d - b) * r;
    const x = Math.sin(dp / 2) ** 2 + Math.cos(a * r) * Math.cos(c * r) * Math.sin(dl / 2) ** 2;
    return 2 * R * Math.asin(Math.sqrt(x));
  }
  function distToAlignment(w, lat, lng) {  // same maths as the server (local metric frame, clamp to segment)
    const R = 6371000, r = Math.PI / 180, c = Math.cos(w.sanctioned_lat * r);
    const px = (lng - w.sanctioned_lng) * r * R * c, py = (lat - w.sanctioned_lat) * r * R;
    const bx = (w.end_lng - w.sanctioned_lng) * r * R * c, by = (w.end_lat - w.sanctioned_lat) * r * R;
    const L2 = bx * bx + by * by, t = L2 ? Math.max(0, Math.min(1, (px * bx + py * by) / L2)) : 0;
    return Math.hypot(px - t * bx, py - t * by);
  }
  function distToTarget(w, lat, lng) {
    const tg = w.step.target || {};
    if (tg.kind === "alignment") return distToAlignment(w, lat, lng);
    return haversine(lat, lng, tg.lat ?? w.sanctioned_lat, tg.lng ?? w.sanctioned_lng);
  }
  function sunAltitude(lat, lng, date) {
    const doy = Math.floor((Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate()) - Date.UTC(date.getUTCFullYear(), 0, 0)) / 864e5);
    const hour = date.getUTCHours() + date.getUTCMinutes() / 60, g = 2 * Math.PI / 365 * (doy - 1 + (hour - 12) / 24);
    const decl = 0.006918 - 0.399912 * Math.cos(g) + 0.070257 * Math.sin(g) - 0.006758 * Math.cos(2 * g) + 0.000907 * Math.sin(2 * g) - 0.002697 * Math.cos(3 * g) + 0.00148 * Math.sin(3 * g);
    const eq = 229.18 * (0.000075 + 0.001868 * Math.cos(g) - 0.032077 * Math.sin(g) - 0.014615 * Math.cos(2 * g) - 0.040849 * Math.sin(2 * g));
    const ha = ((hour * 60 + eq + 4 * lng) / 4 - 180) * Math.PI / 180, la = lat * Math.PI / 180;
    const cz = Math.sin(la) * Math.sin(decl) + Math.cos(la) * Math.cos(decl) * Math.cos(ha);
    return 90 - Math.acos(Math.max(-1, Math.min(1, cz))) * 180 / Math.PI;
  }
  // quick on-phone check of a captured photo: brightness + sharpness (Laplacian variance on a 320 px copy)
  function quickQuality(canvas) {
    const w = 320, h = Math.round(320 * canvas.height / canvas.width), c = document.createElement("canvas"); c.width = w; c.height = h;
    const x = c.getContext("2d"); x.drawImage(canvas, 0, 0, w, h);
    const d = x.getImageData(0, 0, w, h).data, g = new Float32Array(w * h);
    let sum = 0;
    for (let i = 0; i < w * h; i++) { g[i] = 0.299 * d[i * 4] + 0.587 * d[i * 4 + 1] + 0.114 * d[i * 4 + 2]; sum += g[i]; }
    let m = 0, m2 = 0, n = 0;
    for (let yy = 1; yy < h - 1; yy++) for (let xx = 1; xx < w - 1; xx++) {
      const i = yy * w + xx, l = g[i - 1] + g[i + 1] + g[i - w] + g[i + w] - 4 * g[i]; m += l; m2 += l * l; n++;
    }
    const lapVar = m2 / n - (m / n) ** 2, mean = sum / (w * h);
    return { dark: mean < 50, blurry: lapVar < 25, mean, lapVar };
  }
  const stepName = (s) => s && s.stage ? `${T("st_" + s.stage)} · ${T("pos_" + s.position)}` : "";
  function goText(w) {
    const p = w.step.position;
    if (p === "closeup") return T("go_close");
    if (w.end_lat == null) return T("go_site");
    return T("go_" + p);
  }

  // ---------------------------------------------------------------- language
  function applyLang() {
    document.documentElement.lang = state.lang;
    $$("[data-i18n]").forEach((el) => (el.textContent = T(el.dataset.i18n)));
    $("#lang").value = state.lang;
    renderWorkSelect(); renderStep(); updateGuide(); renderHistory(); renderNotes(); renderContacts();
  }

  // ---------------------------------------------------------------- network
  function setNet() {
    const on = navigator.onLine, b = $("#netBadge");
    b.className = "net " + (on ? "on" : "off"); b.textContent = "● " + T(on ? "online" : "offline");
    if (on) { syncQueue(); loadNotes(); }
  }
  window.addEventListener("online", setNet); window.addEventListener("offline", setNet);

  // ---------------------------------------------------------------- sites
  async function loadWorks() {
    try {
      const r = await fetch("/api/works/", { credentials: "same-origin" });
      if (r.status === 401 || r.status === 403 || r.redirected) { location.href = "/accounts/login/?next=/field/"; return; }
      const d = await r.json(); state.works = d.works; state.contacts = d.contacts;
      await kvSet("works", d);
    } catch (e) { const d = (await kvGet("works")) || { works: [], contacts: [] }; state.works = d.works; state.contacts = d.contacts; }
    const keep = state.work && state.works.find((w) => w.work_id === state.work.work_id);
    const last = localStorage.getItem("nn_work");
    state.work = keep || state.works.find((w) => w.work_id === last) || state.works.find((w) => w.step.state !== "done") || state.works[0] || null;
    renderWorkSelect(); renderStep(); renderContacts();
  }
  function stateIcon(w) { return { capture: "📷", waiting: "⏳", recapture: "⚠", done: "✅" }[w.step.state] || ""; }
  function renderWorkSelect() {
    const sel = $("#workSel");
    if (!state.works.length) { sel.innerHTML = `<option>${T("no_sites")}</option>`; sel.disabled = true; return; }
    sel.disabled = false;
    sel.innerHTML = state.works.map((w) => `<option value="${w.work_id}">${stateIcon(w)} ${w.work_id} · ${esc(w.title)} — ${esc(state.lang === "gu" && w.village_gu ? w.village_gu : w.village)}</option>`).join("");
    if (state.work) sel.value = state.work.work_id;
  }

  // ---------------------------------------------------------------- step card (what to do now)
  async function localQueued(w) { return (await qMine()).find((q) => q.work_id === w.work_id && q.seq === w.step.seq); }
  async function renderStep() {
    const card = $("#stepCard"), box = $("#captureBox"), w = state.work;
    if (!w) {
      card.innerHTML = `<div class="card-soft warn">${T("no_sites_hint")}</div>${contactHtml(true)}`; box.classList.add("d-none"); return;
    }
    $("#hdrSub").textContent = `${w.work_id} · ${state.lang === "gu" && w.village_gu ? w.village_gu : w.village}`;
    const s = w.step, q = await localQueued(w);
    const pct = Math.round(100 * Math.min(s.seq, s.total) / s.total);
    let head = `<div class="d-flex justify-content-between small text-secondary"><span>${T("step_of", Math.min(s.seq + 1, s.total), s.total)}</span><span>${esc(w.work_type)}</span></div>
      <div class="progress my-1" style="height:6px"><div class="progress-bar bg-success" style="width:${pct}%"></div></div>`;
    if (s.state === "done") {
      card.innerHTML = head + `<div class="card-soft good"><b>✅ ${T("done_title")}</b><div class="small">${T("done_body")}</div></div>`; box.classList.add("d-none"); return;
    }
    head += `<div class="step-name">${stepName(s)}</div>`;
    if (q) {
      card.innerHTML = head + `<div class="card-soft warn"><b>📦 ${T("queued_title")}</b><div class="small">${T("queued_body")}</div></div>`; box.classList.add("d-none"); return;
    }
    if (s.state === "waiting") {
      card.innerHTML = head + `<div class="card-soft info"><b>⏳ ${T("waiting_title")}</b><div class="small">${T("waiting_body")}</div></div>${contactHtml(true)}`;
      box.classList.add("d-none"); return;
    }
    let extra = `<div class="small"><i class="bi bi-signpost"></i> ${goText(w)}</div><div class="small text-secondary">${T("take3")}</div>`;
    const sun = sunAltitude(state.pos ? state.pos.lat : w.sanctioned_lat, state.pos ? state.pos.lng : w.sanctioned_lng, new Date());
    if (sun < -4) extra = `<div class="card-soft bad small">🌙 ${T("night_warn")}</div>` + extra;
    if (s.state === "recapture") {
      extra = `<div class="card-soft bad"><b>⚠ ${T("recap_title")}</b>
        <div class="small mt-1">“${esc(s.instruction)}” <span class="text-secondary">— ${esc(s.reviewed_by || "TDO")}</span></div>
        <div class="small mt-1">${T("recap_which")}: <b>${s.sides.map((k) => T("side") + " " + k).join(", ")}</b></div></div>` + extra;
    }
    card.innerHTML = head + extra;
    box.classList.remove("d-none");
    renderSlots(); updateGuide();
  }
  function neededSides() { const w = state.work; return w && w.step.state === "recapture" ? w.step.sides : SIDES; }
  function renderSlots() {
    const need = neededSides();
    $("#slots").innerHTML = SIDES.map((k) => {
      const sl = state.slots[k], needed = need.includes(k);
      if (!needed) return `<div class="slot kept"><span>${T("side")} ${k}</span><b>${T("kept")}</b></div>`;
      return sl ? `<div class="slot filled ${sl.warn ? "warn" : ""}"><img src="${sl.url}"><span>${T("side")} ${k}</span>${sl.warn ? `<b class="slot-warn">⚠ ${T("q_" + sl.warn)}</b>` : ""}<button data-retake="${k}">${T("retake_slot")}</button></div>`
                : `<div class="slot empty ${nextSide() === k ? "next" : ""}"><span>${T("side")} ${k}</span><i class="bi bi-camera"></i></div>`;
    }).join("");
    $$("[data-retake]").forEach((b) => b.onclick = () => { URL.revokeObjectURL(state.slots[b.dataset.retake].url); delete state.slots[b.dataset.retake]; renderSlots(); });
    const done = need.every((k) => state.slots[k]);
    $("#uploadBtn").disabled = !done;
    $("#uploadTxt").textContent = state.work && state.work.step.state === "recapture" ? T("upload_retake") : T("upload_set");
    $("#shutter").disabled = done || !state.work;
  }
  function nextSide() { return neededSides().find((k) => !state.slots[k]); }

  // ---------------------------------------------------------------- camera
  async function startCamera() {
    if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { state.camState = "insecure"; renderPerm(); return; }
    try {
      state.stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" }, width: { ideal: 1600 }, height: { ideal: 1200 } }, audio: false });
      $("#video").srcObject = state.stream; state.camState = "granted";
    } catch (e) {
      state.stream = null; state.camState = (e && (e.name === "NotAllowedError" || e.name === "SecurityError")) ? "denied" : "unavailable";
    }
    renderPerm();
  }
  function watermark(ctx, W, H, m) {
    const lines = [`${m.work_id} · ${stepName(state.work.step)} · ${T("side")} ${m.side}`,
                   m.lat != null ? `${m.lat.toFixed(6)}N ${m.lng.toFixed(6)}E ±${Math.round(m.acc)}m` : "GPS —", new Date(m.ts).toLocaleString("en-IN")];
    const fs = Math.max(14, Math.round(W / 50)); ctx.font = `700 ${fs}px system-ui`;
    const h = fs * 1.35 * lines.length + 12;
    ctx.fillStyle = "rgba(0,0,0,.55)"; ctx.fillRect(0, H - h, W, h);
    ctx.fillStyle = "#fff"; lines.forEach((l, i) => ctx.fillText(l, 10, H - h + 8 + fs * (i + 1) * 1.3));
  }
  function capture() {
    const k = nextSide(); if (!k || !state.work) return;
    if (!state.pos) toast(T("no_gps_warn"), 3500);
    if (!state.stream) { $("#fallbackInput").click(); return; }
    const v = $("#video"), c = $("#snap"), W = v.videoWidth || 1280, H = v.videoHeight || 960, sc = Math.min(1, 1600 / W);
    c.width = Math.round(W * sc); c.height = Math.round(H * sc);
    c.getContext("2d").drawImage(v, 0, 0, c.width, c.height);
    keepShot(c, k, true);
  }
  function keepShot(canvas, k, inApp) {
    const p = state.pos, ts = Date.now();
    const meta = { work_id: state.work.work_id, side: k, ts, lat: p ? p.lat : null, lng: p ? p.lng : null, acc: p ? p.acc : null, in_app: inApp };
    const qq = quickQuality(canvas);   // before the watermark is drawn
    watermark(canvas.getContext("2d"), canvas.width, canvas.height, meta);
    canvas.toBlob((blob) => {
      state.slots[k] = { blob, meta, url: URL.createObjectURL(blob), warn: qq.dark ? "dark" : (qq.blurry ? "blurry" : "") };
      renderSlots(); flash();
      if (qq.dark || qq.blurry) toast(T(qq.dark ? "warn_dark" : "warn_blurry"), 4500);
    }, "image/jpeg", 0.88);
  }
  function flash() { const c = $(".cam-wrap"); c.classList.add("flash"); setTimeout(() => c.classList.remove("flash"), 180); }
  $("#fallbackInput").addEventListener("change", (e) => {
    const f = e.target.files[0], k = nextSide(); if (!f || !k) return;
    const fresh = Date.now() - f.lastModified < 2 * 60 * 1000;  // just taken with the phone camera, not an old gallery photo
    const img = new Image(); img.onload = () => {
      const c = $("#snap"), s = Math.min(1, 1600 / img.width); c.width = img.width * s; c.height = img.height * s;
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height); keepShot(c, k, fresh);
    }; img.src = URL.createObjectURL(f); e.target.value = "";
  });

  // ---------------------------------------------------------------- GPS & permissions
  async function checkGpsPermission() {
    if (!("geolocation" in navigator)) { state.gpsState = "unsupported"; return renderPerm(); }
    if (!window.isSecureContext) { state.gpsState = "insecure"; return renderPerm(); }
    let st = "prompt";
    try { const q = await navigator.permissions.query({ name: "geolocation" }); st = q.state;
      q.onchange = () => { state.gpsState = q.state; if (q.state === "granted") startGps(); renderPerm(); }; } catch (e) { /* old Safari */ }
    state.gpsState = st; if (st === "granted") startGps(); renderPerm();
  }
  function requestGps() {
    state.gpsState = "asking"; renderPerm();
    navigator.geolocation.getCurrentPosition((p) => { onPos(p); startGps(); }, onGpsErr, { enableHighAccuracy: true, timeout: 25000, maximumAge: 0 });
  }
  function startGps() {
    if (state.watchId != null || !navigator.geolocation) return;
    state.watchId = navigator.geolocation.watchPosition(onPos, onGpsErr, { enableHighAccuracy: true, maximumAge: 3000, timeout: 30000 });
  }
  function onPos(p) {
    if ($("#demoGps").checked) return;
    state.gpsState = "granted"; state.pos = { lat: p.coords.latitude, lng: p.coords.longitude, acc: p.coords.accuracy, demo: false };
    updateGuide(); renderPerm();
  }
  function onGpsErr(e) {
    state.gpsState = e.code === 1 ? "denied" : (e.code === 2 ? "off" : "timeout");
    if (e.code === 1 && state.watchId != null) { navigator.geolocation.clearWatch(state.watchId); state.watchId = null; }
    if (e.code === 3 && state.watchId == null) startGps();
    updateGuide(); renderPerm();
  }
  function renderPerm() {
    const box = $("#permBanner"), demo = $("#demoGps").checked, msgs = [], btns = [], g = state.gpsState, c = state.camState;
    if (!demo && g && g !== "granted") {
      const m = { insecure: "perm_insecure", unsupported: "perm_unsupported", denied: "perm_denied", off: "gps_off", timeout: "gps_timeout", asking: "perm_asking" }[g] || "perm_loc_why";
      msgs.push("📍 " + T(m));
      if (["denied", "off", "timeout"].includes(g)) btns.push(["gps", T("perm_retry")]); else if (!["insecure", "unsupported", "asking"].includes(g)) btns.push(["gps", T("perm_allow_loc")]);
    }
    if (c === "denied") { msgs.push("📷 " + T("cam_denied2")); btns.push(["cam", T("perm_allow_cam")]); }
    else if (c === "unavailable") { msgs.push("📷 " + T("cam_unavail")); btns.push(["cam", T("perm_allow_cam")]); }
    else if (c === "insecure" && g !== "insecure") msgs.push("🔒 " + T("perm_insecure"));
    box.classList.toggle("d-none", !msgs.length);
    box.innerHTML = msgs.map((m) => `<div>${m}</div>`).join("") + (btns.length ? `<div class="mt-1 d-flex gap-2 flex-wrap">${btns.map(([k, l]) => `<button class="btn btn-sm btn-light fw-bold" data-perm="${k}">${l}</button>`).join("")}</div>` : "");
    $$("[data-perm]").forEach((b) => b.onclick = () => (b.dataset.perm === "gps" ? requestGps() : startCamera()));
  }
  function demoPos() {
    const w = state.work; if (!w || !w.step.target) return;
    const t = w.step.target, j = () => (Math.random() - 0.5) * 0.00016;
    const lat = t.lat ?? (w.sanctioned_lat + (w.end_lat - w.sanctioned_lat) * 0.4), lng = t.lng ?? (w.sanctioned_lng + (w.end_lng - w.sanctioned_lng) * 0.4);
    state.pos = { lat: lat + j(), lng: lng + j(), acc: 6 + Math.random() * 3, demo: true }; updateGuide();
  }
  function updateGuide() {
    const chip = $("#gpsChip"), g = $("#guide"), w = state.work, p = state.pos;
    if (!p) {
      const bad = ["denied", "insecure", "off", "unsupported"].includes(state.gpsState);
      chip.className = "gps-chip" + (bad ? " bad" : ""); chip.innerHTML = `<i class="bi bi-geo-alt"></i> ${bad ? T("gps_none") : T("gps_wait")}`; g.textContent = ""; return;
    }
    chip.innerHTML = `<i class="bi bi-geo-alt-fill"></i> GPS ±${Math.round(p.acc)} ${T("m")}${p.demo ? " (demo)" : ""}`;
    if (!w || !w.step || !w.step.stage) { chip.className = "gps-chip"; g.textContent = ""; return; }
    if (p.acc > GOOD_ACC) { chip.className = "gps-chip bad"; g.textContent = T("gps_weak", Math.round(p.acc)); return; }
    const d = distToTarget(w, p.lat, p.lng), ok = d <= w.geofence_m;
    chip.className = "gps-chip " + (ok ? "ok" : "bad");
    const where = w.step.target && w.step.target.kind === "alignment" ? "" : ` (${T("pos_" + w.step.position)})`;
    g.textContent = `${d >= 1000 ? (d / 1000).toFixed(1) + " km" : Math.round(d) + " " + T("m")} ${T("from_target")}${where} · ${ok ? T("inside") : T("outside")}`;
  }
  setInterval(() => { $("#timeChip").textContent = new Date().toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }); }, 1000);

  // ---------------------------------------------------------------- upload a set (queued, then synced)
  async function queueSet() {
    const w = state.work, need = neededSides();
    if (!need.every((k) => state.slots[k])) { toast(T("need_all")); return; }
    const item = { uuid: uuid(), owner: NN.user, work_id: w.work_id, seq: w.step.seq, label: stepName(w.step), created: Date.now(), tries: 0, sides: {} };
    for (const k of need) { const s = state.slots[k]; item.sides[k] = { blob: s.blob, ...s.meta, captured_at: new Date(s.meta.ts).toISOString() }; URL.revokeObjectURL(s.url); }
    state.slots = {};
    await qPut(item); toast(T("saved_offline"));
    await renderStep(); renderPending(); renderHistory(); syncQueue();
  }
  async function syncQueue() {
    if (state.syncing || !navigator.onLine) return;
    state.syncing = true;
    let changed = false;
    try {
      for (const it of await qMine()) {
        const fd = new FormData();
        fd.append("work_id", it.work_id); fd.append("seq", it.seq); fd.append("client_uuid", it.uuid);
        for (const [k, s] of Object.entries(it.sides)) {
          fd.append(`image_${k}`, s.blob, `${it.work_id}_${it.seq}_${k}.jpg`); fd.append(`captured_at_${k}`, s.captured_at); fd.append(`in_app_${k}`, s.in_app ? "true" : "false");
          if (s.lat != null) { fd.append(`lat_${k}`, s.lat); fd.append(`lng_${k}`, s.lng); fd.append(`accuracy_${k}`, s.acc); }
        }
        try {
          const r = await fetch("/api/submissions/", { method: "POST", body: fd, credentials: "same-origin", headers: { "X-CSRFToken": NN.csrf } });
          if (r.ok) {
            const d = await r.json(); await qDel(it.uuid); changed = true;
            toast(`${it.work_id} · ${it.label}: ${T("uploaded")} · ${d.ai_flagged ? "⚠ " + T("flagged") : "✓ " + T("verified")}`, 3500);
          } else if (r.status >= 400 && r.status < 500 && ![408, 429].includes(r.status)) {
            const d = await r.json().catch(() => ({}));
            it.tries++; it.error = d.detail || String(r.status); await qPut(it); toast(`${it.work_id}: ${it.error}`, 6000);
            if (r.status === 409) { await qDel(it.uuid); changed = true; }  // step moved on (e.g. already uploaded) — drop the stale set
          } else throw new Error(r.status);
        } catch (e) { it.tries++; await qPut(it); break; }  // network dropped: retry later
      }
    } finally { state.syncing = false; renderPending(); if (changed) { await loadWorks(); loadHistory(); } }
  }
  async function renderPending() {
    const n = (await qMine()).length;
    $("#pendingBar").classList.toggle("d-none", !n); $("#pendingTxt").textContent = n ? T("pending_up", n) : "";
  }

  // ---------------------------------------------------------------- history
  async function loadHistory() {
    let items = null;
    if (navigator.onLine) {
      try {
        const r = await fetch("/api/history/", { credentials: "same-origin" });
        if (r.ok) {
          items = await r.json(); await kvSet("history", items);
          if (window.caches) caches.open("nirmaannetra-v6").then((c) => Promise.all(items.map((h) => h.thumb).filter(Boolean).map((u) => c.match(u).then((m) => m || c.add(u).catch(() => null)))));
        }
      } catch (e) { /* offline */ }
    }
    state.history = items || (await kvGet("history")) || []; renderHistory();
  }
  async function renderHistory() {
    const box = $("#historyList"); if (!box) return;
    const queued = [];
    for (const it of await qMine()) for (const [k, s] of Object.entries(it.sides))
      queued.push({ local: true, work_id: it.work_id, step: it.label, side: +k, captured_at: s.captured_at, lat: s.lat, lng: s.lng, accuracy: s.acc, src: URL.createObjectURL(s.blob) });
    let all = queued.concat(state.history.map((h) => ({ ...h, src: h.thumb || h.image })));
    if (state.histFilter === "work" && state.work) all = all.filter((h) => h.work_id === state.work.work_id);
    $$("#histFilter button").forEach((b) => b.classList.toggle("sel", b.dataset.f === state.histFilter));
    $("#histCount").textContent = `${all.length} 📷`;
    if (!all.length) { box.innerHTML = `<div class="text-secondary small p-2">${T("hist_empty")}</div>`; return; }
    const groups = {};
    all.forEach((h) => { const key = `${h.work_id} · ${h.local ? h.step : (state.lang === "en" ? h.step : h.step_gu || h.step)}`; (groups[key] = groups[key] || []).push(h); });
    state.histShown = all; let i = 0;
    box.innerHTML = Object.entries(groups).map(([g, hs]) => {
      const st = hs[0].local ? T("waiting_upload") : ({ approved: "✓ " + T("approved"), pending: "⏳ " + T("to_review"), recapture: "⚠ " + T("retake_asked") }[hs[0].set_status] || "");
      return `<div class="hist-day d-flex justify-content-between"><span>${esc(g)}</span><span>${st}</span></div><div class="hist-grid">` + hs.map((h) => {
        const idx = i++, cls = h.local ? "wait" : h.superseded ? "old" : (h.officer_flag || h.decision === "flagged" ? "bad" : "ok");
        const badge = h.local ? "⏳" : h.superseded ? T("replaced") : h.officer_flag ? "⚠ " + T("retake_slot") : (h.decision === "flagged" ? "⚠" : "✓");
        return `<button class="hist-item ${cls}" data-h="${idx}"><img src="${h.src}" loading="lazy" alt=""><span class="hb">${badge}</span>
          <span class="hc">${T("side")} ${h.side} · ${new Date(h.captured_at).toLocaleDateString("en-IN", { day: "2-digit", month: "short" })}</span></button>`;
      }).join("") + "</div>";
    }).join("");
    $$("[data-h]").forEach((b) => b.onclick = () => openViewer(state.histShown[+b.dataset.h]));
  }
  function openViewer(h) {
    const reasons = h.local ? [] : (state.lang === "en" ? h.reasons : (h.reasons_gu && h.reasons_gu.length ? h.reasons_gu : h.reasons)) || [];
    const gps = h.lat != null ? `${(+h.lat).toFixed(6)}, ${(+h.lng).toFixed(6)} ±${Math.round(h.accuracy || 0)} ${T("m")}` : "—";
    const fmt = (t) => new Date(t).toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
    $("#viewerBody").innerHTML = `<img src="${h.local ? h.src : h.image}" class="w-100 rounded mb-2">
      <div class="fw-bold">${esc(h.work_id)} · ${esc(h.local ? h.step : (state.lang === "en" ? h.step : h.step_gu || h.step))} · ${T("side")} ${h.side}</div>
      <table class="table table-sm small mb-1">
        <tr><td>${T("captured")}</td><td>${fmt(h.captured_at)}</td></tr>
        ${h.uploaded_at ? `<tr><td>${T("uploaded")}</td><td>${fmt(h.uploaded_at)}</td></tr>` : `<tr><td colspan="2">⏳ ${T("waiting_upload")}</td></tr>`}
        <tr><td>GPS</td><td>${gps}</td></tr>
        ${h.distance_m != null ? `<tr><td>${T("distance")}</td><td>${Math.round(h.distance_m)} ${T("m")} ${T("from_target")}</td></tr>` : ""}
        ${h.looks_like && h.looks_like.length ? `<tr><td>${T("ai_sees")}</td><td>${h.looks_like.slice(0, 2).map((x) => esc(x[0]) + " " + (+x[1]).toFixed(2)).join(", ")}${h.site_score != null ? ` · ${T("site_score")} ${(+h.site_score).toFixed(2)}` : ""}</td></tr>` : ""}
        ${h.decision ? `<tr><td>${T("score")}</td><td><b class="${h.decision === "flagged" ? "text-danger" : "text-success"}">${h.confidence.toFixed(2)} · ${h.decision === "flagged" ? T("flagged") : T("verified")}</b></td></tr>` : ""}
      </table>${h.instruction ? `<div class="card-soft bad small">⚠ ${esc(h.instruction)}</div>` : ""}${reasons.map((r) => `<div class="small text-danger">• ${esc(r)}</div>`).join("")}`;
    $("#viewer").classList.remove("d-none");
  }

  // ---------------------------------------------------------------- notifications
  async function loadNotes() {
    if (!navigator.onLine) return;
    try {
      const r = await fetch("/api/notifications/", { credentials: "same-origin" }); if (!r.ok) return;
      const d = await r.json(); state.notes = d.items;
      $("#bellBadge").textContent = d.unread || "";
      if (state.lastUnread >= 0 && d.unread > state.lastUnread) {
        const n = d.items.find((x) => !x.read);
        if (n) { toast("🔔 " + (state.lang === "en" ? n.title : n.title_gu || n.title), 5000); systemNotify(n); }
        loadWorks(); loadHistory();
      }
      state.lastUnread = d.unread; renderNotes();
    } catch (e) { /* offline */ }
  }
  function renderNotes() {
    const box = $("#noteList"); if (!box) return;
    box.innerHTML = state.notes.length ? state.notes.map((n) => `<div class="note ${n.read ? "" : "unread"} lvl-${n.level}" data-work="${n.work_id || ""}">
      <b>${esc(state.lang === "en" ? n.title : n.title_gu || n.title)}</b><div class="small">${esc(state.lang === "en" ? n.body : n.body_gu || n.body)}</div>
      <div class="text-secondary" style="font-size:.7rem">${new Date(n.created_at).toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })}</div></div>`).join("")
      : `<div class="small text-secondary">${T("no_notes")}</div>`;
    $$("#noteList .note").forEach((el) => el.onclick = () => { if (el.dataset.work) { selectWork(el.dataset.work); showTab("capture"); } $("#noteSheet").classList.add("d-none"); });
    $("#pushBtn").classList.toggle("d-none", !("Notification" in window) || Notification.permission !== "default");
  }
  async function systemNotify(n) {
    if (!("Notification" in window) || Notification.permission !== "granted") return;
    try { const reg = await navigator.serviceWorker.ready; reg.showNotification(state.lang === "en" ? n.title : n.title_gu || n.title,
      { body: state.lang === "en" ? n.body : n.body_gu || n.body, icon: "/static/field/icon.svg", tag: "nn-" + n.id }); } catch (e) { /* ignore */ }
  }
  async function markRead() {
    await fetch("/api/notifications/read/", { method: "POST", credentials: "same-origin", headers: { "X-CSRFToken": NN.csrf, "Content-Type": "application/json" }, body: "{}" }).catch(() => {});
    $("#bellBadge").textContent = ""; state.lastUnread = 0; state.notes.forEach((n) => (n.read = true)); renderNotes();
  }

  // ---------------------------------------------------------------- contacts (TDO / district office)
  function contactHtml(compact) {
    if (!state.contacts.length) return "";
    const list = compact ? state.contacts.filter((c) => c.role === "TDO").slice(0, 1) : state.contacts;
    return (compact ? `<div class="small text-secondary mt-2">${T("questions")}:</div>` : "") + list.map((c) => `<div class="contact">
      <div><b>${esc(c.name)}</b> <span class="badge text-bg-light border">${c.role === "TDO" ? T("your_tdo") : T("district")}</span><div class="small text-secondary">${esc(c.designation)}</div>
      ${c.phone ? `<div class="small">📞 ${esc(c.phone)}</div>` : ""}</div>
      ${c.phone ? `<div class="d-flex gap-1"><a class="btn btn-sm btn-success" href="tel:${esc(c.phone)}"><i class="bi bi-telephone"></i> ${T("call")}</a>
        <a class="btn btn-sm btn-outline-success" href="https://wa.me/91${esc(c.phone.replace(/\D/g, "").slice(-10))}" target="_blank"><i class="bi bi-whatsapp"></i></a></div>` : ""}</div>`).join("");
  }
  function renderContacts() { const b = $("#contactList"); if (b) b.innerHTML = contactHtml(false) || `<div class="small text-secondary">—</div>`; }

  // ---------------------------------------------------------------- wiring
  function showTab(t) {
    $$(".tab").forEach((s) => s.classList.toggle("active", s.id === "tab-" + t));
    $$(".bottom button").forEach((b) => b.classList.toggle("active", b.dataset.tab === t));
    if (t === "history") loadHistory();
  }
  function selectWork(id) {
    const w = state.works.find((x) => x.work_id === id); if (!w) return;
    if (state.work && state.work.work_id !== id) { Object.values(state.slots).forEach((s) => URL.revokeObjectURL(s.url)); state.slots = {}; }
    state.work = w; localStorage.setItem("nn_work", id); $("#workSel").value = id;
    if ($("#demoGps").checked) demoPos();
    renderStep(); renderHistory();
  }
  $("#lang").onchange = (e) => { state.lang = e.target.value; localStorage.setItem("nn_lang", state.lang); applyLang(); };
  $("#workSel").onchange = (e) => selectWork(e.target.value);
  $$(".bottom button").forEach((b) => b.onclick = () => showTab(b.dataset.tab));
  $("#shutter").onclick = capture; $("#uploadBtn").onclick = queueSet; $("#syncNow").onclick = () => syncQueue();
  $$("#histFilter button").forEach((b) => b.onclick = () => { state.histFilter = b.dataset.f; localStorage.setItem("nn_hist", b.dataset.f); renderHistory(); });
  $("#viewerClose").onclick = () => $("#viewer").classList.add("d-none");
  $$(".viewer").forEach((v) => v.onclick = (e) => { if (e.target === v) v.classList.add("d-none"); });
  $$("[data-close]").forEach((b) => b.onclick = () => $("#" + b.dataset.close).classList.add("d-none"));
  $("#bellBtn").onclick = () => { renderNotes(); $("#noteSheet").classList.remove("d-none"); };
  $("#readAll").onclick = markRead;
  $("#pushBtn").onclick = async () => { await Notification.requestPermission(); renderNotes(); };
  $("#demoGps").onchange = (e) => { e.target.checked ? demoPos() : (state.pos = null, updateGuide()); renderPerm(); };
  $("#userBtn").onclick = async () => {
    const n = (await qMine()).length, w = $("#logoutWarn"); w.classList.toggle("d-none", !n); w.textContent = n ? T("logout_pending", n) : "";
    renderContacts(); $("#userSheet").classList.remove("d-none");
  };
  $("#logoutForm").onsubmit = async (e) => {
    e.preventDefault();
    if ((await qMine()).length && navigator.onLine) await syncQueue();
    const left = (await qMine()).length;
    if (left && !confirm(T("logout_confirm", left))) return;
    try { await kvSet("works", null); await kvSet("history", null); } catch (err) { /* ignore */ }
    try { const c = await caches.open("nirmaannetra-v6"); for (const k of await c.keys()) if (/\/api\/|\/field\/$/.test(k.url)) await c.delete(k); } catch (err) { /* ignore */ }
    localStorage.removeItem("nn_work"); e.target.submit();
  };

  (async function init() {
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
    await DB.open();
    $("#demoBox").classList.toggle("d-none", !state.demo);  // demo GPS only with ?demo=1 (judges' laptop), never by default
    applyLang(); setNet();
    await loadWorks(); renderPending();
    startCamera(); checkGpsPermission(); loadHistory(); loadNotes();
    setInterval(syncQueue, 20000); setInterval(loadNotes, 45000); setInterval(() => { if (!$("#captureBox").classList.contains("d-none")) renderStep(); }, 300000);
  })();
})();
