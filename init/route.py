from pathlib import Path

import config
from util import route

PROJECT_DIR = Path(__file__).resolve().parent.parent


def get_route():
    path = Path(config.config.routeConfig)
    if not path.is_absolute():
        path = PROJECT_DIR / path
    if path.stat().st_size > route.MAX_ROUTE_BYTES:
        raise ValueError("路线文件超过 8 MiB；请精简至最多 20000 个点。")
    return route.parse_route(path.read_text(encoding="utf-8"))
