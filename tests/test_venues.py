import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.btcmap import (
    MapLookupError,
    bbox_from_nominatim,
    bbox_search_area,
    get_bitcoin_bars,
    get_city_bbox,
)


class NominatimParseTest(unittest.TestCase):
    def test_bbox_order_matches_nominatim(self):
        payload = [
            {
                "boundingbox": ["-34.7058155", "-34.5265535", "-58.5314535", "-58.3351423"],
                "name": "Buenos Aires",
            }
        ]
        bbox = bbox_from_nominatim(payload)
        self.assertEqual(bbox[0], -34.7058155)
        self.assertEqual(bbox[1], -34.5265535)
        self.assertLess(bbox[2], bbox[3])

    def test_empty_payload(self):
        self.assertIsNone(bbox_from_nominatim([]))
        self.assertIsNone(bbox_from_nominatim([{"boundingbox": ["1", "2"]}]))

    def test_city_radius_covers_the_box_without_a_country(self):
        bbox = [-34.7058155, -34.5265535, -58.5314535, -58.3351423]
        lat, lon, radius = bbox_search_area(bbox)
        self.assertAlmostEqual(lat, (bbox[0] + bbox[1]) / 2, places=4)
        self.assertGreater(radius, 8)
        self.assertLess(radius, 30)

    def test_huge_box_is_capped(self):
        _lat, _lon, radius = bbox_search_area([-55,  -20, -75, -50])
        self.assertEqual(radius, 80.0)


class GeocodeTest(unittest.TestCase):
    def test_unknown_city_returns_none(self):
        session = Mock()
        response = Mock()
        response.json.return_value = []
        response.raise_for_status.return_value = None
        session.get.return_value = response
        self.assertIsNone(get_city_bbox("NotARealCityXYZ", session=session))

    def test_network_error_is_not_an_unknown_city(self):
        session = Mock()
        session.get.side_effect = OSError("down")
        with self.assertRaises(MapLookupError):
            get_city_bbox("Buenos Aires", session=session)


def _response(payload):
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = payload
    return response


class VenueSelectionTest(unittest.TestCase):
    def test_keeps_bars_and_cafes_and_skips_deleted_and_duplicates(self):
        def fake_get(url, params=None, headers=None, timeout=None):
            if url.endswith("/search/"):
                amenity = (params or {}).get("tag_value")
                if amenity == "bar":
                    return _response(
                        [
                            {"id": 1, "name": "Rodizinho", "icon": "local_bar"},
                            {"id": 1, "name": "Rodizinho", "icon": "local_bar"},
                            {
                                "id": 2,
                                "name": "Closed Bar",
                                "icon": "local_bar",
                                "deleted_at": "2024-01-01T00:00:00Z",
                            },
                        ]
                    )
                if amenity == "cafe":
                    return _response([{"id": 3, "name": "Rita Cafe", "icon": "local_cafe"}])
                if amenity == "restaurant":
                    return _response([{"id": 4, "name": "Hotel Restaurant", "icon": "hotel"}])
                return _response([])
            if url.endswith("/1"):
                return _response({"id": 1, "osm:payment:lightning": "yes", "osm:payment:onchain": "yes"})
            if url.endswith("/3"):
                return _response({"id": 3, "osm:payment:lightning": "no", "osm:addr:city": "Buenos Aires"})
            if url.endswith("/4"):
                return _response({"id": 4, "osm:currency:XBT": "yes"})
            raise AssertionError(url)

        session = Mock()
        session.get.side_effect = fake_get
        bars = get_bitcoin_bars(
            [-34.7, -34.5, -58.5, -58.3],
            session=session,
        )
        names = [bar["name"] for bar in bars]
        self.assertEqual(names, ["Hotel Restaurant", "Rita Cafe", "Rodizinho"])
        by_name = {bar["name"]: bar for bar in bars}
        self.assertTrue(by_name["Rodizinho"]["lightning"])
        self.assertEqual(by_name["Rodizinho"]["amenity"], "bar")
        self.assertEqual(by_name["Rodizinho"]["url"], "https://btcmap.org/merchant/1")
        self.assertFalse(by_name["Rita Cafe"]["lightning"])
        self.assertTrue(by_name["Rita Cafe"]["onchain"])
        self.assertEqual(by_name["Rita Cafe"]["city"], "Buenos Aires")
        self.assertEqual(by_name["Hotel Restaurant"]["amenity"], "restaurant")
        self.assertNotIn("Closed Bar", names)

    def test_icon_fallback_drops_atms_and_shops(self):
        def fake_get(url, params=None, headers=None, timeout=None):
            if (params or {}).get("tag_name"):
                return _response([])
            if url.endswith("/search/"):
                return _response(
                    [
                        {"id": 10, "name": "Aura", "icon": "local_bar"},
                        {"id": 11, "name": "Exchange", "icon": "currency_exchange"},
                        {"id": 12, "name": "Night", "icon": "nightlife"},
                        {"id": 13, "name": "Shop", "icon": "storefront"},
                    ]
                )
            return _response({"id": 1})

        session = Mock()
        session.get.side_effect = fake_get
        bars = get_bitcoin_bars([-34.7, -34.5, -58.5, -58.3], session=session)
        self.assertEqual([bar["name"] for bar in bars], ["Aura", "Night"])
        self.assertEqual([bar["amenity"] for bar in bars], ["bar", "nightclub"])

    def test_total_outage_raises(self):
        session = Mock()
        session.get.side_effect = OSError("btcmap down")
        with self.assertRaises(MapLookupError):
            get_bitcoin_bars([-34.7, -34.5, -58.5, -58.3], session=session)

    def test_empty_area_is_not_an_error(self):
        session = Mock()
        session.get.return_value = _response([])
        self.assertEqual(get_bitcoin_bars([-34.7, -34.5, -58.5, -58.3], session=session), [])


if __name__ == "__main__":
    unittest.main()
