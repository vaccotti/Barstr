import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.reply import (
    build_reply,
    detect_language,
    extract_city,
    format_bar,
    is_relevant,
)


class QueryTest(unittest.TestCase):
    def test_hashtag_and_mention_leave_the_city(self):
        self.assertEqual(extract_city("#Barstr Buenos Aires"), "Buenos Aires")
        self.assertEqual(extract_city("@Barstr  Madrid"), "Madrid")
        self.assertEqual(
            extract_city("nostr:npub1example #barstr Córdoba"),
            "Córdoba",
        )

    def test_hashtag_only_in_the_tag_still_counts(self):
        tags = [["t", "barstr"], ["p", "abcd"]]
        self.assertTrue(is_relevant("Buenos Aires", tags, "abcd"))
        self.assertTrue(is_relevant("hello #Barstr Lisbon", [], "ffff"))
        self.assertFalse(is_relevant("just a city", [["t", "bitcoin"]], "abcd"))

    def test_mention_without_a_city_is_empty(self):
        self.assertIsNone(extract_city("#barstr"))
        self.assertIsNone(extract_city("@someone"))


class ReplyTextTest(unittest.TestCase):
    def test_english_list_links_and_overflow(self):
        bars = [
            {
                "name": f"Place {index}",
                "amenity": "bar",
                "lightning": index == 0,
                "url": f"https://btcmap.org/merchant/{index}",
            }
            for index in range(12)
        ]
        text = build_reply("Berlin", "en", [1, 2, 3, 4], bars)
        lines = text.splitlines()
        self.assertEqual(lines[0], "Here are the Bitcoin-friendly bars in Berlin:")
        self.assertTrue(lines[1].startswith("⚡ Place 0 (bar) https://btcmap.org/merchant/0"))
        self.assertTrue(lines[2].startswith("⛓️ Place 1 (bar)"))
        self.assertEqual(len(lines), 12)
        self.assertIn("and 2 more", lines[-1])

    def test_spanish_unknown_city_and_empty_list(self):
        self.assertIn("no pude encontrar", build_reply("Quilmes", "es", None, []))
        self.assertIn(
            "no encontré bares",
            build_reply("Quilmes", "es", [1, 2, 3, 4], []),
        )

    def test_unknown_language_uses_english(self):
        text = build_reply("Oslo", "no", None, [])
        self.assertTrue(text.startswith("Sorry"))

    def test_format_bar_without_url(self):
        self.assertEqual(format_bar({"name": "X", "amenity": "pub", "lightning": False}), "⛓️ X (pub)")


class LanguageTest(unittest.TestCase):
    def test_spanish_and_english_sentences(self):
        self.assertEqual(
            detect_language("Hola, ¿dónde hay bares de bitcoin en esta ciudad?"),
            "es",
        )
        self.assertEqual(
            detect_language("Please show me the bitcoin bars in this city"),
            "en",
        )

    def test_very_short_query_stays_english(self):
        self.assertEqual(detect_language("BA"), "en")


if __name__ == "__main__":
    unittest.main()
