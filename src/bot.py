import asyncio
import logging
import signal
import time
from datetime import timedelta

from nostr_sdk import (
    ClientBuilder,
    EventBuilder,
    Filter,
    Kind,
    Keys,
    PublicKey,
    RelayUrl,
    ReqTarget,
    SignerAuthenticator,
    Tag,
    Timestamp,
    uniffi_set_event_loop,
)

from src.btcmap import MapLookupError, get_bitcoin_bars, get_city_bbox
from src.config import lookback_seconds, public_key_npub, relay_urls, secret_key
from src.reply import (
    build_reply,
    detect_language,
    extract_city,
    is_relevant,
    lookup_failed_message,
)

logger = logging.getLogger(__name__)


def load_bot_keys(ephemeral=False):
    """Load NOSTR_NSEC, or generate a throwaway key when ``ephemeral`` is set.

    A bad key is a startup error. Generating a random identity in that case
    would make the bot look alive while ignoring the owner's npub.
    """
    if ephemeral:
        logger.warning(
            "Starting with a temporary key. Mentions of your real npub will not be seen."
        )
        return Keys.generate()

    raw = secret_key()
    if not raw:
        raise SystemExit(
            "NOSTR_NSEC is not set. Copy .env.example to .env and add your nsec or hex key, "
            "or pass --ephemeral to try the bot with a temporary identity."
        )
    try:
        return Keys.parse(raw)
    except Exception as exc:
        raise SystemExit(f"NOSTR_NSEC is not a valid nsec or hex private key ({exc}).") from exc


def load_watch_pubkey(ephemeral=False):
    """Public key used by read-only checks. Publishing still needs the secret."""
    if ephemeral:
        keys = Keys.generate()
        return keys.public_key(), keys
    raw = secret_key()
    if raw:
        try:
            keys = Keys.parse(raw)
        except Exception as exc:
            raise SystemExit(f"NOSTR_NSEC is not a valid nsec or hex private key ({exc}).") from exc
        return keys.public_key(), keys
    npub = public_key_npub()
    if npub:
        try:
            return PublicKey.parse(npub), None
        except Exception as exc:
            raise SystemExit(f"NOSTR_NPUB is not a valid npub or hex public key ({exc}).") from exc
    raise SystemExit(
        "Set NOSTR_NSEC (to publish) or NOSTR_NPUB (read-only check). See .env.example."
    )


def reply_tags_for(event):
    """NIP-10 tags so clients thread the reply under the note we answered."""
    rows = []
    for tag in event.tags():
        try:
            rows.append(tag.to_vec())
        except Exception:
            continue

    root_id = None
    for row in rows:
        if len(row) >= 4 and row[0] == "e" and row[3] == "root":
            root_id = row[1]
            break
    if root_id is None:
        for row in rows:
            if len(row) >= 2 and row[0] == "e":
                root_id = row[1]
                break

    reply_id = event.id().to_hex()
    if root_id is None:
        root_id = reply_id

    tags = [Tag.parse(["e", root_id, "", "root"])]
    if reply_id != root_id:
        tags.append(Tag.parse(["e", reply_id, "", "reply"]))

    pubkeys = [event.author().to_hex()]
    for row in rows:
        if len(row) >= 2 and row[0] == "p" and row[1] not in pubkeys:
            pubkeys.append(row[1])
    for pubkey in pubkeys:
        try:
            tags.append(Tag.public_key(PublicKey.parse(pubkey)))
        except Exception:
            logger.debug("Skipping p tag that is not a public key: %s", pubkey)
    return tags


class BarstrHandler:
    def __init__(self, client, keys):
        self.client = client
        self.keys = keys
        self.public_key = keys.public_key()
        self.processed_ids = set()

    async def process_event(self, event):
        event_id = event.id().to_hex()
        if event_id in self.processed_ids:
            return
        self.processed_ids.add(event_id)
        if len(self.processed_ids) > 10000:
            self.processed_ids.clear()

        if event.kind().as_u16() != 1:
            return

        author_hex = event.author().to_hex()
        bot_hex = self.public_key.to_hex()
        if author_hex == bot_hex:
            return

        content = event.content().strip()
        tag_rows = [tag.to_vec() for tag in event.tags()]
        if not is_relevant(content, tag_rows, bot_hex):
            return

        try:
            author_label = event.author().to_bech32()
        except Exception:
            author_label = author_hex
        logger.info("Received relevant event: %s from %s", content, author_label)

        query = extract_city(content)
        if not query:
            logger.info("Note mentioned Barstr but did not include a city.")
            return

        lang = detect_language(query)
        logger.info("Looking up bars in: %s (detected lang: %s)", query, lang)

        try:
            bbox = await asyncio.to_thread(get_city_bbox, query)
            bars = await asyncio.to_thread(get_bitcoin_bars, bbox) if bbox else []
            reply_msg = build_reply(query, lang, bbox, bars)
        except MapLookupError as exc:
            logger.error("Lookup failed for %s: %s", query, exc)
            reply_msg = lookup_failed_message(lang)

        try:
            builder = EventBuilder(Kind(1), reply_msg).tags(reply_tags_for(event))
            signed = builder.finalize(self.keys)
            await self.client.send_event(signed)
            logger.info("Replied to %s", event_id)
        except Exception as exc:
            logger.error("Failed to reply: %s", exc)


class BarstrBot:
    def __init__(self, ephemeral=False, relays=None):
        self.ephemeral = ephemeral
        self.relays = list(relays) if relays else None
        self.client = None
        self.keys = None
        self._closed = False
        self._shutdown_lock = None

    def _install_stop_signals(self):
        """Stop by closing the client. Cancelling the relay future crashes the process."""
        loop = asyncio.get_running_loop()

        def request_stop():
            logger.info("Stop requested.")
            asyncio.create_task(self._shutdown())

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, request_stop)
            except NotImplementedError:
                return

    async def _client(self, keys):
        uniffi_set_event_loop(asyncio.get_running_loop())
        # SignerAuthenticator lets the client answer NIP-42 AUTH challenges.
        client = ClientBuilder().authenticator(SignerAuthenticator(keys)).build()
        # Visible to the signal handler while connect() is still running.
        self.client = client
        relays = self.relays if self.relays is not None else relay_urls()
        added = 0
        for relay in relays:
            try:
                await client.add_relay(RelayUrl.parse(relay))
                added += 1
            except Exception as exc:
                logger.error("Could not add relay %s: %s", relay, exc)
        if added == 0:
            raise SystemExit("No relays could be added. Check NOSTR_RELAYS.")
        try:
            await client.connect(timedelta(seconds=15))
        except Exception:
            if self._closed:
                logger.info("Connection closed before it finished.")
                return
            raise
        if self._closed:
            return
        logger.info("Connected to %s relay(s).", added)
        await self._log_relay_status()

    def _filters(self, pubkey):
        since_time = Timestamp.from_secs(max(0, int(time.time()) - lookback_seconds()))
        # A limit keeps relays that reject open-ended filters from dropping the subscription.
        mentions = Filter().kind(Kind(1)).pubkey(pubkey).since(since_time).limit(100)
        hashtags = (
            Filter()
            .kind(Kind(1))
            .hashtags(["barstr", "Barstr"])
            .since(since_time)
            .limit(100)
        )
        return mentions, hashtags

    async def start(self, ready=None):
        self._install_stop_signals()
        self.keys = load_bot_keys(ephemeral=self.ephemeral)
        logger.info("Bot public key (npub): %s", self.keys.public_key().to_bech32())
        await self._client(self.keys)
        if self._closed or self.client is None:
            return

        mentions, hashtags = self._filters(self.keys.public_key())
        mentions_sub = await self.client.subscribe(ReqTarget.auto([mentions]), "barstr-mentions")
        hashtags_sub = await self.client.subscribe(ReqTarget.auto([hashtags]), "barstr-hashtags")
        logger.info("Subscribed to mentions (%s).", _subscription_summary(mentions_sub))
        logger.info("Subscribed to #barstr (%s).", _subscription_summary(hashtags_sub))
        if not mentions_sub.success and not hashtags_sub.success:
            raise SystemExit("No relay accepted the subscription. Check NOSTR_RELAYS and network access.")

        if ready is not None:
            ready.set()

        handler = BarstrHandler(self.client, self.keys)
        try:
            await self._listen(handler)
        finally:
            await self._shutdown()

    async def _listen(self, handler):
        if self.client is None:
            return
        stream = self.client.notifications()
        while True:
            notification = await stream.next()
            if notification is None or notification.is_shutdown():
                logger.info("Notification stream closed.")
                return
            if not notification.is_new_event():
                continue
            try:
                await handler.process_event(notification.event)
            except Exception as exc:
                logger.error("Error processing event: %s", exc)

    async def check(self):
        """Read recent mentions from relays and print them. Does not publish."""
        pubkey, keys = load_watch_pubkey(ephemeral=self.ephemeral)
        try:
            # A read-only check still needs a signer object for the client builder
            # when the secret is available. Without one, connect anonymously.
            if keys is None:
                uniffi_set_event_loop(asyncio.get_running_loop())
                self.client = ClientBuilder().build()
                relays = self.relays if self.relays is not None else relay_urls()
                for relay in relays:
                    await self.client.add_relay(RelayUrl.parse(relay))
                await self.client.connect(timedelta(seconds=15))
            else:
                self.keys = keys
                await self._client(keys)
                if self.client is None:
                    raise SystemExit("Could not connect to relays.")

            mentions, hashtags = self._filters(pubkey)
            events = await self.client.fetch_events(
                ReqTarget.auto([mentions, hashtags]),
                timedelta(seconds=8),
            )
        finally:
            await self._shutdown()

        logger.info("Public key: %s", pubkey.to_bech32())
        if not events:
            print("No recent #barstr notes or mentions in the lookback window.")
            return 0
        print(f"Found {len(events)} recent note(s):")
        for event in events:
            author = event.author().to_bech32()
            preview = " ".join(event.content().split())
            if len(preview) > 180:
                preview = preview[:177] + "..."
            print(f"- {author}: {preview}")
        return 0

    async def _log_relay_status(self):
        if self.client is None:
            return
        try:
            relays = await self.client.relays()
        except Exception as exc:
            logger.debug("Could not list relays: %s", exc)
            return
        for url, relay in relays.items():
            try:
                logger.info("Relay %s: %s", url, relay.status())
            except Exception:
                logger.info("Relay %s: status unknown", url)

    async def _shutdown(self):
        if self._shutdown_lock is None:
            self._shutdown_lock = asyncio.Lock()
        async with self._shutdown_lock:
            if self._closed:
                return
            self._closed = True
            client = self.client
            self.client = None
            if client is None:
                return
            # Disconnect before shutdown. Dropping live sockets during interpreter
            # teardown has crashed the nostr-sdk binding.
            try:
                await client.disconnect()
            except Exception as exc:
                logger.debug("Client disconnect: %s", exc)
            try:
                await client.shutdown()
            except Exception as exc:
                logger.debug("Client shutdown: %s", exc)


def _subscription_summary(output):
    try:
        failed_bits = [f"{url}: {reason}" for url, reason in output.failed.items()]
        failed = "; ".join(failed_bits) if failed_bits else "none"
        return f"ok={len(output.success)}, failed={failed}"
    except Exception:
        return "requested"


async def run_bot(ephemeral=False, relays=None, ready=None):
    bot = BarstrBot(ephemeral=ephemeral, relays=relays)
    await bot.start(ready=ready)
    return bot
