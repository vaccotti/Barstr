import asyncio
import os
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nostr_sdk import (
    ClientBuilder,
    EventBuilder,
    Filter,
    Keys,
    Kind,
    LocalRelay,
    ReqTarget,
    Tag,
    Timestamp,
    uniffi_set_event_loop,
)

from src.bot import BarstrBot, load_bot_keys, reply_tags_for


class KeyLoadingTest(unittest.TestCase):
    def test_ephemeral_key_does_not_require_env(self):
        previous = os.environ.pop("NOSTR_NSEC", None)
        try:
            keys = load_bot_keys(ephemeral=True)
            self.assertTrue(keys.public_key().to_bech32().startswith("npub1"))
        finally:
            if previous is not None:
                os.environ["NOSTR_NSEC"] = previous

    def test_missing_key_exits(self):
        previous = os.environ.pop("NOSTR_NSEC", None)
        try:
            with patch("src.bot.secret_key", return_value=""):
                with self.assertRaises(SystemExit):
                    load_bot_keys(ephemeral=False)
        finally:
            if previous is not None:
                os.environ["NOSTR_NSEC"] = previous

    def test_hex_round_trip(self):
        original = Keys.generate()
        parsed = Keys.parse(original.secret_key().to_hex())
        self.assertEqual(parsed.public_key().to_hex(), original.public_key().to_hex())


class ReplyTagTest(unittest.TestCase):
    def test_direct_reply_tags_root_and_author(self):
        author = Keys.generate()
        note = (
            EventBuilder(Kind(1), "#barstr Buenos Aires")
            .tags([Tag.hashtag("barstr")])
            .finalize(author)
        )
        rows = [tag.to_vec() for tag in reply_tags_for(note)]
        e_rows = [row for row in rows if row[0] == "e"]
        p_rows = [row for row in rows if row[0] == "p"]
        self.assertEqual(e_rows, [["e", note.id().to_hex(), "", "root"]])
        self.assertEqual(p_rows, [["p", author.public_key().to_hex()]])

    def test_reply_keeps_existing_root(self):
        root_author = Keys.generate()
        parent_author = Keys.generate()
        root = EventBuilder(Kind(1), "#barstr Madrid").finalize(root_author)
        parent = (
            EventBuilder(Kind(1), "another one")
            .tags(
                [
                    Tag.parse(["e", root.id().to_hex(), "", "root"]),
                    Tag.public_key(root_author.public_key()),
                ]
            )
            .finalize(parent_author)
        )
        rows = [tag.to_vec() for tag in reply_tags_for(parent)]
        markers = {row[3]: row[1] for row in rows if row[0] == "e"}
        self.assertEqual(markers["root"], root.id().to_hex())
        self.assertEqual(markers["reply"], parent.id().to_hex())
        pubkeys = {row[1] for row in rows if row[0] == "p"}
        self.assertIn(parent_author.public_key().to_hex(), pubkeys)
        self.assertIn(root_author.public_key().to_hex(), pubkeys)


class LocalRelayTest(unittest.IsolatedAsyncioTestCase):
    async def test_bot_replies_to_a_mention(self):
        uniffi_set_event_loop(asyncio.get_running_loop())
        relay = LocalRelay()
        relay_task = asyncio.create_task(relay.run())
        url = str(await relay.url())
        bot = BarstrBot(ephemeral=True, relays=[url])
        ready = asyncio.Event()
        bars = [
            {
                "name": "Rodizinho",
                "amenity": "bar",
                "lightning": True,
                "onchain": True,
                "city": "Buenos Aires",
                "url": "https://btcmap.org/merchant/4012",
            }
        ]
        user = Keys.generate()
        sender = ClientBuilder().build()
        bot_task = None
        try:
            with patch("src.bot.get_city_bbox", return_value=[-34.7, -34.5, -58.5, -58.3]), patch(
                "src.bot.get_bitcoin_bars", return_value=bars
            ):
                bot_task = asyncio.create_task(bot.start(ready=ready))
                await asyncio.wait_for(ready.wait(), timeout=10)
                await sender.add_relay(await relay.url())
                await sender.connect(timedelta(seconds=5))
                note = (
                    EventBuilder(Kind(1), "#barstr Buenos Aires")
                    .tags(
                        [
                            Tag.public_key(bot.keys.public_key()),
                            Tag.hashtag("barstr"),
                        ]
                    )
                    .finalize(user)
                )
                sent = await sender.send_event(note)
                self.assertTrue(sent.success)

                reply = None
                query = Filter().kind(Kind(1)).author(bot.keys.public_key()).since(Timestamp.from_secs(0))
                for _ in range(20):
                    events = await sender.fetch_events(ReqTarget.auto([query]), timedelta(seconds=1))
                    if events:
                        reply = events[0]
                        break
                    await asyncio.sleep(0.2)
                self.assertIsNotNone(reply, "bot did not publish a reply")
                self.assertIn("Rodizinho", reply.content())
                self.assertIn("https://btcmap.org/merchant/4012", reply.content())
                markers = [tag.to_vec() for tag in reply.tags() if tag.to_vec()[0] == "e"]
                self.assertTrue(any(row[-1] == "root" and row[1] == note.id().to_hex() for row in markers))
        finally:
            await bot._shutdown()
            await sender.shutdown()
            relay.shutdown()
            try:
                await asyncio.wait_for(bot_task, timeout=5)
            except Exception:
                pass
            try:
                await asyncio.wait_for(relay_task, timeout=5)
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
