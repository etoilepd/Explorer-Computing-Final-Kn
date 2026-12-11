"""위경도 GeoJSON의 경계·표본점과 구면 거리 계산. API 호출 없음."""
from __future__ import annotations

import math
import numpy as np
from scipy.spatial import cKDTree

EARTH_RADIUS = 6371008.8


def _ring_contains(x, y, ring):
    hit = False
    for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1]):
        if ((ay > y) != (by > y)) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            hit = not hit
    return hit


def inside_geometry(lon: float, lat: float, geometry: dict) -> bool:
    if geometry['type'] == 'Polygon':
        rings = geometry['coordinates']
        return bool(rings and _ring_contains(lon, lat, rings[0])
                    and not any(_ring_contains(lon, lat, hole) for hole in rings[1:]))
    if geometry['type'] == 'MultiPolygon':
        return any(inside_geometry(lon, lat, {'type':'Polygon', 'coordinates': part}) for part in geometry['coordinates'])
    return False


def coordinates(geometry):
    parts = geometry['coordinates'] if geometry['type'] == 'MultiPolygon' else [geometry['coordinates']]
    return [p for part in parts for ring in part for p in ring]


def bounds(geometry):
    points = np.asarray(coordinates(geometry), dtype=float)
    return (*points.min(axis=0), *points.max(axis=0))


def sample_points(geometry: dict, spacing_m: float = 250) -> list[tuple[float, float]]:
    if spacing_m <= 0:
        raise ValueError('표본점 간격은 양수여야 합니다.')
    # 구면상의 위도 간격과 중심 위도의 경도 간격을 사용. 거리는 아래에서 구면으로 계산.
    minx, miny, maxx, maxy = bounds(geometry)
    dy = math.degrees(spacing_m / EARTH_RADIUS)
    dx = dy / math.cos(math.radians((miny + maxy) / 2))
    points = [(float(x), float(y)) for y in np.arange(miny + dy/2, maxy, dy)
              for x in np.arange(minx + dx/2, maxx, dx) if inside_geometry(x, y, geometry)]
    if not points:
        # 아주 작은 폴리곤은 간격을 줄여 내부점을 확보. 비어 있는 경계는 오류로 처리.
        for divisor in (4, 16, 64):
            for y in np.linspace(miny, maxy, divisor + 2)[1:-1]:
                for x in np.linspace(minx, maxx, divisor + 2)[1:-1]:
                    if inside_geometry(x, y, geometry):
                        return [(float(x), float(y))]
        raise ValueError('경계 내부의 표본점을 만들 수 없습니다.')
    return points


def _unit_xyz(points):
    array = np.radians(np.asarray(points, dtype=float))
    lon, lat = array[:, 0], array[:, 1]
    return np.column_stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)))


def mean_nearest_distance(points, destinations) -> float:
    if not len(destinations) or not len(points):
        return float('nan')
    tree = cKDTree(_unit_xyz(destinations))
    chord, _ = tree.query(_unit_xyz(points), k=1)
    distances = 2 * EARTH_RADIUS * np.arcsin(np.clip(chord / 2, 0, 1))
    return float(np.mean(distances))


def assign_dong(lon: float, lat: float, features: list[dict]):
    matches = []
    for feature in features:
        minx, miny, maxx, maxy = feature.get('bbox') or bounds(feature['geometry'])
        if minx <= lon <= maxx and miny <= lat <= maxy and inside_geometry(lon, lat, feature['geometry']):
            matches.append(feature['properties']['dong_code'])
    return matches[0] if len(matches) == 1 else None


def geometry_area_km2(geometry: dict) -> float:
    # 면적은 구면 다각형 적분. 서울 규모에서 밀도/참고 수치에 사용할 수 있는 구면 근사.
    def ring_area(ring):
        rad = np.radians(np.asarray(ring, dtype=float))
        x, y = rad[:, 0], rad[:, 1]
        return abs(np.sum((np.roll(x, -1) - x) * (2 + np.sin(y) + np.sin(np.roll(y, -1))))) * EARTH_RADIUS**2 / 2
    parts = geometry['coordinates'] if geometry['type'] == 'MultiPolygon' else [geometry['coordinates']]
    return sum(ring_area(p[0]) - sum(ring_area(h) for h in p[1:]) for p in parts) / 1e6


def to_wgs84(geometry: dict, source_crs: str) -> dict:
    if source_crs.upper() in ('EPSG:4326', '4326', 'WGS84'):
        return geometry
    try:
        from pyproj import Transformer
    except ImportError as exc:
        raise ValueError('투영좌표 변환에는 requirements-preprocess.txt의 pyproj 설치가 필요합니다.') from exc
    transformer = Transformer.from_crs(source_crs, 'EPSG:4326', always_xy=True)
    def walk(item):
        if isinstance(item[0], (int, float)):
            return list(transformer.transform(*item[:2]))
        return [walk(part) for part in item]
    return {'type':geometry['type'], 'coordinates':walk(geometry['coordinates'])}
