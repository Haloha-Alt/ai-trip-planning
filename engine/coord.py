# @author: 助手
"""坐标系转换：WGS-84 ⇄ GCJ-02（国测局"火星坐标"）。

为什么需要这个模块
------------------
项目里同时存在两种坐标，混用就会"地图定位不准"：

    数据层  data/cities/*/pois*.csv   高德 POI 导出 → **GCJ-02**
    高德底图 AMap JS SDK              只认 **GCJ-02**
    浏览器  navigator.geolocation     只给 **WGS-84**
    第三方 OSM / GPS 轨迹               **WGS-84**

把浏览器定位（WGS-84）直接和高德点位（GCJ-02）算距离，在大连会稳定偏
300～600 米 —— 近商圈边界时就会选错商圈。所以两边都必须在**同一坐标系**里比对。

算法来源：国测局公开的 GCJ-02 偏移算法（俗称 eviltransform / coordtransform
的实现，各家一致）。纯标准库，离线可跑，不引入任何第三方依赖。
"""

from __future__ import annotations

import math

__all__ = ["wgs84_to_gcj02", "gcj02_to_wgs84", "out_of_china"]

_A = 6378245.0                    # 克拉索夫斯基椭球长半轴
_EE = 0.00669342162296594323      # 偏心率平方


def out_of_china(lat: float, lon: float) -> bool:
    """粗略判断是否在中国境外 —— 境外不做偏移（GCJ-02 只在国内生效）。"""
    return not (73.66 < lon < 135.05 and 3.86 < lat < 53.55)


def _transform_lat(x: float, y: float) -> float:
    ret = (-100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y
           + 0.2 * math.sqrt(abs(x)))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * math.pi) + 320.0 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lon(x: float, y: float) -> float:
    ret = (300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y
           + 0.1 * math.sqrt(abs(x)))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    return ret


def _delta(lat: float, lon: float) -> tuple[float, float]:
    dlat = _transform_lat(lon - 105.0, lat - 35.0)
    dlon = _transform_lon(lon - 105.0, lat - 35.0)
    rad_lat = lat / 180.0 * math.pi
    magic = math.sin(rad_lat)
    magic = 1 - _EE * magic * magic
    sqrt_magic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_A * (1 - _EE)) / (magic * sqrt_magic) * math.pi)
    dlon = (dlon * 180.0) / (_A / sqrt_magic * math.cos(rad_lat) * math.pi)
    return dlat, dlon


def wgs84_to_gcj02(lat: float, lon: float) -> tuple[float, float]:
    """WGS-84 → GCJ-02。境外原样返回。"""
    lat, lon = float(lat), float(lon)
    if out_of_china(lat, lon):
        return lat, lon
    dlat, dlon = _delta(lat, lon)
    return round(lat + dlat, 6), round(lon + dlon, 6)


def gcj02_to_wgs84(lat: float, lon: float) -> tuple[float, float]:
    """GCJ-02 → WGS-84（一次反解 + 一次迭代修正，残差 < 1 米）。"""
    lat, lon = float(lat), float(lon)
    if out_of_china(lat, lon):
        return lat, lon
    t_lat, t_lon = lat, lon
    for _ in range(2):                       # 不动点迭代，两次已足够收敛
        g_lat, g_lon = wgs84_to_gcj02(t_lat, t_lon)
        t_lat += lat - g_lat
        t_lon += lon - g_lon
    return round(t_lat, 6), round(t_lon, 6)
