/* NirmaanNetra maps (Leaflet + OpenStreetMap / satellite tiles).
 * NNMap.planned(el, dataUrl)  — where photos HAD to be taken (site point / start-middle-end of roads, with the allowed radius)
 *                               and where they WERE taken (each photo's GPS), with a dashed line when a photo is outside.
 * NNMap.picker(el, form)      — click / drag to set the site's start (and end) point on the site form.
 */
window.NNMap = (() => {
  const COLORS = { approved: "#1a7f4b", pass: "#2f6bff", flagged: "#c62828", recapture: "#e08a00", target: "#6a1b9a" };
  function base(el, opts = {}) {
    const map = L.map(el, { scrollWheelZoom: opts.scroll !== false }).setView([22.1, 71.7], 10);
    const osm = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "© OpenStreetMap" }).addTo(map);
    const sat = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
      { maxZoom: 19, attribution: "Imagery © Esri" });
    L.control.layers({ "Map": osm, "Satellite": sat }, null, { position: "topright" }).addTo(map);
    L.control.scale({ imperial: false }).addTo(map);
    return map;
  }
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  function photoColor(p) {
    if (p.set === "approved") return COLORS.approved;
    if (p.set === "recapture") return COLORS.recapture;
    return p.decision === "flagged" ? COLORS.flagged : COLORS.pass;
  }
  function legend(map) {
    const c = L.control({ position: "bottomleft" });
    c.onAdd = () => {
      const d = L.DomUtil.create("div", "nn-legend");
      d.innerHTML = `<b>Where photos must be taken</b><br>
        <span class="lg-ring"></span> site / start · middle · end point (with allowed radius)<br>
        <span class="lg-ring cur"></span> next step's point<br>
        <b>Where photos were taken</b><br>
        <span class="lg-dot" style="background:${COLORS.approved}"></span> approved
        <span class="lg-dot" style="background:${COLORS.pass}"></span> awaiting review (AI ok)<br>
        <span class="lg-dot" style="background:${COLORS.flagged}"></span> AI flagged
        <span class="lg-dot" style="background:${COLORS.recapture}"></span> re-take asked<br>
        <span class="lg-line"></span> photo outside the allowed radius → its target`;
      return d;
    };
    c.addTo(map);
  }

  async function planned(el, dataUrl, opts = {}) {
    const map = base(el, opts);
    legend(map);
    const layer = L.featureGroup().addTo(map);
    const zoomCls = () => el.classList.toggle("zoomed-in", map.getZoom() >= 15);
    map.on("zoomend", zoomCls); zoomCls();
    async function load(url) {
      layer.clearLayers();
      const r = await fetch(url, { credentials: "same-origin" });
      const d = await r.json();
      for (const s of d.sites) {
        const statusTxt = `${esc(s.id)} · ${esc(s.title)}<br>${esc(s.village)}, ${esc(s.taluka)} · Talati: ${esc(s.talati || "not assigned")}<br>
          Step ${esc(s.progress)} — next: <b>${esc(s.step)}</b><br><a href="${s.url}">Open site →</a>`;
        if (s.end_lat != null) {
          L.polyline([[s.lat, s.lng], [s.end_lat, s.end_lng]], { color: "#33415c", weight: 3, dashArray: "6 6" }).bindPopup(statusTxt).addTo(layer);
        }
        s.targets.forEach((t, i) => {
          L.circle([t.lat, t.lng], { radius: s.fence, color: t.current && s.status !== "closed" ? COLORS.target : "#7d8ba1",
            weight: t.current ? 3 : 1, fillOpacity: t.current ? 0.12 : 0.05 }).bindPopup(statusTxt).addTo(layer);
          if (i === 0)  // site ID: always visible
            L.marker([t.lat, t.lng], { icon: L.divIcon({ className: "nn-tlabel lbl-id" + (s.status === "flagged" ? " flag" : ""), html: esc(s.id), iconSize: null }) })
              .bindPopup(statusTxt).addTo(layer);
          if (t.pos !== "site")  // START / MIDDLE / END: only when zoomed in
            L.marker([t.lat, t.lng], { icon: L.divIcon({ className: "nn-tlabel lbl-pos" + (t.current ? " cur" : ""), html: t.pos.toUpperCase(), iconSize: null, iconAnchor: [-6, -10] }) })
              .bindPopup(statusTxt).addTo(layer);
        });
      }
      for (const p of d.photos) {
        const col = photoColor(p);
        if (p.ok_loc === false && p.tlat != null) {
          L.polyline([[p.lat, p.lng], [p.tlat, p.tlng]], { color: COLORS.flagged, weight: 2, dashArray: "4 6" }).addTo(layer);
        }
        if (p.acc) L.circle([p.lat, p.lng], { radius: p.acc, color: col, weight: 0, fillOpacity: 0.08, interactive: false }).addTo(layer);
        L.circleMarker([p.lat, p.lng], { radius: 6, color: "#fff", weight: 1.5, fillColor: col, fillOpacity: 0.95 })
          .bindPopup(`<img src="${p.thumb}" style="width:200px;border-radius:6px"><br><b>${esc(p.work)}</b> · ${esc(p.step)} · side ${p.side}<br>
            ${esc(p.when)} · GPS ±${Math.round(p.acc || 0)} m<br>${p.dist != null ? `<b style="color:${p.ok_loc ? COLORS.approved : COLORS.flagged}">${p.dist} m from its target point</b><br>` : ""}
            <a href="${p.url}">Open →</a>`).addTo(layer);
      }
      if (layer.getLayers().length) map.fitBounds(layer.getBounds().pad(0.15), { maxZoom: 17 });
      if (opts.onLoad) opts.onLoad(d);
    }
    await load(dataUrl);
    return { map, reload: load };
  }

  function picker(el, f) {
    const map = base(el, { scroll: true });
    let start = null, end = null, line = null, circles = [];
    const num = (i) => (i.value.trim() === "" ? null : parseFloat(i.value));
    const fence = () => parseInt(f.fence.value || "100", 10);
    let mode = "start";
    const icon = (t, c) => L.divIcon({ className: "nn-pin", html: `<span style="background:${c}">${t}</span>`, iconSize: [30, 30], iconAnchor: [15, 30] });
    function draw(fit) {
      circles.forEach((c) => map.removeLayer(c)); circles = [];
      if (line) { map.removeLayer(line); line = null; }
      const s = [num(f.lat), num(f.lng)], e = [num(f.elat), num(f.elng)], linear = f.linear.checked;
      if (s[0] != null && s[1] != null && !isNaN(s[0])) {
        if (!start) { start = L.marker(s, { draggable: true, icon: icon("S", "#1a7f4b") }).addTo(map); start.on("dragend", () => set("start", start.getLatLng())); }
        start.setLatLng(s);
        circles.push(L.circle(s, { radius: fence(), color: "#1a7f4b", weight: 1, fillOpacity: 0.08 }).addTo(map));
      }
      if (linear && e[0] != null && e[1] != null && !isNaN(e[0])) {
        if (!end) { end = L.marker(e, { draggable: true, icon: icon("E", "#c62828") }).addTo(map); end.on("dragend", () => set("end", end.getLatLng())); }
        end.setLatLng(e);
        circles.push(L.circle(e, { radius: fence(), color: "#c62828", weight: 1, fillOpacity: 0.08 }).addTo(map));
        if (start) {
          line = L.polyline([s, e], { color: "#33415c", weight: 4, dashArray: "8 6" }).addTo(map);
          const mid = [(s[0] + e[0]) / 2, (s[1] + e[1]) / 2];
          circles.push(L.circle(mid, { radius: fence(), color: "#2f6bff", weight: 1, fillOpacity: 0.06 }).addTo(map));
          circles.push(L.marker(mid, { icon: L.divIcon({ className: "nn-tlabel", html: "MIDDLE", iconSize: null }) }).addTo(map));
          const R = 6371000, r = Math.PI / 180, dLat = (e[0] - s[0]) * r, dLng = (e[1] - s[1]) * r;
          const a = Math.sin(dLat / 2) ** 2 + Math.cos(s[0] * r) * Math.cos(e[0] * r) * Math.sin(dLng / 2) ** 2;
          f.lenOut.textContent = `Length ≈ ${(2 * R * Math.asin(Math.sqrt(a))).toFixed(0)} m`;
        }
      } else { if (end) { map.removeLayer(end); end = null; } f.lenOut.textContent = ""; }
      if (fit) {
        const g = L.featureGroup([start, end].filter(Boolean));
        if (g.getLayers().length) map.fitBounds(g.getBounds().pad(0.6), { maxZoom: 17 });
      }
    }
    function set(which, ll) {
      const la = ll.lat.toFixed(6), ln = ll.lng.toFixed(6);
      if (which === "start") { f.lat.value = la; f.lng.value = ln; } else { f.elat.value = la; f.elng.value = ln; }
      draw(false);
    }
    map.on("click", (ev) => {
      if (f.linear.checked && mode === "end") { set("end", ev.latlng); setMode("start"); }
      else { set("start", ev.latlng); if (f.linear.checked && !f.elat.value) setMode("end"); }
    });
    function setMode(m) { mode = m; f.modeOut.innerHTML = m === "start" ? "Click the map to set the <b class='text-success'>START</b> point" : "Now click the <b class='text-danger'>END</b> point"; }
    [f.lat, f.lng, f.elat, f.elng, f.fence].forEach((i) => i.addEventListener("change", () => draw(true)));
    f.linear.addEventListener("change", () => { f.endBox.classList.toggle("d-none", !f.linear.checked); setMode(f.linear.checked && !f.elat.value ? "end" : "start"); draw(true); });
    f.paste.addEventListener("change", () => {  // "21.97012, 71.58034" from Google Maps
      const m = f.paste.value.match(/(-?\d+(?:\.\d+)?)\s*[, ]\s*(-?\d+(?:\.\d+)?)/);
      if (!m) return;
      let a = parseFloat(m[1]), b = parseFloat(m[2]);
      if (a > 60 && b < 40) [a, b] = [b, a];  // swapped → fix
      set(f.pasteTarget.value, { lat: a, lng: b }); map.setView([a, b], 16); f.paste.value = "";
    });
    f.here.addEventListener("click", () => {
      if (!navigator.geolocation) return;
      navigator.geolocation.getCurrentPosition((p) => { set(mode, { lat: p.coords.latitude, lng: p.coords.longitude }); map.setView([p.coords.latitude, p.coords.longitude], 17); },
        () => alert("Location not available here — click on the map instead."), { enableHighAccuracy: true, timeout: 15000 });
    });
    f.endBox.classList.toggle("d-none", !f.linear.checked);
    setMode("start"); draw(true);
    return map;
  }
  return { planned, picker };
})();
