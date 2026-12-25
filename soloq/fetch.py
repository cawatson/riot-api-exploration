"""Step 1: download your ranked solo queue games from the Riot API.

This is the only part that talks to Riot. It saves the API's responses under
data/raw/ without interpreting them. Afterwards run: python -m soloq.analyze

    python -m soloq.fetch --account "Name#TAG"              first run
    python -m soloq.fetch --account "A#TAG" --account "B#TAG" --platform euw1
    python -m soloq.fetch                                   refresh every account fetched before
    python -m soloq.fetch --games 300                       go further back

Instead of --account you can set SOLOQ_ACCOUNTS="Name#TAG,Other#TAG" (and
SOLOQ_PLATFORM), for example in a git-ignored .env file used with
`uv run --env-file .env python -m soloq.fetch`.

It asks for your API key (typing is hidden) unless RIOT_API_KEY is set. The key
is only sent to Riot and is never written to disk. Safe to stop and rerun:
finished downloads are kept, and games from earlier runs stay in your history,
so running it every few days builds a longer record and a rank history.
"""

import argparse
import getpass
import os
import sys
import time

from . import config, storage
from .api import ApiError, NotFound, RiotApi


def download(api, match_id):
    """Save the match and its timeline unless already saved. True if anything was new."""
    fetched = False
    for path, get in (
        (storage.match_path(match_id), api.match),
        (storage.timeline_path(match_id), api.timeline),
    ):
        if os.path.exists(path):
            continue
        try:
            storage.write_json(path, get(match_id))
        except NotFound:
            return fetched
        fetched = True
    return fetched


def rank_snapshot(api, puuid):
    try:
        entry = api.solo_rank(puuid)
    except (NotFound, ApiError) as e:
        print("  rank unavailable (%s)" % e)
        return None
    if not entry:
        return None
    return {
        "tier": entry["tier"],
        "division": entry["rank"],
        "lp": entry["leaguePoints"],
        "wins": entry["wins"],
        "losses": entry["losses"],
    }


def fetch_account(api, store, account, platform, games):
    name, tag = account.rsplit("#", 1)
    print("\n" + account)
    try:
        puuid = api.puuid(name, tag)
    except NotFound:
        print("  not found, skipping")
        return
    entry = store.setdefault(account, {"match_ids": [], "rank_history": []})
    entry["puuid"], entry["platform"] = puuid, platform

    rank = rank_snapshot(api, puuid)
    if rank:
        history = entry["rank_history"]
        last = dict(history[-1]) if history else None
        if last:
            last.pop("at")
        if rank != last:
            history.append(dict(rank, at=time.strftime("%Y-%m-%d %H:%M")))
        print("  %s %s, %d LP" % (rank["tier"], rank["division"], rank["lp"]))

    ids = api.match_ids(puuid, games)
    latest = set(ids)
    entry["match_ids"] = ids + [m for m in entry["match_ids"] if m not in latest]
    new = 0
    for i, match_id in enumerate(ids, 1):
        new += download(api, match_id)
        print("  %d/%d games" % (i, len(ids)), end="\r", flush=True)
    print(
        "  %d solo queue games listed, %d newly downloaded, %d in history"
        % (len(ids), new, len(entry["match_ids"]))
    )
    storage.save_accounts(store)


def choose_accounts(args, store):
    """(account, platform) pairs: --account, else SOLOQ_ACCOUNTS, else accounts fetched before."""
    named = args.account or [
        a.strip() for a in os.environ.get(config.ACCOUNTS_ENV, "").split(",") if a.strip()
    ]
    platform = args.platform or config.DEFAULT_PLATFORM
    if named:
        return [(a, platform) for a in named]
    return [(a, args.platform or e.get("platform", platform)) for a, e in store.items()]


def main():
    ap = argparse.ArgumentParser(description="Download ranked solo queue games.")
    ap.add_argument("--games", type=int, default=100, help="recent games per account (default 100)")
    ap.add_argument(
        "--account",
        action="append",
        metavar="NAME#TAG",
        help="repeatable; default: $%s, else accounts fetched before" % config.ACCOUNTS_ENV,
    )
    ap.add_argument(
        "--platform",
        choices=sorted(config.PLATFORM_REGION),
        help="server (default $SOLOQ_PLATFORM or na1)",
    )
    args = ap.parse_args()
    if args.games < 1:
        ap.error("--games must be at least 1")
    if (
        args.platform is None
        and os.environ.get("SOLOQ_PLATFORM")
        and config.DEFAULT_PLATFORM not in config.PLATFORM_REGION
    ):
        ap.error("SOLOQ_PLATFORM is not a known server: " + config.DEFAULT_PLATFORM)
    store = storage.load_accounts()
    accounts = choose_accounts(args, store)
    if not accounts:
        ap.error(
            'say which account to download: --account "Name#TAG" (or set %s). '
            "After the first run, fetch remembers it." % config.ACCOUNTS_ENV
        )
    for a, _ in accounts:
        if "#" not in a:
            ap.error("write accounts as Name#TAG, got: " + a)

    key = (os.environ.get("RIOT_API_KEY") or getpass.getpass("Riot API key (hidden): ")).strip()
    if not key:
        sys.exit("No key given.")
    apis = {}
    try:
        for account, platform in accounts:
            api = apis.setdefault(platform, RiotApi(key, platform))
            fetch_account(api, store, account, platform, args.games)
    except ApiError as e:
        sys.exit(str(e))
    print("\nRaw data is in %s. Next: python -m soloq.analyze" % os.path.abspath(config.RAW_DIR))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nStopped. Run it again to pick up where it left off.")
