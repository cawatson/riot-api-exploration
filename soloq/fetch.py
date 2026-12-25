"""Step 1: download your ranked solo queue games from the Riot API.

This is the only part that talks to Riot. It saves the API's responses under
data/raw/ without interpreting them. Afterwards run: python -m soloq.analyze

    python -m soloq.fetch                     last 100 games on each account
    python -m soloq.fetch --games 300         go further back
    python -m soloq.fetch --account "Name#TAG" --platform euw1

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
    for path, get in ((storage.match_path(match_id), api.match),
                      (storage.timeline_path(match_id), api.timeline)):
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
    return {"tier": entry["tier"], "division": entry["rank"], "lp": entry["leaguePoints"],
            "wins": entry["wins"], "losses": entry["losses"]}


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
    print("  %d solo queue games listed, %d newly downloaded, %d in history"
          % (len(ids), new, len(entry["match_ids"])))
    storage.save_accounts(store)


def main():
    ap = argparse.ArgumentParser(description="Download ranked solo queue games.")
    ap.add_argument("--games", type=int, default=100, help="recent games per account (default 100)")
    ap.add_argument("--account", action="append", metavar="NAME#TAG")
    ap.add_argument("--platform", default=config.DEFAULT_PLATFORM,
                    choices=sorted(config.PLATFORM_REGION), help="server (default na1)")
    args = ap.parse_args()
    if args.games < 1:
        ap.error("--games must be at least 1")
    accounts = args.account or config.DEFAULT_ACCOUNTS
    for a in accounts:
        if "#" not in a:
            ap.error("write accounts as Name#TAG, got: " + a)

    key = (os.environ.get("RIOT_API_KEY") or getpass.getpass("Riot API key (hidden): ")).strip()
    if not key:
        sys.exit("No key given.")
    api = RiotApi(key, args.platform)
    store = storage.load_accounts()
    try:
        for account in accounts:
            fetch_account(api, store, account, args.platform, args.games)
    except ApiError as e:
        sys.exit(str(e))
    print("\nRaw data is in %s. Next: python -m soloq.analyze" % os.path.abspath(config.RAW_DIR))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nStopped. Run it again to pick up where it left off.")
