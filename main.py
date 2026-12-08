import argparse
import asyncio
import logging
import sys

from src.btcmap import MapLookupError, get_bitcoin_bars, get_city_bbox
from src.reply import build_reply, detect_language, lookup_failed_message


def _logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )


def dry_run(city):
    """Look up a city and print the reply. Does not connect to Nostr."""
    lang = detect_language(city)
    try:
        bbox = get_city_bbox(city)
        bars = get_bitcoin_bars(bbox) if bbox else []
        print(build_reply(city, lang, bbox, bars))
    except MapLookupError as exc:
        logging.error("%s", exc)
        print(lookup_failed_message(lang))
        return 1
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Barstr replies on Nostr with Bitcoin-friendly bars for a city."
    )
    parser.add_argument(
        "--dry-run",
        metavar="CITY",
        help="Print the reply for CITY and exit. No Nostr key and no relays.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Connect read-only and print recent #barstr notes or mentions.",
    )
    parser.add_argument(
        "--ephemeral",
        action="store_true",
        help="Use a temporary Nostr key for this process (testing only).",
    )
    args = parser.parse_args(argv)
    _logging()

    if args.dry_run and args.check:
        parser.error("Use either --dry-run or --check, not both.")

    if args.dry_run:
        return dry_run(args.dry_run)

    # Imported here so `python main.py --dry-run` still works if the caller
    # only wants the map lookup. The running bot always needs nostr-sdk.
    from src.bot import BarstrBot

    bot = BarstrBot(ephemeral=args.ephemeral)
    try:
        if args.check:
            return asyncio.run(bot.check())
        asyncio.run(bot.start())
    except KeyboardInterrupt:
        logging.info("Bot stopped by user.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
