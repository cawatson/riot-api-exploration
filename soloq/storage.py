"""Where the raw data lives on disk. This is the contract between the layers.

data/raw/accounts.json      per account: puuid, platform, match ids, rank history
data/raw/matches/<id>.json  match-v5 response, unchanged
data/raw/timelines/<id>.json  match-v5 timeline response, unchanged

fetch.py only writes here; analyze.py only reads here. Raw files contain other
players' names, so data/ is git-ignored.
"""

import json
import os

from . import config


def match_path(match_id):
    return os.path.join(config.MATCH_DIR, match_id + ".json")


def timeline_path(match_id):
    return os.path.join(config.TIMELINE_DIR, match_id + ".json")


def read_json(path):
    """The file's data, or None if it is missing or half-written."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def write_json(path, data, compact=True):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        if compact:
            json.dump(data, f, separators=(",", ":"))
        else:
            json.dump(data, f, indent=1)
    os.replace(tmp, path)


def load_accounts():
    return read_json(config.ACCOUNTS_FILE) or {}


def save_accounts(accounts):
    write_json(config.ACCOUNTS_FILE, accounts, compact=False)
