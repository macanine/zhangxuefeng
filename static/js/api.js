export const $ = id => document.getElementById(id);

async function request(url, method = "GET", body, options = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), options.timeout || (url.includes("/deps/install") ? 600000 : 30000));
  try {
    const response = await fetch(url, {
      method, signal: controller.signal, cache: "no-store",
      ...(method === "GET" ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) }),
    });
    let data;
    try { data = await response.json(); }
    catch { throw new Error(`服务返回了无法读取的内容（HTTP ${response.status}），请检查服务日志后重试`); }
    if (!response.ok || data.error || data.ok === false) {
      throw new Error([data.error || data.msg || `请求失败（HTTP ${response.status}）`, data.hint].filter(Boolean).join("；"));
    }
    return data;
  } catch (error) {
    if (error.name === "AbortError") throw new Error("请求超时，请检查设备连接与服务日志后重试");
    if (error instanceof TypeError) throw new Error("无法连接本地服务，请确认控制台仍在运行后刷新");
    throw error;
  } finally { clearTimeout(timer); }
}
export const jget = (url, options) => request(url, "GET", undefined, options);
export const jpost = (url, body, options) => request(url, "POST", body, options);
export const jput = (url, body, options) => request(url, "PUT", body, options);

export function toast(text) {
  const el = $("toast");
  el.textContent = text || "操作完成";
  el.classList.add("show");
  clearTimeout(el._timer);
  el._timer = setTimeout(() => el.classList.remove("show"), 5500);
}
export function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
export function ago(ts) {
  if (!ts) return "尚未同步";
  const seconds = Math.max(0, Math.round(Date.now() / 1000 - ts));
  return seconds < 2 ? "刚刚更新" : seconds < 60 ? seconds + " 秒前更新" : Math.floor(seconds / 60) + " 分钟前更新";
}
export const CFG_KEYS = ["pace", "dt", "fit_curve", "fit_samples", "wander_m", "wander_step_m", "wander_step_hz", "pace_var_s", "lap_jitter_s"];
