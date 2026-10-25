import { $, esc } from "./api.js";

const phone = connected => `<svg viewBox="0 0 24 24" width="32" height="38" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><rect x="5.5" y="2" width="13" height="20" rx="3"/><path d="M10 5h4m-3 14h2"/>${connected ? "" : '<path d="m3 3 18 18"/>'}</svg>`;
export function tplDevice(device) {
  if (!device || !device.connected) return `<div class="device-heading"><span class="device-icon offline">${phone(false)}</span><div><strong>等待连接 iPhone</strong><p>使用数据线连接，解锁设备并选择「信任」。</p></div></div><div class="device-note">一次连接一台设备，连接后点击右上角刷新检查。</div>`;
  const model = [device.marketing_name, device.product_type].find(x => x && x !== "?") || "iPhone";
  const major = parseInt(device.ios, 10) || 0;
  const state = window._lastChecks || {};
  const pill = (text, status) => `<span class="health-pill ${status}"><span class="dot"></span>${text}</span>`;
  const checkStatus = value => value === "pass" ? "good" : value === "warn" ? "warning" : "unknown";
  return `<div class="device-heading"><span class="device-icon">${phone(true)}</span><div class="min-w-0"><strong>${esc(device.name || "iPhone")}</strong><p>${esc(model)} · iOS ${esc(device.ios || "未知")}</p></div></div>
  <div class="device-metadata">${esc([device.connection, device.model_number, device.build].filter(x => x && x !== "?").join(" · "))}</div>
  <div class="health-pills">${pill("设备连接", checkStatus(state.device))}${pill(device.locked == null ? "解锁待确认" : device.locked ? "需要解锁" : "已解锁", checkStatus(state.unlock))}${pill(major > 0 && major < 16 ? "无需开发者模式" : device.devmode ? "开发者模式已开" : "开发者模式待确认", checkStatus(state.devmode))}</div>`;
}
export function tplChecks(list = [], showAll) {
  const passed = list.filter(item => item.status === "pass").length;
  const failed = list.filter(item => item.status === "fail" || item.status === "error").length;
  $("healthChip").textContent = `${passed} / ${list.length} 就绪`;
  $("healthBar").style.width = Math.round(passed / Math.max(1, list.length) * 100) + "%";
  $("healthBar").parentElement.setAttribute("aria-valuenow", passed);
  $("healthBar").parentElement.setAttribute("aria-valuemax", list.length);
  $("healthTitle").textContent = !list.length ? "等待检查结果" : passed === list.length ? "设备与环境已就绪" : failed ? "完成以下检查后即可出发" : "请留意以下提示";
  const rows = showAll ? list : list.filter(item => item.status !== "pass");
  if (!rows.length) return `<div class="check-ready"><span aria-hidden="true">✓</span><div><strong>一切就绪</strong><p>选择路线与配速，开始本次跑步。</p></div></div>`;
  return rows.map(item => `<div class="check-row"><span class="check-indicator ${item.status === "pass" ? "good" : item.status === "warn" ? "warning" : "error"}" aria-hidden="true">${item.status === "pass" ? "✓" : "!"}</span><div><strong>${esc(item.name)}</strong><p>${esc(item.detail || "")}</p>${item.hint ? `<div class="check-hint">${esc(item.hint)}</div>` : ""}${item.id === "deps" && item.status !== "pass" ? '<button class="btn btn-primary btn-sm mt-2" id="btnInstallDeps" onclick="installDeps()">安装所需依赖</button>' : ""}</div></div>`).join("") + (!showAll && passed ? `<small class="text-muted">另有 ${passed} 项检查已通过</small>` : "");
}
export function tplRoutes(data) {
  const routes = data.routes || [];
  $("routes").innerHTML = routes.map(route => `<button class="route-chip ${route.active ? "active" : ""}" data-route="${esc(route.file)}" aria-pressed="${!!route.active}">${route.active ? '<span aria-hidden="true">↗</span> ' : ""}${esc(route.file)}</button>`).join("") || '<span class="text-muted small">暂无路线，请展开下方「新建路线」。</span>';
  const current = routes.find(route => route.active);
  $("routeTitle").textContent = current ? current.file : "选择一条路线";
}
export function tplPreview(data) {
  if (data.error) {
    $("previewStats").innerHTML = `<div class="preview-error" role="alert">路线试算失败：${esc(data.error)}。请检查路线与配速后刷新。</div>`; return;
  }
  const spacing = data.spacing || {};
  const seconds = Math.max(0, Math.round(Number(data.lap_s) || 0));
  const time = Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
  const cell = (label, value, detail) => `<div class="stat-cell"><span>${label}</span><strong>${esc(value)}</strong><small>${esc(detail)}</small></div>`;
  $("previewStats").innerHTML = cell("目标配速", data.pace || "—", `${data.speed ?? "—"} 米 / 秒`) + cell("路线环长", `${data.loop_m ?? "—"} m`, `${data.points ?? "—"} 个路线点`) + cell("预计单圈", time, `${data.lap_points ?? "—"} 个定位采样点`) + cell("平均点距", `${spacing.mean ?? "—"} m`, `波动 ±${spacing.std ?? "—"} m`);
}
