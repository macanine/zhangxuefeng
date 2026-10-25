import { $ } from "./api.js";

export const ZJU_FALLBACK = [30.304, 120.083];
let map, routeLayers = [], pickMarker, pinMarker, routeBounds, lastRouteKey = "", lastData;
let hooks = { isPinMode: () => false, onPick: () => {} };
const points = values => (values || []).map(p => Array.isArray(p) ? p : [Number(p.lat), Number(p.lng)]).filter(p => p.every(Number.isFinite));
const notice = text => { $("mapNotice").textContent = text; $("mapNotice").hidden = !text; };
export function initMap(value) { hooks = { ...hooks, ...value }; }
export function ensureMap(center = ZJU_FALLBACK, zoom = 15) {
  if (map) return map;
  map = window.L.map("map", { scrollWheelZoom: false }).setView(center, zoom);
  const tiles = window.L.tileLayer("https://webrd0{s}.is.autonavi.com/appmaptile?style=7&lang=zh_cn&size=1&scale=1&x={x}&y={y}&z={z}", {
    subdomains: ["1", "2", "3", "4"], maxZoom: 18, attribution: '底图 © 高德地图 · GCJ02',
  }).addTo(map);
  tiles.on("tileerror", () => notice("底图暂时无法加载，请检查网络。路线轨迹仍可查看；自由选点建议手动输入已知的 GCJ02 坐标。"));
  map.on("click", event => {
    if (!hooks.isPinMode()) return;
    const lat = +event.latlng.lat.toFixed(6), lng = +event.latlng.lng.toFixed(6);
    updatePick(lat, lng);
    hooks.onPick(lat, lng);
  });
  return map;
}
export function updatePick(lat, lng) {
  if (!window.L || !map || !Number.isFinite(lat) || !Number.isFinite(lng)) return;
  if (pickMarker) map.removeLayer(pickMarker);
  pickMarker = window.L.circleMarker([lat, lng], { radius: 8, color: "#fff", weight: 3, fillColor: "#e30613", fillOpacity: 1 }).addTo(map);
  pickMarker.bindTooltip("待确认选点 · GCJ02").openTooltip();
}
export function invalidateMap() {
  if (map) setTimeout(() => map.invalidateSize(), 60);
  else if (lastData && !hooks.isPinMode()) drawMapFallback(lastData.raw, lastData.lap);
}
export function clearMapLayers() {
  if (map) {
    routeLayers.forEach(layer => map.removeLayer(layer));
    if (pickMarker) map.removeLayer(pickMarker);
  }
  routeLayers = []; pickMarker = null; lastRouteKey = "";
}
export function clearPinMarker() {
  if (map && pinMarker) map.removeLayer(pinMarker);
  pinMarker = null;
}
export function drawConfirmedPin(pin) {
  if (!pin || !window.L) return;
  ensureMap([pin.lat, pin.lng]);
  if (pinMarker) { pinMarker.setLatLng([pin.lat, pin.lng]); return; }
  pinMarker = window.L.circleMarker([pin.lat, pin.lng], { radius: 9, color: "#fff", weight: 3, fillColor: "#111111", fillOpacity: 1 }).addTo(map);
  pinMarker.bindTooltip("当前手机定位 · GCJ02");
}
export function drawPinBase() {
  if (!window.L) {
    $("map").style.display = "none"; $("map_fallback").style.display = "block";
    drawCanvas([], []);
    notice("地图库尚未加载。可手动输入 GCJ02 经纬度完成定点，联网后刷新恢复地图。");
    ensureLeaflet(drawPinBase); return;
  }
  $("map_fallback").style.display = "none"; $("map").style.display = "block";
  ensureMap(); invalidateMap();
}
export function drawMapFallback(raw = [], lap = []) {
  $("map").style.display = "none"; $("map_fallback").style.display = "block";
  drawCanvas(points(raw), points(lap));
  notice("离线轨迹预览 · 底图不可用，路线数据仍可查看。联网后刷新可恢复地图。");
}
function drawCanvas(raw, lap) {
  const canvas = $("map_fallback"), ctx = canvas.getContext("2d");
  const width = canvas.clientWidth || 600, height = canvas.clientHeight || 400, ratio = window.devicePixelRatio || 1;
  canvas.width = width * ratio; canvas.height = height * ratio; ctx.scale(ratio, ratio);
  ctx.clearRect(0, 0, width, height);
  ctx.strokeStyle = "#e2e2e2"; ctx.lineWidth = 1;
  for (let x = 0; x < width; x += 32) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, height); ctx.stroke(); }
  for (let y = 0; y < height; y += 32) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(width, y); ctx.stroke(); }
  const all = raw.concat(lap);
  if (!all.length) return;
  let minLat = Infinity, maxLat = -Infinity, minLng = Infinity, maxLng = -Infinity;
  all.forEach(([lat, lng]) => { minLat = Math.min(minLat, lat); maxLat = Math.max(maxLat, lat); minLng = Math.min(minLng, lng); maxLng = Math.max(maxLng, lng); });
  const cos = Math.cos((minLat + maxLat) / 2 * Math.PI / 180);
  const dx = (maxLng - minLng) * cos || 1e-9, dy = maxLat - minLat || 1e-9;
  const scale = Math.min((width - 64) / dx, (height - 64) / dy);
  const X = lng => (lng - minLng) * cos * scale + (width - dx * scale) / 2;
  const Y = lat => height - ((lat - minLat) * scale + (height - dy * scale) / 2);
  ctx.strokeStyle = "#111111"; ctx.lineWidth = 3; ctx.beginPath();
  (lap.length ? lap : raw).forEach(([lat, lng], i) => i ? ctx.lineTo(X(lng), Y(lat)) : ctx.moveTo(X(lng), Y(lat))); ctx.stroke();
  ctx.fillStyle = "#e30613";
  raw.forEach(([lat, lng]) => { ctx.beginPath(); ctx.arc(X(lng), Y(lat), 2.5, 0, Math.PI * 2); ctx.fill(); });
  const start = raw[0] || lap[0];
  ctx.fillStyle = "#111111"; ctx.beginPath(); ctx.arc(X(start[1]), Y(start[0]), 7, 0, Math.PI * 2); ctx.fill();
  ctx.font = "13px sans-serif"; ctx.fillText("起点", X(start[1]) + 12, Y(start[0]) - 10);
}
export function drawMap(data) {
  lastData = data;
  const raw = points(data.raw), lap = points(data.lap);
  if (!raw.length && !lap.length) { drawMapFallback(); notice("路线没有有效坐标，请检查路线文件后重试。"); return; }
  if (!window.L) { drawMapFallback(data.raw, data.lap); ensureLeaflet(() => hooks.isPinMode() ? drawPinBase() : drawMap(lastData)); return; }
  $("map_fallback").style.display = "none"; $("map").style.display = "block";
  ensureMap(raw[0] || lap[0]);
  const key = JSON.stringify([raw, lap]);
  if (key === lastRouteKey) return;
  const rawKey = JSON.stringify(raw), routeChanged = map._routeRawKey !== rawKey;
  clearMapLayers(); lastRouteKey = key; map._routeRawKey = rawKey;
  const line = window.L.polyline(lap.length ? lap : raw, { color: "#111111", weight: 3, opacity: .9 }).addTo(map);
  routeLayers.push(line);
  raw.forEach(p => routeLayers.push(window.L.circleMarker(p, { radius: 2.5, color: "#e30613", weight: 1, fillOpacity: .9 }).addTo(map)));
  const start = window.L.circleMarker(raw[0] || lap[0], { radius: 7, color: "#fff", weight: 3, fillColor: "#111111", fillOpacity: 1 }).addTo(map);
  start.bindTooltip("路线起点", { permanent: true, direction: "top", className: "start-label" }); routeLayers.push(start);
  routeBounds = line.getBounds();
  if (routeChanged) recenterRoute();
}
export function recenterRoute() {
  if (map && routeBounds) map.fitBounds(routeBounds, { padding: [40, 40], maxZoom: 17 });
  else if (lastData) drawMapFallback(lastData.raw, lastData.lap);
}
export function ensureLeaflet(onReady) {
  if (window.L) { if (onReady) onReady(); return; }
  if (window._lflTried) return;
  window._lflTried = true;
  const css = document.createElement("link"); css.rel = "stylesheet"; css.href = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"; document.head.appendChild(css);
  const script = document.createElement("script"); script.src = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"; script.async = true;
  script.onload = () => { notice(""); if (onReady) onReady(); };
  script.onerror = () => notice("地图库加载失败，已保留离线轨迹。请检查网络后刷新页面。");
  document.head.appendChild(script);
}
