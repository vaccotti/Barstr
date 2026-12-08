# Barstr Bot

Barstr is a Nostr bot that helps people find Bitcoin-friendly bars, pubs, cafes and restaurants in a city. Place data comes from [BTCmap.org](https://btcmap.org). City boundaries come from OpenStreetMap Nominatim.

## Features

- **Hashtag and mentions**: replies to notes that contain `#barstr` (or a `t` tag of `barstr`) and to notes that tag the bot's pubkey, followed by a city name. Example: `#barstr Buenos Aires`.
- **Language**: the reply is Spanish when the query is detected as Spanish, and English otherwise.
- **Threaded replies**: replies carry NIP-10 `e` and `p` tags so clients show them in the thread.
- **Short lists**: up to 10 venues, with a lightning or on-chain marker and a link to the BTC Map merchant page.

## Setup

1. Clone the repository and enter it:

   ```bash
   git clone https://github.com/vaccotti/Barstr.git
   cd Barstr
   ```

2. Create a virtual environment and install dependencies:

   ```bash
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   ```

3. Configure the environment:

   ```bash
   cp .env.example .env
   ```

   Edit `.env` and set `NOSTR_NSEC` to your Nostr private key (`nsec1...` or 64-character hex). The process reads that variable. A file that contains only the raw key, with no variable name, is not loaded.

   Relays, the startup lookback window, and an optional public key for read-only checks are documented in `.env.example`. If `NOSTR_RELAYS` is empty, the bot uses `relay.damus.io`, `relay.primal.net`, `relay.nostr.band` and `nos.lol`.

## Running the bot

The process has to stay running. It opens websockets to the relays, and answers notes that arrive after startup (plus `NOSTR_LOOKBACK_SECONDS`, 300 seconds by default).

```bash
python main.py
# or
./run.sh
```

On startup the log prints the bot's `npub`. That is the account people must mention. If `NOSTR_NSEC` is missing or invalid, the process exits instead of inventing a new key.

### Try a city without Nostr

This uses Nominatim and BTC Map and prints the reply. It does not need a key and does not publish anything.

```bash
python main.py --dry-run "Buenos Aires"
```

### See whether relays have recent notes

With `NOSTR_NSEC` or `NOSTR_NPUB` set, this connects and prints recent mentions and `#barstr` notes. It does not publish.

```bash
python main.py --check
```

`--ephemeral` starts a temporary identity for a local test. Mentions of your real `npub` will not reach that process.

## Tests

```bash
source venv/bin/activate
python -m unittest discover -s tests -v
```

The tests cover city parsing, venue selection, reply text, and a local Nostr relay. They do not need your private key.

## Notes

- Nominatim asks for a descriptive User-Agent. Set `NOMINATIM_EMAIL` in `.env` if you want a contact address included.
- Keep `.env` private. It is listed in `.gitignore`.
