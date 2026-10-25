import os
import sys
import subprocess
import threading
import time
from .paths import ROOT
from .settings import load_config, validate_config
from .routes import read_route_file, spacing_stats

def check_root():
    try:
        ok = (os.geteuid() == 0)
    except AttributeError:
        import ctypes
        try:
            ok = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            ok = False
    return {"id": "root", "name": "管理员权限",
            "status": "pass" if ok else "fail",
            "detail": "已具备管理员权限" if ok else "当前为普通权限；iOS 17+ 建隧道需要提权",
            "hint": "" if ok else "连接 iOS 17+ 时请用启动脚本提权运行；iOS 14～16 无需管理员权限"}


def check_python():
    ok = sys.version_info >= (3, 10)
    return {"id": "python", "name": "Python 版本",
            "status": "pass" if ok else "fail",
            "detail": sys.version.split()[0],
            "hint": "" if ok else "建议 Python 3.10+"}


def check_deps():
    import importlib
    mods = ["pymobiledevice3", "yaml", "geopy", "coloredlogs", "qh3"]
    bad, vers = [], []
    for m in mods:
        try:
            mod = importlib.import_module(m)
            try:
                from importlib.metadata import version as _v
                dist = {"yaml": "PyYAML"}.get(m, m)
                v = _v(dist)
            except Exception:
                v = getattr(mod, "__version__", "?")
            if m == "qh3":
                if str(v).split(".")[0] != "1":
                    bad.append(f"qh3 必须是 1.x (现 {v}), 与 pymobiledevice3 2.46.1 冲突")
                    continue
            vers.append(f"{m} {v}")
        except Exception as e:
            bad.append(f"{m} 导入失败: {e}")
    from importlib.metadata import version, PackageNotFoundError
    for dist, expected in (("pymobiledevice3", "2.46.1"), ("qh3", "1.9.4"), ("ipsw-parser", "1.3.9")):
        try:
            actual = version(dist)
            if actual != expected:
                bad.append(f"{dist} 需要 {expected}，当前 {actual}")
        except PackageNotFoundError:
            bad.append(f"缺少 {dist}，请安装项目依赖")
    if bad:
        return {"id": "deps", "name": "依赖", "status": "fail",
                "detail": "; ".join(bad),
                "hint": "点本行「一键安装依赖」; 或 .venv 下 pip install -r requirements.txt; "
                        "Mac 报 openssl/ssl.h 缺失先装 openssl@3 (见 README 第 2 节); "
                        "qh3 不要升到 2.x"}
    return {"id": "deps", "name": "依赖", "status": "pass",
            "detail": ", ".join(vers), "hint": ""}


DEPS_LOCK = threading.Lock()


def _openssl_env():
    env = dict(os.environ)
    for base in ("/opt/homebrew/opt/openssl@3", "/usr/local/opt/openssl@3"):
        if os.path.isdir(os.path.join(base, "include")):
            env.setdefault("LDFLAGS", "-L%s/lib" % base)
            env.setdefault("CPPFLAGS", "-I%s/include" % base)
            env.setdefault("PKG_CONFIG_PATH", "%s/lib/pkgconfig" % base)
            break
    return env


def _fix_venv_owner():
    # sudo 起的 WebUI 装依赖会留下 root 文件, 还给 sudo 用户
    if os.name == "nt":
        return
    try:
        if os.geteuid() != 0:
            return
        uid = int(os.environ.get("SUDO_UID", ""))
    except (AttributeError, ValueError):
        return
    try:
        gid = int(os.environ.get("SUDO_GID", ""))
    except ValueError:
        gid = -1
    try:
        subprocess.run(["chown", "-R", "%d:%d" % (uid, gid),
                        os.path.join(ROOT, ".venv")],
                       timeout=120, capture_output=True)
    except Exception:
        pass


def install_deps(timeout=420):
    if not DEPS_LOCK.acquire(blocking=False):
        return False, "依赖正在安装中, 稍等半分钟再点刷新看结果"
    try:
        req = os.path.join(ROOT, "requirements.txt")
        p = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-r", req],
            capture_output=True, text=True, timeout=timeout,
            env=_openssl_env(), cwd=ROOT)
        blob = (p.stdout or "") + "\n" + (p.stderr or "")
        tail = "; ".join(blob.strip().splitlines()[-3:])
        if p.returncode != 0:
            hint = ""
            if "openssl/ssl.h" in blob:
                hint = " ➜ Mac 缺 OpenSSL 头文件: brew install openssl@3 后重试 (见 README 第 2 节)"
            elif "qh3" in tail:
                hint = " ➜ qh3 固定 1.9.4, 别升 2.x"
            return False, "依赖安装失败: %s%s" % (tail[:500], hint)
        _fix_venv_owner()
        return True, "依赖安装成功, 点刷新重新检查"
    except subprocess.TimeoutExpired:
        return False, "pip 安装超时, 网络慢时重试, 或手动 .venv 下 pip install"
    finally:
        try:
            DEPS_LOCK.release()
        except RuntimeError:
            pass


def check_devices():
    try:
        from pymobiledevice3.usbmux import list_devices
        devs = list_devices()
    except Exception as e:
        return {"id": "device", "name": "设备连接", "status": "fail",
                "detail": f"usbmux 查询失败: {e}",
                "hint": "Windows 先装 iTunes 并打开过一次; 重插数据线"}
    n = len(devs)
    if n == 0:
        return {"id": "device", "name": "设备连接", "status": "fail",
                "detail": "没发现设备",
                "hint": "数据线直连、解锁、点信任; 同一时间只连一台"}
    if n > 1:
        return {"id": "device", "name": "设备连接", "status": "warn",
                "detail": f"发现 {n} 台: " + ", ".join(
                    f"{d.serial} {str(d.connection_type).upper()}" for d in devs),
                "hint": "同一时间只能连一台, 多台会出问题, 先拔掉多余的"}
    d = devs[0]
    return {"id": "device", "name": "设备连接", "status": "pass",
            "detail": f"{d.serial} {str(d.connection_type).upper()}", "hint": ""}


def device_info_from_values(vals):
    vals = vals or {}
    name = (vals.get("DeviceName") or vals.get("Device Name")
            or "iPhone")
    product_type = vals.get("ProductType") or "?"
    model_number = vals.get("ModelNumber") or vals.get("Model Number") or ""
    product_name = vals.get("ProductName") or ""
    ios = vals.get("ProductVersion") or "?"
    build = vals.get("BuildVersion") or ""
    serial = vals.get("SerialNumber") or ""
    try:
        from util import iphone_models as _ipm
        marketing = _ipm.marketing_name(product_type)
        display = _ipm.display_label(product_type, model_number)
    except Exception:
        marketing, display = str(product_type), str(product_type)
    region = vals.get("RegionInfo") or vals.get("ModelNumber") or ""
    return {"name": str(name), "product_type": str(product_type),
            "marketing_name": str(marketing), "display_model": str(display),
            "product_name": str(product_name), "model_number": str(model_number),
            "ios": str(ios), "build": str(build), "serial": str(serial)}


def query_device():
    info = {"connected": False, "name": "未连接", "product_type": "—",
            "marketing_name": "—", "display_model": "—",
            "product_name": "", "model_number": "", "ios": "—", "build": "",
            "serial": "", "connection": "", "locked": None, "devmode": None}
    try:
        from pymobiledevice3.usbmux import list_devices
        devs = list_devices()
        if len(devs) == 1:
            d = devs[0]
            info["serial"] = getattr(d, "serial", "") or ""
            info["connection"] = str(getattr(d, "connection_type", "") or "").upper()
        elif len(devs) > 1:
            info["connection"] = f"{len(devs)} 台设备"
    except Exception:
        pass
    try:
        from pymobiledevice3.lockdown import create_using_usbmux
        ld = create_using_usbmux(autopair=False)
        vals = getattr(ld, "all_values", {}) or {}
        info.update(device_info_from_values(vals))
        info["connected"] = True
        try:
            info["locked"] = bool(vals.get("PasswordProtected"))
        except Exception:
            pass
        try:
            major = int(str(vals.get("ProductVersion") or "").split(".")[0])
        except ValueError:
            major = 0
        if major >= 16:
            try:
                ok, dev_or_err = _call_with_timeout(lambda: bool(ld.developer_mode_status),
                                                    timeout=8)
                info["devmode"] = bool(dev_or_err) if ok else None
            except Exception:
                info["devmode"] = None
        try:
            ld.close()
        except Exception:
            pass
    except Exception:
        pass
    return info


_PROBE_SLOTS = threading.BoundedSemaphore(4)


def _call_with_timeout(fn, timeout=8):
    import concurrent.futures
    import queue
    if not _PROBE_SLOTS.acquire(blocking=False):
        return False, concurrent.futures.TimeoutError("设备检查仍在等待响应，请重插数据线后重试")
    result = queue.Queue(maxsize=1)
    expired = threading.Event()

    def work():
        try:
            value = fn()
            if expired.is_set() and hasattr(value, "close"):
                value.close()
            else:
                result.put((True, value))
        except Exception as exc:
            result.put((False, exc))
        finally:
            _PROBE_SLOTS.release()

    threading.Thread(target=work, daemon=True).start()
    try:
        return result.get(timeout=timeout)
    except queue.Empty:
        expired.set()
        return False, concurrent.futures.TimeoutError("设备响应超时，请解锁并重新连接数据线")


def check_lockdown():
    try:
        from pymobiledevice3.lockdown import create_using_usbmux
    except Exception as e:
        return {"id": "lockdown", "name": "设备握手", "status": "fail",
                "detail": f"pymobiledevice3 异常: {e}", "hint": ""}
    ok, ld_or_err = _call_with_timeout(lambda: create_using_usbmux(autopair=False),
                                       timeout=8)
    if not ok:
        e = ld_or_err
        import concurrent.futures as _cf
        if isinstance(e, _cf.TimeoutError):
            return {"id": "lockdown", "name": "设备握手", "status": "fail",
                    "detail": "握手超时 (8s 没响应)",
                    "hint": "手机保持解锁亮屏、重插数据线; 只连一台; 没点过信任就先点信任"}
        if "NoDevice" in type(e).__name__ or "No device" in str(e):
            return {"id": "lockdown", "name": "设备握手", "status": "fail",
                    "detail": "无设备", "hint": "先连设备并信任"}
        if "Pairing" in type(e).__name__ or "pair" in str(e).lower():
            return {"id": "lockdown", "name": "设备握手", "status": "fail",
                    "detail": f"未配对/未信任 ({type(e).__name__})",
                    "hint": "手机解锁亮屏, 弹出\"信任此电脑?\"时点信任并输密码; "
                            "没弹框就重插线. 配对好再点启动"}
        return {"id": "lockdown", "name": "设备握手", "status": "fail",
                "detail": f"{type(e).__name__}: {e}",
                "hint": "设备端点信任 / 解锁后重试"}
    ld = ld_or_err
    try:
        vals = getattr(ld, "all_values", {}) or {}
    except Exception:
        vals = {}
    out = {}
    ver = (vals.get("ProductVersion") or "?")
    try:
        major = int(str(ver).split(".")[0])
    except ValueError:
        major = 0
    try:
        paired = bool(getattr(ld, "paired", True))
    except Exception:
        paired = True
    if not paired:
        out["pair"] = {
            "id": "pair", "name": "配对信任", "status": "fail",
            "detail": "未配对/未信任",
            "hint": "手机上点\"信任此电脑\"并输密码, 然后再启动. "
                    "没弹框就重插线等几秒."}
    out["ios"] = {
        "id": "ios", "name": "iOS 版本", "status": "pass" if major >= 14 else "fail",
        "detail": f"iOS {ver}",
        "hint": "" if major >= 14 else "仅支持 iOS 14 及以上"}
    locked = bool(vals.get("PasswordProtected"))
    out["unlock"] = {
        "id": "unlock", "name": "设备解锁", "status": "fail" if locked else "pass",
        "detail": "已锁, 需解锁" if locked else "已解锁",
        "hint": "解锁设备 (输密码进主屏) 后重试" if locked else ""}
    if major >= 16:
        ok2, dev_or_err = _call_with_timeout(lambda: bool(ld.developer_mode_status),
                                             timeout=8)
        if not ok2:
            import concurrent.futures as _cf2
            e = dev_or_err
            if isinstance(e, _cf2.TimeoutError):
                dev, dev_detail = False, "查询超时"
                dev_hint = "手机解锁亮屏后点刷新重试"
            else:
                dev, dev_detail = False, f"查询失败: {e}"
                dev_hint = "解锁后重试, 或用 idevicedevmodectl enable"
        else:
            dev = bool(dev_or_err)
            dev_detail = "已开启" if dev else "未开启"
            dev_hint = "" if dev else "手机 设置-隐私与安全性-开发者模式 打开, 重启手机, 或用 idevicedevmodectl enable"
    else:
        dev, dev_detail = True, "无需 (iOS <16)"
        dev_hint = ""
    out["devmode"] = {
        "id": "devmode", "name": "开发者模式", "status": "pass" if dev else "fail",
        "detail": dev_detail, "hint": dev_hint}
    try:
        ld.close()
    except Exception:
        pass
    return out


def check_route_file(path=None):
    cfg_path = path or load_config()["routeConfig"]
    full = os.path.join(ROOT, str(cfg_path))
    if not os.path.isfile(full):
        return {"id": "route", "name": "路线文件", "status": "fail",
                "detail": f"不存在: {cfg_path}", "hint": "新建 .json 并粘贴高德 GCJ-02 坐标点"}
    try:
        loc = read_route_file(cfg_path)
        st = spacing_stats(loc)
        if len(loc) < 3:
            raise ValueError(f"只有 {len(loc)} 个点, 至少 3 个")
        hint = ""
        if st["std"] > st["mean"] * 0.5:
            hint = f"点不均匀 (均值{st['mean']}m/标准差{st['std']}m), 可点一键均匀化"
        elif st["max"] > 100:
            hint = "混进了很远的点, 跑起来会像飞, 删掉它"
        return {"id": "route", "name": "路线文件", "status": "pass",
                "detail": f"{cfg_path}: {st['n']}点, 环长约{st['total']:.0f}m, "
                          f"点距{st['mean']}±{st['std']}m", "hint": hint}
    except Exception as e:
        return {"id": "route", "name": "路线文件", "status": "fail",
                "detail": f"{cfg_path} 解析失败: {e}",
                "hint": "格式: {\"lng\":\"120.x\",\"lat\":\"30.x\"} 逗号分隔, GCJ-02 坐标"}


def _build_status():
    checks = []
    for fn in (check_root, check_python, check_deps, check_devices):
        try:
            checks.append(fn())
        except Exception as e:
            checks.append({"id": "?", "name": "检查", "status": "fail",
                           "detail": f"{type(e).__name__}: {e}", "hint": "点↻刷新重试"})
    try:
        ld = check_lockdown()
    except Exception as e:
        ld = {"lockdown": {"id": "lockdown", "name": "设备握手", "status": "fail",
                           "detail": f"{type(e).__name__}: {e}",
                           "hint": "解锁/信任后重试"}}
    if isinstance(ld, dict) and "ios" in ld:
        for k in ("pair", "ios", "unlock", "devmode"):
            if k in ld:
                checks.append(ld[k])
    else:
        checks.append(ld if isinstance(ld, dict) else
                      {"id": "lockdown", "name": "设备握手", "status": "fail",
                       "detail": str(ld), "hint": ""})
    ios_check = next((item for item in checks if item.get("id") == "ios"), {})
    import re
    match = re.search(r"iOS (\d+)", ios_check.get("detail", ""))
    if match and 14 <= int(match.group(1)) < 17:
        checks = [{**item, "status": "pass", "detail": "iOS 14～16 无需管理员权限", "hint": ""}
                  if item["id"] == "root" else item for item in checks]
    try:
        cfg = load_config()
        errs = validate_config(cfg)
        checks.append({"id": "config", "name": "配置", "status": "pass" if not errs else "fail",
                       "detail": "合法" if not errs else "; ".join(errs),
                       "hint": "" if not errs else "在下面表单里改"})
    except Exception as e:
        checks.append({"id": "config", "name": "配置", "status": "fail",
                       "detail": f"config.yaml 读取失败: {e}", "hint": ""})
    try:
        checks.append(check_route_file())
    except Exception as e:
        checks.append({"id": "route", "name": "路线文件", "status": "fail",
                       "detail": f"{type(e).__name__}: {e}", "hint": ""})
    try:
        ok, dev_or_err = _call_with_timeout(query_device, timeout=10)
        device = dev_or_err if ok else {"connected": False, "name": "查询超时",
                                        "product_type": "—", "ios": "—"}
    except Exception:
        device = {"connected": False, "name": "未知"}
    return {"checks": checks, "device": device, "ts": time.time()}



_STATUS_LOCK = threading.Lock()
_STATUS_CACHE = None
_STATUS_TIME = 0.0


def status_payload(run_state=None):
    global _STATUS_CACHE, _STATUS_TIME
    fallback = {"checks": [{"id": "lockdown", "name": "设备检查", "status": "fail",
                            "detail": "设备检查尚未完成", "hint": "请稍候刷新，若持续等待请解锁并重插设备"}],
                "device": {"connected": False, "name": "检查中"}, "ts": time.time()}
    if (_STATUS_CACHE is None or time.monotonic() - _STATUS_TIME > 8) and _STATUS_LOCK.acquire(blocking=False):
        try:
            ok, result = _call_with_timeout(_build_status, timeout=20)
            _STATUS_CACHE = result if ok else {**fallback, "checks": [{
                "id": "lockdown", "name": "设备检查", "status": "fail",
                "detail": "设备检查超时或失败", "hint": "请解锁手机并重新插拔数据线后刷新"}]}
            _STATUS_TIME = time.monotonic()
        finally:
            _STATUS_LOCK.release()
    payload = dict(_STATUS_CACHE or fallback)
    return {**payload, "run": run_state or {"running": False, "pid": None}}


def invalidate_status():
    global _STATUS_TIME
    _STATUS_TIME = 0.0
