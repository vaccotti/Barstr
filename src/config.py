import os

from dotenv import load_dotenv

DEFAULT_RELAYS = [
    "wss://relay.damus.io",
    "wss://relay.primal.net",
    "wss://relay.nostr.band",
    "wss://nos.lol",
]


def load_settings():
    """Load .env without overriding variables that are already set."""
    load_dotenv()


def relay_urls():
    load_settings()
    raw = os.getenv("NOSTR_RELAYS", "")
    relays = [part.strip() for part in raw.split(",") if part.strip()]
    return relays or list(DEFAULT_RELAYS)


def lookback_seconds():
    load_settings()
    raw = os.getenv("NOSTR_LOOKBACK_SECONDS", "300")
    try:
        return max(0, int(raw))
    except ValueError:
        return 300


def secret_key():
    load_settings()
    raw = os.getenv("NOSTR_NSEC", "")
    return raw.strip().strip('"').strip("'")


def public_key_npub():
    load_settings()
    raw = os.getenv("NOSTR_NPUB", "")
    return raw.strip().strip('"').strip("'")
