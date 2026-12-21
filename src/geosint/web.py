"""Local web console (NiceGUI). Binds 127.0.0.1 unless --host says otherwise.

Layout: the main area (left) shows the map with the pinpoint and its lines, or one of the advanced views;
the answer panel (right) reads top to bottom: answer, summary, location, three tiles, how it was found,
other possible places, the case. Everything on screen comes from one Answer (geosint.answer) and the
Result behind it. Keys and cases open in side drawers; nothing opens by itself.

Keys typed here stay in the page session's memory unless "save" is ticked. Faces are blurred in every
image shown: the photo, its zoom view, thumbnails, street-level and reference photos, exports.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import html as htmlmod
import io
import json
import logging
import math
import queue
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageOps

from geosint import (
    __version__,
    answer,
    cases,
    config,
    faces,
    inputs,
    pages,
    signals,
    steps,
    streetlevel,
    terrain,
    views,
)
from geosint import strings as S
from geosint.clues import catalog, ensemble
from geosint.clues import providers as prov
from geosint.engine import Engine, Options
from geosint.geo import fmt_radius, haversine
from geosint.models import CANT_CHECK, CONFLICT, DETECTED, MATCH, NOT_FOUND, Result
from geosint.net import Net, OfflineMiss
from geosint.provenance import timeline
from geosint.report import annotate, explain, exports, forensics, html, sundiagram

OSM_TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
OSM_ATTR = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
SAT_TILES = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
SAT_ATTR = "Tiles &copy; Esri | Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community"
TOPO_TILES = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}"
TOPO_ATTR = "Tiles &copy; Esri | Source: Esri, HERE, Garmin, USGS, NGA, EPA, NPS"
TILES = {"map": (OSM_TILES, OSM_ATTR), "sat": (SAT_TILES, SAT_ATTR), "terrain": (TOPO_TILES, TOPO_ATTR)}
MODES = {"map": "Map", "sat": "Satellite", "terrain": "Terrain", "3d": "3D", "street": "Street"}
MAX_UPLOAD = 100 * 1024 * 1024
UPLOAD_ID = re.compile(r"^[0-9a-f]{16}\.[a-z0-9]{2,5}$")
KEY_PAGES = {  # keys that are not model providers; those are in data/providers.toml
    "mapillary": ("Mapillary", "https://www.mapillary.com/dashboard/developers"),
    "tineye": ("TinEye", "https://services.tineye.com/TinEyeAPI"),
}
MIN_ANALYSING_S = 1.5
log = logging.getLogger("geosint.web")
LABEL_CHARS = 24
FILE_CHARS = 28

# one meaning per colour: accent = interactive; green match; amber partial or city level; red conflict; grey can't check
TONE = {"match": "var(--ok)", "partial": "var(--part)", "conflict": "var(--bad)", "none": "var(--na)"}
OUTCOME_TONE = {MATCH: "match", CONFLICT: "conflict", NOT_FOUND: "none", CANT_CHECK: "none", DETECTED: "partial"}
OUTCOME_HEX = {MATCH: "#22c55e", CONFLICT: "#f87171", NOT_FOUND: "#94a3b8", CANT_CHECK: "#94a3b8"}
LINE_HEX = {MATCH: "#facc15", CONFLICT: "#f87171"}  # map lines from the pin to what a clue matched; not found is not drawn
LEVEL_HEX = {"street": "#22c55e", "city": "#f59e0b", "country": "#f59e0b", "": "#94a3b8"}
STEP_MARK = {"waiting": "○", "done": "✓", "skipped": "–", "timed out": "!", "failed": "✕"}

CSS = r"""
<style>
:root {
  --bg:#0a0d12; --surface:#10151c; --raised:#161d27; --line:#243040; --text:#e8eef5; --muted:#aab6c5;
  --acc:#38bdf8; --acc-ink:#03131c; --ok:#22c55e; --part:#f59e0b; --bad:#f87171; --na:#94a3b8;
  --fs-b:15px; --fs-s:13px; --fs-h:26px; --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
}
html, body { background:var(--bg) !important; color:var(--text); font-size:var(--fs-b); }
body, .q-field__native, .q-item, .q-btn, .q-toggle__label, .q-checkbox__label { font-size:var(--fs-b); }
.nicegui-content { padding:0 !important; gap:0 !important; }
.t-s { font-size:var(--fs-s) !important; } .t-b { font-size:var(--fs-b) !important; } .t-h { font-size:var(--fs-h) !important; line-height:1.2; font-weight:650; }
.muted { color:var(--muted) !important; }
.mono { font-family:var(--mono); }
.sec-title { font-size:var(--fs-s); letter-spacing:.06em; text-transform:uppercase; color:var(--muted); font-weight:600; }
:focus-visible { outline:2px solid var(--acc) !important; outline-offset:2px; }
a.lnk, .lnk { color:var(--acc) !important; text-decoration:none; font-size:var(--fs-s); cursor:pointer; }
a.lnk:hover, .lnk:hover { text-decoration:underline; }

/* header */
.gs-head { height:56px; background:var(--bg); border-bottom:1px solid var(--line); }
.gs-logo { font:700 22px var(--mono); letter-spacing:1px; white-space:nowrap; flex-shrink:0; }
.gs-i { position:relative; display:inline-block; }
.gs-i i { position:absolute; left:50%; top:.02em; width:.3em; height:.3em; border-radius:50%; background:#FF4D4D;
  box-shadow:0 0 0 .07em #8A2A2E; transform:translateX(-50%); animation:gs-ping 2.4s ease-in-out 2; }
@keyframes gs-ping { 0%,100% { opacity:1; } 50% { opacity:.25; } }
@media (prefers-reduced-motion: reduce) { .gs-i i { animation:none; } }
.chip { display:inline-flex; align-items:center; gap:8px; border:1px solid var(--line); border-radius:999px; padding:4px 12px;
  font-size:var(--fs-s); color:var(--text); background:var(--surface); white-space:nowrap; max-width:420px; overflow:hidden; text-overflow:ellipsis; }
.chip .mono { color:var(--muted); }
.hbtn { color:var(--muted) !important; } .hbtn:hover { color:var(--text) !important; }
.dot { width:8px; height:8px; border-radius:50%; display:inline-block; flex:none; }
.q-btn .q-btn__content { flex-wrap:nowrap; white-space:nowrap; }
.q-btn.text-primary { color:var(--text) !important; }
.q-btn.lnk.text-primary { color:var(--acc) !important; }
.q-btn.on.text-primary, .q-btn.btn-primary.text-primary, .q-btn.vtab.on.text-primary { color:var(--acc-ink) !important; }
.q-btn.btn { border:1px solid var(--line) !important; border-radius:8px !important; color:var(--text) !important; background:var(--surface) !important;
  min-height:36px; padding:0 12px !important; font-size:var(--fs-s) !important; text-transform:none !important; }
.q-btn.btn:before { box-shadow:none !important; }
.q-btn.lnk { padding:0 4px !important; min-height:28px; color:var(--acc) !important; text-transform:none; }
.q-btn.btn:hover { border-color:var(--acc) !important; }
.q-btn.btn-primary { background:var(--acc) !important; color:var(--acc-ink) !important; border-color:var(--acc) !important; font-weight:650; }
.q-btn.btn-ghost { background:transparent !important; border-color:transparent !important; }

/* layout */
.gs-main { display:flex; width:100%; height:calc(100vh - 56px); }
.gs-pane { position:relative; flex:1 1 62%; min-width:0; height:100%; background:#05080c; overflow:hidden; }
.gs-pane:fullscreen { width:100vw; height:100vh; }
.gs-panel { flex:0 0 38%; min-width:440px; max-width:640px; height:100%; display:flex; flex-direction:column; background:var(--surface); border-left:1px solid var(--line); }
.gs-scroll { flex:1; overflow-y:auto; padding:24px; display:flex; flex-direction:column; gap:24px; }
.gs-foot { border-top:1px solid var(--line); padding:12px 24px; display:flex; gap:8px; align-items:center; background:var(--surface); }
@media (max-width:1279px) {
  .gs-main { flex-direction:column; height:auto; }
  .gs-pane { flex:none; height:64vh; }
  .gs-panel { flex:none; max-width:none; min-width:0; width:100%; border-left:none; border-top:1px solid var(--line); }
}

/* cards, tiles, rows: one style each */
.card { background:var(--raised); border:1px solid var(--line); border-radius:12px; padding:16px; }
.answer { display:flex; flex-direction:column; gap:8px; }
.lvl { white-space:nowrap; display:inline-flex; align-items:center; gap:6px; padding:2px 10px; border-radius:999px; font-size:var(--fs-s); font-weight:650; border:1px solid currentColor; }
.tiles { display:grid; grid-template-columns:repeat(3, minmax(0,1fr)); gap:8px; }
.tile { border:1px solid var(--line); border-radius:10px; padding:8px 12px; cursor:pointer; min-width:0; background:var(--surface); }
.tile:hover { border-color:var(--acc); }
.tile .w { font-weight:650; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.tile .l { font-size:var(--fs-s); color:var(--muted); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.crow { width:100%; display:grid; grid-template-columns:52px minmax(0,1fr) auto; gap:8px; align-items:center; padding:8px 4px; border-bottom:1px solid var(--line); cursor:pointer; }
.crow:hover { background:var(--raised); }
.crow > .nicegui-column { width:100%; align-items:stretch; }
.crow .what { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.crow .sub { font-size:var(--fs-s); color:var(--muted); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.crow-det { padding:8px 8px 12px 60px; border-bottom:1px solid var(--line); background:var(--bg); display:flex; flex-direction:column; gap:4px; font-size:var(--fs-s); }
.ctag { display:inline-flex; align-items:center; gap:6px; font:600 var(--fs-s) var(--mono); white-space:nowrap; }
.ctag i { width:10px; height:10px; border-radius:2px; display:inline-block; }
.oc { font:650 var(--fs-s) var(--mono); white-space:nowrap; }
.oc.match { color:var(--ok); } .oc.conflict { color:var(--bad); } .oc.none { color:var(--na); } .oc.partial { color:var(--part); }
.place { display:grid; grid-template-columns:28px minmax(0,1fr) auto auto; gap:8px; align-items:center; padding:8px 4px; border-bottom:1px solid var(--line); }
.place.sel { background:var(--raised); }
.place.rej { opacity:.55; text-decoration:line-through; }
.pnum { width:24px; height:24px; border-radius:50%; background:#334155; color:#fff; font:650 var(--fs-s)/24px var(--mono); text-align:center; cursor:pointer; }
.cite { display:inline-flex; align-items:center; gap:4px; font:600 var(--fs-s) var(--mono); border:1px solid var(--line); border-radius:6px; padding:0 6px; cursor:pointer; vertical-align:1px; }
.cite i { width:8px; height:8px; border-radius:2px; display:inline-block; }
.banner { display:flex; align-items:center; gap:8px; border-bottom:1px solid var(--line); background:var(--surface); padding:4px 16px; font-size:var(--fs-s); }
.kv { display:grid; grid-template-columns:96px minmax(0,1fr) auto; gap:4px 12px; align-items:center; }

/* view tabs and floating controls over the main area */
.vtabs { position:absolute; left:16px; top:16px; z-index:1002; display:flex; gap:4px; flex-wrap:wrap; max-width:calc(100% - 420px);
  background:rgba(16,21,28,.96); border:1px solid var(--line); border-radius:10px; padding:4px; }
.q-btn.vtab { min-height:30px; padding:0 12px; border-radius:8px; font-size:var(--fs-s); color:var(--text) !important; }
.q-btn.vtab.on { background:var(--acc) !important; color:var(--acc-ink) !important; font-weight:650; }
.ctrl { position:absolute; left:50%; transform:translateX(-50%); bottom:24px; z-index:1002; display:flex; align-items:center; gap:4px;
  background:rgba(16,21,28,.96); border:1px solid var(--line); border-radius:10px; padding:4px; }
.ctrl .sep { width:1px; height:24px; background:var(--line); margin:0 4px; }
.ctrl .q-btn { min-height:30px; padding:0 8px; font-size:var(--fs-s); text-transform:none; color:var(--text) !important; }
.ctrl .q-btn.on { background:var(--acc) !important; color:var(--acc-ink) !important; }
.inset { position:absolute; right:16px; top:16px; z-index:1002; width:380px; background:rgba(16,21,28,.97); border:1px solid var(--line); border-radius:12px; overflow:hidden; }
.vtabs.wide { max-width:calc(100% - 32px); }
.view { position:absolute; inset:0; z-index:1001; background:var(--bg); overflow:auto; padding:80px 32px 32px; }
.legend { position:absolute; left:16px; bottom:24px; z-index:1002; background:rgba(16,21,28,.96); border:1px solid var(--line); border-radius:10px; padding:8px 12px; font-size:var(--fs-s); }

/* photo with clue boxes */
.photo { position:relative; line-height:0; overflow:hidden; }
.photo .stage { position:relative; transform-origin:0 0; transition:transform .45s ease; }
.photo img { width:100%; display:block; }
.cbox { position:absolute; cursor:pointer; border:2px solid var(--c); border-radius:3px;
  background:color-mix(in srgb, var(--c) 10%, transparent); box-shadow:0 0 0 1px rgba(0,0,0,.45), 0 0 10px color-mix(in srgb, var(--c) 55%, transparent);
  transition:background .15s, box-shadow .15s; }
.cbox:hover, .cbox.sig.on { background:color-mix(in srgb, var(--c) 22%, transparent);
  box-shadow:0 0 0 1px rgba(0,0,0,.45), 0 0 16px color-mix(in srgb, var(--c) 80%, transparent); }
.clab { position:absolute; z-index:2; font:700 var(--fs-s)/18px var(--mono); padding:0 6px; border-radius:3px; background:var(--c); color:var(--t);
  white-space:nowrap; cursor:pointer; box-shadow:0 1px 3px rgba(0,0,0,.6); }
.cap { display:flex; align-items:center; gap:8px; padding:8px 12px; font-size:var(--fs-s); color:var(--muted); line-height:1.4; }
.wchips { display:flex; flex-wrap:wrap; gap:4px; padding:0 12px 8px; line-height:1.4; }
.spin { display:inline-block; width:12px; height:12px; border-radius:50%; border:2px solid var(--line); border-top-color:var(--acc); animation:gs-spin .8s linear infinite; }
@keyframes gs-spin { to { transform:rotate(360deg); } }

/* linked highlighting: one clue lights up everywhere, the rest dims */
body.gs-focus .sig:not(.on) { opacity:.28; transition:opacity .15s; }
body.gs-focus path.sig:not(.on) { stroke-opacity:.2 !important; }
.sig.on.crow, .sig.on.cite { background:var(--raised); outline:1px solid var(--acc); }
path.sig.on { stroke-width:4 !important; }
.cbox.sig.on { border-width:3px; }

/* map */
.leaflet-container { background:#05080c; font-size:var(--fs-s); }
.leaflet-control-attribution, .leaflet-control-scale-line { font-size:var(--fs-s) !important; }
.lbl { background:rgba(6,10,15,.85) !important; color:#e2e8f0 !important; border:1px solid #334155 !important; font:600 var(--fs-s) var(--mono) !important;
  padding:1px 8px !important; box-shadow:none !important; border-radius:4px !important; }
.lbl::before { display:none; }
.lbl.lbl-c { border-color:var(--bad) !important; }
.pin-a div { width:20px; height:20px; border-radius:50% 50% 50% 0; transform:rotate(-45deg); border:3px solid #fff; box-shadow:0 1px 6px rgba(0,0,0,.7); }
.pin-o div { width:24px; height:24px; border-radius:50%; background:#475569; color:#fff; font:650 var(--fs-s)/20px var(--mono); text-align:center; border:2px solid #cbd5e1; }
.pin-o.sel div { background:var(--acc); color:var(--acc-ink); border-color:#fff; }
path.draw { stroke-dasharray:1200; stroke-dashoffset:1200; animation:gs-draw .9s ease-out forwards; }
@keyframes gs-draw { to { stroke-dashoffset:0; } }
img.leaflet-image-layer.heat { transition:opacity .8s; }
@media (prefers-reduced-motion: reduce) {
  path.draw { animation:none; stroke-dasharray:none; stroke-dashoffset:0; }
  .spin { animation:none; border:none; background:var(--acc); width:8px; height:8px; }
  .photo .stage, img.leaflet-image-layer.heat { transition:none; }
}

/* charts and tables in the views */
.gs-chart { width:100%; max-width:820px; background:var(--surface); border:1px solid var(--line); border-radius:12px; }
.gs-chart .grid { stroke:var(--line); } .gs-chart .ax { fill:var(--muted); font:var(--fs-s) var(--mono); }
.gs-chart .terrain { fill:none; stroke:var(--na); stroke-width:2; } .gs-chart .photo { fill:none; stroke:var(--acc); stroke-width:2.5; }
.mx { border-collapse:collapse; font-size:var(--fs-s); }
.mx th, .mx td { border:1px solid var(--line); padding:6px 8px; text-align:left; }
.mx th { color:var(--muted); font-weight:600; }
.mx td.cell { width:44px; text-align:center; cursor:pointer; }
.mx td.cell i { display:inline-block; width:14px; height:14px; border-radius:3px; }
.tbl { width:100%; border-collapse:collapse; font-size:var(--fs-s); }
.tbl td, .tbl th { padding:6px 8px; border-bottom:1px solid var(--line); text-align:left; vertical-align:top; }
.tbl th { color:var(--muted); font-weight:600; }
.swipe { position:relative; overflow:hidden; border:1px solid var(--line); border-radius:12px; max-width:900px; }
.swipe img { display:block; width:100%; }
.swipe .top { position:absolute; inset:0; overflow:hidden; }
.swipe .top img { width:100%; height:100%; object-fit:cover; }

/* overlays: lightbox, palette, shortcuts */
.ovl { position:fixed; inset:0; z-index:6000; background:rgba(5,8,12,.86); display:flex; align-items:center; justify-content:center; }
.box-l { position:relative; width:min(1500px, 94vw); height:min(940px, 88vh); overflow:hidden; background:#05080c; border:1px solid var(--line); border-radius:12px; cursor:grab; }
.pal { width:min(640px, 92vw); background:var(--surface); border:1px solid var(--line); border-radius:12px; overflow:hidden; align-self:flex-start; margin-top:14vh; }
.pal input { width:100%; background:var(--bg); color:var(--text); border:none; border-bottom:1px solid var(--line); padding:16px; font-size:var(--fs-b); outline:none; }
.pal .it { display:flex; justify-content:space-between; padding:8px 16px; cursor:pointer; }
.pal .it.on, .pal .it:hover { background:var(--raised); }
kbd { font:var(--fs-s) var(--mono); border:1px solid var(--line); border-bottom-width:2px; border-radius:4px; padding:0 6px; color:var(--muted); }
.drop { border:2px dashed #334155 !important; background:var(--surface) !important; border-radius:12px; }
.drop .q-uploader__header { background:transparent !important; }
.drop .q-uploader__subtitle { display:none; }
.recent { display:flex; gap:12px; align-items:center; padding:8px; border-radius:8px; cursor:pointer; }
.recent:hover { background:var(--raised); }
.recent img { width:64px; height:48px; object-fit:cover; border-radius:4px; flex:none; background:var(--line); }
.recent .ttl { font-weight:600; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.drop .q-uploader__list { min-height:180px; display:flex; align-items:center; justify-content:center; }
.q-uploader__file { display:none !important; }  /* raw previews would show unblurred faces */
.q-drawer { background:var(--surface) !important; border-left:1px solid var(--line); }
.q-expansion-item .q-item { padding-left:0; padding-right:0; min-height:40px; }
.q-expansion-item .q-item__label { font-size:var(--fs-b); }
</style>
"""

JS = r"""
<script>
// ---- linked highlighting: hover or select a clue anywhere; it lights up in the photo, the map, the list, the summary
(function () {
  const sigOf = (n) => { const m = n && n.closest && n.closest('[data-sig]'); return m ? m.getAttribute('data-sig') : null; };
  let hover = null;
  window.gsSel = null;
  const paint = () => {
    const id = hover || window.gsSel;
    document.querySelectorAll('.sig.on').forEach((n) => n.classList.remove('on'));
    document.body.classList.toggle('gs-focus', !!id);
    if (!id) return;
    document.querySelectorAll('[data-sig="' + id + '"]').forEach((n) => { n.classList.add('sig', 'on'); });
    document.querySelectorAll('path.sig-' + id).forEach((n) => n.classList.add('on'));
  };
  window.gsPaint = paint;
  document.addEventListener('mouseover', (e) => { const id = sigOf(e.target) || ((e.target.getAttribute && (e.target.getAttribute('class') || '').match(/sig-(C\d+)/)) || [])[1] || null;
    if (id !== hover) { hover = id; paint(); } });
  document.addEventListener('focusin', (e) => { const id = sigOf(e.target); if (id !== hover) { hover = id; paint(); } });
  // click a clue: select it, fly the map to its feature, zoom the photo to its box; again to clear
  window.gsPick = function (id) {
    window.gsSel = window.gsSel === id ? null : id;
    paint();
    const pt = (window.gsPoints || {})[window.gsSel];
    const el = window.gsMapId && getElement(window.gsMapId);
    if (el && el.map) {
      if (pt && window.gsSel) el.map.flyTo([pt[0], pt[1]], Math.max(el.map.getZoom(), 17), { duration: window.gsReduced ? 0 : 0.8 });
      else if (!window.gsSel && window.gsHome) el.map.flyTo(window.gsHome[0], window.gsHome[1], { duration: window.gsReduced ? 0 : 0.8 });
    }
    document.querySelectorAll('.photo .stage').forEach((st) => {
      const b = (window.gsBoxes || {})[window.gsSel];
      if (!b || !window.gsSel) { st.style.transform = ''; return; }
      const w = b[2] - b[0], h = b[3] - b[1], k = Math.min(3, 0.7 / Math.max(w, h, 0.05));
      const cx = (b[0] + b[2]) / 2, cy = (b[1] + b[3]) / 2;
      const tx = Math.min(0, Math.max(1 - k, 0.5 - cx * k)), ty = Math.min(0, Math.max(1 - k, 0.5 - cy * k));
      st.style.transform = 'translate(' + (tx * 100) + '%,' + (ty * 100) + '%) scale(' + k + ')';
    });
    const row = document.querySelector('.crow[data-sig="' + window.gsSel + '"]');
    if (row) row.scrollIntoView({ behavior: window.gsReduced ? 'auto' : 'smooth', block: 'nearest' });
  };
  window.gsReduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
})();

// ---- photo labels: outside each box, never on another label
window.gsPhotoLabels = function () {
  document.querySelectorAll('.photo .stage').forEach((st) => {
    const W = st.offsetWidth, H = st.offsetHeight; if (!W) return;
    const placed = [];
    st.querySelectorAll('.clab').forEach((lab) => {
      const b = JSON.parse(lab.getAttribute('data-box'));
      const x0 = b[0] * W, y0 = b[1] * H, x1 = b[2] * W, y1 = b[3] * H, w = lab.offsetWidth, h = lab.offsetHeight;
      const tries = [[x0, y0 - h - 2], [x0, y1 + 2], [x1 + 2, y0], [x0 - w - 2, y0], [x1 - w, y0 - h - 2], [x1 - w, y1 + 2]];
      let best = null;
      for (const t of tries) {
        const x = Math.min(Math.max(0, t[0]), W - w), y = Math.min(Math.max(0, t[1]), H - h);
        if (!placed.some((p) => x < p[2] + 2 && x + w + 2 > p[0] && y < p[3] + 2 && y + h + 2 > p[1])) { best = [x, y]; break; }
      }
      if (!best) { lab.style.display = 'none'; return; }
      lab.style.display = ''; lab.style.left = best[0] + 'px'; lab.style.top = best[1] + 'px';
      placed.push([best[0], best[1], best[0] + w, best[1] + h]);
    });
  });
};
window.addEventListener('resize', () => window.gsPhotoLabels());

// ---- map labels: "C2 · name · 120 m", clear of each other and of the pins; the least important hide first
window.gsLabels = function (id) {
  const el = getElement(id); if (!el || !el.map) return; const map = el.map;
  if (!map._gsHooked) { map._gsHooked = true; map.on('zoomend moveend', () => window.gsLabels(id)); }
  if (map._gsLeaders) map._gsLeaders.clearLayers(); else map._gsLeaders = L.layerGroup().addTo(map);
  const items = [], blocks = [];
  map.eachLayer((l) => {
    const t = l.getTooltip && l.getTooltip();
    if (t && String(t.options.className || '').includes('lbl') && l.getLatLng)
      items.push({ t, l, ll: l.getLatLng(), p: map.latLngToContainerPoint(l.getLatLng()), imp: t.options.imp || 0, col: t.options.col || '#64748b' });
    const ic = l.options && l.options.icon && l.options.icon.options;
    if (ic && String(ic.className || '').includes('pin-') && l.getLatLng) {
      const p = map.latLngToContainerPoint(l.getLatLng()); blocks.push({ x: p.x - 16, y: p.y - 28, w: 32, h: 32 });
    }
  });
  items.forEach((it) => blocks.push({ x: it.p.x - 6, y: it.p.y - 6, w: 12, h: 12 }));
  items.sort((a, b) => a.imp - b.imp);
  const placed = [], size = map.getSize();
  const free = (r) => r.x >= 0 && r.y >= 0 && r.x + r.w <= size.x && r.y + r.h <= size.y &&
    !placed.concat(blocks).some((b) => r.x < b.x + b.w + 2 && r.x + r.w + 2 > b.x && r.y < b.y + b.h + 2 && r.y + r.h + 2 > b.y);
  items.forEach((it) => {
    const node = it.t.getElement(); if (!node) return;
    node.style.display = '';
    const w = node.offsetWidth, h = node.offsetHeight, gap = 14, slots = [];
    for (let k = 0; k < 12; k++) { const dy = (k % 2 ? -1 : 1) * Math.ceil(k / 2) * (h + 6) - h / 2; slots.push([gap, dy], [-gap - w, dy]); }
    let best = null;
    for (const sl of slots) { if (free({ x: it.p.x + sl[0], y: it.p.y + sl[1], w, h })) { best = sl; break; } }
    if (!best) { node.style.display = 'none'; return; }
    const r = { x: it.p.x + best[0], y: it.p.y + best[1], w, h }; placed.push(r);
    it.t.options.direction = 'center'; it.t.options.offset = L.point(best[0] + w / 2, best[1] + h / 2); it.t.update();
    const ex = best[0] > 0 ? r.x : r.x + w, ey = Math.max(r.y, Math.min(it.p.y, r.y + h));
    L.polyline([it.ll, map.containerPointToLatLng([ex, ey])], { color: it.col, weight: 1, opacity: 0.9, interactive: false }).addTo(map._gsLeaders);
  });
};

// ---- zoom and pan in the large photo view; boxes are inside the same transformed stage
window.gsLightbox = function (id) {
  const box = document.getElementById(id); if (!box) return;
  const st = box.querySelector('.stage'); let k = 1, x = 0, y = 0, drag = null;
  const set = () => { st.style.transform = 'translate(' + x + 'px,' + y + 'px) scale(' + k + ')'; };
  box.addEventListener('wheel', (e) => { e.preventDefault(); const r = box.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top, k2 = Math.min(8, Math.max(1, k * (e.deltaY < 0 ? 1.2 : 1 / 1.2)));
    x = mx - (mx - x) * k2 / k; y = my - (my - y) * k2 / k; k = k2; if (k === 1) { x = 0; y = 0; } set(); }, { passive: false });
  box.addEventListener('mousedown', (e) => { drag = [e.clientX - x, e.clientY - y]; box.style.cursor = 'grabbing'; });
  window.addEventListener('mouseup', () => { drag = null; box.style.cursor = 'grab'; });
  window.addEventListener('mousemove', (e) => { if (drag) { x = e.clientX - drag[0]; y = e.clientY - drag[1]; set(); } });
  st.style.transition = 'none'; setTimeout(() => window.gsPhotoLabels(), 50);
};

// ---- swipe between the photo and the matched image
window.gsSwipe = function (id) {
  const el = document.getElementById(id); if (!el) return;
  const top = el.querySelector('.top'), rng = el.parentElement.querySelector('input[type=range]');
  const set = () => { top.style.clipPath = 'inset(0 ' + (100 - rng.value) + '% 0 0)'; };
  rng.addEventListener('input', set); set();
};

// ---- clipboard paste of an image
document.addEventListener('paste', async (ev) => {
  const items = [...((ev.clipboardData || {}).items || [])].filter(i => i.type && i.type.startsWith('image/'));
  if (!items.length) return;
  ev.preventDefault();
  const f = items[0].getAsFile();
  const r = await fetch('/_geosint/paste', {method: 'POST', headers: {'content-type': f.type, 'x-filename': f.name || 'pasted.png'}, body: f});
  if (r.ok) emitEvent('geosint_paste', await r.json());
});
</script>
"""

# actions of the command palette and the keyboard: (id, name, key)
FAVICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
           '<circle cx="16" cy="16" r="13" fill="none" stroke="#8A2A2E" stroke-width="4"/>'
           '<circle cx="16" cy="16" r="8" fill="#FF4D4D"/></svg>')

ACTIONS = [
    ("new", "New analysis", "n"), ("lines", "Lines on or off", "l"), ("all", "Show all clues", "a"),
    ("mode:map", "Map", "m"), ("mode:sat", "Satellite", "s"), ("mode:terrain", "Terrain", "t"), ("mode:3d", "3D", "3"),
    ("mode:street", "Street", "v"), ("full", "Fullscreen", "f"), ("photo", "Photo, large view", "p"),
    ("view:map", "View: Answer", "1"), ("view:heat", "View: Possible area", "2"), ("view:compare", "View: Photo match", ""),
    ("view:skyline", "View: Skyline", ""), ("view:sun", "View: Sun and shadows", ""), ("view:weather", "View: Weather", ""),
    ("view:agreement", "View: Source agreement", ""), ("view:trace", "View: Trace", ""), ("view:file", "View: File", ""),
    ("export:html", "Export report (HTML)", "e"), ("export:json", "Export JSON", ""), ("export:geojson", "Export GeoJSON", ""),
    ("export:kml", "Export KML", ""), ("export:evidence", "Export evidence image (PNG)", ""), ("export:pack", "Export handover pack (zip)", ""), ("copy", "Copy summary", "c"), ("rerun", "Rerun the analysis", "r"),
    ("cases", "Cases", "h"), ("keys", "Keys and models", "k"), ("help", "Keyboard shortcuts", "?"),
]
KEY_OF = {k: a for a, _, k in ACTIONS if k and not a.startswith("view:") and a != "mode:3d"}
KEY_OF.update({"1": "view:map", "2": "view:heat", "3": "mode:3d"})


def short(name: str, n: int = LABEL_CHARS) -> str:
    """Name cut to n characters with an ellipsis; the full name goes in the hover title and the lists."""
    name = " ".join(str(name).split())
    return name if len(name) <= n else name[: n - 1].rstrip() + "…"


def short_file(name: str, n: int = FILE_CHARS) -> str:
    """File name cut to n characters, keeping the extension. Full name on hover."""
    stem, dot, ext = name.rpartition(".")
    if not dot or len(name) <= n + len(ext) + 1:
        return name
    return stem[:n].rstrip() + "…." + ext


def _save_upload(upload_dir: Path, data: bytes, name: str) -> Path:
    digest = hashlib.sha256(data).hexdigest()
    ext = Path(name).suffix.lower()
    if not re.fullmatch(r"\.[a-z0-9]{2,5}", ext):
        ext = ".bin"
    dest = upload_dir / f"{digest[:16]}{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return dest


def _size(n: int) -> str:
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{n / 1024:.0f} KB"


def _data_url(img) -> str:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _blurred_remote(net: Net, url: str, side: int = 900) -> str:
    """Fetch a photo, blur faces, return a data URL."""
    data, _ = net.get_bytes(url, engine="street")
    img = Image.open(io.BytesIO(data)).convert("RGB")
    img.thumbnail((side, side))
    return _data_url(faces.blur(img, faces.detect(img)))


def esc(s) -> str:
    return htmlmod.escape(str(s))


def ctag(cid: str, outcome: str) -> str:
    return f'<span class="ctag"><i style="background:{OUTCOME_HEX.get(outcome, "#94a3b8")}"></i>{esc(cid)}</span>'


def oc(outcome: str) -> str:
    """The outcome word in its colour; what it means on hover."""
    if not outcome:
        return ""
    return f'<span class="oc {OUTCOME_TONE.get(outcome, "none")}" title="{esc(S.OUTCOME_HELP.get(outcome, ""))}">{esc(S.OUTCOME.get(outcome, outcome))}</span>'


def matched_text(row: dict, rank) -> str:
    """What a clue matched at a place and how far, or why not, in a few words."""
    o = signals.at(row, rank)
    if o is None:
        return S.NOT_CHECKED_HERE
    ck = o.get("check") or {}
    d = ck.get("detail") or {}
    name = d.get("name") or ""
    dist = d.get("distance_m")
    if o["result"] == MATCH and name:
        return f"{name}" + (f", {fmt_radius(dist).lstrip('±')}" if dist is not None else "") + (f" · {o['source']}" if o["source"] else "")
    return o["text"] + (f" · {o['source']}" if o["source"] and o["result"] == MATCH else "")


def summary_html(sentences: list[str], tone: dict[str, str]) -> str:
    """Summary text with each [C3] as a clue chip that lights up that clue everywhere."""
    out = []
    for snt in sentences:
        e = esc(snt)
        e = re.sub(r"\[(C\d+)\]", lambda m: (f'<a class="cite sig" data-sig="{m.group(1)}" tabindex="0" role="button" '
                                            f'aria-label="clue {m.group(1)}" onclick="gsPick(\'{m.group(1)}\')">'
                                            f'<i style="background:{OUTCOME_HEX.get(tone.get(m.group(1), ""), "#94a3b8")}"></i>{m.group(1)}</a>'), e)
        out.append(e)
    return " ".join(out)


def tiles_for(r: Result, sel: int, rows: list[dict]) -> list[tuple]:
    """(key, title, word, tone, short line, full text) for File check, Time, Checks."""
    a, t = r.authenticity, r.time
    a_tone = {"NO SYNTHETIC SIGNALS": "match", "EDITED": "partial", "SYNTHETIC (declared)": "conflict", "LIKELY SYNTHETIC": "conflict"}.get(a.verdict, "none")
    a_line = a.generator or a.camera or a.method or S.verdict_means(a.verdict)
    a_full = " · ".join(x for x in (S.verdict_means(a.verdict), a.generator, a.method, a.camera) if x)
    src = timeline.label(t.taken_source) if t.taken_source else ""
    if t.verdict:
        t_word, t_tone = S.verdict_label(t.verdict), {"TIME-CONSISTENT": "match", "TIME-INCONSISTENT": "conflict", "TIME-BOUND": "partial"}.get(t.verdict, "none")
        t_line = t.window_local or t.capture_local or t.taken
        t_full = " · ".join(x for x in (t.taken, src, t.check or t.summary) if x)
    elif t.taken:
        t_word, t_tone, t_line = t.taken[:16], "none", src or S.NO_SHADOW
        t_full = " · ".join(x for x in (src, S.NOT_DECISIVE if t.check else S.NO_SHADOW, t.check) if x)
    else:
        t_word, t_tone, t_line, t_full = "No date", "none", S.NO_DATE_SUB, S.NO_DATE_SUB
    tl = signals.tally(rows, sel) if sel else {"matched": 0, "not_found": 0, "conflicts": 0, "cant": 0}
    n = tl["matched"] + tl["not_found"] + tl["conflicts"]
    if n:
        c_word = f"{tl['matched']} matched"
        c_tone = "conflict" if tl["conflicts"] else "match" if tl["matched"] else "none"
        c_line = S.tally_sub(tl["not_found"], tl["conflicts"])
        c_full = S.tally(tl["matched"], tl["not_found"], tl["conflicts"]) + (f" · {S.CANT_CHECK_LINE.format(n=tl['cant'])}" if tl["cant"] else "")
    else:
        why = r.no_checks or (S.NO_PLACE if not sel else "no clue could be checked here")
        c_word, c_tone, c_line, c_full = "None ran", "none", why, S.NO_CHECKS.format(why=why)
    return [("file", S.FILE_CHECK, S.verdict_label(a.verdict), a_tone, a_line, a_full),
            ("time", S.TIME, t_word, t_tone, t_line, t_full),
            ("checks", S.CHECKS, c_word, c_tone, c_line, c_full)]


def stack_words(cfg: config.Config, names: list[str]) -> str:
    """What is active, in plain words: 'Gemini + local model + GeoCLIP'."""
    from geosint.clues import geoclip

    parts = ["local model" if n == "ollama" else catalog.label(n) for n in names]
    if cfg.geoclip and cfg.vision and geoclip.available():
        parts.append("GeoCLIP")
    return " + ".join(parts) or "No AI model"


@dataclass
class Session:
    cfg: config.Config
    net: Net
    path: Path | None = None
    info: object | None = None
    result: Result | None = None
    case: cases.Case | None = None
    view: str = "empty"  # empty, analysing, result
    pane_view: str = "map"  # map or one of views.available()
    mode: str = "sat"
    sel: int = 1
    all_clues: bool = False
    lines: bool = True
    heat_on: bool = False
    band_on: bool = False  # the sun band drawn on the map over a located place
    busy: bool = False
    form: dict = field(default_factory=dict)  # context, guess, claim, date of the last run
    cam: dict = field(default_factory=lambda: {"az": 0.0, "tilt": 50.0, "dist": 62.0})


def main(host: str = "127.0.0.1", port: int = 8765, cfg: config.Config | None = None,
         provider_names: list[str] | None = None, show: bool = False, preload: Result | None = None) -> None:
    from fastapi import Request
    from fastapi.responses import JSONResponse
    from nicegui import app, run, ui

    def button(*args, **kwargs):
        """A button with no Quasar colour class: the console's own styles colour it."""
        kwargs.setdefault("color", None)
        return ui.button(*args, **kwargs)

    base_cfg = cfg or config.load()
    upload_dir = inputs.default_case_dir() / "uploads"

    @app.post("/_geosint/paste")
    async def paste(request: Request):
        data = await request.body()
        if not data or len(data) > MAX_UPLOAD:
            return JSONResponse({"error": "empty or too large"}, status_code=413)
        ctype = request.headers.get("content-type", "")
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}.get(ctype, ".png")
        name = Path(request.headers.get("x-filename") or f"pasted{ext}").name
        dest = _save_upload(upload_dir, data, Path(name).stem + ext)
        return {"id": dest.name, "name": name}

    @ui.page("/")
    def index() -> None:
        ui.dark_mode().enable()
        ui.add_head_html(CSS)
        ui.add_head_html(JS)
        s = Session(cfg=copy.deepcopy(base_cfg), net=Net(offline=base_cfg.offline, cache_days=base_cfg.cache_days))
        events: queue.Queue = queue.Queue()
        step_rows: dict[str, tuple] = {}
        board: dict = {"now": steps.Board(), "engine": None}
        refs: dict = {}

        def active() -> list[str]:
            return prov.selectable(s.cfg, list(provider_names)) if provider_names else prov.configured(s.cfg)

        # ================================================================= header
        with ui.header().classes("gs-head items-center gap-3 q-px-md no-wrap"):
            ui.html('<span class="gs-logo" aria-label="geosint">geos<span class="gs-i">\u0131<i></i></span>nt</span>', sanitize=False)
            file_chip = ui.html("", sanitize=False)
            stack_chip = ui.html("", sanitize=False).classes("cursor-pointer").on("click", lambda: open_keys())
            ui.space()
            ui.label(f"v{__version__}").classes("t-s muted mono")
            for icon, tip, act in (("dynamic_feed", "Actions · Ctrl+K", lambda: open_palette()), ("history", "Cases · H", lambda: open_cases()),
                                   ("key", "Keys and models · K", lambda: open_keys()), ("keyboard", "Keyboard shortcuts · ?", lambda: open_help())):
                ui.button(icon=icon, on_click=act).props(f"flat dense round aria-label='{tip.split(' · ')[0]}'").classes("hbtn").tooltip(tip)
            ui.button("New analysis", icon="add", on_click=lambda: new_analysis()).props(
                "unelevated no-caps dense").classes("btn btn-primary q-px-sm").tooltip("N")

        def refresh_header() -> None:
            names = active()
            where = prov.find_ollama(s.cfg) if "ollama" in names else ""
            words = stack_words(s.cfg, names) + (f" ({where})" if where and where != "this machine" else "")
            words += " · sensitive mode" if s.cfg.sensitive else ""
            col = "var(--ok)" if names else "var(--bad)"
            stack_chip.set_content(f'<span class="chip" title="{esc(S.STACK_HELP)}"><span class="dot" style="background:{col}"></span>{esc(words)}</span>')
            info = s.info
            if info is None:
                file_chip.set_content("")
            else:
                file_chip.set_content(f'<span class="chip" title="{esc(info.name)} · sha256 {esc(info.sha256)}">{esc(short_file(info.name))}'
                                      f' <span class="mono">{_size(info.size)} · {esc(info.sha256[:8])}</span></span>')

        # ================================================================= drawers
        with ui.right_drawer(value=False, fixed=True).props("overlay bordered width=520") as keys_drawer:
            keys_body = ui.column().classes("w-full gap-4 q-pa-md")
        with ui.right_drawer(value=False, fixed=True).props("overlay bordered width=520") as cases_drawer:
            cases_body = ui.column().classes("w-full gap-2 q-pa-md")

        # ----------------------------------------------------------- keys drawer
        key_ids = [p.id for p in catalog.all_providers() if p.api != "ollama"] + [n for n, *_ in S.KEYS_INFO]
        key_names = {**{p.id: p.label for p in catalog.all_providers()}, **{n: KEY_PAGES[n][0] for n, *_ in S.KEYS_INFO}}
        hw_state: dict = {}

        def open_keys() -> None:
            cases_drawer.hide()
            build_keys()
            keys_drawer.show()

        def build_keys() -> None:
            keys_body.clear()
            with keys_body:
                with ui.row().classes("w-full items-center no-wrap"):
                    ui.label("Keys and models").classes("t-h grow")
                    button("Close", on_click=keys_drawer.hide).props("flat no-caps").classes("btn btn-ghost")
                ui.label("Active: " + stack_words(s.cfg, active())).classes("t-b")
                ui.switch("Sensitive mode: only models that do not train on the image", value=s.cfg.sensitive,
                          on_change=lambda e: set_sensitive(e.value)).props("color=light-blue")
                ui.label("Local model").classes("sec-title")
                refs["ollama_line"] = ui.label().classes("t-s")
                ollama_model = ui.input("Local model name (empty: the best one that passed the test)", value=s.cfg.models.get("ollama", "")).props(
                    "dark outlined dense").classes("w-full")
                refs["hw_line"] = ui.label().classes("t-s muted")
                with ui.row().classes("w-full items-center no-wrap gap-2"):
                    refs["hw_suggest"] = ui.label().classes("t-s grow")
                    refs["pull_btn"] = button("Download", on_click=lambda: ask_pull()).props("flat no-caps").classes("btn")
                    refs["pull_btn"].set_visibility(False)
                refs["pull_ask"] = ui.row().classes("w-full items-center gap-2")
                refs["pull_ask"].set_visibility(False)
                refs["pull_bar"] = ui.linear_progress(value=0.0, show_value=False, size="6px", color="light-blue").props("rounded track-color=grey-9")
                refs["pull_bar"].set_visibility(False)
                ui.label("Hosted models and other keys").classes("sec-title")
                pick = ui.select({k: key_names[k] for k in key_ids}, value=key_ids[0], label="Service").props("dark outlined dense").classes("w-full")
                link = ui.html("", sanitize=False).classes("t-s")
                key_in = ui.input("Key", password=True, password_toggle_button=True).classes("w-full").props("dark outlined dense")
                model_in = ui.input("Model (empty: the fastest that passed the test)").classes("w-full").props("dark outlined dense")
                save_box = ui.checkbox("Save to the config file")
                state = ui.label().classes("t-s muted mono")

                def show_key() -> None:
                    p = catalog.get(pick.value)
                    url = p.signup if p else KEY_PAGES[pick.value][1]
                    link.set_content(f'<a class="lnk" href="{esc(url)}" target="_blank" rel="noopener">Get a key: {esc(url)}</a>')
                    state.set_text(f"{key_names[pick.value]}: {s.cfg.masked(pick.value)}")
                    model_in.set_visibility(p is not None)
                    model_in.set_value(s.cfg.models.get(pick.value, ""))

                def apply() -> None:
                    v = (key_in.value or "").strip()
                    if v:
                        s.cfg.keys[pick.value] = v
                        where = config.save_key(pick.value, v) if save_box.value else "memory only"
                        ui.notify(f"{key_names[pick.value]} key {s.cfg.masked(pick.value)} ({where})", type="positive")
                        key_in.set_value("")
                    if catalog.get(pick.value) is not None:
                        if (model_in.value or "").strip():
                            s.cfg.models[pick.value] = model_in.value.strip()
                        else:
                            s.cfg.models.pop(pick.value, None)
                    if (ollama_model.value or "").strip():
                        s.cfg.models["ollama"] = ollama_model.value.strip()
                    else:
                        s.cfg.models.pop("ollama", None)
                    show_key()
                    refresh_header()
                    if s.view == "empty":
                        render()

                pick.on_value_change(show_key)
                show_key()
                button("Apply", on_click=apply).props("unelevated no-caps").classes("btn btn-primary")
                ui.label("Providers").classes("sec-title")
                on = set(active())
                rows = []
                for p in catalog.all_providers():
                    state_ = "runs on this machine" if p.api == "ollama" else ("key set" if s.cfg.key(p.id) else "no key")
                    chosen = s.cfg.models.get(p.id) or ((catalog.recall(p.id, s.cfg, offline=True).get("ranked") or [{}])[0].get("model", ""))
                    rows.append(f'<tr><td><span class="dot" style="background:{"var(--ok)" if p.id in on else "#334155"}"></span> {esc(p.label)}</td>'
                                f'<td>{esc(p.cost)}</td><td>{esc(state_)}</td><td>{esc(chosen)}</td></tr>'
                                f'<tr><td></td><td colspan="3" class="muted">{esc(p.adds)} {esc(p.terms)}</td></tr>')
                ui.html(f'<table class="tbl"><tr><th>Provider</th><th>Cost</th><th>State</th><th>Model</th></tr>{"".join(rows)}</table>', sanitize=False)
            ui.timer(0.1, check_hardware, once=True)

        def set_sensitive(on: bool) -> None:
            s.cfg.sensitive = bool(on)
            refresh_header()
            if s.view == "empty":
                render()

        async def check_hardware() -> None:
            from geosint import hardware

            where = await run.io_bound(prov.find_ollama, s.cfg) if not s.cfg.offline else ""
            if "ollama_line" not in refs:
                return
            refs["ollama_line"].set_text(f"Ollama runs on {where} ({s.cfg.ollama_url})." if where else f"Ollama is not running at {s.cfg.ollama_url}.")
            hw = await run.io_bound(hardware.detect)
            refs["hw_line"].set_text(S.HW_LINE.format(hw=hw.line()))
            if not where:
                refs["hw_suggest"].set_text(S.HW_NO_OLLAMA)
                return
            have = await run.io_bound(prov.ollama_vision, s.cfg)
            choice = await run.io_bound(hardware.recommend, s.net, hw)
            hw_state["choice"] = choice
            from geosint.clues import local

            ok = bool(have) and hardware.light(hw, (await run.io_bound(local.spec, s.cfg, have[0])).size / 1e9)
            if ok:
                refs["hw_suggest"].set_text(S.HW_HAVE.format(model=prov._base(have[0])))
            elif choice is None:
                refs["hw_suggest"].set_text(S.HW_NONE)
            else:
                heavy = S.HW_HEAVY.format(model=prov._base(have[0])) + " " if have else ""
                refs["hw_suggest"].set_text(heavy + S.HW_SUGGEST.format(model=choice.model, size=choice.size_gb, speed=choice.speed))
                refs["pull_btn"].set_visibility(True)

        def ask_pull() -> None:
            choice = hw_state.get("choice")
            if choice is None:
                return
            box = refs["pull_ask"]
            box.clear()
            with box:
                ui.label(S.HW_ASK.format(model=choice.model, size=choice.size_gb)).classes("t-s grow")
                button("Download", on_click=lambda: do_pull()).props("unelevated no-caps").classes("btn btn-primary")
                button("No", on_click=lambda: box.set_visibility(False)).props("flat no-caps").classes("btn")
            box.set_visibility(True)

        async def do_pull() -> None:
            from geosint import hardware

            choice = hw_state["choice"]
            refs["pull_ask"].set_visibility(False)
            refs["pull_btn"].disable()
            refs["pull_bar"].set_visibility(True)
            prog = {"v": 0.0}

            def on_progress(done: int, total: int, _status: str) -> None:
                prog["v"] = done / total if total else prog["v"]

            timer = ui.timer(0.3, lambda: (refs["pull_bar"].set_value(prog["v"]),
                                           refs["hw_suggest"].set_text(S.PULLING.format(model=choice.model, pct=round(prog["v"] * 100)))))
            why = await run.io_bound(hardware.pull, s.cfg, choice.model, on_progress)
            timer.cancel()
            refs["pull_bar"].set_visibility(False)
            refs["pull_btn"].enable()
            refs["hw_suggest"].set_text(S.PULL_FAILED.format(why=why) if why else S.PULLED.format(model=choice.model))
            if not why:
                refs["pull_btn"].set_visibility(False)
                refresh_header()

        # ----------------------------------------------------------- cases drawer
        def open_cases() -> None:
            keys_drawer.hide()
            build_cases()
            cases_drawer.show()

        def build_cases() -> None:
            cases_body.clear()
            with cases_body:
                with ui.row().classes("w-full items-center no-wrap"):
                    ui.label("Cases").classes("t-h grow")
                    button("Close", on_click=cases_drawer.hide).props("flat no-caps").classes("btn btn-ghost")
                all_ = cases.all_cases()
                if not all_:
                    ui.label("No saved cases yet. Each analysis is saved here.").classes("muted")
                for c in all_:
                    th = c.thumb()
                    uri = "data:image/jpeg;base64," + base64.b64encode(th.read_bytes()).decode() if th else ""
                    with ui.row().classes("w-full items-center no-wrap gap-3 q-py-sm cursor-pointer").style(
                            "border-bottom:1px solid var(--line)").on("click", lambda _, c=c: open_case(c)):
                        if uri:
                            ui.image(uri).style("width:72px;height:54px;border-radius:6px;flex:none").props("fit=cover")
                        with ui.column().classes("gap-0 grow").style("min-width:0"):
                            ui.label(c.title or "Not located").classes("t-b ellipsis w-full")
                            ui.label(" · ".join(x for x in (c.level, c.name) if x)).classes("t-s muted ellipsis w-full")
                            ui.label(f"{c.id} · {c.created[:16].replace('T', ' ')} · {c.sha256[:8]}").classes("t-s muted mono")
                ui.label("Batch").classes("sec-title q-mt-md")
                ui.label("Add several images; each is analysed and saved as a case.").classes("t-s muted")
                ui.upload(label="Images", multiple=True, auto_upload=True, max_file_size=MAX_UPLOAD,
                          on_upload=lambda e: batch_add(e)).props("accept=image/* flat dark").classes("w-full drop")
                refs["batch_state"] = ui.label(f"{len(queue_files)} queued").classes("t-s muted")
                button("Run batch", on_click=lambda: run_batch()).props("unelevated no-caps").classes("btn btn-primary")

        def open_case(c: cases.Case) -> None:
            r = c.result()
            if r is None:
                ui.notify("This case's result could not be read.", type="negative")
                return
            cases_drawer.hide()
            s.case = c
            open_result(r, save=False)

        queue_files: list[tuple[Path, str]] = []

        async def batch_add(e) -> None:
            data = await e.file.read()
            queue_files.append((_save_upload(upload_dir, data, e.file.name), e.file.name))
            if "batch_state" in refs:
                refs["batch_state"].set_text(f"{len(queue_files)} queued")

        async def run_batch() -> None:
            if s.busy or not queue_files:
                return
            s.busy = True
            try:
                while queue_files:
                    path, name = queue_files.pop(0)
                    if "batch_state" in refs:
                        refs["batch_state"].set_text(f"Analysing {name}, {len(queue_files)} left")
                    info = inputs.describe(path, name=name)
                    r = await run.io_bound(Engine(s.cfg, s.net, None, provider_names).run, path, info, Options())
                    await run.io_bound(cases.new, r)
                if "batch_state" in refs:
                    refs["batch_state"].set_text("Batch done")
                build_cases()
            finally:
                s.busy = False

        # ================================================================= body
        with ui.element("div").classes("gs-main") as root:
            pane = ui.element("div").classes("gs-pane").props('role=region aria-label="Map and views"')
            with ui.element("div").classes("gs-panel").props('role=region aria-label="Answer"'):
                panel = ui.element("div").classes("gs-scroll")
                foot = ui.element("div").classes("gs-foot")
        overlay = ui.element("div")

        def banner() -> None:
            """One slim line when something is missing: what works, what is missing, one fix."""
            names = active()
            if len(names) >= 2 or s.view == "analysing":
                return
            line = (f"One model: {stack_words(s.cfg, names)}. A second cross-checks it." if names
                    else "No model reads photos. File, map and land checks run.")
            with panel, ui.element("div").classes("banner").style("margin:-24px -24px 0;").props("role=status"):
                ui.label(line).classes("grow")
                button("Set up a model" if not names else "Add a model", on_click=open_keys).props("flat dense no-caps").classes("lnk")

        # ================================================================= steps
        def refresh_steps() -> None:
            for row in board["now"]:
                if row.key not in step_rows:
                    continue
                mark, spin, detail, clock = step_rows[row.key]
                running = row.state == steps.RUNNING
                spin.set_visibility(running)
                mark.set_visibility(not running)
                if not running:
                    mark.set_text(STEP_MARK.get(row.state, "○"))
                    mark.style(f"color:{ {'done': 'var(--ok)', 'failed': 'var(--bad)', 'timed out': 'var(--part)'}.get(row.state, 'var(--muted)') }")
                detail.set_text(row.line() or (S.STEP_STATE[row.state] if row.state in (steps.TIMED_OUT, steps.FAILED) else ""))
                clock.set_text(steps.clock(row.elapsed()))
            if "bar" in refs:
                pct = board["now"].percent()
                refs["bar"].set_value(pct / 100)
                refs["bar_pct"].set_text(f"{pct}%")

        def steps_list() -> None:
            step_rows.clear()
            with ui.column().classes("w-full gap-1"):
                for row in board["now"]:
                    with ui.row().classes("w-full items-center no-wrap gap-2"):
                        mark = ui.label("○").classes("mono").style("width:16px;text-align:center;flex:none;color:var(--muted)")
                        spin = ui.html('<span class="spin" aria-hidden="true"></span>', sanitize=False).style("width:16px;flex:none")
                        spin.set_visibility(False)
                        ui.label(row.label).style("width:128px;flex:none")
                        detail = ui.label().classes("t-s muted ellipsis grow").style("min-width:0")
                        clock = ui.label().classes("t-s muted mono").style("flex:none")
                    step_rows[row.key] = (mark, spin, detail, clock)

        def pump() -> None:
            while not events.empty():
                item = events.get_nowait()
                try:
                    show_event(item)
                except Exception:  # noqa: BLE001 - a live preview must never stop the analysis
                    log.exception("live update failed")
            if s.view == "analysing":
                refresh_steps()

        def show_event(item: tuple) -> None:
            if item[0] == "__faces__":
                live_photo(item[1])
            elif item[0] == "__first__":
                live_photo(item[1])
                live_first(item[1])
            elif item[0] == "__clues__":
                live_photo(item[1], final=True)
            elif item[0] == "__place__":
                live_place(item[1], item[2])
            else:
                board["now"].update(item[0], item[1], item[2])

        ui.timer(0.2, pump)

        # ================================================================= input
        def load_file(path: Path, name: str) -> None:
            info = inputs.describe(path, name=name)
            if info.media_type != "image":
                ui.notify(f"{name}: not a readable image", type="negative")
                return
            s.path, s.info = path, info
            refresh_header()
            if "loaded" in refs:
                refs["loaded"].set_text(f"{name} · {info.format} {info.width}×{info.height} · {_size(info.size)}")

        async def on_upload(e) -> None:
            data = await e.file.read()
            load_file(_save_upload(upload_dir, data, e.file.name), e.file.name)
            e.sender.reset()

        def on_paste(e) -> None:
            args = e.args if isinstance(e.args, dict) else (e.args[0] if e.args else {})
            fid = str(args.get("id", ""))
            if UPLOAD_ID.match(fid):
                load_file(upload_dir / fid, str(args.get("name") or fid))

        ui.on("geosint_paste", on_paste)
        ui.on("gs_place", lambda e: refs["select_evt"](e) if "select_evt" in refs else None)
        ui.on("gs_large", lambda: photo_large(s.result) if s.result is not None else None)

        def new_analysis() -> None:
            if s.busy:
                return
            s.path = s.info = s.result = s.case = None
            s.view = "empty"
            refresh_header()
            render()

        # ================================================================= analyse
        async def analyse(form: dict | None = None) -> None:
            with root:
                await _analyse(form)

        async def _analyse(form: dict | None) -> None:
            if s.busy:
                return
            form = form or {k: (refs[k].value or "").strip() if k in refs else "" for k in ("url_in", "ctx", "guess", "claim", "date")}
            path, info = s.path, s.info
            s.busy = True
            try:
                if form.get("url_in"):
                    try:
                        res = await run.io_bound(inputs.resolve, form["url_in"], s.net)
                    except pages.WebPage as wp:
                        s.busy = False
                        await page_picker(wp.page)
                        return
                    except pages.NotImage as exc:
                        ui.notify(str(exc), type="negative")
                        return
                    path, info = res.path, res.info
                    s.path, s.info = path, info
                    refresh_header()
                if path is None:
                    ui.notify("Drop, paste or link an image first", type="warning")
                    return
                s.form = {k: form.get(k, "") for k in ("ctx", "guess", "claim", "date", "when")}
                s.form["search"] = form.get("search") or None
                s.view, s.pane_view = "analysing", "map"
                s.band_on = False
                board["now"] = steps.Board()
                render()
                shown = time.monotonic()
                progress = lambda a, b, c: events.put((a, b, c))  # noqa: E731
                claim = s.form["claim"]
                opts = Options(context=s.form["ctx"], guess=s.form["guess"], claim_place=claim,
                               claim_date=s.form["date"] if claim else "", mode="claim" if claim else "locate", search=s.form["search"],
                               when=s.form["when"])
                s.net.log.clear()
                eng = Engine(s.cfg, s.net, progress, provider_names)
                board["engine"] = eng
                eng.on_faces = lambda p: events.put(("__faces__", copy.copy(p)))
                eng.on_first = lambda p: events.put(("__first__", copy.copy(p)))
                eng.on_clues = lambda p: events.put(("__clues__", copy.copy(p)))
                eng.on_place = lambda c, ev: events.put(("__place__", c, ev))
                r = await run.io_bound(eng.run, path, info, opts)
                board["engine"] = None
                pump()
                board["now"].finish()
                refresh_steps()
                await asyncio.sleep(max(0.0, shown + MIN_ANALYSING_S - time.monotonic()))
                if s.case is not None and s.case.sha256 == r.input.sha256:
                    await run.io_bound(cases.update_result, s.case, r)
                    open_result(r, save=False)
                else:
                    open_result(r)
            except (OfflineMiss, FileNotFoundError, ValueError, OSError) as exc:
                log.warning("analysis stopped: %s", exc, exc_info=True)
                ui.notify(str(exc), type="negative")
                s.view = "empty"
                render()
            except Exception as exc:  # noqa: BLE001 - surface the error, keep the console alive
                log.exception("analysis failed")
                ui.notify(f"error: {exc}", type="negative", multi_line=True)
                s.view = "empty"
                render()
            finally:
                s.busy = False

        def cancel_run() -> None:
            eng = board.get("engine")
            if eng is not None:
                eng.cancel()
                if "cancel_btn" in refs:
                    refs["cancel_btn"].set_text(S.STOPPING)
                    refs["cancel_btn"].disable()

        def open_result(r: Result, save: bool = True) -> None:
            s.result, s.view, s.sel = r, "result", 1
            s.pane_view = "map"
            s.cam = {"az": 0.0, "tilt": 50.0, "dist": 62.0}
            s.path, s.info = Path(r.input.path), r.input
            if save:
                try:
                    s.case = cases.new(r)
                except OSError as exc:
                    s.case = None
                    ui.notify(f"Case not saved: {exc}", type="warning")
            with root:
                refresh_header()
                render()

        if preload is not None:
            ui.timer(0.3, lambda: open_result(preload), once=True)

        # ----------------------------------------------------------- page picker (inline, no dialog)
        async def page_picker(page) -> None:
            if not page.images:
                ui.notify("No images on the page", type="negative")
                return
            thumbs = await run.io_bound(lambda: [_data_url(faces.blur(t, faces.detect(t))) for t in (pages.thumbnail(im) for im in page.images)])
            pane.clear()
            with pane, ui.element("div").classes("view"):
                ui.label(page.title or page.url).classes("t-h")
                ui.label(f"{len(page.images)} images on this page. Pick one to analyse.").classes("muted")
                with ui.row().classes("gap-4 q-mt-md"):
                    for im, th in zip(page.images, thumbs, strict=True):
                        with ui.column().classes("card gap-1 cursor-pointer").on("click", lambda _, im=im: pick_one(im)):
                            ui.image(th).style("width:220px;height:150px;border-radius:8px").props("fit=cover")
                            ui.label(f"{im.width}×{im.height} · {_size(im.size)}").classes("t-s mono muted")

            async def pick_one(im) -> None:
                res = inputs.save(im.data, im.url, name=im.name, source_page=page.url)
                load_file(res.path, im.name)
                await analyse({**s.form, "url_in": ""})

        # ================================================================= render
        def render() -> None:
            for k in [k for k in refs if k not in ("ollama_line", "hw_line", "hw_suggest", "pull_btn", "pull_ask", "pull_bar", "batch_state")]:
                refs.pop(k)
            pane.clear()
            panel.clear()
            foot.clear()
            foot.set_visibility(s.view == "result")
            banner()
            if s.view == "empty":
                empty_view()
            elif s.view == "analysing":
                analysing_view()
            else:
                result_view(s.result)

        # ----------------------------------------------------------- empty
        def empty_view() -> None:
            with pane, ui.column().classes("absolute-full items-center justify-center q-pa-xl"), \
                    ui.column().classes("w-full gap-3").style("max-width:600px"):
                ui.label("Where was this photo taken?").classes("t-h")
                ui.upload(label="Drop, paste or browse", auto_upload=True, max_file_size=MAX_UPLOAD, on_upload=on_upload).props(
                    "accept=image/* flat dark").classes("w-full drop")
                refs["loaded"] = ui.label().classes("t-s mono muted")
                if s.info is not None:
                    refs["loaded"].set_text(f"{s.info.name} · {s.info.format} {s.info.width}×{s.info.height} · {_size(s.info.size)}")
                refs["url_in"] = ui.input(placeholder="Image or page URL").props("dark outlined dense clearable").classes("w-full")
                refs["url_in"].on("keydown.enter", lambda: analyse())
                button("Analyse", on_click=lambda: analyse()).props("unelevated no-caps size=lg").classes("btn btn-primary w-full")
            board["now"] = steps.Board()
            with panel:
                recent = cases.all_cases(8)
                ui.label("Recent").classes("sec-title")
                if not recent:
                    ui.label("No photos analysed yet.").classes("muted")
                for c in recent:
                    th = c.thumb()
                    img = f'<img src="data:image/jpeg;base64,{base64.b64encode(th.read_bytes()).decode()}" alt="">' if th else "<img alt=\"\">"
                    when = (c.log[-1]["time"] if c.log else c.created)[:16].replace("T", " ")
                    sub_ = " · ".join(x for x in (c.level, short_file(c.name), when) if x)
                    ui.html(f'<div class="recent">{img}<div style="min-width:0"><div class="ttl">{esc(c.title or "Not located")}</div>'
                            f'<div class="t-s muted">{esc(sub_)}</div></div></div>', sanitize=False).classes("w-full").on(
                        "click", lambda _, c=c: open_case(c))

        # ----------------------------------------------------------- analysing: the result layout, filling in
        def analysing_view() -> None:
            with pane:
                m = ui.leaflet(center=(20.0, 0.0), zoom=2, options={"zoomControl": False, "zoomSnap": 0.5, "worldCopyJump": True}).classes(
                    "absolute-full").style("height:100%")
                m.clear_layers()
                m.tile_layer(url_template=SAT_TILES, options={"attribution": SAT_ATTR, "maxZoom": 21, "maxNativeZoom": 19})
                refs["live_map"] = m
                with ui.element("div").classes("inset"):
                    refs["live_photo"] = ui.element("div").classes("photo")
                    with ui.element("div").classes("cap").props("aria-live=polite"):
                        refs["cap_spin"] = ui.html('<span class="spin" aria-hidden="true"></span>', sanitize=False)
                        refs["cap"] = ui.label("Hiding faces…")
            with panel:
                with ui.element("div").classes("card answer").props("aria-live=polite"):
                    refs["live_title"] = ui.label("Reading the photo…").classes("t-h")
                    refs["live_line"] = ui.label(s.info.name if s.info else "").classes("muted")
                with ui.column().classes("w-full gap-2"):
                    ui.label("Steps").classes("sec-title")
                    steps_list()
                with ui.row().classes("w-full items-center no-wrap gap-3"):
                    refs["bar"] = ui.linear_progress(value=0.0, show_value=False, size="8px", color="light-blue").props(
                        "rounded track-color=grey-9").classes("grow")
                    refs["bar_pct"] = ui.label("0%").classes("mono").style("flex:none;width:48px;text-align:right")
                refs["cancel_btn"] = button(S.CANCEL, on_click=cancel_run).props("flat no-caps").classes("btn")

        def live_photo(r: Result, final: bool = False) -> None:
            holder = refs.get("live_photo")
            if holder is None:
                return
            holder.clear()
            with holder:
                photo_block(r, interactive=False)
            if final:
                boxes, _ = annotate.clue_boxes(r)
                refs["cap_spin"].set_visibility(False)
                refs["cap"].set_text(S.clue_footer(len(boxes), r.faces))
            else:
                refs["cap"].set_text(S.GENERATING_BOXES)

        def live_first(r: Result) -> None:
            if "live_title" not in refs:
                return
            if not r.candidates:
                refs["live_line"].set_text("The first read named no place. Checking the clues…")
                return
            top = r.candidates[0]
            refs["live_title"].set_text(top.name)
            refs["live_line"].set_text(f"First read · {round(top.model_confidence * 100)}% · checking now")
            m = refs["live_map"]
            h = views.heat(r, checked=False)

            def place() -> None:
                m.run_map_method("invalidateSize")
                if h:
                    m.generic_layer(name="imageOverlay", args=[h["png"], h["bounds"], {"opacity": 0.85, "className": "heat", "interactive": False}])
                for i, c in enumerate(r.candidates, start=1):
                    m.generic_layer(name="circle", args=[[c.lat, c.lon], {"radius": max(c.radius_m or 0, 150.0), "color": "#94a3b8",
                                                                         "weight": 2 if i == 1 else 1, "fillOpacity": 0.05, "interactive": False}])
                radius = max(top.radius_m or 0, 300.0)
                m.run_map_method("flyTo", [top.lat, top.lon], max(3.0, min(16.0, 16 - math.log2(radius / 300))), {"duration": 1.0})

            ui.timer(0.3, place, once=True)

        def live_place(c, evidence: list) -> None:
            m = refs.get("live_map")
            if m is None:
                return
            for e in evidence:
                d = e.detail or {}
                if e.result != MATCH or d.get("lat") is None or d.get("lon") is None or haversine(c.lat, c.lon, d["lat"], d["lon"]) < 1:
                    continue
                m.generic_layer(name="polyline", args=[[[c.lat, c.lon], [d["lat"], d["lon"]]], {"color": LINE_HEX[MATCH], "weight": 2,
                                                                                              "interactive": False, "className": "draw"}])
                m.generic_layer(name="circleMarker", args=[[d["lat"], d["lon"]], {"radius": 4, "color": LINE_HEX[MATCH], "weight": 2, "fillOpacity": 0.9}])

        # ----------------------------------------------------------- photo with clue boxes
        def photo_block(r: Result, interactive: bool = True, side: int = 900, dom_id: str = "") -> None:
            """The face-blurred photo with a box in each clue's own colour; matched clues only unless "Show all clues"."""
            boxes, _ = annotate.clue_boxes(r, s.sel)
            shown = [b for b in boxes if s.all_clues or b["outcome"] in (MATCH, CONFLICT)] if interactive else boxes
            uri = annotate.to_data_uri(annotate.safe_image(r, side))
            parts = []
            for b in shown:
                x0, y0, x1, y1 = b["x0"], b["y0"], b["x1"], b["y1"]
                act = f' onclick="gsPick(\'{b["id"]}\')"' if interactive else ""
                parts.append(f'<div class="cbox sig" data-sig="{b["id"]}" style="--c:{b["color"]};left:{x0 * 100:.2f}%;top:{y0 * 100:.2f}%;'
                             f'width:{(x1 - x0) * 100:.2f}%;height:{(y1 - y0) * 100:.2f}%" title="{esc(b["id"])} · {esc(b["label"])}"{act}></div>'
                             f'<span class="clab sig" data-sig="{b["id"]}" data-box="[{x0:.4f},{y0:.4f},{x1:.4f},{y1:.4f}]" '
                             f'style="--c:{b["color"]};--t:{annotate.tag_text(b["color"])};left:{x0 * 100:.2f}%;top:{y0 * 100:.2f}%"{act}>{esc(b["id"])}</span>')
            ui.html(f'<div class="photo" {f"id={dom_id}" if dom_id else ""} role="img" aria-label="The photo, faces hidden, with {len(shown)} clue boxes">'
                    f'<div class="stage"><img src="{uri}" alt="" onload="gsPhotoLabels()"'
                    f'{" style=cursor:zoom-in onclick=emitEvent(&quot;gs_large&quot;)" if interactive and not dom_id else ""}>{"".join(parts)}</div></div>', sanitize=False).classes("w-full")
            if interactive:
                ui.run_javascript("window.gsBoxes = Object.assign(window.gsBoxes || {}, " + json.dumps(
                    {b["id"]: [b["x0"], b["y0"], b["x1"], b["y1"]] for b in boxes}) + "); setTimeout(gsPhotoLabels, 80);")

        def photo_large(r: Result) -> None:
            """Large view with zoom (wheel) and pan (drag); boxes stay aligned. Escape or Close returns."""
            overlay.clear()
            with overlay, ui.element("div").classes("ovl").props('role=dialog aria-label="Photo, large view"') as ov:  # noqa: SIM117 - the overlay and its frame are kept apart for clarity
                with ui.column().classes("items-end gap-2"):
                    with ui.row().classes("items-center gap-3"):
                        ui.label("Scroll to zoom, drag to move").classes("t-s muted")
                        button("Close", on_click=lambda: overlay.clear()).props("flat no-caps aria-label='Close'").classes("btn")
                    with ui.element("div").classes("box-l").props("id=gs-lb"):
                        photo_block(r, side=1800)
                    _, whole = annotate.clue_boxes(r, s.sel)
                    whole_chips(whole)
            ov.on("keydown.escape", lambda: overlay.clear())
            ov.on("click.self", lambda: overlay.clear())
            ui.run_javascript("setTimeout(() => gsLightbox('gs-lb'), 100)")

        def whole_chips(whole: list[dict]) -> None:
            if whole:
                ui.html('<div class="wchips">' + "".join(
                    f'<span class="cite sig" data-sig="{w["id"]}" onclick="gsPick(\'{w["id"]}\')" title="{esc(w["label"])}">'
                    f'<i style="background:{w["color"]}"></i>{esc(w["id"])} · {esc(short(w["label"], 28))}</span>' for w in whole) + "</div>", sanitize=False)

        # ----------------------------------------------------------- result
        def result_view(r: Result) -> None:
            avail = ["map"] + views.available(r)
            if s.pane_view not in avail:
                s.pane_view = "map"
            with pane:
                with ui.element("div").classes("vtabs" + ("" if s.pane_view == "map" else " wide")).props('role=tablist aria-label="Views"'):
                    for v in avail:
                        button(views.VIEW_LABEL[v], on_click=lambda _, v=v: set_view(v)).props(
                            f"flat no-caps dense role=tab aria-selected={'true' if v == s.pane_view else 'false'}").classes(
                            "vtab" + (" on" if v == s.pane_view else ""))
                if s.pane_view == "map":
                    map_view(r)
                else:
                    with ui.element("div").classes("view").props(f'role=tabpanel aria-label="{views.VIEW_LABEL[s.pane_view]}"'):
                        advanced_view(r, s.pane_view)
            with panel:
                answer_panel(r)
            with foot:
                export_bar(r)

        def set_view(v: str) -> None:
            s.pane_view = v
            render()

        # ----------------------------------------------------------- map: the pinpoint and its lines
        def map_view(r: Result) -> None:
            cands = r.candidates[:8]
            a = answer.of(r, s.sel)
            band = r.sun_band if r.sun_band.get("rects_up") else None
            if not cands and not (r.claim and r.claim.lat is not None) and band is None:
                with ui.column().classes("absolute-full items-center justify-center gap-3 q-pa-xl"):
                    with ui.element("div").style("width:min(900px,90%)"):
                        photo_block(r)
                    _, whole = annotate.clue_boxes(r, s.sel)
                    whole_chips(whole)
                    ui.label("Nothing to show on a map.").classes("muted")
                return
            sel_c = cands[s.sel - 1] if 1 <= s.sel <= len(cands) else None
            start = (sel_c.lat, sel_c.lon) if sel_c else (r.claim.lat, r.claim.lon) if r.claim and r.claim.lat is not None else (20.0, 0.0)
            world = band is not None and (s.band_on or not (sel_c or (r.claim and r.claim.lat is not None)))
            if world:  # the sun band spans the Earth: open on the whole of it
                start = (20.0, start[1])
            m = ui.leaflet(center=start, zoom=2 if world else 15, options={"maxZoom": 21, "zoomSnap": 0.5, "zoomControl": False}).classes("absolute-full").style("height:100%")
            m.clear_layers()
            refs["map"] = m
            st: dict = {"tiles": None, "over": []}

            def set_tiles() -> None:
                url, attr = TILES["sat" if s.mode in ("sat", "3d", "street") else s.mode]
                if st["tiles"] is not None:
                    m.remove_layer(st["tiles"])
                st["tiles"] = m.tile_layer(url_template=url, options={"attribution": attr, "maxZoom": 21, "maxNativeZoom": 19})
                ui.timer(0.3, lambda: st["tiles"].run_method("bringToBack"), once=True)

            rows = signals.rows(r)

            def overlays() -> None:
                for lyr in st["over"]:
                    m.remove_layer(lyr)
                st["over"] = []
                sel = s.sel
                c = cands[sel - 1] if 1 <= sel <= len(cands) else None
                tone_hex = LEVEL_HEX.get(a.level, "#94a3b8") if sel == 1 and a.located else "#38bdf8"
                if s.heat_on:
                    h = views.heat(r)
                    if h:
                        st["over"].append(m.generic_layer(name="imageOverlay", args=[h["png"], h["bounds"], {"opacity": 0.8, "className": "heat", "interactive": False}]))
                if band is not None and (c is None or s.band_on):  # where the sun stood as the shadows show
                    for key, col, op in (("rects_up", "#94a3b8", 0.10), ("rects", "#facc15", 0.28)):
                        polys = views.band_polygons(band.get(key) or [])
                        if polys:
                            st["over"].append(m.generic_layer(name="polygon", args=[polys, {"stroke": False, "fillColor": col, "fillOpacity": op,
                                                                                            "interactive": False}]))
                if c is not None and c.radius_m:
                    st["over"].append(m.generic_layer(name="circle", args=[[c.lat, c.lon], {
                        "radius": c.radius_m, "color": tone_hex, "weight": 2, "fillOpacity": 0.08, "interactive": False}]))
                cam = views.camera(r, sel) if c is not None else None
                cone = None if cam is not None else views.skyline(r)  # a camera fix carries the heading already
                if c is not None and cone and cone["result"] == MATCH and cone["rank"] == sel and cone.get("heading") is not None:
                    reach = max((c.radius_m or 0) * 4, 1500.0)
                    pts = [[c.lat, c.lon]] + [_dest(c.lat, c.lon, cone["heading"] + d, reach) for d in
                                              (-cone["fov"] / 2, -cone["fov"] / 4, 0, cone["fov"] / 4, cone["fov"] / 2)]
                    st["over"].append(m.generic_layer(name="polygon", args=[pts, {"color": "#e8eef5", "weight": 1, "fillOpacity": 0.08,
                                                                                  "dashArray": "4 4", "interactive": False}]))
                if cam is not None:  # where the camera stood and what it saw
                    from geosint.verify import camera as camera_fit

                    reach = max(cam["radius_m"] * 4, 250.0)
                    st["over"].append(m.generic_layer(name="polygon", args=[camera_fit.wedge(cam["lat"], cam["lon"], cam["heading"], cam["fov"], reach), {
                        "color": "#facc15", "weight": 1, "fillOpacity": 0.12, "interactive": False}]))
                    st["over"].append(m.generic_layer(name="circleMarker", args=[[cam["lat"], cam["lon"]], {
                        "radius": 6, "color": "#0b0f14", "weight": 2, "fillColor": "#facc15", "fillOpacity": 1}]))
                if r.claim and r.claim.lat is not None:
                    st["over"].append(m.generic_layer(name="circleMarker", args=[[r.claim.lat, r.claim.lon], {"radius": 8, "color": "#e8eef5",
                                                                                                             "dashArray": "3 3", "fillOpacity": 0}]))
                labels, points = [], {}
                if c is not None and s.lines:
                    seen: set = set()
                    for imp, row in enumerate(sorted(rows, key=lambda x: signals.strength(x, sel))):
                        for pt in row["points"]:
                            if pt["candidates"] and sel not in pt["candidates"]:
                                continue
                            if pt["result"] != MATCH and not (s.all_clues and pt["result"] == CONFLICT):
                                continue
                            key = (row["id"], round(pt["lat"], 5), round(pt["lon"], 5))
                            if key in seen or haversine(c.lat, c.lon, pt["lat"], pt["lon"]) < 1:
                                continue
                            seen.add(key)
                            col = LINE_HEX[pt["result"]]
                            st["over"].append(m.generic_layer(name="polyline", args=[[[c.lat, c.lon], [pt["lat"], pt["lon"]]], {
                                "color": col, "weight": 2, "opacity": 0.95, "dashArray": "8 6" if pt["result"] == CONFLICT else None,
                                "interactive": False, "className": f"sig sig-{row['id']} draw"}]))
                            dot = m.generic_layer(name="circleMarker", args=[[pt["lat"], pt["lon"]], {
                                "radius": 5, "color": col, "weight": 2, "fillOpacity": 0.95, "className": f"sig sig-{row['id']}"}])
                            st["over"].append(dot)
                            full = str(pt.get("name") or row["what"])
                            dist = pt.get("distance_m")
                            if dist is None:
                                dist = round(haversine(c.lat, c.lon, pt["lat"], pt["lon"]))
                            text = f'{row["id"]} · {esc(short(full))} · {fmt_radius(dist).lstrip("±")}'
                            labels.append((dot, f'<span data-sig="{row["id"]}" title="{esc(full)}" onclick="gsPick(\'{row["id"]}\')">{text}</span>', col, imp))
                            points.setdefault(row["id"], [pt["lat"], pt["lon"]])
                markers = []
                for i, cc in enumerate(cands, start=1):
                    if i in rejected():
                        continue
                    mk = m.marker(latlng=(cc.lat, cc.lon))
                    st["over"].append(mk)
                    markers.append((mk, i, cc))

                def decorate() -> None:
                    for mk, i, cc in markers:
                        if i == sel:
                            mk.run_method(":setIcon", f"L.divIcon({{className:'pin-a',html:'<div style=\"background:{tone_hex}\"></div>',iconSize:[26,26],iconAnchor:[13,28]}})")
                            mk.run_method("setZIndexOffset", 1000)
                        else:
                            mk.run_method(":setIcon", f"L.divIcon({{className:'pin-o',html:'<div>{i}</div>',iconSize:[24,24],iconAnchor:[12,12]}})")
                        mk.run_method("bindTooltip", f"#{i} {esc(cc.name)} · {round(cc.score * 100)}%", {"direction": "top"})
                    for dot, label, col, imp in labels:
                        kind = "lbl lbl-m" if col == LINE_HEX[MATCH] else "lbl lbl-c"
                        dot.run_method("bindTooltip", label, {"permanent": True, "direction": "center", "className": kind, "interactive": True,
                                                              "col": col, "imp": imp})
                    for mk, i, _ in markers:
                        mk.run_method(":on", "'click'", f"() => emitEvent('gs_place', {i})")
                    js = f"window.gsMapId = {m.id}; window.gsPoints = {json.dumps(points)};"
                    if c is not None:
                        js += f"window.gsHome = [[{c.lat}, {c.lon}], {zoom_for(c)}];"
                    js += f"setTimeout(() => window.gsLabels({m.id}), 80);"
                    ui.run_javascript(js)

                ui.timer(0.5, decorate, once=True)

            refs["overlays"] = overlays

            def zoom_for(c) -> float:
                return max(4.0, min(18.0, 17 - math.log2(max(c.radius_m or 150, 50) / 150)))

            async def select(i: int) -> None:
                with root:
                    s.sel = i
                    render()
                    if s.mode == "3d":
                        await build_3d()
                    elif s.mode == "street":
                        await build_street()

            refs["select"] = select
            refs["select_evt"] = lambda e: select(int(e.args if not isinstance(e.args, list) else e.args[0]))

            def init_map() -> None:
                m.run_map_method(":addControl", "L.control.scale({imperial: false, position: 'bottomleft'})")
                ui.run_javascript(f"getElement({m.id}).map.attributionControl.setPosition('bottomright');"
                                  f"getElement({m.id}).map.getContainer().setAttribute('aria-label', 'Map of the answer and the clues it was found from')")
                if world:
                    m.run_map_method("setView", list(start), 2)
                elif sel_c is not None:
                    m.run_map_method("setView", [sel_c.lat, sel_c.lon], zoom_for(sel_c))

            set_tiles()
            overlays()
            ui.timer(0.6, init_map, once=True)

            layer3d = ui.element("div").classes("absolute-full").style("z-index:1000;background:#05080c")
            layer_street = ui.element("div").classes("absolute-full").style("z-index:1000;background:var(--bg)")

            # ---- 3D: terrain with imagery, pins, radius rings, matched features
            def cam_move() -> None:
                sc = refs.get("scene")
                if sc is None:
                    return
                az, tilt, d = math.radians(s.cam["az"]), math.radians(s.cam["tilt"]), s.cam["dist"]
                h0 = refs.get("h0", 0.0)
                sc.move_camera(x=d * math.sin(tilt) * math.sin(az), y=-d * math.sin(tilt) * math.cos(az), z=h0 + d * math.cos(tilt),
                               look_at_x=0, look_at_y=0, look_at_z=h0, up_x=0, up_y=0, up_z=1, duration=0.4)

            async def build_3d() -> None:
                layer3d.clear()
                refs.pop("scene", None)
                c = cands[s.sel - 1] if 1 <= s.sel <= len(cands) else None
                if c is None:
                    return
                with layer3d, ui.column().classes("absolute-full items-center justify-center") as wait:
                    ui.html('<span class="spin"></span>', sanitize=False)
                    ui.label("Loading terrain…").classes("muted")
                try:
                    t = await run.io_bound(terrain.load, s.net, c.lat, c.lon, c.radius_m)
                except Exception as exc:  # noqa: BLE001 - tile server down or offline cache miss
                    wait.clear()
                    with wait:
                        ui.label(f"Terrain is not available: {str(exc)[:120]}").classes("muted")
                    return
                layer3d.clear()
                scale, ex = 100 / t.size_m, 1.5
                base = float(t.heights.min())
                tex = "data:image/jpeg;base64," + base64.b64encode(t.texture).decode()

                def z_at(lat: float, lon: float) -> float:
                    return (t.height_at(lat, lon) - base) * scale * ex

                with layer3d:
                    sc = ui.scene(grid=False, background_color="#05080c").classes("absolute-full")
                    refs["scene"] = sc
                    with sc:
                        sc.texture(tex, terrain.mesh(t, scale, ex))
                        for i, cc in enumerate(cands, start=1):
                            x, y = t.local(cc.lat, cc.lon)
                            if abs(x) > t.size_m / 2 or abs(y) > t.size_m / 2:
                                continue
                            x, y, z = x * scale, y * scale, z_at(cc.lat, cc.lon)
                            col = LEVEL_HEX.get(a.level, "#38bdf8") if i == s.sel else "#94a3b8"
                            sc.cylinder(0.25, 0.25, 8, 8).move(x, y, z + 4).rotate(math.pi / 2, 0, 0).material(col)
                            sc.sphere(1.2).move(x, y, z + 8.5).material(col)
                            sc.text(f"#{i}", "color:#fff;font:600 13px ui-monospace,monospace;background:rgba(10,13,18,.9);"
                                    "padding:1px 6px;border-radius:4px").move(x, y, z + 11)
                            if cc.radius_m and cc.radius_m * scale < 60:
                                rr = cc.radius_m * scale
                                sc.ring(max(rr - 0.35, 0.01), rr, 96).move(x, y, z + 0.6).material(col, opacity=0.9)
                        for e in r.evidence:
                            d = e.detail or {}
                            if s.sel in e.candidates and e.result == MATCH and d.get("lat") is not None and d.get("lon") is not None:
                                x, y = t.local(d["lat"], d["lon"])
                                if abs(x) < t.size_m / 2 and abs(y) < t.size_m / 2:
                                    sc.sphere(0.7).move(x * scale, y * scale, z_at(d["lat"], d["lon"]) + 1).material(OUTCOME_HEX[MATCH])
                    with ui.element("div").classes("legend").style("left:auto;right:16px;bottom:88px"):
                        ui.label("Drag to turn. Scroll to zoom.").classes("t-s muted")
                refs["h0"] = z_at(c.lat, c.lon)
                ui.timer(0.4, cam_move, once=True)

            # ---- street: the photo beside the nearest street-level photo, both with faces hidden
            async def build_street() -> None:
                layer_street.clear()
                c = cands[s.sel - 1] if 1 <= s.sel <= len(cands) else None
                with layer_street, ui.row().classes("absolute-full no-wrap items-start gap-4").style("padding:72px 24px 88px"):
                    with ui.column().classes("gap-2").style("flex:1;min-width:0"):
                        ui.label("The photo").classes("sec-title")
                        ui.image(annotate.to_data_uri(annotate.safe_image(r, 1100))).classes("w-full").props("fit=contain").style("max-height:calc(100vh - 260px);border-radius:8px")
                    holder = ui.column().classes("gap-2").style("flex:1;min-width:0")
                with holder:
                    ui.label("Street level").classes("sec-title")
                    ui.html('<span class="spin"></span>', sanitize=False)
                if c is None:
                    holder.clear()
                    return
                try:
                    ref = await run.io_bound(streetlevel.nearest, s.net, s.cfg, c.lat, c.lon)
                except Exception:  # noqa: BLE001 - fall back to the reference photos of the result
                    ref = None
                if ref is None and r.references:
                    p = min(r.references, key=lambda p: haversine(c.lat, c.lon, p["lat"], p["lon"]))
                    ref = {"thumb": p["thumb"], "page": p["page"], "distance_m": round(haversine(c.lat, c.lon, p["lat"], p["lon"])),
                           "source": "Wikimedia Commons", "title": p.get("title", "")}
                uri = ""
                if ref:
                    try:
                        uri = await run.io_bound(_blurred_remote, s.net, ref["thumb"])
                    except Exception:  # noqa: BLE001
                        uri = ""
                holder.clear()
                with holder:
                    ui.label("Street level").classes("sec-title")
                    if uri:
                        ui.image(uri).classes("w-full").props("fit=contain").style("max-height:calc(100vh - 260px);border-radius:8px")
                    if ref:
                        ui.label(f"{ref['source']} · {ref['distance_m']} m from the pin" + (f" · {ref['title'][:60]}" if ref.get("title") else "")).classes("t-s muted")
                        ui.link(f"Open in {ref['source']}", ref["page"], new_tab=True).classes("lnk")
                    else:
                        ui.label("No street-level photo near this place.").classes("muted")
                    if c.links.get("street_view"):
                        ui.link("Open Google Street View", c.links["street_view"], new_tab=True).classes("lnk")

            async def switch(mode: str) -> None:
                s.mode = mode
                set_tiles()
                show_mode()
                if mode == "3d":
                    await build_3d()
                elif mode == "street":
                    await build_street()
                else:
                    ui.timer(0.2, lambda: ui.run_javascript(f"getElement({m.id}).map.invalidateSize()"), once=True)
                paint_ctrl()

            refs["switch"] = switch

            # ---- photo inset, top right
            inset = ui.element("div").classes("inset")
            with inset:
                photo_block(r)
                boxes, whole = annotate.clue_boxes(r, s.sel)
                whole_chips(whole)
                n_shown = len([b for b in boxes if s.all_clues or b["outcome"] in (MATCH, CONFLICT)])
                with ui.element("div").classes("cap"):
                    ui.label(f"{S.count(n_shown, 'clue box', 'clue boxes')} · {S.count(r.faces, 'face', 'faces')} hidden").classes("grow")
                    button("Large", on_click=lambda: photo_large(r)).props("flat dense no-caps aria-label='Show the photo large'").classes("lnk").tooltip("P")

            # ---- one control bar
            ctrl_btns: dict = {}
            with ui.element("div").classes("ctrl").props('role=toolbar aria-label="Map controls"'):
                for k, label in MODES.items():
                    ctrl_btns[k] = button(label, on_click=lambda _, k=k: switch(k)).props("flat dense no-caps").tooltip(
                        {"map": "M", "sat": "S", "terrain": "T", "3d": "3", "street": "V"}[k])
                ui.element("div").classes("sep")
                button("−", on_click=lambda: m.run_map_method("zoomOut")).props("flat dense aria-label='Zoom out'").tooltip("Zoom out")
                button("+", on_click=lambda: m.run_map_method("zoomIn")).props("flat dense aria-label='Zoom in'").tooltip("Zoom in")
                button("Fullscreen", on_click=lambda: fullscreen()).props("flat dense no-caps").tooltip("F")
                ui.element("div").classes("sep")
                ctrl_btns["lines"] = button("Lines", on_click=lambda: toggle_lines()).props("flat dense no-caps").tooltip("Lines from the pin to each matched clue · L")
                ctrl_btns["all"] = button("All clues", on_click=lambda: toggle_all()).props("flat dense no-caps").tooltip("Show all clues · A")
                if views.heat_sources(r):
                    ctrl_btns["heat"] = button("Possible area", on_click=lambda: toggle_heat()).props("flat dense no-caps").tooltip(
                        "Layer: where the models and GeoCLIP put the photo, weighted by the checks")

            def paint_ctrl() -> None:
                for k, b in ctrl_btns.items():
                    on = s.mode == k if k in MODES else {"lines": s.lines, "all": s.all_clues, "heat": s.heat_on}[k]
                    b.classes(replace="on" if on else "")
                    b.props(f"aria-pressed={'true' if on else 'false'}")

            def show_mode() -> None:
                layer3d.set_visibility(s.mode == "3d")
                layer_street.set_visibility(s.mode == "street")
                inset.set_visibility(s.mode in ("map", "sat", "terrain"))

            paint_ctrl()
            show_mode()
            if s.heat_on and views.heat_sources(r):
                with ui.element("div").classes("legend"):
                    heat_legend(views.heat(r))
            if s.mode == "3d":
                ui.timer(0.1, build_3d, once=True)
            elif s.mode == "street":
                ui.timer(0.1, build_street, once=True)

        def fullscreen() -> None:
            ui.run_javascript(f"const el=document.getElementById('c{pane.id}');"
                              "if(document.fullscreenElement)document.exitFullscreen();else el.requestFullscreen();"
                              "setTimeout(()=>{ if (window.gsMapId) getElement(window.gsMapId).map.invalidateSize(); }, 300);")

        def toggle_lines() -> None:
            s.lines = not s.lines
            render()

        def toggle_all() -> None:
            s.all_clues = not s.all_clues
            render()

        def toggle_heat() -> None:
            s.heat_on = not s.heat_on
            render()

        def heat_legend(h: dict | None) -> None:
            if not h:
                return
            ui.label("Possible area").classes("sec-title")
            ui.html('<div style="height:10px;width:200px;border-radius:3px;background:linear-gradient(90deg, rgba(245,158,11,.05), rgba(245,158,11,.75))"></div>'
                    '<div class="t-s muted" style="display:flex;justify-content:space-between;width:200px"><span>less likely</span><span>more likely</span></div>',
                    sanitize=False)
            for x in h["shares"]:
                ui.label(f"#{x['rank']} {short(x['name'], 30)} · {x['pct']}% inside its radius").classes("t-s")

        # ----------------------------------------------------------- the answer panel
        def rejected() -> set[int]:
            return set(s.case.rejected) if s.case else set()

        def answer_panel(r: Result) -> None:
            a = answer.of(r, s.sel)
            sel = s.sel if 1 <= s.sel <= len(r.candidates) else 0
            c = r.candidates[sel - 1] if sel else None
            rows = signals.rows(r)
            removed = set(s.case.removed_clues) if s.case else set()
            rows = [x for x in rows if x["id"] not in removed]
            tone = {x["id"]: signals.outcome(x, sel or 1) for x in rows}
            # 1. answer card
            with ui.element("div").classes("card answer").props('aria-label="Answer"'):
                if s.sel != 1 and c is not None:
                    ui.label(f"Possible place #{s.sel}").classes("sec-title")
                    ui.label(c.name).classes("t-h")
                    ui.label(f"{round(c.score * 100)}% · {fmt_radius(c.radius_m)}").classes("mono")
                    button("Back to the answer", on_click=lambda: refs["select"](1)).props("flat dense no-caps").classes("lnk self-start")
                elif a.located:
                    ui.label(a.title).classes("t-h").props(f'title="{esc(a.title)}"')
                    with ui.row().classes("items-center gap-2"):
                        col = TONE[answer.LEVEL_TONE.get(a.level, "none")]
                        ui.html(f'<span class="lvl" style="color:{col}">{esc(a.level_label)}</span>', sanitize=False).tooltip(
                            S.verdict_means(r.verdict, r.level))
                        if a.radius:
                            ui.label(a.radius).classes("mono")
                        if a.confidence is not None:
                            ui.label(f"{a.confidence}%").classes("mono").tooltip(S.CALIBRATION_HELP if not r.calibrated else "")
                    ui.label(a.how)
                    if a.counts:
                        ui.label(a.counts).classes("t-s muted")
                else:
                    ui.label("Not located").classes("t-h")
                    ui.label(a.how)
                    if a.counts:
                        ui.label(a.counts).classes("t-s muted")
                    if a.help[0] == "keys":
                        button(a.help[1], on_click=open_keys).props("unelevated no-caps").classes("btn btn-primary self-start")
                if r.claim:
                    ctone = {"CONSISTENT": "match", "INCONSISTENT": "conflict"}.get(r.claim.verdict, "none")
                    ui.html(f'<div class="t-s"><span class="oc {ctone}">{esc(S.verdict_label(r.claim.verdict))}</span> · claimed: {esc(r.claim.place)}'
                            + (f" {esc(r.claim.date)}" if r.claim.date else "") + "</div>", sanitize=False).tooltip(
                        "; ".join(r.claim.reasons[:3]) or S.verdict_means(r.claim.verdict))
            # 2. summary
            sm = r.summary or {}
            if sm.get("sentences"):
                with ui.column().classes("w-full gap-2"):
                    ui.label("Summary").classes("sec-title")
                    ui.html(summary_html(sm["sentences"][:4], tone), sanitize=False).style("line-height:1.6")
            # 3. location
            if c is not None:
                with ui.column().classes("w-full gap-2"):
                    ui.label("Location").classes("sec-title")
                    coords = f"{c.lat:.6f}, {c.lon:.6f}"
                    with ui.row().classes("items-center gap-3 no-wrap"):
                        ui.label(coords).classes("mono")
                        button("Copy", on_click=lambda: (ui.clipboard.write(coords), ui.notify("Coordinates copied"))).props(
                            "flat dense no-caps aria-label='Copy coordinates'").classes("lnk")
                    with ui.row().classes("gap-4"):
                        if c.links.get("google_maps"):
                            ui.link("Open in maps", c.links["google_maps"], new_tab=True).classes("lnk")
                        ui.link("Satellite", f"https://www.google.com/maps/@{c.lat:.6f},{c.lon:.6f},{zoom_link(c)}z/data=!3m1!1e3", new_tab=True).classes("lnk")
                        if c.links.get("street_view"):
                            ui.link("Street view", c.links["street_view"], new_tab=True).classes("lnk")
            # 4. three tiles
            with ui.element("div").classes("tiles"):
                for key, title, word, tn, line, full in tiles_for(r, sel, rows):
                    with ui.element("div").classes("tile").props(f'role=button tabindex=0 aria-label="{esc(title)}: {esc(word)}"').on(
                            "click", lambda _, k=key: open_tile(k)).tooltip(full):
                        ui.label(title).classes("sec-title")
                        ui.label(word).classes("w").style(f"color:{TONE[tn]}")
                        ui.label(line).classes("l")
            # 5. how it was found
            found = sorted(signals.checked(rows, sel), key=lambda x: signals.strength(x, sel)) if sel else []
            n_un, _, unrows = signals.cant_check(rows, sel or 1)
            if found or n_un or (s.case and s.case.added_clues):
                with ui.column().classes("w-full gap-0") as ev:
                    refs["sec_checks"] = ev
                    ui.label("How it was found").classes("sec-title q-mb-sm")
                    for x in found:
                        clue_row(x, sel)
                    if s.case:
                        for ad in s.case.added_clues:
                            with ui.element("div").classes("crow"):
                                ui.html(ctag(ad["id"], CANT_CHECK), sanitize=False)
                                with ui.column().classes("gap-0").style("min-width:0"):
                                    ui.label(ad["what"]).classes("what")
                                    ui.label("added by the analyst" + (f" · {ad.get('note')}" if ad.get("note") else "")).classes("sub")
                                ui.html(oc(CANT_CHECK), sanitize=False)
                    if n_un:
                        with ui.expansion(f"Can't check: {n_un}", value=False).classes("w-full").props("dense"):
                            for x in unrows:
                                clue_row(x, sel or 1)
                    clue_tools()
            # 6. other possible places
            others = [(i, cc) for i, cc in enumerate(r.candidates[:8], start=1) if i != sel]
            if others:
                with ui.expansion(f"Other possible places: {len(others)}", value=False).classes("w-full").props("dense"):
                    for i, cc in others:
                        place_row(i, cc)
            # 7. the case
            if s.case is not None:
                case_block()
            # 8. detail, one click deeper
            with ui.expansion("File check", value=False).classes("w-full").props("dense") as sec:
                refs["sec_file"] = sec
                file_detail(r)
            with ui.expansion("Time", value=False).classes("w-full").props("dense") as sec:
                refs["sec_time"] = sec
                time_detail(r)
            if r.notes:
                with ui.expansion(f"Notes: {len(r.notes)}", value=False).classes("w-full").props("dense"):
                    for note in r.notes:
                        ui.label(note).classes("t-s")
            with ui.expansion("Reverse image search", value=False).classes("w-full").props("dense"):
                ui.label(S.REVERSE_SEARCH_WARNING).classes("t-s muted")
                with ui.row().classes("gap-4 items-center"):
                    for name, url in r.search_links.items():
                        ui.link(name, url, new_tab=True).classes("lnk")
                    button("Face-blurred copy", on_click=lambda: blurred_copy(r)).props("flat dense no-caps").classes("lnk")
            if r.log:
                with ui.expansion(f"Technical log: {len(r.log)}", value=False).classes("w-full").props("dense"):
                    for line in r.log:
                        ui.label(line).classes("t-s muted mono")

        def zoom_link(c) -> int:
            return int(max(4, min(20, 18 - math.log2(max(c.radius_m or 150, 50) / 150))))

        def open_tile(key: str) -> None:
            if key == "checks" and "sec_checks" in refs:
                ui.run_javascript(f"getHtmlElement({refs['sec_checks'].id})?.scrollIntoView({{behavior:'smooth',block:'start'}})")
                return
            sec = refs.get(f"sec_{key}")
            if sec is not None:
                sec.open()
                ui.run_javascript(f"setTimeout(() => getHtmlElement({sec.id})?.scrollIntoView({{behavior:'smooth',block:'start'}}), 150)")
            if key == "file" and s.result is not None:
                set_view("file")
            elif key == "time" and s.result is not None and "sun" in views.available(s.result):
                set_view("sun")

        def clue_row(x: dict, sel) -> None:
            """One clue: colour and C-tag, what was seen, what it matched and how far, the outcome word. Click for the detail."""
            out = signals.outcome(x, sel)
            line = ui.element("div").classes("crow sig").props(f'data-sig="{x["id"]}" role=button tabindex=0 aria-expanded=false')
            with line:
                ui.html(ctag(x["id"], out), sanitize=False)
                with ui.column().classes("gap-0").style("min-width:0"):
                    ui.label(x["what"]).classes("what").tooltip(x["what"])
                    ui.label(matched_text(x, sel)).classes("sub")
                ui.html(oc(out), sanitize=False)
            det = ui.element("div").classes("crow-det")
            with det:
                for ck in x["checks"]:
                    if isinstance(sel, int) and sel not in ck["candidates"] and signals.ALL not in ck["candidates"]:
                        continue
                    with ui.row().classes("no-wrap items-start gap-2"):
                        ui.html(oc(ck["result"]), sanitize=False)
                        ui.label(f"{ck['check']} · {ck['source']}").style("word-break:break-word")
                        url = (ck.get("detail") or {}).get("url")
                        if url:
                            ui.link("source", url, new_tab=True).classes("lnk")
                if not x["checks"]:
                    ui.label((signals.at(x, sel) or {}).get("text") or "No check ran for this clue.").classes("muted")
                if s.case is not None:
                    note = ui.input("Note on this clue", value=s.case.clue_notes.get(x["id"], "")).props("dark outlined dense").classes("w-full")
                    note.on("blur", lambda _, cid=x["id"], n=note: save_clue_note(cid, n.value))
                    button("Remove this clue", on_click=lambda _, cid=x["id"]: remove_clue(cid)).props("flat dense no-caps").classes("lnk self-start")
            det.set_visibility(False)

            def flip(_=None) -> None:
                det.set_visibility(not det.visible)
                line.props(f"aria-expanded={'true' if det.visible else 'false'}")
                ui.run_javascript(f"gsPick('{x['id']}')")

            line.on("click", flip)
            line.on("keydown.enter", flip)

        def place_row(i: int, cc) -> None:
            rej = i in rejected()
            pinned = s.case is not None and i in s.case.pinned
            with ui.element("div").classes("place" + (" rej" if rej else "")):
                ui.html(f'<div class="pnum" role="button" tabindex="0" aria-label="Show possible place {i}">{i}</div>', sanitize=False).on(
                    "click", lambda _, i=i: refs["select"](i) if "select" in refs else None)
                with ui.column().classes("gap-0 cursor-pointer").style("min-width:0").on("click", lambda _, i=i: refs["select"](i) if "select" in refs else None):
                    ui.label(cc.name + ("  · pinned" if pinned else "")).classes("ellipsis w-full").tooltip(cc.name)
                    ui.label(f"{fmt_radius(cc.radius_m)} · suggested by {ensemble.suggested(cc)}").classes("t-s muted ellipsis w-full")
                ui.label(f"{round(cc.score * 100)}%").classes("mono")
                if s.case is not None:
                    with ui.row().classes("gap-1 no-wrap"):
                        button("Pin" if not pinned else "Unpin", on_click=lambda _, i=i: pin_place(i)).props("flat dense no-caps").classes("lnk")
                        button("Reject" if not rej else "Restore", on_click=lambda _, i=i: reject_place(i)).props("flat dense no-caps").classes("lnk")

        # ----------------------------------------------------------- analyst workspace
        def clue_tools() -> None:
            if s.case is None:
                return
            with ui.row().classes("w-full items-center no-wrap gap-2 q-mt-sm"):
                add = ui.input(placeholder="Add a clue you see in the photo").props("dark outlined dense").classes("grow")
                button("Add", on_click=lambda: add_clue(add.value)).props("flat no-caps").classes("btn")

        def add_clue(what: str) -> None:
            what = (what or "").strip()
            if not what or s.case is None:
                return
            n = len(s.result.clues) + len(s.case.added_clues) + 1 if s.result else 1
            s.case.added_clues.append({"id": f"A{n}", "what": what, "note": ""})
            s.case.record(f"added clue A{n}: {what}")
            render()

        def remove_clue(cid: str) -> None:
            if s.case is None:
                return
            s.case.removed_clues.append(cid)
            s.case.record(f"removed clue {cid}")
            render()

        def save_clue_note(cid: str, text: str) -> None:
            if s.case is None or s.case.clue_notes.get(cid, "") == (text or ""):
                return
            s.case.clue_notes[cid] = text or ""
            s.case.record(f"note on {cid}: {text}")

        def pin_place(i: int) -> None:
            if s.case is None:
                return
            if i in s.case.pinned:
                s.case.pinned.remove(i)
                s.case.record(f"unpinned place #{i}")
            else:
                s.case.pinned.append(i)
                s.case.record(f"pinned place #{i}")
            render()

        def reject_place(i: int) -> None:
            if s.case is None:
                return
            if i in s.case.rejected:
                s.case.rejected.remove(i)
                s.case.record(f"restored place #{i}")
            else:
                s.case.rejected.append(i)
                s.case.record(f"rejected place #{i}")
            render()

        def case_block() -> None:
            c = s.case
            with ui.expansion(f"Case {c.id}", value=False).classes("w-full").props("dense"):
                ui.label(f"{c.created[:16].replace('T', ' ')} · sha256 {c.sha256[:16]}…").classes("t-s muted mono")
                notes = ui.textarea("Case notes", value=c.notes).props("dark outlined autogrow").classes("w-full")

                def save_notes() -> None:
                    if notes.value != c.notes:
                        c.notes = notes.value or ""
                        c.record("edited the case notes")

                notes.on("blur", save_notes)
                button("Rerun the analysis", on_click=lambda: rerun()).props("flat no-caps").classes("btn self-start").tooltip("R")
                ui.label("Changes").classes("sec-title q-mt-sm")
                for ev in reversed(c.log[-30:]):
                    ui.label(f"{ev['time'][11:16]}  {ev['what']}").classes("t-s mono muted")

        async def rerun(guess: str | None = None, ctx: str | None = None, search_filters: dict | None = None, when: str | None = None) -> None:
            if s.result is None or s.busy:
                return
            form = {**s.form, "url_in": ""}
            if when is not None:
                form["when"] = when.strip()
                if s.case is not None:
                    s.case.record(f"time given for the sun band: {form['when']}")
            if search_filters is not None:
                form["search"] = search_filters
                if s.case is not None:
                    s.case.record("region search again: " + ", ".join(f"{k} {v}" for k, v in search_filters.items() if v not in (None, "", [])))
            if guess is not None:
                form["guess"] = (guess or "").strip()
            if ctx is not None:
                form["ctx"] = (ctx or "").strip()
            if s.case is not None:
                s.case.record("rerun asked" + (f", guess: {form['guess']}" if form.get("guess") else "") + (f", context: {form['ctx'][:60]}" if form.get("ctx") else ""))
            s.path, s.info = Path(s.result.input.path), s.result.input
            await analyse(form)

        # ----------------------------------------------------------- detail sections
        def file_detail(r: Result) -> None:
            fa = views.file_analysis(r)
            ui.label(S.verdict_means(fa["verdict"])).classes("t-s")
            button("Open the File view", on_click=lambda: set_view("file")).props("flat dense no-caps").classes("lnk self-start")
            with ui.row().classes("gap-3"):
                for k_, (t_, _) in S.PIXEL_CHECKS.items():
                    button(t_, on_click=lambda _, k_=k_: show_pixels(r, k_)).props("flat dense no-caps").classes("lnk")

        def time_detail(r: Result) -> None:
            t = r.time
            rows_ = [("Taken", f"{t.taken} · {timeline.label(t.taken_source)}" if t.taken else "-"), ("Check", t.check or "-"),
                     ("Shadows fit", t.window_local or "-"), ("Date", t.date or "-"), ("UTC offset", t.utc_offset or "-")]
            ui.html('<table class="tbl">' + "".join(f"<tr><th>{esc(k)}</th><td>{esc(v)}</td></tr>" for k, v in rows_) + "</table>", sanitize=False)
            if t.stamps:
                ui.label("Dates in the file").classes("sec-title q-mt-sm")
                ui.html('<table class="tbl">' + "".join(f'<tr><td>{esc(x["kind"])}</td><td class="mono">{esc(x["text"])}</td><td class="muted">{esc(x["field"])}</td></tr>'
                                                       for x in t.stamps) + "</table>", sanitize=False)

        def search_panel(r: Result) -> None:
            sr = r.search
            f0 = sr.get("filters") or {}
            ui.label("Region search").classes("sec-title q-mt-md")
            ui.label(f"{sr['radius_m'] / 1000:.0f} km {sr.get('source', '')}, centre {sr['lat']:.5f}, {sr['lon']:.5f}"
                     + (f". Ended early: {sr['stopped']}" if sr.get("stopped") else "")).classes("t-s")
            ui.html('<table class="tbl" style="max-width:900px"><tr><th>Stage</th><th>In</th><th>Out</th><th>Time</th><th></th></tr>' + "".join(
                f'<tr><td>{esc(st["name"])}</td><td class="mono">{st["n_in"]}</td><td class="mono">{st["n_out"]}</td>'
                f'<td class="mono">{st["seconds"]:.1f} s</td><td class="muted">{esc(st["note"])}</td></tr>' for st in sr.get("stages") or []) + "</table>",
                sanitize=False)
            rar = sr.get("rarity") or {}
            if rar:
                ui.html('<table class="tbl q-mt-sm" style="max-width:900px"><tr><th>Clue feature</th><th>In the region</th><th>Rarity</th></tr>' + "".join(
                    f'<tr><td>{esc(x["label"])}</td><td class="mono">{x["count"]}</td><td class="mono">{x["bits"]:.1f} bits</td></tr>'
                    for x in sorted(rar.values(), key=lambda x: -x["bits"])) + "</table>", sanitize=False)
            ui.label("Filters").classes("sec-title q-mt-md")
            with ui.row().classes("gap-3 items-end"):
                f_lat = ui.number("Centre lat", value=sr["lat"], format="%.5f").classes("w-32")
                f_lon = ui.number("Centre lon", value=sr["lon"], format="%.5f").classes("w-32")
                f_rad = ui.number("Radius km", value=round(sr["radius_m"] / 1000, 1), min=0.5).classes("w-24")
                f_view = ui.number("In view within m", value=f0.get("view_m"), min=10).classes("w-32")
                f_share = ui.number("Clues in view %", value=round(100 * (f0.get("min_share") or 0)), min=0, max=100).classes("w-32")
                f_keep = ui.number("Keep", value=f0.get("keep"), min=1, max=10).classes("w-20")
            pick = {k: ui.checkbox(x["label"], value=not f0.get("features") or k in f0["features"]) for k, x in rar.items()}

            def again() -> None:
                flt = {"lat": f_lat.value, "lon": f_lon.value, "radius_km": float(f_rad.value or 0), "view_m": float(f_view.value or 0),
                       "min_share": float(f_share.value or 0) / 100, "keep": int(f_keep.value or 0),
                       "features": [k for k, cb in pick.items() if cb.value] if not all(cb.value for cb in pick.values()) else []}
                asyncio.ensure_future(rerun(search_filters=flt))

            button("Search again", on_click=again).props("unelevated no-caps").classes("btn q-mt-sm")

        def blurred_copy(r: Result) -> None:
            import io as io_

            with Image.open(r.input.path) as im0:
                im = ImageOps.exif_transpose(im0).convert("RGB")
            buf = io_.BytesIO()
            faces.blur(im, r.face_boxes).save(buf, "JPEG", quality=92)  # no metadata is written
            stem = Path(r.input.name).stem if r.input.name else r.input.sha256[:12]
            ui.download.content(buf.getvalue(), f"{stem}-blurred.jpg", "image/jpeg")

        async def show_pixels(r: Result, kind: str) -> None:
            """One pixel check over the photo, faces blurred, with what it can and cannot show and its numbers. No verdict."""
            with Image.open(r.input.path) as im0:
                im = ImageOps.exif_transpose(im0).convert("RGB")
            if kind == "ela":
                view, nums = await run.cpu_bound(forensics.ela, im, r.face_boxes), ""
            elif kind == "noise":
                view, st = await run.cpu_bound(forensics.noise, im, r.face_boxes)
                nums = (f"{st.get('measured', 0)} of {st.get('blocks', 0)} blocks measured · {st.get('noisier', 0)} noisier, "
                        f"{st.get('quieter', 0)} quieter by {st.get('odd_ratio', 2):.0f} times or more") if st.get("measured") else "Too few smooth parts to measure."
            else:
                view, st = await run.cpu_bound(forensics.copy_move, im, r.face_boxes)
                gs = st["groups"]
                nums = (f"{len(gs)} group{'s' if len(gs) != 1 else ''} of {st['min_pairs']} or more matching points: "
                        + "; ".join(f"{g['pairs']} points shifted {g['shift_px'][0]}, {g['shift_px'][1]} px" for g in gs[:5])) if gs else \
                    f"No group of {st['min_pairs']} or more matching points ({st['keypoints']} points compared)."
            view.thumbnail((1400, 1400))
            title, what = S.PIXEL_CHECKS[kind]
            overlay.clear()
            with overlay, ui.element("div").classes("ovl").props(f'role=dialog aria-label="{title}"') as ov:  # noqa: SIM117 - the overlay and its frame are kept apart for clarity
                with ui.column().classes("items-end gap-2").style("max-width:min(1400px,92vw)"):
                    button("Close", on_click=lambda: overlay.clear()).props("flat no-caps").classes("btn")
                    ui.label(title).classes("t-b self-start")
                    ui.label(what).classes("t-s self-start")
                    if nums:
                        ui.label(nums).classes("t-s mono self-start")
                    ui.label(S.PIXEL_NO_VERDICT).classes("t-s muted self-start")
                    ui.image(annotate.to_data_uri(view)).style("max-width:90vw;max-height:70vh").props("fit=contain")
            ov.on("keydown.escape", lambda: overlay.clear())
            ov.on("click.self", lambda: overlay.clear())

        # ----------------------------------------------------------- advanced views
        def advanced_view(r: Result, v: str) -> None:
            if v == "heat":
                h = views.heat(r)
                before = views.heat(r, checked=False)
                ui.label("Possible area").classes("t-h")
                ui.label("Where the models and GeoCLIP put the photo, weighted by the checks. Darker is more likely.").classes("muted")
                with ui.element("div").style("position:relative;height:calc(100vh - 300px);min-height:360px;border:1px solid var(--line);border-radius:12px;overflow:hidden;margin-top:16px"):
                    hm = ui.leaflet(center=(r.candidates[0].lat, r.candidates[0].lon) if r.candidates else (0, 0), zoom=10,
                                    options={"zoomSnap": 0.5}).classes("absolute-full").style("height:100%")
                    hm.clear_layers()
                    hm.tile_layer(url_template=TOPO_TILES, options={"attribution": TOPO_ATTR, "maxZoom": 19})
                    lyr0 = hm.generic_layer(name="imageOverlay", args=[before["png"], before["bounds"], {"opacity": 0.85, "className": "heat"}]) if before else None
                    for cc in r.candidates[:8]:
                        hm.generic_layer(name="circleMarker", args=[[cc.lat, cc.lon], {"radius": 5, "color": "#e8eef5", "weight": 2, "fillOpacity": 0.9}])

                    def tighten() -> None:
                        hm.run_map_method("fitBounds", h["bounds"])
                        hm.generic_layer(name="imageOverlay", args=[h["png"], h["bounds"], {"opacity": 0.85, "className": "heat"}])
                        if lyr0 is not None:
                            ui.timer(0.9, lambda: hm.remove_layer(lyr0), once=True)

                    ui.timer(0.8, tighten, once=True)  # the surface before the checks, then after: it tightens
                    with ui.element("div").classes("legend"):
                        heat_legend(h)
            elif v == "compare":
                ui.label("Photo match").classes("t-h")
                ui.label("The photo beside each matched image. Drag the slider to swipe between them. Lines join points that match.").classes("muted")
                fits = views.skyline_fits(r)
                if fits:
                    ui.label("Skyline fits").classes("t-b q-mt-lg")
                    ui.label("The terrain horizon of the best fits drawn on the photo. The camera tilt is unknown: each line is placed at the "
                             "photo skyline's mean height, so only its shape counts.").classes("t-s muted")
                    ui.image(annotate.to_data_uri(annotate.skyline_overlays(annotate.safe_image(r, 1200), fits))).classes("w-full").style("max-width:1100px")
                    ui.html('<table class="tbl q-mt-sm" style="max-width:900px"><tr><th>Fit</th><th>Correlation</th><th>Looking</th><th>Where</th></tr>' + "".join(
                        f'<tr><td><i style="display:inline-block;width:10px;height:10px;background:{annotate.SKYLINE_COLORS[k % 3]}"></i> {esc(x["label"])}</td>'
                        f'<td class="mono">{x["r"]:.2f}</td><td class="mono">{x["heading"]:.0f}°</td>'
                        f'<td class="mono">{(str(round(x["lat"], 5)) + ", " + str(round(x["lon"], 5))) if x.get("lat") is not None else "the place"}</td></tr>'
                        for k, x in enumerate(fits)) + "</table>", sanitize=False)
                for k, cm in enumerate(views.comparisons(r)):
                    compare_block(r, cm, k)
            elif v == "skyline":
                sk = views.skyline(r)
                ui.label("Skyline").classes("t-h")
                ui.label("The ridge line in the photo (blue) against the terrain horizon at the place (grey), at the best heading.").classes("muted")
                ui.html(views.skyline_svg(sk), sanitize=False).classes("q-mt-md")
                ui.html(f'<p class="t-b">{oc(sk["result"])} · correlation <span class="mono">{sk["r"]:.2f}</span> · looking '
                        f'<span class="mono">{sk["heading"]:.0f}°</span> · field of view <span class="mono">{sk["fov"]:.0f}°</span> · possible place #{sk["rank"]}</p>',
                        sanitize=False)
            elif v == "sun":
                sv = views.sun(r)
                ui.label("Sun and shadows").classes("t-h")
                if sv:
                    with ui.row().classes("gap-8 items-start q-mt-md no-wrap"):
                        svg = sundiagram.svg(r)
                        if svg:
                            ui.html(svg, sanitize=False).style("width:360px;flex:none")
                        with ui.column().classes("gap-2"):
                            rows_ = [("Sun at the place", f"azimuth {sv['azimuth']:.0f}°, elevation {sv['elevation']:.0f}°" if sv["azimuth"] is not None and sv["elevation"] is not None else "-"),
                                     ("From the shadows", f"elevation {sv['estimate']:.0f}° ± {sv['tolerance']:.0f}°" if sv["estimate"] is not None else "-"),
                                     ("Shadow direction", f"sun expected at {sv['expected_azimuth']:.0f}°" if sv.get("expected_azimuth") is not None else "not measured"),
                                     ("Time that fits", f"{sv['window']} on {sv['date']}" if sv["window"] else "-")]
                            ui.html('<table class="tbl">' + "".join(f"<tr><th>{esc(k)}</th><td>{esc(v_)}</td></tr>" for k, v_ in rows_) + "</table>", sanitize=False)
                            if sv["elevation_result"]:
                                ui.html(f"<div>Elevation: {oc(sv['elevation_result'])}</div>", sanitize=False)
                            if sv["azimuth_result"]:
                                ui.html(f"<div>Direction: {oc(sv['azimuth_result'])}</div>", sanitize=False)
                sb = views.sun_band(r)
                if sb:
                    ui.label("Sun band").classes("t-b q-mt-lg")
                    if sb.get("needs_time"):
                        ui.label("The photo shows shadows but the file gives no time. Enter when it was taken to draw where on Earth the sun "
                                 "stood that way.").classes("t-s muted")
                    else:
                        ui.label(f"At {sb['when']}: the sun was up on {sb['share_up'] * 100:.0f} % of the Earth (grey on the map)"
                                 + (f", at {sb['elev_lo']:.0f}° to {sb['elev_hi']:.0f}° on {sb['share_fit'] * 100:.0f} % (yellow)" if sb.get("rects") else "")
                                 + ". A place in night cannot show these shadows. The elevation range comes from the model's shadow reading and is not counted.").classes("t-s")
                        def band_map() -> None:
                            s.band_on = True
                            set_view("map")

                        button("Show on the map", on_click=band_map).props("flat dense no-caps").classes("lnk self-start")
                    if sb.get("needs_time") or sb.get("source") == "analyst":  # the file's own time is never replaced
                        with ui.row().classes("items-center gap-2 q-mt-sm"):
                            when_in = ui.input("Taken at", placeholder="YYYY-MM-DD HH:MM +HH:MM", value=s.form.get("when", "")).props("dense outlined").style("width:260px")
                            button("Draw the sun band", on_click=lambda: rerun(when=when_in.value)).props("unelevated no-caps").classes("btn")
                        ui.label("Leave out the UTC offset when it is not known: every time zone that can cover a longitude is tried.").classes("t-s muted")
            elif v == "weather":
                ui.label("Weather match").classes("t-h")
                ui.label("What the photo shows next to the weather recorded at the place and time.").classes("muted")
                ws = views.weather(r)
                ui.html('<table class="tbl q-mt-md" style="max-width:900px"><tr><th>Place</th><th>The photo shows</th><th>The record says</th><th></th></tr>' + "".join(
                    f'<tr><td class="mono">#{w["rank"]}</td><td>{esc(w["photo"])}</td><td>{esc(w["record"])}</td><td>{oc(w["result"])}</td></tr>' for w in ws) + "</table>",
                    sanitize=False)
            elif v == "agreement":
                ag = views.agreement(r)
                ui.label("Source agreement").classes("t-h")
                ui.label("Which models and sources support each possible place. Click a cell for the evidence.").classes("muted")
                head = "".join(f'<th title="{esc(cl["label"])}">{esc(short(cl["label"], 14))}</th>' for cl in ag["cols"])
                body = ""
                for p in ag["places"]:
                    cells = ""
                    for cl in ag["cols"]:
                        cell = ag["cells"].get(f'{p["rank"]}|{cl["key"]}')
                        if cell:
                            act = f' onclick="gsPick(\'{cell["row"]}\')"' if cell["row"] else ""
                            cells += (f'<td class="cell" title="{esc(cell["text"])}"{act}><i style="background:{OUTCOME_HEX.get(cell["result"], "#94a3b8")}"></i></td>')
                        else:
                            cells += '<td class="cell" title="no data"></td>'
                    body += f'<tr><th>#{p["rank"]} {esc(short(p["name"], 30))} <span class="mono muted">{p["fit"]}%</span></th>{cells}</tr>'
                ui.html(f'<table class="mx q-mt-md"><tr><th>Place</th>{head}</tr>{body}</table>', sanitize=False)
                ui.html('<p class="t-s muted q-mt-sm"><span class="oc match">■ MATCH</span> · <span class="oc conflict">■ CONFLICT</span> · '
                        '<span class="oc none">■ NOT FOUND</span> · empty: no data</p>', sanitize=False)
                refs["ag_detail"] = ui.label("").classes("t-s")
            elif v == "trace":
                tr = views.trace(r)
                ui.label("Investigation trace").classes("t-h")
                ui.label("Each step with its time, then each query sent and what came back.").classes("muted")
                if r.search:
                    search_panel(r)
                steps_ = [t for t in tr if t["kind"] == "step"]
                qs = [t for t in tr if t["kind"] == "query"]
                if steps_:
                    ui.html('<table class="tbl q-mt-md" style="max-width:900px"><tr><th>Step</th><th>Time</th><th>Ended</th></tr>' + "".join(
                        f'<tr><td>{esc(t["what"])}</td><td class="mono">{t["seconds"]:.1f} s</td><td>{esc(t["ended"])}</td></tr>' for t in steps_) + "</table>",
                        sanitize=False)
                if qs:
                    ui.label(f"Queries: {len(qs)}").classes("sec-title q-mt-md")
                    ui.html('<table class="tbl" style="max-width:1100px"><tr><th>Query</th><th>Answer</th></tr>' + "".join(
                        f'<tr><td class="mono">{esc(q["what"])}</td><td>{esc(q["status"] if q["status"] is not None else "no answer")}'
                        f'{" · from the cache" if q["cached"] else ""}</td></tr>' for q in qs) + "</table>", sanitize=False)
            elif v == "file":
                fa = views.file_analysis(r)
                ui.label("File analysis").classes("t-h")
                tone = {"NO SYNTHETIC SIGNALS": "match", "EDITED": "partial", "SYNTHETIC (declared)": "conflict", "LIKELY SYNTHETIC": "conflict"}.get(fa["verdict"], "none")
                ui.html(f'<p class="t-b"><span class="oc {tone}">{esc(S.verdict_label(fa["verdict"]))}</span> · {esc(S.verdict_means(fa["verdict"]))}</p>', sanitize=False)
                facts = [("Made by", fa["generator"] + (f" ({fa['vendor']})" if fa["vendor"] else "")), ("Camera", fa["camera"]), ("How it is known", fa["method"])]
                ui.html('<table class="tbl" style="max-width:900px">' + "".join(f"<tr><th>{esc(k)}</th><td>{esc(v_)}</td></tr>" for k, v_ in facts if v_) + "</table>",
                        sanitize=False)
                for g, items in fa["groups"].items():
                    ui.label(g).classes("sec-title q-mt-md")
                    ui.html('<table class="tbl" style="max-width:1100px">' + "".join(
                        f'<tr><td style="width:120px"><span class="oc {"partial" if it["result"] == DETECTED else "none"}">'
                        f'{ {DETECTED: "FOUND", "NONE": "NONE", "SKIP": "SKIPPED", "INFO": "READ"}.get(it["result"], esc(it["result"])) }</span></td>'
                        f'<td>{esc(it["what"])}</td><td class="muted">{esc(it["found"])}</td><td class="muted">{esc(it["source"])}</td></tr>' for it in items) + "</table>",
                        sanitize=False)
                ui.label("Pixel checks").classes("sec-title q-mt-md")
                ui.label(S.PIXEL_NO_VERDICT).classes("t-s muted")
                with ui.column().classes("gap-1").style("max-width:1100px"):
                    for k_, (t_, what_) in S.PIXEL_CHECKS.items():
                        with ui.row().classes("items-start no-wrap gap-3"):
                            button(t_, on_click=lambda _, k_=k_: show_pixels(r, k_)).props("unelevated no-caps").classes("btn").style("min-width:190px")
                            ui.label(what_).classes("t-s")
                if r.metadata:
                    with ui.expansion("All metadata", value=False).classes("q-mt-md").style("max-width:1100px").props("dense"):
                        ui.html('<table class="tbl">' + "".join(f'<tr><th class="mono">{esc(k)}</th><td class="mono">{esc(v_)}</td></tr>'
                                                               for k, v_ in r.metadata.items()) + "</table>", sanitize=False)

        def compare_block(r: Result, cm: dict, k: int) -> None:
            ui.label(f"#{cm['rank']} · {cm['title']}").classes("t-b q-mt-lg")
            meta = " · ".join(x for x in (cm["source"], f"{cm['distance_m']} m from the pin" if cm["distance_m"] is not None else "",
                                          f"{cm['inliers']} matching points" if cm["inliers"] else "",
                                          f"similarity {cm['similarity']:.2f}" if cm["similarity"] is not None else "", cm["licence"]) if x)
            ui.label(meta).classes("t-s muted")
            mine = annotate.to_data_uri(annotate.safe_image(r, 900))
            holder = ui.row().classes("gap-4 no-wrap items-start q-mt-sm")
            with holder:
                ui.html('<span class="spin"></span>', sanitize=False)

            async def load() -> None:
                try:
                    theirs = await run.io_bound(_blurred_remote, s.net, cm["thumb"])
                except Exception as exc:  # noqa: BLE001
                    holder.clear()
                    with holder:
                        ui.label(f"The matched image could not be loaded: {str(exc)[:100]}").classes("muted")
                    return
                holder.clear()
                lines = "".join(f'<line x1="{p[0] * 50:.2f}" y1="{p[1] * 100:.2f}" x2="{50 + p[2] * 50:.2f}" y2="{p[3] * 100:.2f}" '
                                'stroke="#22c55e" stroke-width=".25" vector-effect="non-scaling-stroke" opacity=".85"/>' for p in cm["pairs"])
                with holder:  # noqa: SIM117 - the overlay and its frame are kept apart for clarity
                    with ui.column().classes("gap-2").style("flex:1;min-width:0"):
                        ui.html(f'<div style="position:relative;display:grid;grid-template-columns:1fr 1fr;gap:0;max-width:1000px">'
                                f'<img src="{mine}" style="width:100%;height:320px;object-fit:fill" alt="The photo, faces hidden">'
                                f'<img src="{theirs}" style="width:100%;height:320px;object-fit:fill" alt="The matched image, faces hidden">'
                                + (f'<svg viewBox="0 0 100 100" preserveAspectRatio="none" style="position:absolute;inset:0;width:100%;height:100%;pointer-events:none">{lines}</svg>'
                                   if lines else "") + "</div>", sanitize=False)
                        if not cm["pairs"]:
                            ui.label("Matched by overall similarity; no point pairs were kept for this match.").classes("t-s muted")
                        sid = f"gs-sw-{k}"
                        ui.html(f'<div><div class="swipe" id="{sid}"><img src="{theirs}" alt="">'
                                f'<div class="top"><img src="{mine}" alt=""></div></div>'
                                f'<input type="range" min="0" max="100" value="50" aria-label="Swipe between the photo and the matched image" style="width:100%;max-width:900px"></div>',
                                sanitize=False)
                        ui.run_javascript(f"setTimeout(() => gsSwipe('{sid}'), 50)")
                        if cm["url"]:
                            ui.link("Open the matched image", cm["url"], new_tab=True).classes("lnk")

            ui.timer(0.1, load, once=True)

        # ----------------------------------------------------------- export bar
        def export_bar(r: Result) -> None:
            stem = Path(r.input.name).stem if r.input.name else r.input.sha256[:12]
            with ui.dropdown_button("Export report", auto_close=True, color=None).props("unelevated no-caps").classes("btn btn-primary"):
                ui.item("HTML report", on_click=lambda: export("html"))
                ui.item("JSON", on_click=lambda: export("json"))
                ui.item("GeoJSON", on_click=lambda: export("geojson"))
                ui.item("KML", on_click=lambda: export("kml"))
                ui.item("Evidence image (PNG)", on_click=lambda: export("evidence"))
                ui.item("Handover pack (zip)", on_click=lambda: export("pack"))
            button("Copy summary", on_click=lambda: copy_summary()).props("flat no-caps").classes("btn").tooltip(
                "Plain text: no image, no faces, no file metadata · C")
            ui.space()
            ui.label(stem).classes("t-s muted ellipsis").style("max-width:200px")

        def export(kind: str) -> None:
            r = s.result
            if r is None:
                return
            stem = Path(r.input.name).stem if r.input.name else r.input.sha256[:12]
            if kind == "html":
                ui.download.content(html.render(r, offline=s.cfg.offline), f"{stem}.geosint.html", "text/html")
            elif kind == "json":
                ui.download.content(exports.to_json(r), f"{stem}.geosint.json", "application/json")
            elif kind == "geojson":
                ui.download.content(exports.to_geojson(r), f"{stem}.geojson", "application/geo+json")
            elif kind == "kml":
                ui.download.content(exports.to_kml(r), f"{stem}.kml", "application/vnd.google-earth.kml+xml")
            elif kind == "evidence":
                from geosint.report import evidence

                ui.download.content(evidence.render(r, offline=s.cfg.offline), f"{stem}-evidence.png", "image/png")
            elif kind == "pack":
                from geosint import report as rep_

                case = s.case.__dict__ if s.case is not None else None
                ui.download.content(rep_.pack(r, case, offline=s.cfg.offline), f"{stem}-geosint.zip", "application/zip")
            if s.case is not None:
                s.case.record(f"exported {kind.upper()}")

        def copy_summary() -> None:
            if s.result is not None:
                ui.clipboard.write(explain.summary(s.result))
                ui.notify("Summary copied: no image, no faces, no file metadata")

        # ================================================================= palette, shortcuts
        async def run_action(a: str) -> None:
            overlay.clear()
            if a == "new":
                new_analysis()
            elif a == "keys":
                open_keys()
            elif a == "cases":
                open_cases()
            elif a == "help":
                open_help()
            elif s.result is None or s.view != "result":
                return
            elif a == "lines":
                toggle_lines()
            elif a == "all":
                toggle_all()
            elif a.startswith("mode:") and "switch" in refs:
                if s.pane_view != "map":
                    s.pane_view = "map"
                    s.mode = a[5:]
                    render()
                else:
                    await refs["switch"](a[5:])
            elif a == "full":
                fullscreen()
            elif a == "photo":
                photo_large(s.result)
            elif a.startswith("view:"):
                if a[5:] == "map" or a[5:] in views.available(s.result):
                    set_view(a[5:])
                else:
                    ui.notify(f"{views.VIEW_LABEL[a[5:]]}: no data in this analysis")
            elif a.startswith("export:"):
                export(a[7:])
            elif a == "copy":
                copy_summary()
            elif a == "rerun":
                await rerun()

        def open_palette() -> None:
            overlay.clear()
            items = [(a, n, k) for a, n, k in ACTIONS]
            with overlay, ui.element("div").classes("ovl").props('role=dialog aria-label="Command palette"') as ov:  # noqa: SIM117 - the overlay and its frame are kept apart for clarity
                with ui.element("div").classes("pal"):
                    with ui.row().classes("w-full items-center no-wrap q-pr-sm"):
                        q = ui.input(placeholder="Type an action…").props("dark borderless autofocus aria-label='Action name'").classes("grow q-px-md")
                        button("Close", on_click=lambda: overlay.clear()).props("flat no-caps aria-label='Close'").classes("btn")
                    q.on("keydown.escape", lambda: overlay.clear())
                    lst = ui.column().classes("w-full gap-0 q-pb-sm")

                    def fill() -> None:
                        lst.clear()
                        text = (q.value or "").lower()
                        hits = [x for x in items if text in x[1].lower()]
                        refs["pal_hits"] = hits
                        with lst:
                            for a, n, k in hits[:12]:
                                with ui.element("div").classes("it").on("click", lambda _, a=a: run_action(a)):
                                    ui.label(n)
                                    if k:
                                        ui.html(f"<kbd>{esc(k.upper() if len(k) == 1 and k.isalpha() else k)}</kbd>", sanitize=False)

                    q.on_value_change(fill)
                    async def first_hit() -> None:
                        if refs.get("pal_hits"):
                            await run_action(refs["pal_hits"][0][0])

                    q.on("keydown.enter", first_hit)
                    fill()
            ov.on("keydown.escape", lambda: overlay.clear())
            ov.on("click.self", lambda: overlay.clear())

        def open_help() -> None:
            overlay.clear()
            with overlay, ui.element("div").classes("ovl").props('role=dialog aria-label="Keyboard shortcuts"') as ov:  # noqa: SIM117 - the overlay and its frame are kept apart for clarity
                with ui.element("div").classes("pal").style("padding:16px 24px"):
                    with ui.row().classes("w-full items-center no-wrap"):
                        ui.label("Keyboard shortcuts").classes("t-h grow")
                        button("Close", on_click=lambda: overlay.clear()).props("flat no-caps").classes("btn")
                    rows_ = [("Ctrl+K", "All actions by name"), ("Esc", "Close a drawer, the large photo or this sheet")]
                    rows_ += [(k.upper() if k.isalpha() else k, n) for a, n, k in ACTIONS if k]
                    ui.html('<table class="tbl">' + "".join(f"<tr><td><kbd>{esc(k)}</kbd></td><td>{esc(n)}</td></tr>" for k, n in rows_) + "</table>", sanitize=False)
            ov.on("keydown.escape", lambda: overlay.clear())
            ov.on("click.self", lambda: overlay.clear())

        async def on_key(e) -> None:
            if not e.action.keydown:
                return
            key = str(getattr(e.key, "name", e.key))
            if (e.modifiers.ctrl or e.modifiers.meta) and key.lower() == "k":
                open_palette()
                return
            if key == "Escape":
                overlay.clear()
                keys_drawer.hide()
                cases_drawer.hide()
                return
            if e.modifiers.ctrl or e.modifiers.meta or e.modifiers.alt:
                return
            a = KEY_OF.get(key if key == "?" else key.lower())
            if a:
                await run_action(a)

        ui.keyboard(on_key=on_key, ignore=["input", "select", "button", "textarea"])

        refresh_header()
        render()

    print(f"geosint web console: http://{host}:{port}  (Ctrl+C to stop)")
    ui.run(host=host, port=port, title="geosint", reload=False, show=show, show_welcome_message=False, favicon=FAVICON, dark=True)


def _dest(lat: float, lon: float, bearing: float, dist_m: float) -> list[float]:
    """The point dist_m from (lat, lon) on the bearing (degrees from north)."""
    r = 6_371_000.0
    b = math.radians(bearing)
    p1, l1 = math.radians(lat), math.radians(lon)
    p2 = math.asin(math.sin(p1) * math.cos(dist_m / r) + math.cos(p1) * math.sin(dist_m / r) * math.cos(b))
    l2 = l1 + math.atan2(math.sin(b) * math.sin(dist_m / r) * math.cos(p1), math.cos(dist_m / r) - math.sin(p1) * math.sin(p2))
    return [math.degrees(p2), math.degrees(l2)]


if __name__ in {"__main__", "__mp_main__"}:  # pragma: no cover
    main()
