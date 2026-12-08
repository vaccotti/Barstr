"""Turn a Nostr note into a city query and a reply body."""

from langdetect import DetectorFactory, detect

# Same input should always pick the same language.
DetectorFactory.seed = 0

MESSAGES = {
    "en": {
        "not_found_map": "Sorry, I couldn't find the city '{city}' on the map.",
        "not_found_bars": "I found the city '{city}', but I couldn't find any Bitcoin-friendly bars there on BTCmap.",
        "found_header": "Here are the Bitcoin-friendly bars in {city}:",
        "more": "... and {count} more. Check https://btcmap.org",
        "lookup_failed": "Sorry, the map service is not reachable right now. Try again in a moment.",
    },
    "es": {
        "not_found_map": "Lo siento, no pude encontrar la ciudad '{city}' en el mapa.",
        "not_found_bars": "Encontré la ciudad '{city}', pero no encontré bares Bitcoin-friendly ahí en BTCmap.",
        "found_header": "Aquí están los bares Bitcoin-friendly de tu ciudad ({city}):",
        "more": "... y {count} más. Revisa https://btcmap.org",
        "lookup_failed": "Lo siento, el servicio de mapas no responde en este momento. Inténtalo de nuevo en un rato.",
    },
}


def detect_language(text):
    """Return ``es`` or ``en``. Any other detected language stays English."""
    query = (text or "").strip()
    if len(query) <= 3:
        return "en"
    try:
        lang = detect(query)
    except Exception:
        return "en"
    return "es" if lang == "es" else "en"


def labels_for(lang):
    return MESSAGES.get(lang, MESSAGES["en"])


def is_relevant(content, tag_rows, bot_pubkey_hex):
    """True when the note mentions this bot or carries #barstr."""
    bot_hex = (bot_pubkey_hex or "").lower()
    for row in tag_rows or []:
        if len(row) >= 2 and row[0] == "p" and str(row[1]).lower() == bot_hex:
            return True
        if len(row) >= 2 and row[0] == "t" and str(row[1]).lower() == "barstr":
            return True
    return "#barstr" in (content or "").lower()


def extract_city(content):
    """Drop the #barstr command and mentions, leaving the place name."""
    words = []
    for raw in (content or "").split():
        token = raw.strip(".,!?:;()[]{}<>\"'")
        lower = token.lower()
        if not token:
            continue
        if lower in {"#barstr", "barstr"}:
            continue
        if raw.startswith("@") or lower.startswith("nostr:"):
            continue
        if lower.startswith("npub") or lower.startswith("nprofile"):
            continue
        if lower.startswith("#"):
            continue
        words.append(token)
    city = " ".join(words).strip()
    return city or None


def format_bar(bar):
    icon = "⚡" if bar.get("lightning") else "⛓️"
    name = bar.get("name") or "Unknown Place"
    amenity = bar.get("amenity") or "place"
    line = f"{icon} {name} ({amenity})"
    url = bar.get("url") or ""
    if url:
        line = f"{line} {url}"
    return line


def build_reply(city, lang, bbox, bars):
    labels = labels_for(lang)
    if not bbox:
        return labels["not_found_map"].format(city=city)
    if not bars:
        return labels["not_found_bars"].format(city=city)
    lines = [labels["found_header"].format(city=city)]
    shown = list(bars)[:10]
    lines.extend(format_bar(bar) for bar in shown)
    extra = len(bars) - len(shown)
    if extra > 0:
        lines.append(labels["more"].format(count=extra))
    return "\n".join(lines)


def lookup_failed_message(lang):
    return labels_for(lang)["lookup_failed"]
