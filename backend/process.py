import math
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections import deque

from .paths import ROOT
from .health import status_payload


class RunManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._action = threading.Lock()
        self.proc = None
        self.logs = deque(maxlen=3000)
        self.seq = 0
        self.started_at = None
        self.exit_code = None
        self.mode = None
        self.pin = None
        self.starting = False
        self.stopping = False
        self._closing = False

    def state(self):
        with self._lock:
            running = self.proc is not None and self.proc.poll() is None
            return {"running": running, "pid": self.proc.pid if self.proc else None,
                    "started_at": self.started_at, "exit_code": None if running else self.exit_code,
                    "log_seq": self.seq, "mode": self.mode if running else None,
                    "pin": dict(self.pin) if running and self.mode == "pin" else None,
                    "starting": self.starting, "stopping": self.stopping}

    def _emit(self, line):
        with self._lock:
            self.seq += 1
            self.logs.append({"seq": self.seq, "line": line})
        tail = line.split("\r")[-1].strip()
        if tail and not re.match(r"^第\d+圈 \d+/", tail):
            print(tail, flush=True)

    def _reader(self, proc):
        try:
            for line in proc.stdout:
                with self._lock:
                    if self.proc is not proc:
                        break
                    self._emit(line.rstrip("\n"))
            code = proc.wait()
            with self._lock:
                if self.proc is proc:
                    self.exit_code = code
                    self._emit(f"[控制台] 任务已退出（退出码 {code}）")
        except Exception as exc:
            self._emit(f"[控制台] 日志读取结束：{exc}，请刷新任务状态")
        finally:
            proc.stdout.close()

    def _gate(self, mode):
        checks = status_payload()["checks"]
        gates = {"root", "python", "deps", "device", "lockdown", "pair", "unlock", "ios", "devmode"}
        if mode == "run":
            gates.update(("route", "config"))
        blocked = [c for c in checks if c["id"] in gates and c["status"] != "pass"]
        if blocked:
            return False, "启动前请处理：" + "；".join(
                f"{c['name']}：{c['detail']}" + (f"。{c['hint']}" if c.get("hint") else "") for c in blocked)
        return True, ""

    def _start(self, mode, pin=None):
        if not self._action.acquire(blocking=False):
            return False, "任务正在启动或停止，请稍候再试"
        try:
            with self._lock:
                if self._closing:
                    return False, "服务正在退出，请重新启动控制台"
                if self.proc is not None and self.proc.poll() is None:
                    return False, "已有任务运行，请先停止当前任务"
                self.starting = True
            ok, msg = self._gate(mode)
            if not ok:
                return False, msg
            argv = [sys.executable, "-u", str(ROOT / "main.py")]
            if pin:
                from util.coordinates import gcj02_to_wgs84
                wgs = gcj02_to_wgs84(pin)
                argv += ["--pin", f"{wgs['lat']},{wgs['lng']}"]
            options = {"cwd": ROOT, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT,
                       "text": True, "encoding": "utf-8", "errors": "replace", "bufsize": 1}
            if os.name == "nt":
                options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                options["start_new_session"] = True
            with self._lock:
                if self._closing:
                    return False, "服务正在退出，请重新启动控制台"
                proc = subprocess.Popen(argv, **options)
                self.proc = proc
                self.logs.clear()
                self.started_at = time.time()
                self.exit_code = None
                self.mode = mode
                self.pin = dict(pin) if pin else None
            threading.Thread(target=self._reader, args=(proc,), daemon=True).start()
            self._emit(f"[控制台] 已启动{'跑步' if mode == 'run' else '定点'}任务（PID {proc.pid}）")
            return True, "任务已启动，停止时将尝试清除虚拟定位"
        except Exception as exc:
            return False, f"启动失败：{exc}。请检查依赖与设备连接后重试"
        finally:
            with self._lock:
                self.starting = False
            self._action.release()

    def start(self):
        return self._start("run")

    @staticmethod
    def check_pin(lat, lng):
        try:
            lat, lng = float(lat), float(lng)
            if not math.isfinite(lat) or not math.isfinite(lng) or not (-90 <= lat <= 90 and -180 <= lng <= 180):
                raise ValueError()
            return True, "", (round(lat, 7), round(lng, 7))
        except (ValueError, TypeError):
            return False, "坐标无效，请填写纬度 -90～90、经度 -180～180 的高德坐标", (None, None)

    def start_pin(self, lat, lng):
        ok, msg, point = self.check_pin(lat, lng)
        return self._start("pin", dict(zip(("lat", "lng"), point))) if ok else (False, msg)

    @staticmethod
    def _force_signal(proc, sig):
        if os.name != "nt" and isinstance(proc.pid, int):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                pass
        elif os.name == "nt" and isinstance(proc.pid, int):
            result = subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                    capture_output=True, timeout=5,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode and proc.poll() is None:
                proc.kill()
        elif sig == signal.SIGTERM:
            proc.terminate()
        else:
            proc.kill()

    def _stop_process(self, proc):
        graceful = False
        try:
            if os.name == "nt":
                proc.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                proc.send_signal(signal.SIGINT)
            proc.wait(timeout=25)
            graceful = proc.returncode == 0
        except ProcessLookupError:
            graceful = proc.poll() == 0
        except (OSError, subprocess.TimeoutExpired, ValueError):
            if proc.poll() is None:
                self._emit("[控制台] 优雅停止未完成，升级为 terminate；定位可能需要重启手机恢复")
                self._force_signal(proc, signal.SIGTERM)
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self._force_signal(proc, getattr(signal, "SIGKILL", 9))
                    proc.wait(timeout=5)
                if os.name != "nt":
                    self._force_signal(proc, getattr(signal, "SIGKILL", 9))
        with self._lock:
            if self.proc is proc:
                self.exit_code = proc.poll()
        return graceful

    def stop(self):
        if not self._action.acquire(blocking=False):
            return False, "任务正在启动或停止，请稍候再试"
        try:
            with self._lock:
                proc = self.proc
                if proc is None or proc.poll() is not None:
                    return False, "当前没有运行中的任务"
                self.stopping = True
            graceful = self._stop_process(proc)
            msg = "任务已正常退出，已请求清除定位" if graceful else "任务已停止，定位可能未清除；若未恢复请重启手机"
            self._emit("[控制台] " + msg)
            return True, msg
        except Exception as exc:
            return False, f"停止失败：{exc}。请重试停止，定位未恢复时重启手机"
        finally:
            with self._lock:
                self.stopping = False
            self._action.release()

    def snapshot_log(self, cursor):
        with self._lock:
            return {"cursor": self.seq, "lines": [item for item in self.logs if item["seq"] > cursor]}

    def shutdown(self):
        with self._lock:
            self._closing = True
        with self._action:
            with self._lock:
                proc = self.proc
            if proc is not None and proc.poll() is None:
                self._stop_process(proc)
