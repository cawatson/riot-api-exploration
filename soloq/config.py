"""Settings shared by the fetch and analysis steps."""

import os

# Accounts are never written in the code. fetch takes them from --account, from
# this environment variable ("Name#TAG,Other#TAG"), or from the accounts it has
# already downloaded. A git-ignored .env file is a good place to set it.
ACCOUNTS_ENV = "SOLOQ_ACCOUNTS"
DEFAULT_PLATFORM = os.environ.get("SOLOQ_PLATFORM", "na1")
SOLO_QUEUE = 420

# Riot routes match and account data by region, and rank data by platform.
PLATFORM_REGION = {
    "na1": "americas",
    "br1": "americas",
    "la1": "americas",
    "la2": "americas",
    "euw1": "europe",
    "eun1": "europe",
    "tr1": "europe",
    "ru": "europe",
    "me1": "europe",
    "kr": "asia",
    "jp1": "asia",
    "oc1": "sea",
    "sg2": "sea",
    "tw2": "sea",
    "vn2": "sea",
}

DATA_DIR = os.environ.get("SOLOQ_DATA", "data")
RAW_DIR = os.path.join(DATA_DIR, "raw")
MATCH_DIR = os.path.join(RAW_DIR, "matches")
TIMELINE_DIR = os.path.join(RAW_DIR, "timelines")
ACCOUNTS_FILE = os.path.join(RAW_DIR, "accounts.json")
GAMES_FILE = os.path.join(DATA_DIR, "games.json")
REPORT_FILE = os.path.join(DATA_DIR, "report.json")
