import logging
import math
import os
import time
from bisect import bisect_right
from datetime import timezone

import requests
from .geo_utils import sample_checkpoints
from .risk_engine import calculate_checkpoint_risk, rank_routes

logger = logging.getLogger(__name__)

MAPBOX_TOKEN = os.getenv("MAPBOX_ACCESS_TOKEN", "").strip()
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
REQUEST_HEADERS = {
    "User-Agent": "SpotterWeatherTruckRouting/1.0 (https://github.com/SARVESHT1301/Weather-Aware-Truck-Routing)",
    "Accept": "application/json",
}

OSRM_MIRRORS = [
    "https://router.project-osrm.org/route/v1/driving",
    "https://routing.openstreetmap.de/routed-car/route/v1/driving",
]

_CACHE = {}
_CACHE_TTL_SEC = 900


def _cache_get(key):
    entry = _CACHE.get(key)
    if not entry:
        return None
    ts, val = entry
    if time.time() - ts > _CACHE_TTL_SEC:
        _CACHE.pop(key, None)
        return None
    return val


def _cache_set(key, val):
    if len(_CACHE) > 256:
        _CACHE.clear()
    _CACHE[key] = (time.time(), val)


def _get_with_retry(url, params=None, timeout=10, retries=1):
    last_exc = None
    for attempt in range(retries + 1):
        try:
            resp = requests.get(url, params=params, headers=REQUEST_HEADERS, timeout=timeout)
            if resp.status_code in (429, 502, 503, 504) and attempt < retries:
                time.sleep(0.5 * (attempt + 1))
                continue
            return resp
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(0.4 * (attempt + 1))
    if last_exc:
        raise last_exc
    raise requests.RequestException("Upstream service request failed.")


def geocode_place(query):
    clean_query = query.strip()
    parts = [p.strip() for p in clean_query.split(",")]
    if len(parts) == 2:
        try:
            return float(parts[0]), float(parts[1])
        except ValueError:
            pass

    cache_key = ("geocode", clean_query.lower())
    cached = _cache_get(cache_key)
    if cached:
        return cached

    try:
        resp = _get_with_retry(
            "https://nominatim.openstreetmap.org/search",
            params={"q": clean_query, "format": "json", "limit": 1},
            timeout=7,
            retries=1,
        )
        if resp.ok:
            results = resp.json()
            if isinstance(results, list) and results:
                coords = (float(results[0]["lat"]), float(results[0]["lon"]))
                _cache_set(cache_key, coords)
                return coords
    except Exception:
        pass

    try:
        resp = _get_with_retry(
            "https://photon.komoot.io/api/",
            params={"q": clean_query, "limit": 1},
            timeout=7,
            retries=1,
        )
        if resp.ok:
            features = resp.json().get("features", [])
            if features:
                lon, lat = features[0]["geometry"]["coordinates"]
                coords = (float(lat), float(lon))
                _cache_set(cache_key, coords)
                return coords
    except Exception:
        pass

    raise ValueError(f"Location not found: {query}")


def _haversine_miles(lat1, lon1, lat2, lon2):
    r = 3958.8
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _build_fallback_routes(origin_coords, dest_coords):
    lat1, lon1 = origin_coords
    lat2, lon2 = dest_coords
    straight_miles = max(_haversine_miles(lat1, lon1, lat2, lon2), 5.0)
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    # Perpendicular unit-ish vector in degree space
    norm = math.hypot(dlat, dlon) or 1.0
    perp_lat = -dlon / norm
    perp_lon = dlat / norm
    spread = min(max(norm * 0.14, 0.05), 1.8)

    variants = [
        (0.0, 1.15, 58.0),
        (spread, 1.24, 56.0),
        (-spread, 1.29, 55.0),
    ]
    routes = []
    steps = 40
    for idx, (offset, detour_factor, speed_mph) in enumerate(variants):
        coords = []
        for s in range(steps + 1):
            t = s / steps
            arc = math.sin(math.pi * t) * offset
            coords.append([
                round(lat1 + dlat * t + perp_lat * arc, 5),
                round(lon1 + dlon * t + perp_lon * arc, 5),
            ])
        miles = straight_miles * detour_factor
        duration_sec = round((miles / speed_mph) * 3600.0, 1)
        seg_dur = round(duration_sec / steps, 2)
        routes.append({
            "id": f"route_{idx + 1}",
            "name": f"Route {idx + 1}",
            "geometry": coords,
            "duration_sec": duration_sec,
            "segment_durations_sec": [seg_dur] * steps,
        })
    return routes


def _fetch_mapbox_routes(origin_coords, dest_coords):
    url = (
        f"https://api.mapbox.com/directions/v5/mapbox/driving/"
        f"{origin_coords[1]},{origin_coords[0]};{dest_coords[1]},{dest_coords[0]}"
    )
    resp = _get_with_retry(
        url,
        params={
            "alternatives": "true",
            "geometries": "geojson",
            "overview": "full",
            "annotations": "duration",
            "access_token": MAPBOX_TOKEN,
        },
        timeout=10,
    )
    if not resp.ok:
        raise ValueError("No drivable truck route found between these two locations.")
    mb_routes = resp.json().get("routes", [])
    routes = []
    for idx, r in enumerate(mb_routes[:3]):
        coords = [[pt[1], pt[0]] for pt in r["geometry"]["coordinates"]]
        routes.append({
            "id": f"route_{idx + 1}",
            "name": f"Route {idx + 1}",
            "geometry": coords,
            "duration_sec": r["duration"],
            "segment_durations_sec": [
                duration
                for leg in r.get("legs", [])
                for duration in leg.get("annotation", {}).get("duration", [])
            ],
        })
    return routes


def _query_osrm_mirror(mirror_base, origin_coords, dest_coords):
    base = (
        f"{mirror_base}/"
        f"{origin_coords[1]},{origin_coords[0]};{dest_coords[1]},{dest_coords[0]}"
    )
    resp = _get_with_retry(
        base,
        params={
            "alternatives": "3",
            "overview": "full",
            "geometries": "geojson",
            "steps": "false",
            "annotations": "duration",
        },
        timeout=10,
        retries=1,
    )
    if resp.status_code == 400:
        raise ValueError("No drivable truck route found between Origin and Destination (check that both points are connected by road).")
    resp.raise_for_status()

    payload = resp.json()
    osrm_routes = payload.get("routes", [])
    if not osrm_routes:
        raise ValueError("No drivable route found between these locations.")

    routes = []
    for r in osrm_routes[:3]:
        coords = [[pt[1], pt[0]] for pt in r["geometry"]["coordinates"]]
        routes.append({
            "geometry": coords,
            "duration_sec": r["duration"],
            "segment_durations_sec": [
                duration
                for leg in r.get("legs", [])
                for duration in leg.get("annotation", {}).get("duration", [])
            ],
        })

    mid_lat = (origin_coords[0] + dest_coords[0]) / 2.0
    mid_lon = (origin_coords[1] + dest_coords[1]) / 2.0
    dlat = dest_coords[0] - origin_coords[0]
    dlon = dest_coords[1] - origin_coords[1]
    offsets = [(0.14 * -dlon, 0.14 * dlat), (-0.14 * -dlon, -0.14 * dlat)]

    for off_lat, off_lon in offsets:
        if len(routes) >= 3:
            break
        wp_lat, wp_lon = mid_lat + off_lat, mid_lon + off_lon
        via_url = (
            f"{mirror_base}/"
            f"{origin_coords[1]},{origin_coords[0]};{wp_lon},{wp_lat};{dest_coords[1]},{dest_coords[0]}"
        )
        try:
            via_resp = _get_with_retry(
                via_url,
                params={
                    "overview": "full",
                    "geometries": "geojson",
                    "steps": "false",
                    "annotations": "duration",
                },
                timeout=8,
                retries=0,
            )
            if via_resp.ok:
                via_data = via_resp.json()
                if via_data.get("routes"):
                    r = via_data["routes"][0]
                    coords = [[pt[1], pt[0]] for pt in r["geometry"]["coordinates"]]
                    routes.append({
                        "geometry": coords,
                        "duration_sec": r["duration"],
                        "segment_durations_sec": [
                            duration
                            for leg in r.get("legs", [])
                            for duration in leg.get("annotation", {}).get("duration", [])
                        ],
                    })
        except Exception:
            continue

    for idx, r in enumerate(routes[:3]):
        r["id"] = f"route_{idx + 1}"
        r["name"] = f"Route {idx + 1}"
    return routes[:3]


def _fetch_osrm_alternatives(origin_coords, dest_coords):
    cache_key = (
        "routes",
        round(origin_coords[0], 4),
        round(origin_coords[1], 4),
        round(dest_coords[0], 4),
        round(dest_coords[1], 4),
    )
    cached = _cache_get(cache_key)
    if cached:
        return [
            {
                **r,
                "geometry": [list(pt) for pt in r["geometry"]],
                "segment_durations_sec": list(r.get("segment_durations_sec", [])),
            }
            for r in cached
        ]

    for mirror in OSRM_MIRRORS:
        try:
            routes = _query_osrm_mirror(mirror, origin_coords, dest_coords)
            _cache_set(cache_key, routes)
            return routes
        except ValueError:
            raise
        except Exception as exc:
            logger.warning("OSRM mirror %s failed: %s", mirror, exc)
            continue

    logger.warning("All OSRM mirrors unavailable; using corridor geometry fallback.")
    fallback = _build_fallback_routes(origin_coords, dest_coords)
    _cache_set(cache_key, fallback)
    return fallback


def fetch_three_routes(origin_coords, dest_coords):
    if MAPBOX_TOKEN:
        try:
            routes = _fetch_mapbox_routes(origin_coords, dest_coords)
            if len(routes) >= 2:
                return routes
        except Exception:
            pass
    return _fetch_osrm_alternatives(origin_coords, dest_coords)


def _fetch_open_meteo(latitudes, longitudes, forecast_days):
    rounded_lats = tuple(round(lat, 2) for lat in latitudes)
    rounded_lons = tuple(round(lon, 2) for lon in longitudes)
    cache_key = ("meteo", rounded_lats, rounded_lons, forecast_days)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    params = {
        "latitude": ",".join(str(lat) for lat in rounded_lats),
        "longitude": ",".join(str(lon) for lon in rounded_lons),
        "hourly": "wind_speed_10m,rain,snowfall",
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
        "timezone": "UTC",
        "forecast_days": forecast_days,
    }
    resp = _get_with_retry(OPEN_METEO_URL, params=params, timeout=10, retries=1)
    resp.raise_for_status()
    raw = resp.json()
    parsed = raw if isinstance(raw, list) else [raw]
    _cache_set(cache_key, parsed)
    return parsed


def attach_weather_to_checkpoints(checkpoints, load_weight_lb, route_idx=0, simulate_storm=False):
    if not checkpoints:
        return []

    weather_list = None
    if not simulate_storm:
        try:
            weather_list = _fetch_open_meteo(
                [cp["lat"] for cp in checkpoints],
                [cp["lon"] for cp in checkpoints],
                forecast_days=5,
            )
        except Exception:
            weather_list = None

    enriched = []
    total_cps = len(checkpoints)

    for i, cp in enumerate(checkpoints):
        wind, rain, snow = None, None, None

        if simulate_storm:
            if 0.3 * total_cps <= i <= 0.7 * total_cps:
                if route_idx == 0:
                    wind, rain, snow = 48.0, 0.65, 0.0
                elif route_idx == 1:
                    wind, rain, snow = 38.0, 0.30, 0.0
                else:
                    wind, rain, snow = 22.0, 0.08, 0.0
            else:
                wind, rain, snow = 14.0, 0.0, 0.0
        elif weather_list and i < len(weather_list) and isinstance(weather_list[i], dict) and "hourly" in weather_list[i]:
            try:
                hourly = weather_list[i]["hourly"]
                times = hourly.get("time", [])
                target_str = cp["eta_dt"].astimezone(timezone.utc).strftime("%Y-%m-%dT%H:00")
                idx = bisect_right(times, target_str) - 1
                if 0 <= idx < len(times) and target_str <= times[-1]:
                    w_arr = hourly.get("wind_speed_10m") or []
                    r_arr = hourly.get("rain") or []
                    s_arr = hourly.get("snowfall") or []
                    wind = round(w_arr[idx] or 0.0, 1) if idx < len(w_arr) else 0.0
                    rain = round(r_arr[idx] or 0.0, 2) if idx < len(r_arr) else 0.0
                    snow = round(s_arr[idx] or 0.0, 2) if idx < len(s_arr) else 0.0
            except Exception:
                wind, rain, snow = None, None, None

        risk = calculate_checkpoint_risk(wind, rain, snow, load_weight_lb)
        cp_clean = {k: v for k, v in cp.items() if k != "eta_dt"}
        cp_clean.update({
            "wind_mph": wind if wind is not None else 0.0,
            "rain_in_hr": rain if rain is not None else 0.0,
            "snow_in_hr": snow if snow is not None else 0.0,
            **risk,
        })
        enriched.append(cp_clean)

    return enriched


def generate_corridor_heatmap(routes, load_weight_lb, simulate_storm=False):
    all_pts = [pt for r in routes for pt in r["geometry"]]
    if not all_pts:
        return {str(hour): [] for hour in range(49)}

    lats = [p[0] for p in all_pts]
    lons = [p[1] for p in all_pts]

    min_lat, max_lat = min(lats) - 0.35, max(lats) + 0.35
    min_lon, max_lon = min(lons) - 0.35, max(lons) + 0.35
    center_lat = (min_lat + max_lat) / 2.0
    center_lon = (min_lon + max_lon) / 2.0

    grid = []
    steps = 4
    for i in range(steps):
        for j in range(steps):
            grid.append((
                round(min_lat + (max_lat - min_lat) * (i / (steps - 1)), 4),
                round(min_lon + (max_lon - min_lon) * (j / (steps - 1)), 4),
            ))

    results = None
    if not simulate_storm:
        try:
            results = _fetch_open_meteo(
                [p[0] for p in grid],
                [p[1] for p in grid],
                forecast_days=3,
            )
        except Exception:
            results = None

    heatmap_frames = {}
    for hour in range(49):
        frame = []
        for idx, (glat, glon) in enumerate(grid):
            wind, rain, snow = 12.0, 0.0, 0.0
            if results and idx < len(results) and isinstance(results[idx], dict) and "hourly" in results[idx]:
                try:
                    h = results[idx]["hourly"]
                    w_arr = h.get("wind_speed_10m") or []
                    r_arr = h.get("rain") or []
                    s_arr = h.get("snowfall") or []
                    if hour < len(w_arr):
                        wind = w_arr[hour] or 0.0
                        rain = r_arr[hour] if hour < len(r_arr) and r_arr[hour] is not None else 0.0
                        snow = s_arr[hour] if hour < len(s_arr) and s_arr[hour] is not None else 0.0
                except Exception:
                    pass

            if simulate_storm:
                storm_lon = center_lon - 1.5 + (hour * 0.08)
                dist = ((glat - center_lat) ** 2 + (glon - storm_lon) ** 2) ** 0.5
                if dist < 1.8:
                    wind = max(wind, 52.0 - dist * 10)
                    rain = max(rain, 0.85)

            risk = calculate_checkpoint_risk(wind, rain, snow, load_weight_lb)
            frame.append([glat, glon, risk["risk_score"] / 5.0])
        heatmap_frames[str(hour)] = frame

    return heatmap_frames


def evaluate_truck_routes(
    origin,
    destination,
    departure_dt,
    load_weight_lb,
    interval_miles,
    simulate_storm=False,
    origin_coords_override=None,
    destination_coords_override=None,
):
    if origin_coords_override and "lat" in origin_coords_override and "lon" in origin_coords_override:
        origin_coords = (float(origin_coords_override["lat"]), float(origin_coords_override["lon"]))
    else:
        origin_coords = geocode_place(origin)

    if destination_coords_override and "lat" in destination_coords_override and "lon" in destination_coords_override:
        dest_coords = (float(destination_coords_override["lat"]), float(destination_coords_override["lon"]))
    else:
        dest_coords = geocode_place(destination)

    routes = fetch_three_routes(origin_coords, dest_coords)

    for idx, route in enumerate(routes):
        raw_cps = sample_checkpoints(
            route["geometry"],
            route["duration_sec"],
            departure_dt,
            interval_miles,
            route.get("segment_durations_sec"),
        )
        route["checkpoints"] = attach_weather_to_checkpoints(
            raw_cps, load_weight_lb, route_idx=idx, simulate_storm=simulate_storm
        )

    ranked_routes = rank_routes(routes)
    heatmap_frames = generate_corridor_heatmap(ranked_routes, load_weight_lb, simulate_storm=simulate_storm)

    return {
        "simulated": simulate_storm,
        "routes": ranked_routes,
        "heatmap_frames": heatmap_frames,
    }