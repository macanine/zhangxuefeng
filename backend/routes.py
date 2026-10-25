import datetime
import math
import re
import shutil
import statistics
import threading

from .paths import ROOT
from .storage import atomic_write

ROUTE_LOCK = threading.RLock()
BACKUP_DIR = ROOT / "backups"
BACKUP_KEEP = 10


def route_path(name):
    if not isinstance(name, str) or not re.fullmatch(r"[\w-]+\.json", name):
        raise ValueError("路线文件名只能包含字母、数字、下划线或横杠，并以 .json 结尾，请修改文件名")
    path = ROOT / name
    if path.resolve().parent != ROOT.resolve() or path.is_symlink():
        raise ValueError("路线必须位于项目目录，请使用普通 JSON 文件")
    return path


def read_route_file(name):
    from util.route import parse_route
    path = route_path(name)
    with ROUTE_LOCK:
        if path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("路线文件超过 8 MB，请精简路线后重试")
        return parse_route(path.read_text(encoding="utf-8"))


def write_route_file(name, loc, *, exclusive=False):
    import json
    from util.route import parse_route
    path = route_path(name)
    body = json.dumps(loc, ensure_ascii=False, indent=2) + "\n"
    parse_route(body)
    with ROUTE_LOCK:
        if exclusive and path.exists():
            raise ValueError("同名路线已存在，请换一个文件名以保留原路线")
        atomic_write(path, body)


def segment_lengths(loc):
    from run import geodistance
    return [geodistance(loc[i], loc[(i + 1) % len(loc)]) for i in range(len(loc))]


def spacing_stats(loc):
    segs = segment_lengths(loc)
    if not segs:
        return dict(n=0, total=0, mean=0, std=0, min=0, max=0)
    return dict(n=len(loc), total=round(sum(segs), 1), mean=round(statistics.mean(segs), 2),
                std=round(statistics.stdev(segs), 2) if len(segs) > 1 else 0,
                min=round(min(segs), 2), max=round(max(segs), 2))


def even_resample(loc, spacing_m):
    from run import resample_constant_speed
    spacing_m = float(spacing_m)
    if not math.isfinite(spacing_m) or not 1 <= spacing_m <= 50:
        raise ValueError("点距必须在 1～50 米之间，请修改后重试")
    total = sum(segment_lengths(loc))
    if total / spacing_m > 20000:
        raise ValueError("均匀化后超过 20000 个点，请增大点距或缩短路线")
    return resample_constant_speed(loc, spacing_m, 1)


def optimize_route_file(name, spacing_m=5.0, fit=True, fit_samples=8):
    from run import fit_closed_curve
    with ROUTE_LOCK:
        loc = read_route_file(name)
        before = spacing_stats(loc)
        pts = fit_closed_curve(loc, samples_per_segment=max(1, int(fit_samples))) if fit else loc
        pts = even_resample(pts, spacing_m)
        BACKUP_DIR.mkdir(exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = BACKUP_DIR / (name + ".bak-" + stamp)
        shutil.copy2(route_path(name), backup)
        write_route_file(name, pts)
        for old in sorted(BACKUP_DIR.glob(name + ".bak-*"))[:-BACKUP_KEEP]:
            resolved = old.resolve()
            if resolved.parent == BACKUP_DIR.resolve() and old.is_file():
                old.unlink()
        return {"before": before, "after": spacing_stats(pts), "backup": str(backup.relative_to(ROOT))}
