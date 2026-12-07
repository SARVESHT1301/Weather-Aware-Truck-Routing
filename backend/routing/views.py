from datetime import datetime
import logging
import math
import requests
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework import status
from .services import evaluate_truck_routes

logger = logging.getLogger(__name__)


@api_view(["POST"])
def analyze_routes(request):
    origin = request.data.get("origin")
    destination = request.data.get("destination")
    origin_coords = request.data.get("origin_coords")
    destination_coords = request.data.get("destination_coords")
    departure_str = request.data.get("departure_time")
    if origin is not None and not isinstance(origin, str):
        return Response(
            {"error": "Origin must be a location name."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if destination is not None and not isinstance(destination, str):
        return Response(
            {"error": "Destination must be a location name."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    for label, coords in (
        ("Origin", origin_coords),
        ("Destination", destination_coords),
    ):
        if coords is None:
            continue
        try:
            lat, lon = float(coords["lat"]), float(coords["lon"])
        except (OverflowError, TypeError, ValueError, KeyError):
            return Response(
                {"error": f"{label} coordinates must include valid latitude and longitude."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if (
            not math.isfinite(lat)
            or not math.isfinite(lon)
            or not -90 <= lat <= 90
            or not -180 <= lon <= 180
        ):
            return Response(
                {"error": f"{label} coordinates are outside valid latitude/longitude ranges."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        normalized_coords = {"lat": lat, "lon": lon}
        if label == "Origin":
            origin_coords = normalized_coords
        else:
            destination_coords = normalized_coords
    try:
        load_weight = float(request.data.get("load_weight", 42000))
        interval_value = float(request.data.get("interval_miles", 25))
    except (OverflowError, TypeError, ValueError):
        return Response(
            {"error": "Load weight and checkpoint interval must be valid numbers."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not math.isfinite(load_weight) or load_weight < 0:
        return Response(
            {"error": "Load weight must be a non-negative finite number."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not math.isfinite(interval_value) or interval_value not in (10, 25, 50):
        return Response(
            {"error": "interval_miles must be 10, 25, or 50."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    interval_miles = int(interval_value)
    simulate_storm = bool(request.data.get("simulate_storm", False))

    if (not origin and not origin_coords) or (not destination and not destination_coords) or not departure_str:
        return Response(
            {"error": "Origin, destination, and departure_time are required."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if not isinstance(departure_str, str):
        return Response(
            {"error": "departure_time must be a valid ISO-8601 datetime string."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        departure_dt = datetime.fromisoformat(departure_str)
        if timezone.is_naive(departure_dt):
            departure_dt = timezone.make_aware(
                departure_dt, timezone.get_current_timezone()
            )
        result = evaluate_truck_routes(
            origin=origin or "",
            destination=destination or "",
            departure_dt=departure_dt,
            load_weight_lb=load_weight,
            interval_miles=interval_miles,
            simulate_storm=simulate_storm,
            origin_coords_override=origin_coords,
            destination_coords_override=destination_coords,
        )
        return Response(result, status=status.HTTP_200_OK)
    except requests.Timeout:
        return Response(
            {"error": "A routing or weather service timed out. Please try again."},
            status=status.HTTP_504_GATEWAY_TIMEOUT,
        )
    except requests.RequestException:
        return Response(
            {"error": "A routing, geocoding, or weather service is temporarily unavailable."},
            status=status.HTTP_502_BAD_GATEWAY,
        )
    except ValueError as exc:
        return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except Exception as exc:
        logger.exception("Unhandled error evaluating truck routes")
        return Response(
            {"error": f"Route calculation error ({type(exc).__name__}): {exc}"},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )