import json
import math
import random
import re
import time

from geopy.distance import geodesic

from driver import location
from util.coordinates import gcj02_to_wgs84
from util.route import parse_route

try:
    import config as _config_module

    def _refresh_cfg():
        return _config_module.config.refresh()

    def _cfg(key, default):
        return getattr(_config_module.config, key, default)
except Exception:
    def _refresh_cfg():
        return None

    def _cfg(key, default):
        return default


MIN_DT = 0.01
MAX_LAP_POINTS = 500000
MAX_FIT_POINTS = 200000


def _finite(value, name, minimum=0, maximum=None, strict=False):
    try:
        if isinstance(value, bool):
            raise ValueError
        number = float(value)
        if (not math.isfinite(number) or number < minimum or
                (strict and number == minimum) or
                (maximum is not None and number > maximum)):
            raise ValueError
    except (ValueError, TypeError, OverflowError) as exc:
        bound = f"{minimum}～{maximum}" if maximum is not None else f">{'=' if not strict else ''}{minimum}"
        raise ValueError(f"{name} 无效；请设置有限数值（{bound}）。") from exc
    return number


def _sampling(v, dt):
    return (_finite(v, "速度", strict=True),
            _finite(dt, "dt 定位间隔", MIN_DT, 60))


def _sample_budget(count):
    if not math.isfinite(count) or count > MAX_LAP_POINTS:
        raise ValueError("每圈采样超过 500000 点；请增大 dt、提高配速速度或缩短路线。")


def _route_points(loc):
    try:
        content = json.dumps(loc, allow_nan=False)
    except (ValueError, TypeError, OverflowError, RecursionError) as exc:
        raise ValueError("路线坐标无效；请检查有限经纬度并重新保存路线。") from exc
    points = parse_route(content)
    if loop_length(points) < 0.1:
        raise ValueError("路线长度不足 0.1 米；请重新绘制至少 3 个有间距的点。")
    return points


def geodistance(p1, p2):
    return geodesic((p1["lat"], p1["lng"]), (p2["lat"], p2["lng"])).m


def parse_pace(pace):
    if pace is None or (isinstance(pace, str) and not pace.strip()):
        raise ValueError('pace 不能为空；请设置如 "4:25" 的配速。')
    try:
        if isinstance(pace, bool):
            raise ValueError
        if isinstance(pace, str):
            text = pace.strip().replace("’", "'").replace("”", '"').replace("″", '"')
            match = re.fullmatch(r"(\d+)\s*[:'分]\s*(\d+(?:\.\d+)?)\s*(?:\"|秒)?", text)
            if match:
                seconds = float(match.group(2))
                if seconds >= 60:
                    raise ValueError
                pace = int(match.group(1))*60 + seconds
        return _finite(pace, "pace（秒/公里）", strict=True)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError('配速无效；请设置有限正数秒/公里或 "4:25"（秒数小于 60）。') from exc


def _as_bool(v, default=True):
    if isinstance(v, bool):
        return v
    if v is None:
        return default
    if isinstance(v, (int, float)):
        return bool(v)
    s = str(v).strip().lower()
    if s in ("true", "1", "yes", "y", "on"):
        return True
    if s in ("false", "0", "no", "n", "off", ""):
        return False
    return default


def resolve_speed(pace=None):
    if pace is None:
        pace = _cfg("pace", None)
    sec = parse_pace(pace)
    if sec is None:
        raise ValueError("pace 不能为空, 如 \"4:25\"")
    return _finite(1000.0 / sec, "配速换算速度", strict=True)


def speed_to_pace_str(v):
    sec = 1000.0 / v
    tot = int(round(sec))
    m, s = divmod(tot, 60)
    return f"{m}'{s:02d}\"/km"


def _catmull_rom_1d(p0, p1, p2, p3, t):
    t2 = t * t
    t3 = t2 * t
    return 0.5 * (2 * p1 + (-p0 + p2) * t +
                  (2 * p0 - 5 * p1 + 4 * p2 - p3) * t2 +
                  (-p0 + 3 * p1 - 3 * p2 + p3) * t3)


def fit_closed_curve(loc, samples_per_segment=8):
    samples = _finite(samples_per_segment, "fit_samples", 1, 1000)
    if not samples.is_integer():
        raise ValueError("fit_samples 必须为整数；请设置如 8。")
    samples_per_segment = int(samples)
    n = len(loc)
    if n * samples_per_segment > MAX_FIT_POINTS:
        raise ValueError("拟合超过 200000 点；请降低 fit_samples 或减少路线点数。")
    if n < 3:
        return [p.copy() for p in loc]
    out = []
    for i in range(n):
        p0 = loc[(i - 1) % n]
        p1 = loc[i]
        p2 = loc[(i + 1) % n]
        p3 = loc[(i + 2) % n]
        for k in range(samples_per_segment):
            t = k / samples_per_segment
            out.append({
                "lat": _catmull_rom_1d(p0["lat"], p1["lat"], p2["lat"], p3["lat"], t),
                "lng": _catmull_rom_1d(p0["lng"], p1["lng"], p2["lng"], p3["lng"], t),
            })
    return out


def resample_constant_speed(loc, v, dt):
    v, dt = _sampling(v, dt)
    n = len(loc)
    if n == 0:
        return []
    if n == 1:
        return [loc[0].copy()]
    step = v * dt
    if step <= 0:
        raise ValueError(f"非法 v/dt: v={v} dt={dt}")
    seg_len = [geodistance(loc[i], loc[(i + 1) % n]) for i in range(n)]
    total = sum(seg_len)
    if total <= 0:
        return [loc[0].copy()]
    _sample_budget(total / step)
    count = max(3, int(round(total / step)))
    out = []
    seg_idx = 0
    seg_start = 0.0
    for k in range(count):
        target = k * total / count
        while (seg_idx < n - 1 and
               target >= seg_start + seg_len[seg_idx]):
            seg_start += seg_len[seg_idx]
            seg_idx += 1
        a = loc[seg_idx]
        b = loc[(seg_idx + 1) % n]
        L = seg_len[seg_idx]
        f = 0.0 if L <= 0 else (target - seg_start) / L
        f = min(1.0, max(0.0, f))
        out.append({
            "lat": a["lat"] + (b["lat"] - a["lat"]) * f,
            "lng": a["lng"] + (b["lng"] - a["lng"]) * f,
        })
    return out


def _pace_components(rng, total_m):
    comps = []
    for _ in range(3):
        wavelength = rng.choice([120, 160, 200, 250, 300])
        cycles = max(2, int(round(total_m / wavelength)))
        comps.append((cycles, rng.uniform(0, 2 * math.pi), rng.uniform(0.4, 1.0)))
    wsum = sum(w for _, _, w in comps)
    return [(c, ph, w / wsum) for c, ph, w in comps]


def pace_factor_at(s, total, comps, amount=0.10):
    if total <= 0 or amount <= 0:
        return 1.0
    u = sum(w * math.sin(2 * math.pi * c * s / total + ph) for c, ph, w in comps)
    return 1.0 + u * amount


def resample_variable_speed(loc, base_v, dt, var_s=20.0, seed=None):
    base_v, dt = _sampling(base_v, dt)
    var_s = _finite(var_s, "pace_var_s")
    n = len(loc)
    if n == 0:
        return []
    if n == 1:
        return [loc[0].copy()]
    if dt <= 0 or base_v <= 0:
        raise ValueError(f"非法 base_v/dt: {base_v}/{dt}")
    seg_len = [geodistance(loc[i], loc[(i + 1) % n]) for i in range(n)]
    total = sum(seg_len)
    if total <= 0:
        return [loc[0].copy()]
    _sample_budget(total / base_v / dt / 0.65 + 3)
    if not var_s or var_s <= 0:
        return resample_constant_speed(loc, base_v, dt)

    base_pace = 1000.0 / base_v
    amount = min(0.30, float(var_s) / base_pace)
    rng = random.Random(seed if seed is not None else time.time_ns())
    comps = _pace_components(rng, total)

    cum = [0.0]
    for L in seg_len:
        cum.append(cum[-1] + L)

    def point_at(s):
        s = s % total
        lo, hi = 0, n
        while lo < hi:
            mid = (lo + hi) // 2
            if cum[mid + 1] < s:
                lo = mid + 1
            else:
                hi = mid
        i = min(lo, n - 1)
        L = seg_len[i]
        f = 0.0 if L <= 0 else (s - cum[i]) / L
        f = min(1.0, max(0.0, f))
        a, b = loc[i], loc[(i + 1) % n]
        return {
            "lat": a["lat"] + (b["lat"] - a["lat"]) * f,
            "lng": a["lng"] + (b["lng"] - a["lng"]) * f,
        }

    out = []
    s = 0.0
    max_steps = int(total / base_v / dt * 3) + 10
    while s < total and len(out) < max_steps:
        out.append(point_at(s))
        f = min(1.35, max(0.65, pace_factor_at(s, total, comps, amount)))
        s += base_v * f * dt
    if len(out) < 3:
        return resample_constant_speed(loc, base_v, dt)
    return out


def _meters_per_deg(lat):
    return 111320.0, 111320.0 * math.cos(math.radians(lat))


def add_wander(loc, amp_m=1.0, seed=None, step_m=0.25, step_hz=1.8, dt=0.01):
    n = len(loc)
    if n == 0 or (amp_m <= 0 and step_m <= 0):
        return [p.copy() for p in loc]
    rng = random.Random(seed if seed is not None else time.time_ns())

    cum = [0.0]
    for i in range(1, n):
        cum.append(cum[-1] + geodistance(loc[i - 1], loc[i]))
    total = cum[-1] + geodistance(loc[-1], loc[0])
    if total <= 0:
        return [p.copy() for p in loc]

    comps = []
    for _ in range(3):
        comps.append((rng.choice([2, 3, 4, 5, 7, 9]),
                      rng.uniform(0, 2 * math.pi), rng.uniform(0.4, 1.0)))
    wsum = sum(w for _, _, w in comps)

    out = []
    for idx, p in enumerate(loc):
        wiggle = sum(w * math.sin(2 * math.pi * c * cum[idx] / total + ph)
                     for c, ph, w in comps) / wsum
        stride = 0.0
        if step_m > 0 and step_hz > 0:
            t = idx * dt
            stride = (math.sin(2 * math.pi * step_hz * t) * 0.6 +
                      math.sin(2 * math.pi * step_hz * 2 * t + 1.3) * 0.4)

        prev = loc[(idx - 1) % n]
        nxt = loc[(idx + 1) % n]
        mlat, mlng = _meters_per_deg(p["lat"])
        dx = (nxt["lng"] - prev["lng"]) * mlng
        dy = (nxt["lat"] - prev["lat"]) * mlat
        norm = math.hypot(dx, dy)
        if norm <= 1e-9 or abs(mlng) < 1e-6:
            out.append(p.copy())
            continue
        nx, ny = -dy / norm, dx / norm
        tx, ty = dx / norm, dy / norm
        off_n = wiggle * amp_m + stride * step_m * 0.5
        off_t = stride * step_m * 0.5
        q = p.copy()
        q["lat"] += (ny * off_n + ty * off_t) / mlat
        q["lng"] += (nx * off_n + tx * off_t) / mlng
        out.append(q)
    return out


def build_lap(loc, v, dt=0.01, fit_curve=None, fit_samples=None,
              wander_m=None, step_m=None, step_hz=None, seed=None, pace_var_s=None):
    if fit_curve is None:
        fit_curve = _as_bool(_cfg("fit_curve", True), True)
    else:
        fit_curve = _as_bool(fit_curve, True)
    if fit_samples is None:
        fit_samples = _cfg("fit_samples", 8)
    if wander_m is None:
        wander_m = float(_cfg("wander_m", 1.0))
    if step_m is None:
        step_m = float(_cfg("wander_step_m", 0.25))
    if step_hz is None:
        step_hz = float(_cfg("wander_step_hz", 1.8))
    if pace_var_s is None:
        pace_var_s = float(_cfg("pace_var_s", 10.0))
    v, dt = _sampling(v, dt)
    wander_m = _finite(wander_m, "wander_m", 0, 100)
    step_m = _finite(step_m, "wander_step_m", 0, 100)
    step_hz = _finite(step_hz, "wander_step_hz", 0, 100)
    pace_var_s = _finite(pace_var_s, "pace_var_s")
    pts = _route_points(loc)
    if fit_curve:
        fitted = fit_closed_curve(pts, samples_per_segment=fit_samples)
        if all(-90 <= p["lat"] <= 90 and -180 <= p["lng"] <= 180 for p in fitted):
            pts = fitted
    pts = resample_variable_speed(pts, v, dt, var_s=pace_var_s, seed=seed)
    return add_wander(pts, amp_m=wander_m, seed=seed, step_m=step_m, step_hz=step_hz, dt=dt)


def fmt_pace(sec_per_km):
    if not sec_per_km or sec_per_km <= 0 or sec_per_km == float("inf"):
        return "--'--\"/km"
    tot = int(round(sec_per_km))
    m, s = divmod(tot, 60)
    return f"{m}'{s:02d}\"/km"


def fmt_dur(sec):
    sec = int(round(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h{m:02d}'{s:02d}\"" if h else f"{m}'{s:02d}\""


def fmt_dist(m):
    return f"{m / 1000:.2f}km" if m >= 1000 else f"{m:.0f}m"


def loop_length(loc):
    n = len(loc)
    if n < 2:
        return 0.0
    return sum(geodistance(loc[i], loc[(i + 1) % n]) for i in range(n))


def print_banner(loc, v):
    lap_m = loop_length(loc)
    print("=" * 46)
    print(f"  路线: {_cfg('routeConfig', '?')}  ({len(loc)}点, 环长约{lap_m:.0f}m)")
    print(f"  目标: {v:.2f} m/s ({fmt_pace(1000.0 / v)})  每圈约{fmt_dur(lap_m / v)}")
    print("  提示: 无限循环, Ctrl+C 退出 (勿直接关窗口)")
    print("=" * 46)


def run1(dvt, loc, v=None, dt=None, lap_no=1, totals=None):
    if v is None:
        v = resolve_speed()
    if dt is None:
        dt = float(_cfg("dt", 0.01))
    else:
        dt = float(dt)
    v, dt = _sampling(v, dt)
    lap = build_lap(loc, v, dt=dt, seed=random.randint(0, 2**31 - 1))
    n = len(lap)
    tick = max(1, int(5 / dt))
    win = max(1, int(5 / dt))
    hist = []
    try:
        next_t = time.perf_counter()
        for idx, p in enumerate(lap):
            location.set_location(dvt, **gcj02_to_wgs84(p))
            hist.append(p)
            if len(hist) > win + 1:
                hist.pop(0)
            if idx % tick == 0 or idx == n - 1:
                done = sum(geodistance(hist[k], hist[k + 1]) for k in range(len(hist) - 1))
                t = (len(hist) - 1) * dt
                cur = fmt_pace(t / done * 1000 if done > 0 else 0)
                line = (f"\r第{lap_no}圈 {idx + 1}/{n}  "
                        f"本圈{fmt_dist(v * dt * idx)} {fmt_dur(idx * dt)}  当前{cur}")
                if totals is not None:
                    line += (f"  累计{fmt_dist(totals['dist'] + v * dt * idx)} "
                             f"{fmt_dur(totals['time'] + idx * dt)}")
                print(line + " " * 6, end="", flush=True)
            next_t += dt
            delay = next_t - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            else:
                next_t = time.perf_counter()
    finally:
        print()
    lap_dist = sum(geodistance(lap[i], lap[(i + 1) % n]) for i in range(n))
    return lap_dist, n * dt


def run(dvt, loc, v=None, lap_jitter_s=None, dt=None):
    random.seed()
    loc = _route_points(loc)
    fixed_v = None if v is None else _finite(v, "速度", strict=True)
    fixed_jitter = None if lap_jitter_s is None else float(lap_jitter_s)
    fixed_dt = None if dt is None else float(dt)
    _refresh_cfg()
    print_banner(loc, fixed_v if fixed_v is not None else resolve_speed())
    totals = {"dist": 0.0, "time": 0.0, "laps": 0}
    wall_start = time.time()
    while True:
        _refresh_cfg()
        current_v = fixed_v if fixed_v is not None else resolve_speed()
        current_jitter = (fixed_jitter if fixed_jitter is not None
                          else float(_cfg("lap_jitter_s", 15)))
        current_dt = fixed_dt if fixed_dt is not None else float(_cfg("dt", 0.01))
        current_v, current_dt = _sampling(current_v, current_dt)
        current_jitter = _finite(current_jitter, "lap_jitter_s")
        if current_jitter >= 1000 / current_v:
            raise ValueError("lap_jitter_s 必须小于目标配速秒数；请减小每圈配速起伏。")
        totals["laps"] += 1
        v_lap = 1000 / (1000 / current_v - (2 * random.random() - 1) * current_jitter)
        lap_dist, lap_time = run1(
            dvt, loc, v_lap, dt=current_dt, lap_no=totals["laps"], totals=totals)
        totals["dist"] += lap_dist
        totals["time"] += lap_time
        avg = fmt_pace(lap_time / lap_dist * 1000 if lap_dist > 0 else 0)
        print(f"✓ 第{totals['laps']}圈: {fmt_dist(lap_dist)} {fmt_dur(lap_time)} "
              f"均速{avg} | 累计{fmt_dist(totals['dist'])} "
              f"{fmt_dur(totals['time'])} (实际{fmt_dur(time.time() - wall_start)})")
