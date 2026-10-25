import ast
import json

from util.coordinates import _position

MAX_ROUTE_POINTS = 20000
MAX_ROUTE_BYTES = 8 * 1024 * 1024


def parse_route(content):
    """解析 GCJ-02 标准数组，兼容旧版逗号对象文本。"""
    if not isinstance(content, str) or not content.strip():
        raise ValueError("路线为空；请保存至少 3 个不同的高德 GCJ-02 点。")
    if len(content) > MAX_ROUTE_BYTES:
        raise ValueError("路线文件过大；请精简至最多 20000 个点、8 MiB 以内。")
    try:
        try:
            points = json.loads(content)
        except (ValueError, RecursionError):
            text = content.strip()
            points = ast.literal_eval(text if text.startswith("[") else "[" + text + "]")
    except (ValueError, SyntaxError, TypeError, RecursionError, MemoryError) as exc:
        raise ValueError('路线格式错误；请使用 [{"lng":120.08,"lat":30.31}, ...] JSON 数组。') from exc
    if not isinstance(points, list):
        raise ValueError("路线必须是点数组；请将经纬度对象放入 JSON 方括号中。")
    if len(points) > MAX_ROUTE_POINTS:
        raise ValueError("路线超过 20000 个点；请先均匀化或减少点数。")
    result = []
    for index, point in enumerate(points, 1):
        try:
            lat, lng = _position(point)
        except ValueError as exc:
            raise ValueError(f"路线第 {index} 点无效；请检查有限经纬度及 lat/lng 字段。{exc}") from exc
        normalized = {"lng": lng, "lat": lat}
        if not result or normalized != result[-1]:
            result.append(normalized)
    while len(result) > 1 and result[-1] == result[0]:
        result.pop()
    if len({(p["lat"], p["lng"]) for p in result}) < 3:
        raise ValueError("路线不足 3 个不同点；请在地图上补点后保存，首尾会自动闭环。")
    return result
