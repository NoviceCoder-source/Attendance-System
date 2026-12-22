"""GPS helpers. Location is checked once at check-in/out; it is never tracked."""
import math
from decimal import Decimal

EARTH_RADIUS_M = 6_371_000


def haversine_m(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = (math.radians(float(v)) for v in (lat1, lon1, lat2, lon2))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def suspicious_location_reasons(lat, lon, accuracy, center):
    """Heuristics that hint at spoofed ("mock") locations.

    Browsers do not reveal whether a location is mocked, so these are only
    signals for human review, never proof.
    """
    reasons = []
    if accuracy is not None and accuracy < 1:
        reasons.append("Implausibly precise GPS accuracy (<1 m)")
    if center.has_geofence:
        if Decimal(str(round(float(lat), 6))) == center.latitude and Decimal(str(round(float(lon), 6))) == center.longitude:
            reasons.append("Coordinates exactly match the center's configured point")
    lat_s, lon_s = f"{float(lat):.6f}", f"{float(lon):.6f}"
    if lat_s.endswith("0000") and lon_s.endswith("0000"):
        reasons.append("Rounded coordinates (possible manual entry)")
    return reasons
