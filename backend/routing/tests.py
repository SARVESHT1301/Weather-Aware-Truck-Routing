import math
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch

import requests
from rest_framework.test import APIClient

from .geo_utils import EARTH_RADIUS_MILES, sample_checkpoints
from .risk_engine import (
    calculate_checkpoint_risk,
    classify_rain,
    classify_snow,
    classify_wind,
    rank_routes,
)


class WeatherClassificationTests(TestCase):
    def test_wind_threshold_boundaries(self):
        cases = [
            (24.99, 1),
            (25, 2),
            (34.99, 2),
            (35, 3),
            (44.99, 3),
            (45, 4),
            (54.99, 4),
            (55, 5),
        ]
        for value, expected in cases:
            with self.subTest(wind_mph=value):
                self.assertEqual(classify_wind(value), expected)

    def test_rain_threshold_boundaries(self):
        cases = [
            (0.099, 1),
            (0.10, 2),
            (0.25, 2),
            (0.2501, 3),
            (0.50, 3),
            (0.5001, 4),
            (1.00, 4),
            (1.001, 5),
        ]
        for value, expected in cases:
            with self.subTest(rain_in_hr=value):
                self.assertEqual(classify_rain(value), expected)

    def test_snow_threshold_boundaries(self):
        cases = [
            (0.499, 1),
            (0.5, 2),
            (1.0, 2),
            (1.0001, 3),
            (2.0, 3),
            (2.0001, 4),
            (3.0, 4),
            (3.001, 5),
        ]
        for value, expected in cases:
            with self.subTest(snow_in_hr=value):
                self.assertEqual(classify_snow(value), expected)

    def test_load_weight_escalation_at_assessment_weights(self):
        cases = [
            (50, 25000, "Severe"),
            (50, 35000, "No Travel"),
            (40, 45000, "Severe"),
        ]
        for wind, load, expected in cases:
            with self.subTest(wind_mph=wind, load_weight_lb=load):
                risk = calculate_checkpoint_risk(wind, 0, 0, load)
                self.assertEqual(risk["risk_level"], expected)

    def test_load_weight_escalation_boundaries(self):
        self.assertEqual(
            calculate_checkpoint_risk(45, 0, 0, 30000)["risk_level"], "Severe"
        )
        self.assertEqual(
            calculate_checkpoint_risk(45, 0, 0, 30000.1)["risk_level"], "No Travel"
        )
        self.assertEqual(
            calculate_checkpoint_risk(35, 0, 0, 40000)["risk_level"], "High"
        )
        self.assertEqual(
            calculate_checkpoint_risk(35, 0, 0, 40000.1)["risk_level"], "Severe"
        )

    def test_worst_weather_classification_wins(self):
        risk = calculate_checkpoint_risk(20, 0.3, 0.5, 25000)
        self.assertEqual(risk["risk_level"], "High")


class CheckpointSamplingTests(TestCase):
    def setUp(self):
        self.departure = datetime(2026, 1, 1, tzinfo=timezone.utc)
        longitude_100_miles = math.degrees(100 / EARTH_RADIUS_MILES)
        self.geometry = [(0, 0), (0, longitude_100_miles)]

    def test_supported_checkpoint_spacing_and_route_end(self):
        for interval in (10, 25, 50):
            with self.subTest(interval_miles=interval):
                checkpoints = sample_checkpoints(
                    self.geometry, 3600, self.departure, interval
                )
                mile_markers = [checkpoint["mile"] for checkpoint in checkpoints]
                expected_markers = list(range(0, 101, interval))
                self.assertEqual(mile_markers, expected_markers)
                self.assertEqual(
                    datetime.fromisoformat(checkpoints[-1]["eta"]),
                    self.departure.replace(hour=1),
                )

    def test_eta_uses_segment_durations(self):
        longitude_60_miles = math.degrees(60 / EARTH_RADIUS_MILES)
        checkpoints = sample_checkpoints(
            [(0, 0), (0, longitude_60_miles), (0, 2 * longitude_60_miles)],
            8 * 60 * 60,
            self.departure,
            50,
            [2 * 60 * 60, 6 * 60 * 60],
        )
        expected_elapsed_seconds = [0, 6000, 21600, 28800]
        self.assertEqual(
            [
                (datetime.fromisoformat(cp["eta"]) - self.departure).total_seconds()
                for cp in checkpoints
            ],
            expected_elapsed_seconds,
        )

    def test_invalid_interval_is_rejected(self):
        with self.assertRaises(ValueError):
            sample_checkpoints(self.geometry, 3600, self.departure, 0)


class RouteRankingTests(TestCase):
    @staticmethod
    def route(name, first_score, last_score, duration):
        return {
            "id": name,
            "duration_sec": duration,
            "checkpoints": [
                {"mile": 0, "risk_score": first_score},
                {"mile": 1, "risk_score": last_score},
            ],
        }

    def test_priority_order_and_duration_tiebreak(self):
        routes = [
            self.route("no-travel", 5, 5, 10),
            self.route("severe", 4, 1, 10),
            self.route("high", 3, 1, 10),
            self.route("average-high", 1, 5, 10),
            self.route("average-low-slow", 1, 1, 20),
            self.route("average-low-fast", 1, 1, 10),
        ]
        ranked = rank_routes(routes)
        self.assertEqual(
            [route["id"] for route in ranked],
            [
                "average-low-fast",
                "average-low-slow",
                "average-high",
                "high",
                "severe",
                "no-travel",
            ],
        )
        self.assertTrue(ranked[0]["recommended"])
        self.assertFalse(ranked[-1]["recommended"])
        self.assertEqual(ranked[-2]["summary"]["severe_miles"], 1)
        self.assertEqual(ranked[-1]["summary"]["severe_miles"], 0)

    def test_no_route_is_recommended_when_all_have_no_travel_miles(self):
        ranked = rank_routes([
            self.route("longer-impassable", 5, 5, 20),
            self.route("shorter-impassable", 5, 5, 10),
        ])
        self.assertEqual(ranked[0]["id"], "shorter-impassable")
        self.assertTrue(all(not route["recommended"] for route in ranked))


class RouteAnalysisErrorTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.payload = {
            "origin": "Houston, TX",
            "destination": "Atlanta, GA",
            "departure_time": "2026-01-01T12:00:00Z",
            "load_weight": 25000,
            "interval_miles": 25,
        }

    @patch("routing.views.evaluate_truck_routes", side_effect=requests.Timeout)
    def test_upstream_timeout_is_a_retryable_gateway_error(self, _mock_evaluate):
        response = self.client.post("/api/routes/", self.payload, format="json")
        self.assertEqual(response.status_code, 504)
        self.assertIn("timed out", response.data["error"])

    @patch(
        "routing.views.evaluate_truck_routes",
        side_effect=ValueError("No drivable route found between these locations."),
    )
    def test_undrivable_route_has_a_friendly_client_error(self, _mock_evaluate):
        response = self.client.post("/api/routes/", self.payload, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.data["error"],
            "No drivable route found between these locations.",
        )
