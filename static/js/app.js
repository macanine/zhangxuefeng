import { $, jget, jpost, jput, toast, ago, CFG_KEYS } from "./api.js";
import { tplDevice, tplChecks, tplRoutes, tplPreview } from "./ui.js";
import { initMap, invalidateMap, clearMapLayers, clearPinMarker, drawConfirmedPin, drawPinBase, drawMap, recenterRoute, updatePick } from "./map.js";

let MODE = "run", showAll = false, lastHealth = 0, lastHealthAttempt = 0, lastPreview = 0, previewSeq = 0;
let runState = {}, connected = false, stateAppliedAt = 0, pendingRun = false;
let logCursor = 0, logLines = [], configBaseline = null, configRevision = 0, reloadArmed = false;
let routeFiles = [], refreshPromise, healthPromise, statePromise, logPromise, previewPromise;
const locks = new Set();
const values = () => Object.fromEntries(CFG_KEYS.map(key => [key, $("c_" + key).value.trim()]));
const configDirty = () => configBaseline !== null && JSON.stringify(values()) !== configBaseline;
function message(id, text, type = "") { const el = $(id); el.textContent = text; el.className = "inline-message " + type; }
function updateDirty() {
  const dirty = configDirty();
  $("cfgDirtyBadge").textContent = dirty ? "尚未保存" : "已同步";
  $("cfgDirtyBadge").classList.toggle("dirty", dirty);
  $("runHelp").textContent = dirty ? "有未保存参数 · 启动使用已保存配置" : "使用已保存的配速与路线";
}
function editConfig() {
  configRevision++; reloadArmed = false;
  $("btnReloadCfg").textContent = "重载已保存配置";
  if (configBaseline === null) configBaseline = "{}";
  updateDirty(); message("cfgmsg", "有未保存修改，刷新不会覆盖。保存后更新路线试算。");
}
function applyConfig(config, preserve = false) {
  const canonical = Object.fromEntries(CFG_KEYS.map(key => [key, config[key] == null ? "" : String(config[key])]));
  if (!preserve) for (const key of CFG_KEYS) $("c_" + key).value = canonical[key];
  configBaseline = JSON.stringify(canonical); updateDirty();
}
function renderState(state, stamp = Date.now()) {
  if (stamp < stateAppliedAt) return;
  stateAppliedAt = stamp; runState = state || {}; connected = true;
  const r = runState, transition = r.starting || r.stopping;
  const active = r.running || transition;
  $("runDot").classList.toggle("on", !!r.running && !transition);
  $("runDot").classList.toggle("pending", !!transition);
  const label = r.stopping ? "正在停止并清除定位…" : r.starting ? "正在启动，请稍候…" : r.running ? (r.mode === "pin" ? "定点定位中" : "路线跑步中") : r.exit_code != null && r.exit_code !== 0 ? `已停止 · 退出码 ${r.exit_code}` : "已连接 · 当前空闲";
  $("runstateTxt").textContent = label;
  for (const [id, mode, idle] of [["runStateBadge", "run", "未运行"], ["pinStateBadge", "pin", "未定点"]]) {
    const el = $(id), own = r.mode === mode || (mode === "run" && !r.mode);
    el.textContent = active && own ? (r.stopping ? "停止中" : r.starting ? "启动中" : mode === "run" ? "正在跑步" : "定点生效中") : idle;
    el.className = "subtle-badge" + (active && own ? transition ? " pending" : " running" : "");
  }
  if (r.running && r.mode === "pin") { if (MODE === "pin") drawConfirmedPin(r.pin); }
  else clearPinMarker();
  updateRunButtons();
}
function updateRunButtons() {
  const busy = !!(pendingRun || runState.running || runState.starting || runState.stopping);
  ["btnStart", "btnPinSet"].forEach(id => $(id).disabled = !connected || busy);
  ["btnStop", "btnPinClear"].forEach(id => $(id).disabled = pendingRun || !!runState.stopping || !(runState.running || runState.starting));
}
async function action(key, buttonIds, task, errorId) {
  if (locks.has(key)) return;
  locks.add(key); buttonIds.forEach(id => { if ($(id)) $(id).disabled = true; });
  try { return await task(); }
  catch (error) { const text = error.message || String(error); if (errorId) message(errorId, text, "error"); toast(text); return false; }
  finally { locks.delete(key); buttonIds.forEach(id => { if ($(id)) $(id).disabled = false; }); updateRunButtons(); }
}
function setMode(mode) {
  if (MODE === mode && $("tabRun").dataset.ready) return;
  MODE = mode; previewSeq++;
  $("tabRun").dataset.ready = "1";
  for (const [id, value] of [["tabRun", "run"], ["tabPin", "pin"]]) { $(id).classList.toggle("active", mode === value); $(id).setAttribute("aria-pressed", mode === value); }
  $("paneRun").classList.toggle("d-none", mode !== "run"); $("panePin").classList.toggle("d-none", mode !== "pin"); $("cfgCard").classList.toggle("d-none", mode !== "run");
  $("modeHint").textContent = mode === "run" ? "沿路线按配速循环跑步" : "高德 GCJ02 选点 · 确认后生效";
  clearMapLayers(); clearPinMarker();
  if (mode === "run") loadPreview();
  else { drawPinBase(); if (runState.running && runState.mode === "pin") drawConfirmedPin(runState.pin); }
  invalidateMap();
}
async function refreshStatus(silent = false) {
  if (healthPromise) return healthPromise;
  const stamp = Date.now(); lastHealthAttempt = stamp;
  healthPromise = (async () => {
    try {
      const data = await jget("/api/status", { timeout: 45000 });
      const checks = data.checks || []; window._lastList = checks;
      const by = Object.fromEntries(checks.map(item => [item.id, item.status]));
      window._lastChecks = { ...by, deviceDetail: checks.find(item => item.id === "device")?.detail };
      $("deviceBody").innerHTML = tplDevice(data.device); $("checks").innerHTML = tplChecks(checks, showAll);
      lastHealth = Date.now(); $("updAt").textContent = ago(data.ts || lastHealth / 1000);
      if (data.run) renderState(data.run, stamp);
      return true;
    } catch (error) {
      $("updAt").textContent = "检查未完成 · 可点击刷新重试";
      if (!silent) toast(error.message); return false;
    } finally { healthPromise = null; }
  })();
  return healthPromise;
}
async function refreshRunState(silent = true) {
  if (statePromise) return statePromise;
  const stamp = Date.now();
  statePromise = (async () => {
    try { renderState(await jget("/api/run/state", { timeout: 10000 }), stamp); return true; }
    catch (error) {
      connected = false; $("runDot").classList.remove("on"); $("runstateTxt").textContent = "服务连接中断 · 请刷新重试"; updateRunButtons();
      if (!silent) toast(error.message); return false;
    } finally { statePromise = null; }
  })();
  return statePromise;
}
function toggleShowAll(event) {
  event?.preventDefault(); showAll = !showAll;
  $("toggleChecks").textContent = showAll ? "只看待处理" : "展开全部"; $("toggleChecks").setAttribute("aria-expanded", showAll);
  if (window._lastList) $("checks").innerHTML = tplChecks(window._lastList, showAll);
}
async function pollLog() {
  if (logPromise) return logPromise;
  logPromise = (async () => {
    try {
      const data = await jget("/api/log?cursor=" + encodeURIComponent(logCursor), { timeout: 10000 });
      const el = $("log"), atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 45, oldTop = el.scrollTop, oldHeight = el.scrollHeight;
      logCursor = data.cursor ?? logCursor;
      const added = (data.lines || []).map(entry => String(entry.line ?? entry).split("\r").pop());
      if (added.length) {
        logLines.push(...added); const dropped = Math.max(0, logLines.length - 800); logLines = logLines.slice(-800);
        el.textContent = logLines.join("\n") + "\n";
        if (atBottom) el.scrollTop = el.scrollHeight;
        else el.scrollTop = Math.max(0, oldTop - (dropped ? Math.max(0, oldHeight + added.length * parseFloat(getComputedStyle(el).lineHeight) - el.scrollHeight) : 0));
        $("logCount").textContent = logLines.length + " 行";
      }
      $("logHint").textContent = "仅保留最近 800 行 · 滚动到底部自动跟随";
    } catch { $("logHint").textContent = "日志暂未同步，连接恢复后将自动重试"; }
    finally { logPromise = null; }
  })(); return logPromise;
}
function clearLog() { logLines = []; $("log").textContent = ""; $("logCount").textContent = "0 行"; }
async function copyLog() {
  try { await navigator.clipboard.writeText($("log").textContent); toast("日志已复制"); }
  catch { toast("无法访问剪贴板，请使用「下载」保存日志，或选中文字复制"); }
}
function downloadLog() {
  const url = URL.createObjectURL(new Blob([$("log").textContent], { type: "text/plain;charset=utf-8" }));
  const link = document.createElement("a"); link.href = url; link.download = "running-log-" + new Date().toISOString().slice(0, 19).replace(/:/g, "-") + ".txt"; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
}
async function runAction(url, pin = false, stop = false) {
  if (pendingRun || locks.has("run")) return;
  if (!stop && (runState.running || runState.starting || runState.stopping)) return;
  let body = {};
  if (pin && !stop) {
    const lat = Number($("pinLat").value), lng = Number($("pinLng").value);
    if (!$("pinLat").value.trim() || !$("pinLng").value.trim() || !Number.isFinite(lat) || !Number.isFinite(lng) || Math.abs(lat) > 90 || Math.abs(lng) > 180) { message("pinMsg", "请输入有效的 GCJ02 经纬度：纬度 −90 至 90，经度 −180 至 180。", "error"); return; }
    body = { lat, lng };
  }
  pendingRun = true; updateRunButtons();
  await action("run", [], async () => {
    toast(stop ? "正在停止并清除定位，请稍候…" : "正在检查设备并启动，请稍候…");
    const result = await jpost(url, body, { timeout: 120000 });
    if (!stop) { logCursor = 0; clearLog(); }
    toast(result.msg || "操作完成"); if (pin) message("pinMsg", result.msg || "操作完成", "success");
  }, pin ? "pinMsg" : undefined);
  pendingRun = false; await refreshRunState(); updateRunButtons(); await pollLog();
}
const runStart = () => runAction("/api/run/start");
const runStop = () => runAction("/api/run/stop", false, true);
const pinSet = () => runAction("/api/pin/start", true);
const pinClear = () => runAction("/api/pin/stop", true, true);
async function loadCfg(force = false) {
  if (locks.has("config-save")) return true;
  if (configDirty() && !force) { message("cfgmsg", "保留了尚未保存的修改；保存后同步预览。"); return true; }
  if (configDirty() && force && !reloadArmed) { reloadArmed = true; $("btnReloadCfg").textContent = "确认放弃修改并重载"; message("cfgmsg", "再次点击重载会放弃当前未保存修改。", "error"); return false; }
  const revision = configRevision;
  return action("config-load", ["btnReloadCfg"], async () => {
    const data = await jget("/api/config"); if (!data.config) throw new Error("未收到配置，请检查服务日志后重试");
    if (revision !== configRevision) { message("cfgmsg", "配置读取期间有新修改，已为你保留。"); return true; }
    applyConfig(data.config); reloadArmed = false; $("btnReloadCfg").textContent = "重载已保存配置"; message("cfgmsg", "配置已同步", "success"); return true;
  }, "cfgmsg");
}
function setPace(pace) { $("c_pace").value = pace; editConfig(); }
async function saveCfg() {
  const raw = values(), body = { pace: raw.pace };
  if (!/^\d+:[0-5]\d$/.test(raw.pace) || raw.pace.split(":").reduce((minutes, seconds) => Number(minutes) * 60 + Number(seconds)) <= 0) { message("cfgmsg", "配速请填写有效的「分:秒」，例如 4:25。", "error"); return; }
  const labels = { dt: "定位更新间隔", fit_samples: "拟合采样数", wander_m: "左右摆动", wander_step_m: "步伐起伏", wander_step_hz: "步频", pace_var_s: "圈内配速波动", lap_jitter_s: "圈间配速波动" };
  const ranges = { dt: [.01, 60], fit_samples: [1, 64], wander_m: [0, 20], wander_step_m: [0, 5], wander_step_hz: [.1, 10], pace_var_s: [0, 600], lap_jitter_s: [0, 600] };
  for (const key of Object.keys(labels)) {
    if (!raw[key]) continue;
    const value = Number(raw[key]), [low, high] = ranges[key];
    if (!Number.isFinite(value) || value < low || value > high || (key === "fit_samples" && !Number.isInteger(value))) { message("cfgmsg", `${labels[key]}须在 ${low}–${high} 之间${key === "fit_samples" ? "且为整数" : ""}，请修改后保存。`, "error"); return; }
    body[key] = value;
  }
  const [minutes, seconds] = raw.pace.split(":").map(Number);
  if (body.lap_jitter_s >= minutes * 60 + seconds) { message("cfgmsg", "圈间配速波动必须小于目标配速的总秒数。", "error"); return; }
  if (raw.fit_curve) body.fit_curve = raw.fit_curve === "true";
  const revision = ++configRevision;
  return action("config-save", ["btnSaveCfg", "btnReloadCfg"], async () => {
    message("cfgmsg", "正在保存并同步路线试算…"); const result = await jput("/api/config", body);
    if (result.config) applyConfig(result.config, revision !== configRevision);
    else if (revision === configRevision) { configBaseline = JSON.stringify(raw); updateDirty(); }
    const previewOk = await loadPreview(true);
    message("cfgmsg", configDirty() ? "配置已保存；保存期间的新修改仍待保存。" : previewOk ? "配置与路线试算已同步" : "配置已保存，路线试算未完成，请刷新重试。", previewOk ? "success" : "error");
    toast("配置已保存，运行中参数将在下一圈生效");
    refreshRunState(); return true;
  }, "cfgmsg");
}
async function loadRoutes() {
  try { const data = await jget("/api/routes"); routeFiles = (data.routes || []).map(route => route.file); tplRoutes(data); return true; }
  catch (error) { message("routemsg", "路线列表加载失败：" + error.message, "error"); $("routes").textContent = "路线列表加载失败，请刷新重试"; return false; }
}
async function routeUpdated(text) { toast(text); await loadRoutes(); await loadPreview(true); }
async function selectRoute(file) {
  return action("route", [], async () => { const result = await jpost("/api/routes/select", { file }); message("routemsg", result.msg || "路线已切换", "success"); await routeUpdated(result.msg || "路线已切换"); }, "routemsg");
}
async function createRoute() {
  return action("route", ["btnCreateRoute"], async () => {
    const file = $("n_file").value.trim(), content = $("n_content").value.trim();
    if (!/^[^/\\]+\.json$/i.test(file)) throw new Error("请填写不带目录的 JSON 文件名，例如 park.json");
    if (!content) throw new Error("请粘贴至少 3 个不同的高德 GCJ02 坐标点");
    const latest = await jget("/api/routes"); routeFiles = (latest.routes || []).map(route => route.file);
    if (routeFiles.includes(file)) throw new Error("此路线名已存在，请使用新文件名，已有路线不会被覆盖");
    const result = await jpost("/api/routes/create", { file, content }); message("routemsg", result.msg || "路线已新建", "success"); await routeUpdated(result.msg || "路线已新建");
  }, "routemsg");
}
async function optimizeRoute() {
  return action("route", ["btnOptimize"], async () => {
    const spacing = Number($("o_spacing").value); if (!Number.isFinite(spacing) || spacing < 1 || spacing > 50) throw new Error("采样间距须在 1–50 米之间，请调整后重试");
    message("optimsg", "正在重采样当前路线…"); const result = await jpost("/api/routes/optimize", { spacing_m: spacing }); message("optimsg", result.msg || "路线已均匀化", "success"); await routeUpdated(result.msg || "路线已均匀化");
  }, "optimsg");
}
async function installDeps() {
  return action("deps", ["btnInstallDeps"], async () => {
    toast("依赖正在安装，可能需要几分钟，请等待完成"); message("updAt", "依赖安装中，请稍候…");
    const result = await jpost("/api/deps/install", {}, { timeout: 600000 }); toast(result.msg || "依赖安装完成"); await refreshStatus(true);
  });
}
function portValue() {
  const value = Number($("p_port").value || location.port || "8123");
  if (!Number.isInteger(value) || value < 1 || value > 65535) throw new Error("端口须为 1–65535 的整数，请修改后重试");
  return value;
}
async function portCheck() {
  return action("port", ["btnPortCheck", "btnPortKill"], async () => {
    message("portmsg", "正在检查端口…"); const data = await jget("/api/port/check?port=" + portValue()); message("portmsg", (data.detail || "检测完成") + (data.pids?.length ? " · PID " + data.pids.join(", ") : ""));
  }, "portmsg");
}
async function portKill() {
  return action("port", ["btnPortCheck", "btnPortKill"], async () => {
    const port = portValue();
    const data = await jget("/api/port/check?port=" + port); message("portmsg", data.detail || "端口检测完成");
    if (!confirm(`确认结束端口 ${port} 上的本项目服务？若为当前控制台，将断开连接。其他服务不会被结束。`)) return;
    const result = await jpost("/api/port/kill", { port }); message("portmsg", result.msg || "操作已完成", "success");
  }, "portmsg");
}
async function loadPreview(force = false) {
  if (MODE !== "run") return true;
  if (previewPromise) { if (!force) return previewPromise; await previewPromise; }
  const seq = ++previewSeq; lastPreview = Date.now();
  previewPromise = (async () => {
    try {
      const data = await jget("/api/preview", { timeout: 45000 });
      if (seq !== previewSeq || MODE !== "run") return false;
      tplPreview(data); drawMap(data); lastPreview = Date.now(); return true;
    } catch (error) { if (seq === previewSeq && MODE === "run") tplPreview({ error: error.message }); return false; }
    finally { previewPromise = null; }
  })(); return previewPromise;
}
async function refreshAll(manual = false) {
  if (refreshPromise) return refreshPromise;
  $("btnRefresh").disabled = true;
  refreshPromise = (async () => {
    const results = await Promise.all([refreshRunState(!manual), refreshStatus(!manual), loadCfg(), loadRoutes(), loadPreview(), pollLog()]);
    if (manual) toast(results.every(value => value !== false) ? "控制台已更新" : "部分内容未能同步，请查看对应提示并重试");
  })().finally(() => { refreshPromise = null; $("btnRefresh").disabled = false; }); return refreshPromise;
}
initMap({ isPinMode: () => MODE === "pin", onPick: (lat, lng) => { $("pinLat").value = lat; $("pinLng").value = lng; message("pinMsg", `已选 GCJ02：${lat}, ${lng}。点击「设为手机定位」后生效。`); } });
Object.assign(window, { setMode, refreshStatus, toggleShowAll, pollLog, clearLog, copyLog, downloadLog, runStart, runStop, pinSet, pinClear, loadCfg, saveCfg, setPace, selectRoute, createRoute, optimizeRoute, installDeps, portCheck, portKill, loadPreview, refreshAll, recenterRoute });
CFG_KEYS.forEach(key => $("c_" + key).addEventListener("input", editConfig));
$("routes").addEventListener("click", event => { const button = event.target.closest("button[data-route]"); if (button) selectRoute(button.dataset.route); });
["pinLat", "pinLng"].forEach(id => $(id).addEventListener("input", () => { const lat = Number($("pinLat").value), lng = Number($("pinLng").value); if ($("pinLat").value && $("pinLng").value && Math.abs(lat) <= 90 && Math.abs(lng) <= 180) updatePick(lat, lng); }));
window.addEventListener("beforeunload", event => { if (configDirty()) { event.preventDefault(); event.returnValue = ""; } });
window.addEventListener("resize", invalidateMap);
document.addEventListener("visibilitychange", () => { if (!document.hidden && $("autoRef").checked) { refreshRunState(); pollLog(); invalidateMap(); } });
$("autoRef").addEventListener("change", () => { if ($("autoRef").checked) { refreshRunState(); refreshStatus(true); } });
async function tick() {
  try {
    if (!document.hidden && $("autoRef").checked) {
      await refreshRunState(); await pollLog();
      if (Date.now() - lastHealthAttempt > 45000 && !locks.has("deps")) refreshStatus(true);
      if (MODE === "run" && Date.now() - lastPreview > 15000) loadPreview();
      if (lastHealth) $("updAt").textContent = "设备检查 · " + ago(lastHealth / 1000);
    } else if (lastHealth) $("updAt").textContent = "自动同步已暂停 · " + ago(lastHealth / 1000);
  } finally { setTimeout(tick, 2000); }
}
setMode("run"); refreshAll(); setTimeout(tick, 2000);
