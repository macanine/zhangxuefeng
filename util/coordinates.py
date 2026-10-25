"""路线使用 GCJ-02；设备接口使用 WGS-84，境外坐标保持不变。"""
import math

_PI = math.pi
_A = 6378245.0
_EE = 0.00669342162296594323


def _position(position):
    try:
        if isinstance(position["lat"], bool) or isinstance(position["lng"], bool):
            raise ValueError
        lat, lng = float(position["lat"]), float(position["lng"])
        if not (math.isfinite(lat) and math.isfinite(lng) and
                -90 <= lat <= 90 and -180 <= lng <= 180):
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("坐标无效；请提供有限的 lat 纬度(-90~90)和 lng 经度(-180~180)。") from exc
    return lat, lng


def _offset(lat, lng):
    x, y = lng - 105, lat - 35
    dlat = -100 + 2*x + 3*y + .2*y*y + .1*x*y + .2*math.sqrt(abs(x))
    dlat += (20*math.sin(6*x*_PI) + 20*math.sin(2*x*_PI))*2/3
    dlat += (20*math.sin(y*_PI) + 40*math.sin(y/3*_PI))*2/3
    dlat += (160*math.sin(y/12*_PI) + 320*math.sin(y*_PI/30))*2/3
    dlng = 300 + x + 2*y + .1*x*x + .1*x*y + .1*math.sqrt(abs(x))
    dlng += (20*math.sin(6*x*_PI) + 20*math.sin(2*x*_PI))*2/3
    dlng += (20*math.sin(x*_PI) + 40*math.sin(x/3*_PI))*2/3
    dlng += (150*math.sin(x/12*_PI) + 300*math.sin(x/30*_PI))*2/3
    rad = math.radians(lat)
    magic = 1 - _EE * math.sin(rad)**2
    dlat = dlat*180 / (_A*(1-_EE)/(magic*math.sqrt(magic))*_PI)
    dlng = dlng*180 / (_A/math.sqrt(magic)*math.cos(rad)*_PI)
    return dlat, dlng


def _outside_china(lat, lng):
    return not (72.004 <= lng <= 137.8347 and .8293 <= lat <= 55.8271)


def wgs84_to_gcj02(position):
    lat, lng = _position(position)
    if _outside_china(lat, lng):
        return {"lat": lat, "lng": lng}
    dlat, dlng = _offset(lat, lng)
    return {"lat": lat + dlat, "lng": lng + dlng}


def gcj02_to_wgs84(position):
    lat, lng = _position(position)
    if _outside_china(lat, lng):
        return {"lat": lat, "lng": lng}
    # 迭代反解，避免一次相减留下数米误差。
    wlat, wlng = lat, lng
    for _ in range(10):
        converted = wgs84_to_gcj02({"lat": wlat, "lng": wlng})
        dy, dx = converted["lat"] - lat, converted["lng"] - lng
        wlat, wlng = wlat - dy, wlng - dx
        if max(abs(dy), abs(dx)) < 1e-9:
            break
    return {"lat": wlat, "lng": wlng}
