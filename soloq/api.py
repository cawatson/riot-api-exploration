"""A small Riot API client: rate limiting, retries and the few endpoints we use."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .config import PLATFORM_REGION, SOLO_QUEUE

PAUSE = 1.25  # seconds between calls; stays under a dev key's 100 calls per 2 minutes
TRIES = 6


class NotFound(Exception):
    pass


class ApiError(Exception):
    pass


class RiotApi:
    def __init__(self, key, platform):
        region = PLATFORM_REGION[platform]
        self.key = key
        self.platform_host = "https://%s.api.riotgames.com" % platform
        self.region_host = "https://%s.api.riotgames.com" % region
        # account-v1 is not served from "sea"; any region can look up any account.
        self.account_host = "https://%s.api.riotgames.com" % (
            "asia" if region == "sea" else region)
        self.last = 0.0

    def get(self, url):
        for attempt in range(TRIES):
            wait = PAUSE - (time.monotonic() - self.last)
            if wait > 0:
                time.sleep(wait)
            self.last = time.monotonic()
            req = urllib.request.Request(
                url, headers={"X-Riot-Token": self.key, "User-Agent": "soloq-export/2.0"})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return json.load(resp)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    raise NotFound(url)
                if e.code in (401, 403):
                    raise ApiError("Riot rejected the key (HTTP %d). Development keys "
                                   "expire after 24 hours, so you may need a new one." % e.code)
                if e.code == 429:
                    delay = int(e.headers.get("Retry-After") or 10) + 1
                    print("  rate limited, waiting %ds" % delay)
                    time.sleep(delay)
                elif e.code >= 500:
                    time.sleep(2 ** attempt)
                else:
                    raise ApiError("Riot API error: HTTP %d on %s" % (e.code, url))
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                print("  network problem (%s), retrying" % e)
                time.sleep(2 ** attempt)
        raise ApiError("Gave up after %d tries. Run it again later; "
                       "finished downloads are kept." % TRIES)

    def puuid(self, name, tag):
        return self.get(self.account_host + "/riot/account/v1/accounts/by-riot-id/%s/%s" % (
            urllib.parse.quote(name, safe=""), urllib.parse.quote(tag, safe="")))["puuid"]

    def solo_rank(self, puuid):
        entries = self.get(self.platform_host + "/lol/league/v4/entries/by-puuid/" + puuid)
        return next((e for e in entries if e.get("queueType") == "RANKED_SOLO_5x5"), None)

    def match_ids(self, puuid, wanted):
        """Newest first, solo queue only."""
        ids = []
        while len(ids) < wanted:
            count = min(100, wanted - len(ids))
            page = self.get(self.region_host + "/lol/match/v5/matches/by-puuid/%s/ids"
                            "?queue=%d&start=%d&count=%d" % (puuid, SOLO_QUEUE, len(ids), count))
            ids += page
            if len(page) < count:
                break
        return ids

    def match(self, match_id):
        return self.get(self.region_host + "/lol/match/v5/matches/" + match_id)

    def timeline(self, match_id):
        return self.get(self.region_host + "/lol/match/v5/matches/%s/timeline" % match_id)
