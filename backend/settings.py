import math
import threading
from .paths import ROOT, CONFIG_PATH

CONFIG_LOCK = threading.RLock()
DEFAULTS = {
    "pace": "4:25",
    "routeConfig": "zjg.json",
    "dt": 0.01,
    "fit_curve": True,
    "fit_samples": 8,
    "wander_m": 1.0,
    "wander_step_m": 0.25,
    "wander_step_hz": 1.8,
    "lap_jitter_s": 15,
    "pace_var_s": 10,
}
KNOWN_KEYS = list(DEFAULTS.keys())



def load_config():
    import yaml
    with CONFIG_LOCK:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    if not isinstance(cfg, dict):
        raise ValueError("config.yaml 顶层必须是映射")
    merged = dict(DEFAULTS)
    merged.update({k: cfg.get(k, DEFAULTS[k]) for k in KNOWN_KEYS})
    merged["pace"] = cfg.get("pace")
    return merged


def _dump_scalar(value):
    import yaml
    text = yaml.safe_dump(value, default_flow_style=True,
                          allow_unicode=True).strip().splitlines()
    return text[0] if text else "null"


def save_config_inplace(updates):
    import yaml
    from .storage import atomic_write
    with CONFIG_LOCK:
        try:
            original = CONFIG_PATH.read_text(encoding="utf-8")
        except FileNotFoundError:
            original = ""
        document = yaml.compose(original)
        if document is not None and not isinstance(document, yaml.MappingNode):
            raise ValueError("配置顶层必须是映射，请修复 config.yaml 后重试")
        lines = original.splitlines()
        replacements = {}
        consumed = set()
        pending = dict(updates)
        for key, value in document.value if document else ():
            name = key.value
            if name not in updates:
                continue
            start = key.start_mark.line
            end = max(start + 1, value.end_mark.line + (value.end_mark.column > 0))
            consumed.update(range(start, end))
            if name in pending:
                header = lines[start]
                offset = value.end_mark.column if value.end_mark.line == start else len(header)
                comment = header[offset:]
                replacements[start] = f"{name}: {_dump_scalar(pending.pop(name))}" + ("  " + comment.strip() if "#" in comment else "")
        output = [replacements[index] if index in replacements else line
                  for index, line in enumerate(lines) if index not in consumed or index in replacements]
        output.extend(f"{key}: {_dump_scalar(value)}" for key, value in pending.items())
        content = "\n".join(output) + "\n"
        verified = yaml.safe_load(content)
        if not isinstance(verified, dict) or any(verified.get(key) != value for key, value in updates.items()):
            raise ValueError("配置保存校验失败，请检查 config.yaml 中重复键或特殊格式后重试")
        atomic_write(CONFIG_PATH, content)


def validate_config(cfg):
    from run import parse_pace
    from .routes import route_path
    errs = []
    try:
        pace = parse_pace(cfg.get("pace"))
        if pace is None or not math.isfinite(pace) or pace <= 0:
            raise ValueError("必须为正数")
    except (ValueError, TypeError, OverflowError):
        pace = None
        errs.append("配速不能为空且必须为有效配速，请填写如 4:25")
    ranges = {"dt": (0.01, 60), "fit_samples": (1, 64), "wander_m": (0, 20),
              "wander_step_m": (0, 5), "wander_step_hz": (0.1, 10),
              "pace_var_s": (0, 600), "lap_jitter_s": (0, 600)}
    for key, (low, high) in ranges.items():
        try:
            value = cfg.get(key)
            if isinstance(value, bool):
                raise ValueError()
            number = float(value)
            if not math.isfinite(number) or not low <= number <= high:
                raise ValueError()
            if key == "fit_samples" and not number.is_integer():
                raise ValueError()
        except (TypeError, ValueError, OverflowError):
            errs.append(f"{key} 必须在 {low}～{high} 之间" + ("且为整数" if key == "fit_samples" else "") + "，请修改参数")
    if not isinstance(cfg.get("fit_curve"), bool):
        errs.append("曲线拟合必须为 true 或 false，请重新选择")
    if pace:
        try:
            if float(cfg.get("lap_jitter_s", 0)) >= pace:
                errs.append("圈间配速起伏必须小于目标配速秒数，请减小起伏")
        except (ValueError, TypeError):
            pass
    try:
        if not route_path(cfg.get("routeConfig")).is_file():
            errs.append("路线文件不存在，请选择或新建路线")
    except ValueError as exc:
        errs.append(str(exc))
    return errs
