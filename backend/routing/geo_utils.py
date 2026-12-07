import math
from datetime import timedelta

EARTH_RADIUS_MILES = 3958.8


def haversine_miles(lat1, lon1, lat2, lon2):
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    return 2 * EARTH_RADIUS_MILES * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def sample_checkpoints(
    coords,
    total_duration_sec,
    departure_dt,
    interval_miles,
    segment_durations_sec=None,
):
    """
    Samples checkpoints every 10, 25, or 50 miles along route coordinates
    and computes the truck's ETA at each checkpoint.
    """
    if interval_miles not in (10, 25, 50):
        raise ValueError("interval_miles must be 10, 25, or 50.")
    try:
        total_duration_sec = float(total_duration_sec)
    except (OverflowError, TypeError, ValueError):
        raise ValueError("total_duration_sec must be a non-negative finite number.")
    if not math.isfinite(total_duration_sec) or total_duration_sec < 0:
        raise ValueError("total_duration_sec must be a non-negative finite number.")
    if len(coords) < 2:
        return []

    cum_miles = [0.0]
    for i in range(1, len(coords)):
        dist = haversine_miles(
            coords[i - 1][0], coords[i - 1][1], coords[i][0], coords[i][1]
        )
        cum_miles.append(cum_miles[-1] + dist)

    total_miles = cum_miles[-1]
    if total_miles <= 0:
        return []

    segment_count = len(coords) - 1
    if (
        segment_durations_sec is not None
        and len(segment_durations_sec) == segment_count
        and all(
            isinstance(duration, (int, float))
            and math.isfinite(duration)
            and duration >= 0
            for duration in segment_durations_sec
        )
        and (sum(segment_durations_sec) > 0 or total_duration_sec == 0)
    ):
        segment_total = sum(segment_durations_sec)
        scale = total_duration_sec / segment_total if segment_total else 1.0
        segment_durations = [duration * scale for duration in segment_durations_sec]
    else:
        segment_durations = [
            total_duration_sec * (cum_miles[i + 1] - cum_miles[i]) / total_miles
            for i in range(segment_count)
        ]

    cum_seconds = [0.0]
    for duration in segment_durations:
        cum_seconds.append(cum_seconds[-1] + duration)

    checkpoints = []
    target_mile = 0.0
    seg_idx = 1

    while target_mile <= total_miles:
        while seg_idx < len(cum_miles) - 1 and cum_miles[seg_idx] < target_mile:
            seg_idx += 1

        d0, d1 = cum_miles[seg_idx - 1], cum_miles[seg_idx]
        seg_len = d1 - d0
        frac = (target_mile - d0) / seg_len if seg_len > 0 else 0.0

        lat = coords[seg_idx - 1][0] + (coords[seg_idx][0] - coords[seg_idx - 1][0]) * frac
        lon = coords[seg_idx - 1][1] + (coords[seg_idx][1] - coords[seg_idx - 1][1]) * frac

        elapsed_seconds = cum_seconds[seg_idx - 1] + (
            segment_durations[seg_idx - 1] * frac
        )
        eta_dt = departure_dt + timedelta(seconds=elapsed_seconds)

        checkpoints.append({
            "mile": round(target_mile, 1),
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "eta": eta_dt.isoformat(),
            "eta_dt": eta_dt,
        })
        target_mile += interval_miles

    if checkpoints[-1]["mile"] < round(total_miles, 1):
        end_eta = departure_dt + timedelta(seconds=total_duration_sec)
        checkpoints.append({
            "mile": round(total_miles, 1),
            "lat": round(coords[-1][0], 5),
            "lon": round(coords[-1][1], 5),
            "eta": end_eta.isoformat(),
            "eta_dt": end_eta,
        })

    return checkpoints