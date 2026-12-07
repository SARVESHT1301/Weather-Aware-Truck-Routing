SCORE_TO_LABEL = {
    1: "Low",
    2: "Moderate",
    3: "High",
    4: "Severe",
    5: "No Travel",
}


def classify_wind(wind_mph):
    if wind_mph >= 55:
        return 5
    if wind_mph >= 45:
        return 4
    if wind_mph >= 35:
        return 3
    if wind_mph >= 25:
        return 2
    return 1


def classify_rain(rain_in_hr):
    if rain_in_hr > 1.00:
        return 5
    if 0.50 < rain_in_hr <= 1.00:
        return 4
    if 0.25 < rain_in_hr <= 0.50:
        return 3
    if 0.10 <= rain_in_hr <= 0.25:
        return 2
    return 1


def classify_snow(snow_in_hr):
    if snow_in_hr > 3.0:
        return 5
    if 2.0 < snow_in_hr <= 3.0:
        return 4
    if 1.0 < snow_in_hr <= 2.0:
        return 3
    if 0.5 <= snow_in_hr <= 1.0:
        return 2
    return 1


def calculate_checkpoint_risk(wind_mph, rain_in_hr, snow_in_hr, load_weight_lb):
    score = max(
        classify_wind(wind_mph),
        classify_rain(rain_in_hr),
        classify_snow(snow_in_hr),
    )

    # Load rules
    if wind_mph >= 55:
        score = 5  # No Travel for any load
    elif 45 <= wind_mph < 55 and load_weight_lb > 30000:
        score = max(score, 5)  # No Travel
    elif 35 <= wind_mph < 45 and load_weight_lb > 40000:
        score = max(score, 4)  # Severe

    return {
        "risk_score": score,
        "risk_level": SCORE_TO_LABEL[score],
    }


def rank_routes(routes):
    """
    Prefer:
    1. Fewest No Travel miles
    2. Fewest Severe miles
    3. Fewest High miles
    4. Lowest average risk
    5. Shortest travel time
    """
    ranking_keys = {}
    for route in routes:
        cps = route["checkpoints"]
        no_travel_miles = 0.0
        severe_miles = 0.0
        high_miles = 0.0
        score_sum = 0

        for i, cp in enumerate(cps):
            seg_miles = (cps[i + 1]["mile"] - cp["mile"]) if i < len(cps) - 1 else 0.0
            s = cp["risk_score"]
            score_sum += s

            if s == 5:
                no_travel_miles += seg_miles
            elif s == 4:
                severe_miles += seg_miles
            elif s == 3:
                high_miles += seg_miles

        avg_risk = score_sum / len(cps) if cps else 0.0
        total_miles = cps[-1]["mile"] if cps else 0.0

        route["summary"] = {
            "total_miles": round(total_miles, 1),
            "duration_minutes": round(route["duration_sec"] / 60),
            "no_travel_miles": round(no_travel_miles, 1),
            "severe_miles": round(severe_miles, 1),
            "high_miles": round(high_miles, 1),
            "avg_risk": round(avg_risk, 2),
            "avg_risk_label": SCORE_TO_LABEL[min(5, max(1, round(avg_risk)))],
        }
        ranking_keys[id(route)] = (
            no_travel_miles,
            severe_miles,
            high_miles,
            avg_risk,
            route["duration_sec"],
        )

    ranked = sorted(
        routes,
        key=lambda route: ranking_keys[id(route)],
    )

    for idx, route in enumerate(ranked):
        route["rank"] = idx + 1
        route["recommended"] = idx == 0 and ranking_keys[id(route)][0] == 0

    return ranked