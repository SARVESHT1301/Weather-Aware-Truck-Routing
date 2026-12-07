import os
from bisect import bisect_right
from datetime import timezone

import requests
from .geo_utils import sample_checkpoints
from .risk_engine import calculate_checkpoint_risk, rank_routes

MAPBOX_TOKEN = os.getenv("MAPBOX_ACCESS_TOKEN", "").strip()
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"


def geocode_place(query):
    # Support direct "lat, lon" strings if entered manually
    parts = [p.strip() for p in query.split(",")]
    if len(parts) == 2:
        try:
            return float(parts[0]), float(parts[1])
        except ValueError:
            pass

    resp = requests.get(
        "https://nominatim.openstreetmap.org/search",
        params={"q": query, "format": "json", "limit": 1},
        headers={"User-Agent": "SpotterWeatherTruckRouting/1.0"},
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
    resp = requests.get(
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


def _fetch_osrm_alternatives(origin_coords, dest_coords):
    base = (
        f"http://router.project-osrm.org/route/v1/driving/"
        f"{origin_coords[1]},{origin_coords[0]};{dest_coords[1]},{dest_coords[0]}"
    )
    resp = requests.get(
        base,
        params={
            "alternatives": "3",
            "overview": "full",
            "geometries": "geojson",
            "steps": "true",
            "annotations": "duration",
        },
        timeout=15,
    )
    if not resp.ok:
        raise ValueError("No drivable truck route found between Origin and Destination (check that both points are connected by road).")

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

    # Ensure 3 distinct route options if OSRM returns fewer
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
            f"http://router.project-osrm.org/route/v1/driving/"
            f"{origin_coords[1]},{origin_coords[0]};{wp_lon},{wp_lat};{dest_coords[1]},{dest_coords[0]}"
        )
        via_resp = requests.get(
            via_url,
            params={
                "overview": "full",
                "geometries": "geojson",
                "steps": "true",
                "annotations": "duration",
            },
            timeout=15,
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

    for idx, r in enumerate(routes[:3]):
        r["id"] = f"route_{idx + 1}"
        r["name"] = f"Route {idx + 1}"
    return routes[:3]


def fetch_three_routes(origin_coords, dest_coords):
    if MAPBOX_TOKEN:
        routes = _fetch_mapbox_routes(origin_coords, dest_coords)
        if len(routes) >= 2:
            return routes
    return _fetch_osrm_alternatives(origin_coords, dest_coords)


def attach_weather_to_checkpoints(checkpoints, load_weight_lb, route_idx=0, simulate_storm=False):
    if not checkpoints:
        return []

    params = {
        "latitude": ",".join(str(cp["lat"]) for cp in checkpoints),
        "longitude": ",".join(str(cp["lon"]) for cp in checkpoints),
        "hourly": "wind_speed_10m,rain,snowfall",
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
        "timezone": "UTC",
        "forecast_days": 5,
    }
    resp = requests.get(OPEN_METEO_URL, params=params, timeout=15)
    resp.raise_for_status()
    raw = resp.json()
    weather_list = raw if isinstance(raw, list) else [raw]
    if len(weather_list) != len(checkpoints):
        raise ValueError("The weather service returned incomplete checkpoint data.")

    enriched = []
    total_cps = len(checkpoints)

    for i, (cp, w_data) in enumerate(zip(checkpoints, weather_list)):
        hourly = w_data["hourly"]
        times = hourly["time"]
        target_str = cp["eta_dt"].astimezone(timezone.utc).strftime("%Y-%m-%dT%H:00")

        idx = bisect_right(times, target_str) - 1
        if idx < 0 or target_str > times[-1]:
            raise ValueError(
                f"Weather forecast is not available for checkpoint mile {cp['mile']}."
            )
        wind = round(hourly["wind_speed_10m"][idx] or 0.0, 1)
        rain = round(hourly["rain"][idx] or 0.0, 2)
        snow = round(hourly["snowfall"][idx] or 0.0, 2)

        if simulate_storm and (0.3 * total_cps <= i <= 0.7 * total_cps):
            if route_idx == 0:
                wind, rain, snow = 48.0, 0.65, 0.0
            elif route_idx == 1:
                wind, rain, snow = 38.0, 0.30, 0.0
            else:
                wind, rain, snow = 22.0, 0.08, 0.0

        risk = calculate_checkpoint_risk(wind, rain, snow, load_weight_lb)
        cp_clean = {k: v for k, v in cp.items() if k != "eta_dt"}
        cp_clean.update({
            "wind_mph": wind,
            "rain_in_hr": rain,
            "snow_in_hr": snow,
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

    params = {
        "latitude": ",".join(str(p[0]) for p in grid),
        "longitude": ",".join(str(p[1]) for p in grid),
        "hourly": "wind_speed_10m,rain,snowfall",
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
        "timezone": "UTC",
        "forecast_days": 3,
    }
    resp = requests.get(OPEN_METEO_URL, params=params, timeout=15)
    resp.raise_for_status()
    results = resp.json()

    heatmap_frames = {}
    for hour in range(49):
        frame = []
        for (glat, glon), loc in zip(grid, results):
            h = loc["hourly"]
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