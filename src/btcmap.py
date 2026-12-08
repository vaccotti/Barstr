"""Find Bitcoin-friendly bars and similar venues for a city.

Geocoding uses Nominatim. Venue search uses the BTC Map v4 places API.
The older v2 ``bounding_box`` parameter is ignored by the server, so a
city lookup has to go through ``/v4/places/search/``.
"""

import logging
import math
import os

import requests
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
BTCMAP_SEARCH_URL = "https://api.btcmap.org/v4/places/search/"
BTCMAP_PLACE_URL = "https://api.btcmap.org/v4/places/{id}"
MERCHANT_URL = "https://btcmap.org/merchant/{id}"

# Amenities the bot has always treated as a place to sit down and spend.
VENUE_AMENITIES = ("bar", "pub", "nightclub", "biergarten", "cafe", "restaurant")

# Used when a tag search is empty and we have to read the area feed.
ICON_TO_AMENITY = {
    "local_bar": "bar",
    "sports_bar": "pub",
    "local_cafe": "cafe",
    "restaurant": "restaurant",
    "lunch_dining": "restaurant",
    "nightlife": "nightclub",
    "deck": "biergarten",
}

# A city-sized box is a few tens of kilometres. Cap continent-sized
# Nominatim boxes so one query cannot ask BTC Map for half a country.
MAX_RADIUS_KM = 80.0
MIN_RADIUS_KM = 1.0


class MapLookupError(Exception):
    """Nominatim or BTC Map could not be reached."""


def _headers():
    load_dotenv()
    email = os.getenv("NOMINATIM_EMAIL", "").strip()
    contact = f"; contact={email}" if email else ""
    return {
        "User-Agent": f"BarstrBot/1.0 (Nostr bot for Bitcoin-friendly venues{contact})",
        "Accept": "application/json",
    }


def bbox_from_nominatim(payload):
    """Pull ``[min_lat, max_lat, min_lon, max_lon]`` out of a Nominatim body."""
    if not payload or not isinstance(payload, list):
        return None
    bbox = payload[0].get("boundingbox") if isinstance(payload[0], dict) else None
    if not bbox or len(bbox) != 4:
        return None
    try:
        return [float(value) for value in bbox]
    except (TypeError, ValueError):
        return None


def _haversine_km(lat1, lon1, lat2, lon2):
    radius = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lon / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def bbox_search_area(bbox, max_radius_km=MAX_RADIUS_KM):
    """Center and radius (km) that cover a Nominatim bounding box."""
    min_lat, max_lat, min_lon, max_lon = bbox
    lat = (min_lat + max_lat) / 2
    lon = (min_lon + max_lon) / 2
    radius = max(
        _haversine_km(lat, lon, min_lat, min_lon),
        _haversine_km(lat, lon, min_lat, max_lon),
        _haversine_km(lat, lon, max_lat, min_lon),
        _haversine_km(lat, lon, max_lat, max_lon),
    )
    if radius > max_radius_km:
        logger.info(
            "City box is %.0f km across; searching %.0f km around the center.",
            radius,
            max_radius_km,
        )
        radius = max_radius_km
    return lat, lon, max(MIN_RADIUS_KM, radius)


def get_city_bbox(city_name, session=None):
    """Geocode a city. Returns a bounding box, or None when the name is unknown.

    Network failures raise ``MapLookupError`` so the bot does not tell the
    user the city does not exist when the geocoder is down.
    """
    city_name = (city_name or "").strip()
    if not city_name:
        return None

    session = session or requests
    try:
        response = session.get(
            NOMINATIM_URL,
            params={"q": city_name, "format": "json", "limit": 1},
            headers=_headers(),
            timeout=15,
        )
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:
        logger.error("Error geocoding %s: %s", city_name, exc)
        raise MapLookupError(f"Could not geocode {city_name}") from exc

    bbox = bbox_from_nominatim(payload)
    if not bbox:
        logger.warning("No results found for city: %s", city_name)
    return bbox


def _payment_from_detail(detail):
    def is_yes(key):
        return str(detail.get(key, "")).strip().lower() == "yes"

    lightning = is_yes("osm:payment:lightning")
    onchain = is_yes("osm:payment:onchain") or is_yes("osm:currency:XBT") or is_yes("osm:currency:BTC")
    # Everything returned by BTC Map accepts bitcoin. Missing OSM payment
    # tags should not hide the venue; the chain icon is the fallback.
    if not lightning and not onchain:
        onchain = True
    return lightning, onchain


def _add_place(found, seen, place, amenity, max_results):
    if len(found) >= max_results or not isinstance(place, dict):
        return
    if place.get("deleted_at"):
        return
    if amenity not in VENUE_AMENITIES:
        return
    place_id = place.get("id")
    key = place_id if place_id is not None else (place.get("name"), amenity)
    if key in seen:
        return
    seen.add(key)
    name = (place.get("name") or "").strip() or "Unknown Place"
    found.append(
        {
            "id": place_id,
            "name": name,
            "amenity": amenity,
            "lightning": False,
            "onchain": True,
            "city": "",
            "url": MERCHANT_URL.format(id=place_id) if place_id is not None else "",
        }
    )


def _get_json(session, url, params):
    response = session.get(url, params=params, headers=_headers(), timeout=15)
    response.raise_for_status()
    return response.json()


def get_bitcoin_bars(bbox, session=None, max_results=50):
    """Return Bitcoin-friendly bars, pubs, cafes and restaurants inside ``bbox``.

    Each item is a dict with ``name``, ``amenity``, ``lightning``, ``onchain``,
    ``city`` and ``url``. An empty list means the area has no matching venues.
    ``MapLookupError`` means BTC Map could not be queried.
    """
    if not bbox:
        return []

    lat, lon, radius = bbox_search_area(bbox)
    session = session or requests
    area = {
        "lat": f"{lat:.6f}",
        "lon": f"{lon:.6f}",
        "radius_km": f"{radius:.2f}",
    }
    found = []
    seen = set()
    failures = 0

    for amenity in VENUE_AMENITIES:
        params = dict(area)
        params["tag_name"] = "amenity"
        params["tag_value"] = amenity
        try:
            places = _get_json(session, BTCMAP_SEARCH_URL, params)
        except Exception as exc:
            failures += 1
            logger.error("BTCmap search failed for %s: %s", amenity, exc)
            continue
        if not isinstance(places, list):
            failures += 1
            logger.error("BTCmap returned %s for amenity %s", type(places).__name__, amenity)
            continue
        for place in places:
            _add_place(found, seen, place, amenity, max_results)

    if not found:
        # Tag search can be empty or rejected. The area feed still carries
        # an icon we can map back to a bar, cafe or restaurant.
        try:
            places = _get_json(session, BTCMAP_SEARCH_URL, area)
        except Exception as exc:
            failures += 1
            logger.error("BTCmap area search failed: %s", exc)
            places = []
        if isinstance(places, list):
            for place in places:
                icon = (place or {}).get("icon") or "" if isinstance(place, dict) else ""
                amenity = ICON_TO_AMENITY.get(icon)
                _add_place(found, seen, place, amenity, max_results)

    if not found and failures >= len(VENUE_AMENITIES):
        raise MapLookupError("BTCmap could not be reached")

    found.sort(key=lambda item: (item["name"].casefold(), item["amenity"]))
    for bar in found[:10]:
        if bar.get("id") is None:
            continue
        try:
            detail = _get_json(
                session,
                BTCMAP_PLACE_URL.format(id=bar["id"]),
                {
                    "fields": ",".join(
                        [
                            "id",
                            "osm:payment:lightning",
                            "osm:payment:onchain",
                            "osm:currency:XBT",
                            "osm:currency:BTC",
                            "osm:addr:city",
                        ]
                    )
                },
            )
        except Exception as exc:
            logger.warning("Could not read payment tags for %s: %s", bar["id"], exc)
            continue
        if not isinstance(detail, dict):
            continue
        lightning, onchain = _payment_from_detail(detail)
        bar["lightning"] = lightning
        bar["onchain"] = onchain
        city = detail.get("osm:addr:city")
        if city:
            bar["city"] = city
    return found
