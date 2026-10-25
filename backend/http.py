import argparse
import json
import os
import re
import signal
import sys
import urllib.parse
import functools
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from .paths import ROOT, STATIC_DIR, TEMPLATE_PATH, SERVICE_TAG
from .settings import CONFIG_LOCK, KNOWN_KEYS, load_config, save_config_inplace, validate_config
from .routes import read_route_file, spacing_stats, optimize_route_file, write_route_file, route_path
from .health import status_payload as health_status, check_route_file, install_deps, invalidate_status
from .process import RunManager

RUN = RunManager()

def status_payload():
    return health_status(RUN.state())

def _reject_constant(value):
    raise ValueError("数字必须有限，请使用有效数字")


def guarded(method):
    @functools.wraps(method)
    def wrapper(self):
        try:
            host = self.headers.get("Host", "").split(":")[0].lower()
            if host not in ("127.0.0.1", "localhost"):
                self._json({"error": "请通过本机地址 127.0.0.1 或 localhost 打开控制台"}, 403)
                return
            origin = self.headers.get("Origin")
            if self.command != "GET" and origin:
                parsed = urllib.parse.urlparse(origin)
                if parsed.scheme != "http" or parsed.netloc != self.headers.get("Host"):
                    self._json({"error": "请求来源不匹配，请在本机控制台重新操作"}, 403)
                    return
            return method(self)
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            return
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            self._json({"ok": False, "msg": f"请求参数无效：{exc}。请检查输入后重试"}, 400)
        except FileNotFoundError:
            self._json({"ok": False, "msg": "文件不存在，请刷新路线列表后重试"}, 404)
        except Exception as exc:
            self.log_error("请求失败: %s", exc)
            self._json({"ok": False, "msg": "操作失败，请查看终端日志，检查配置和文件权限后重试"}, 500)
    return wrapper


class Handler(BaseHTTPRequestHandler):
    server_version = SERVICE_TAG

    def log_message(self, fmt, *args):
        msg = fmt % args
        if '"GET /api/' in msg:
            return
        sys.stderr.write("[webui-http] " + msg + "\n")

    def _send(self, code, body, ctype="application/json"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache" if ctype != "application/json" else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False, allow_nan=False), "application/json")

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def _body_json(self):
        if self.headers.get("Transfer-Encoding"):
            raise ValueError("不支持分块请求，请重新加载页面")
        raw_length = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_length)
        except ValueError:
            raise ValueError("请求长度非法，请重新操作")
        if not 0 <= length <= 8 * 1024 * 1024:
            raise ValueError("请求不能超过 8 MB，请精简路线")
        if not length:
            return {}
        if self.headers.get_content_type() != "application/json":
            raise ValueError("请求必须是 JSON，请重新加载页面")
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ValueError("请求内容不完整，请重新提交")
        try:
            body = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("JSON 格式无效，请检查路线内容后重试")
        if not isinstance(body, dict):
            raise ValueError("请求内容必须是 JSON 对象，请重新提交")
        return body

    _STATIC_TYPES = {".css": "text/css", ".js": "text/javascript",
                     ".svg": "image/svg+xml"}

    def _serve_static(self, name):
        full = os.path.normpath(os.path.join(STATIC_DIR, name))
        if not os.path.realpath(full).startswith(os.path.realpath(STATIC_DIR) + os.sep):
            self._json({"error": "not found"}, 404)
            return
        ext = os.path.splitext(full)[1].lower()
        if ext not in self._STATIC_TYPES or not os.path.isfile(full):
            self._json({"error": "not found"}, 404)
            return
        with open(full, "rb") as f:
            self._send(200, f.read(), self._STATIC_TYPES[ext])

    @guarded
    def do_GET(self):
        p = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(p.query)
        if p.path in ("/", "/index.html"):
            self._send(200, PAGE, "text/html")
        elif p.path.startswith("/static/"):
            self._serve_static(p.path[len("/static/"):])
        elif p.path == "/api/status":
            try:
                self._json(status_payload())
            except Exception as e:
                self._json({"error": str(e)}, 500)
        elif p.path == "/api/config":
            try:
                self._json({"config": load_config()})
            except Exception as e:
                self._json({"error": str(e)}, 500)
        elif p.path == "/api/routes":
            try:
                files = sorted(f for f in os.listdir(ROOT) if f.endswith(".json") and not (ROOT / f).is_symlink())
                active = load_config()["routeConfig"]
                items = []
                for f in files:
                    chk = check_route_file(f)
                    items.append({"file": f, "active": f == active,
                                  "status": chk["status"], "detail": chk["detail"]})
                self._json({"routes": items, "active": active})
            except Exception as e:
                self._json({"error": str(e)}, 500)
        elif p.path == "/api/run/state":
            self._json(RUN.state())
        elif p.path == "/api/server/info":
            self._json({"service": SERVICE_TAG, "run": RUN.state(),
                        "pid": os.getpid(), "port_hint": "张雪峰 WebUI"})
        elif p.path == "/api/port/check":
            try:
                from util import ports as _ports
                port = int(q.get("port", ["0"])[0] or 0)
                if not 1 <= port <= 65535:
                    self._json({"error": "缺少 ?port="}, 400)
                else:
                    self._json(_ports.check_port(port))
            except Exception as e:
                self._json({"error": str(e)}, 500)
        elif p.path == "/api/log":
            try:
                cursor = int(q.get("cursor", ["0"])[0])
            except ValueError:
                cursor = 0
            self._json(RUN.snapshot_log(cursor))
        elif p.path == "/api/preview":
            try:
                from run import build_lap, loop_length
                from run import resolve_speed, speed_to_pace_str
                cfg = load_config()
                errors = validate_config(cfg)
                if errors:
                    raise ValueError("；".join(errors))
                loc = read_route_file(cfg["routeConfig"])
                v = resolve_speed(cfg["pace"])
                dt = float(cfg["dt"])
                geo_dt = max(dt, 0.5)
                lap = build_lap(
                    loc, v, dt=geo_dt, fit_curve=cfg["fit_curve"],
                    fit_samples=int(cfg["fit_samples"]),
                    wander_m=float(cfg["wander_m"]),
                    step_m=float(cfg["wander_step_m"]),
                    step_hz=float(cfg["wander_step_hz"]),
                    pace_var_s=float(cfg["pace_var_s"]), seed=42)
                lap_s = len(lap) * geo_dt
                lap_points = int(round(lap_s / dt)) if dt > 0 else len(lap)
                thin = max(1, len(lap) // 300)
                lap_show = lap[::thin]
                raw = loc if len(loc) <= 2000 else loc[::len(loc) // 2000 + 1]
                self._json({
                    "points": len(loc),
                    "loop_m": round(loop_length(loc), 1),
                    "spacing": spacing_stats(loc),
                    "raw": raw,
                    "lap": lap_show,
                    "lap_points": lap_points,
                    "lap_s": round(lap_s, 1),
                    "speed": round(v, 2),
                    "pace": speed_to_pace_str(v),
                    "coordinate_system": "GCJ-02",
                })
            except Exception as e:
                self._json({"error": str(e)}, 500)
        else:
            self._json({"error": "not found"}, 404)

    @guarded
    def do_POST(self):
        p = urllib.parse.urlparse(self.path)
        body = self._body_json()
        if p.path == "/api/run/start":
            ok, msg = RUN.start()
            self._json({"ok": ok, "msg": msg}, 200 if ok else 409)
        elif p.path == "/api/run/stop":
            ok, msg = RUN.stop()
            self._json({"ok": ok, "msg": msg}, 200 if ok else 409)
        elif p.path == "/api/pin/start":
            ok, msg = RUN.start_pin(body.get("lat"), body.get("lng"))
            self._json({"ok": ok, "msg": msg,
                        "state": RUN.state()}, 200 if ok else 409)
        elif p.path == "/api/pin/stop":
            ok, msg = RUN.stop()
            self._json({"ok": ok, "msg": msg,
                        "state": RUN.state()}, 200 if ok else 409)
        elif p.path == "/api/port/kill":
            try:
                from util import ports as _ports
                port = int(body.get("port") or 0)
                if not 1 <= port <= 65535:
                    self._json({"ok": False, "msg": "缺少 port"}, 400)
                    return
                st = _ports.check_port(port)
                if not st["open"]:
                    self._json({"ok": True, "msg": f"端口 {port} 已空闲", "result": {}})
                    return
                if not st["same"]:
                    self._json({"ok": False,
                                "msg": f"端口 {port} 被其他服务占用 ({st['detail']}), "
                                       "拒绝一键 kill, 请手动确认",
                                "check": st}, 409)
                    return
                want = body.get("pids") or st["pids"]
                try:
                    pids = [int(x) for x in want]
                except (TypeError, ValueError):
                    self._json({"ok": False, "msg": "pids 非法"}, 400)
                    return
                pids = [x for x in pids if x in st["pids"]]
                if not pids:
                    self._json({"ok": False, "msg": "没有可杀的同类进程"}, 404)
                    return
                res = _ports.kill_pids(pids)
                self._json({"ok": True, "msg": f"已处理端口 {port} 的同类进程: {res}",
                            "result": res, "check": st})
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 500)
        elif p.path == "/api/deps/install":
            try:
                ok, msg = install_deps()
                invalidate_status()
                self._json({"ok": ok, "msg": msg}, 200 if ok else 500)
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 500)
        elif p.path == "/api/routes/select":
            try:
                name = body.get("file", "")
                full = route_path(name)
                if not full.is_file():
                    self._json({"ok": False, "msg": "文件不存在"}, 400)
                    return
                read_route_file(name)
                save_config_inplace({"routeConfig": name})
                invalidate_status()
                self._json({"ok": True, "msg": f"已切换到 {name}；运行中的任务需停止后重新启动"})
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 500)
        elif p.path == "/api/routes/create":
            try:
                name = (body.get("file") or "").strip()
                content = body.get("content") or ""
                if not re.fullmatch(r"[\w\-]+\.json", name):
                    self._json({"ok": False,
                                "msg": "文件名只能字母/数字/下划线/横杠, 以 .json 结尾"}, 400)
                    return
                from util import route as route_util
                loc = route_util.parse_route(content)
                if len(loc) < 3:
                    self._json({"ok": False, "msg": f"只有 {len(loc)} 个点, 至少 3 个"}, 400)
                    return
                write_route_file(name, loc, exclusive=True)
                save_config_inplace({"routeConfig": name})
                invalidate_status()
                self._json({"ok": True, "msg": f"已保存 {name} ({len(loc)}点) 并设为当前路线"})
            except Exception as e:
                self._json({"ok": False, "msg": f"解析失败: {e}"}, 400)
        elif p.path == "/api/routes/optimize":
            try:
                name = (body.get("file") or load_config()["routeConfig"]).strip()
                spacing = float(body.get("spacing_m", 5.0))
                if not route_path(name).is_file():
                    self._json({"ok": False, "msg": "文件不存在"}, 400)
                    return
                if not 1.0 <= spacing <= 50.0:
                    self._json({"ok": False, "msg": "间距建议 1~50 米"}, 400)
                    return
                res = optimize_route_file(name, spacing_m=spacing)
                invalidate_status()
                b, a = res["before"], res["after"]
                self._json({"ok": True,
                            "msg": f"{name}: {b['n']}点→{a['n']}点, "
                                   f"点距 {b['mean']}±{b['std']}m → {a['mean']}±{a['std']}m, "
                                   f"原文件备份为 {res['backup']}",
                            "result": res})
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 500)
        else:
            self._json({"error": "not found"}, 404)

    @guarded
    def do_PUT(self):
        p = urllib.parse.urlparse(self.path)
        if p.path != "/api/config":
            self._json({"error": "not found"}, 404)
            return
        body = self._body_json()
        try:
            with CONFIG_LOCK:
                cfg = load_config()
                for k in KNOWN_KEYS:
                    if k in body:
                        cfg[k] = body[k]
                if cfg.get("pace") in ("", "null"):
                    cfg["pace"] = None
                errs = validate_config(cfg)
                if errs:
                    self._json({"ok": False, "msg": "; ".join(errs)}, 400)
                    return
                save_config_inplace({k: cfg[k] for k in KNOWN_KEYS})
                saved = load_config()
                invalidate_status()
            self._json({"ok": True, "msg": "已保存", "config": saved})
        except Exception as e:
            self._json({"ok": False, "msg": str(e)}, 500)


def load_page():
    try:
        with open(TEMPLATE_PATH, encoding="utf-8") as f:
            return f.read()
    except Exception as e:
        return ("<h1>模板缺失</h1><p>templates/index.html 读取失败: %s</p>"
                % e)


PAGE = load_page()


class QuietThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True


def main():
    ap = argparse.ArgumentParser(description="张雪峰 WebUI")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8123)))
    args = ap.parse_args()
    if not 1 <= args.port <= 65535:
        ap.error("端口必须在 1～65535 之间，请使用 --port 指定")
    try:
        srv = QuietThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError as e:
        import errno
        if e.errno in (errno.EADDRINUSE, 48, 98):
            try:
                from util import ports as _ports
                st = _ports.check_port(args.port)
            except Exception:
                st = None
            print(f"失败: 端口 {args.port} 已被占用.", flush=True)
            if st and st.get("open"):
                for pid in st.get("pids", []):
                    cmd = (st.get("cmds") or {}).get(str(pid), "")
                    print(f"  占用进程 pid {pid} {cmd}", flush=True)
                print(f"  判断: {st.get('detail')}", flush=True)
                if st.get("same"):
                    print(f"解决办法: 同类服务 (上次 WebUI 没退). 一键清理后重起:", flush=True)
                    print(f"  ./start-ui.sh --port {args.port} --kill", flush=True)
                    print(f"  或换端口: ./start-ui.sh --port {args.port + 1}", flush=True)
                else:
                    print("解决办法: 被其他服务占用. 换端口重起:", flush=True)
                    print(f"  ./start-ui.sh --port {args.port + 1}", flush=True)
                    print(f"  查谁占着: lsof -i :{args.port}", flush=True)
            else:
                print(f"解决办法: 换端口 (./start-ui.sh --port {args.port + 1}) "
                      f"或查占用 (lsof -i :{args.port})", flush=True)
            sys.exit(1)
        raise

    def _on_term(signum, frame):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        print(f"收到信号 {signum}, 停止子进程并退出...", flush=True)
        RUN.shutdown()
        try:
            srv.server_close()
        except Exception:
            pass
        sys.exit(128 + signum)

    signal.signal(signal.SIGTERM, _on_term)
    if signal.getsignal(signal.SIGINT) == signal.default_int_handler:
        signal.signal(signal.SIGINT, _on_term)
    print(f"WebUI: http://127.0.0.1:{args.port}")
    print("说明: iOS 17+ 需管理员权限建立隧道；iOS 14～16 无需提权。")
    print("停止 WebUI 请 Ctrl+C (会先给 main.py 发 SIGINT 清理定位, 等子进程退出).")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        print("WebUI 退出, 清理子进程...")
        RUN.shutdown()
        try:
            srv.server_close()
        except Exception:
            pass
        print("清理完成.", flush=True)


if __name__ == "__main__":
    main()
