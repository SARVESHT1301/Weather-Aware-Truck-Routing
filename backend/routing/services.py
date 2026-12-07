import os
import time
from bisect import bisect_right
from datetime import datetime, timedelta, timezone

import requests
from .geo_utils import sample_checkpoints
from .risk_engine import calculate_checkpoint_risk, rank_routes

MAPBOX_TOKEN = os.getenv("MAPBOX_ACCESS_TOKEN", "").strip()
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
REQUEST_HEADERS = {"User-Agent": "SpotterWeatherTruckRouting/1.0 (https://github.com/SARVESHT1301/Weather-Aware-Truck-Routing)"}

OSRM_MIRRORS = [
    "https://router.project-osrm.org/route/v1/driving",
    "https://routing.openstreetmap.de/routed-car/route/v1/driving",
]


def _get_with_retry(url, params=None, timeout=15, retries=2):
    last_exc = None
    for attempt in range(retries + 1):
        try:
            resp = requests.get(url, params=params, headers=REQUEST_HEADERS, timeout=timeout)
            if resp.status_code == 429 and attempt < retries:
                time.sleep(0.8 * (attempt + 1))
                continue
            return resp
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(0.6 * (attempt + 1))
    if last_exc:
        raise last_exc
    raise requests.RequestException("Upstream service request failed.")


def geocode_place(query):
    parts = [p.strip() for p in query.split(",")]
    if len(parts) == 2:
        try:
            return float(parts[0]), float(parts[1])
        except ValueError:
            pass

    resp = _get_with_retry(
        "https://nominatim.openstreetmap.org/search",
        params={"q": query, "format": "json", "limit": 1},
        timeout=10,
    )
    resp.raise_for_status()
    results = resp.json()
    if not results:
        raise ValueError(f"Location not found: {query}")
    return float(results[0]["lat"]), float(results[0]["lon"])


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
        timeout=15,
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
            "steps": "true",
            "annotations": "duration",
        },
        timeout=15,
        retries=1,
    )
    if resp.status_code == 400:
        raise ValueError("No drivable truck route found between Origin and Destination (check that both points are connected by road).")
    resp.raise_for_status()

    osrm_routes = resp.json().get("routes", [])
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
                    "steps": "true",
                    "annotations": "duration",
                },
                timeout=12,
                retries=1,
            )
            if via_resp.ok and via_resp.json().get("routes"):
                r = via_resp.json()["routes"][0]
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
        except requests.RequestException:
            continue

    for idx, r in enumerate(routes[:3]):
        r["id"] = f"route_{idx + 1}"
        r["name"] = f"Route {idx + 1}"
    return routes[:3]


def _fetch_osrm_alternatives(origin_coords, dest_coords):
    last_exc = None
    for mirror in OSRM_MIRRORS:
        try:
            return _query_osrm_mirror(mirror, origin_coords, dest_coords)
        except ValueError:
            raise
        except requests.RequestException as exc:
            last_exc = exc
            continue
    if last_exc:
        raise last_exc
    raise requests.RequestException("All routing mirrors are unavailable.")


def fetch_three_routes(origin_coords, dest_coords):
    if MAPBOX_TOKEN:
        routes = _fetch_mapbox_routes(origin_coords, dest_coords)
        if len(routes) >= 2:
            return routes
    return _fetch_osrm_alternatives(origin_coords, dest_coords)


def _fetch_open_meteo(latitudes, longitudes, forecast_days):
    params = {
        "latitude": ",".join(str(lat) for lat in latitudes),
        "longitude": ",".join(str(lon) for lon in longitudes),
        "hourly": "wind_speed_10m,rain,snowfall",
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
        "timezone": "UTC",
        "forecast_days": forecast_days,
    }
    resp = _get_with_retry(OPEN_METEO_URL, params=params, timeout=15, retries=2)
    resp.raise_for_status()
    raw = resp.json()
    return raw if isinstance(raw, list) else [raw]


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
        except requests.RequestException:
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
        elif weather_list and i < len(weather_list) and "hourly" in weather_list[i]:
            hourly = weather_list[i]["hourly"]
            times = hourly["time"]
            target_str = cp["eta_dt"].astimezone(timezone.utc).strftime("%Y-%m-%dT%H:00")
            idx = bisect_right(times, target_str) - 1
            if 0 <= idx < len(times) and target_str <= times[-1]:
                wind = round(hourly["wind_speed_10m"][idx] or 0.0, 1)
                rain = round(hourly["rain"][idx] or 0.0, 2)
                snow = round(hourly["snowfall"][idx] or 0.0, 2)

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
    lats = [p[0] for p in all_pts]
    lons = [p[1] for p in all_pts]

    min_lat, max_lat = min(lats) - 0.35, max(lats) + 0.35
    min_lon, max_lon = min(lons) - 0.35, max(lons) + 0.35
    center_lat = (min_lat + max_lat) / 2.0
    center_lon = (min_lon + max_lon) / 2.0

    grid = []
    steps = 7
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
        except requests.RequestException:
            results = None

    heatmap_frames = {}
    for hour in range(49):
        frame = []
        for idx, (glat, glon) in enumerate(grid):
            wind, rain, snow = 12.0, 0.0, 0.0
            if results and idx < len(results) and "hourly" in results[idx]:
                h = results[idx]["hourly"]
                if hour < len(h["wind_speed_10m"]):
                    wind = h["wind_speed_10m"][hour] or 0.0
                    rain = h["rain"][hour] or 0.0
                    snow = h["snowfall"][hour] or 0.0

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