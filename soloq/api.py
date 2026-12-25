"""A small Riot API client: rate limiting, retries and the few endpoints we use."""

import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .config import PLATFORM_REGION, SOLO_QUEUE

TRIES = 6
# A development key's app limits: 20 calls per second and 100 per 2 minutes.
# Riot reports the real limits in each response, and those replace these.
DEFAULT_LIMITS = [(20, 1.0), (100, 120.0)]
MARGIN = 0.1  # seconds of slack, since Riot starts its clock when a call arrives


class NotFound(Exception):
    pass


class ApiError(Exception):
    pass


def parse_limits(header):
    """'20:1,100:120' -> [(20, 1.0), (100, 120.0)]"""
    out = []
    for part in (header or "").split(","):
        count, _, seconds = part.strip().partition(":")
        if count.isdigit() and seconds.isdigit():
            out.append((int(count), float(seconds)))
    return out


class RateLimiter:
    """Sliding windows: makes calls as fast as every window allows, and no faster.

    Riot's limits apply per routing host, so the client keeps one of these per host.
    """

    def __init__(self, limits=None, clock=time.monotonic, sleep=time.sleep):
        self.limits = list(limits or DEFAULT_LIMITS)
        self.calls = []  # send times, oldest first
        self.clock, self.sleep = clock, sleep

    def wait(self):
        while True:
            now = self.clock()
            longest = max(seconds for _, seconds in self.limits)
            self.calls = [t for t in self.calls if now - t < longest + MARGIN]
            delay = 0.0
            for limit, seconds in self.limits:
                recent = [t for t in self.calls if now - t < seconds + MARGIN]
                if len(recent) >= limit:
                    delay = max(delay, recent[-limit] + seconds + MARGIN - now)
            if delay <= 0:
                self.calls.append(now)
                return
            self.sleep(delay)

    def update(self, headers):
        """Take Riot's limits, and its counts, which include calls made by earlier runs."""
        limits = parse_limits(headers.get("X-App-Rate-Limit"))
        if limits:
            self.limits = limits
        now = self.clock()
        for count, seconds in parse_limits(headers.get("X-App-Rate-Limit-Count")):
            mine = sum(1 for t in self.calls if now - t < seconds)
            if count > mine:
                # Calls we did not make (another run). Count them as just made: the safe side.
                self.calls.extend([now] * (count - mine))
                self.calls.sort()


class RiotApi:
    def __init__(self, key, platform):
        region = PLATFORM_REGION[platform]
        self.key = key
        self.platform_host = "https://%s.api.riotgames.com" % platform
        self.region_host = "https://%s.api.riotgames.com" % region
        # account-v1 is not served from "sea"; any region can look up any account.
        self.account_host = "https://%s.api.riotgames.com" % ("asia" if region == "sea" else region)
        self.limiters = {}

    def get(self, url):
        host = urllib.parse.urlsplit(url).netloc
        limiter = self.limiters.setdefault(host, RateLimiter())
        for attempt in range(TRIES):
            limiter.wait()
            req = urllib.request.Request(
                url, headers={"X-Riot-Token": self.key, "User-Agent": "soloq-export/2.0"}
            )
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    limiter.update(resp.headers)
                    return json.load(resp)
            except urllib.error.HTTPError as e:
                if e.headers:
                    limiter.update(e.headers)
                if e.code == 404:
                    raise NotFound(url)
                if e.code in (401, 403):
                    raise ApiError(
                        "Riot rejected the key (HTTP %d). Development keys "
                        "expire after 24 hours, so you may need a new one." % e.code
                    )
                if e.code == 429:
                    delay = int(e.headers.get("Retry-After") or 10) + 1
                    print("  rate limited, waiting %ds" % delay)
                    time.sleep(delay)
                elif e.code >= 500:
                    time.sleep(2**attempt)
                else:
                    raise ApiError("Riot API error: HTTP %d on %s" % (e.code, url))
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                print("  network problem (%s), retrying" % e)
                time.sleep(2**attempt)
        raise ApiError(
            "Gave up after %d tries. Run it again later; finished downloads are kept." % TRIES
        )

    def puuid(self, name, tag):
        return self.get(
            self.account_host
            + "/riot/account/v1/accounts/by-riot-id/%s/%s"
            % (urllib.parse.quote(name, safe=""), urllib.parse.quote(tag, safe=""))
        )["puuid"]

    def solo_rank(self, puuid):
        entries = self.get(self.platform_host + "/lol/league/v4/entries/by-puuid/" + puuid)
        return next((e for e in entries if e.get("queueType") == "RANKED_SOLO_5x5"), None)

    def match_ids(self, puuid, wanted):
        """Newest first, solo queue only."""
        ids = []
        while len(ids) < wanted:
            count = min(100, wanted - len(ids))
            page = self.get(
                self.region_host + "/lol/match/v5/matches/by-puuid/%s/ids"
                "?queue=%d&start=%d&count=%d" % (puuid, SOLO_QUEUE, len(ids), count)
            )
            ids += page
            if len(page) < count:
                break
        return ids

    def match(self, match_id):
        return self.get(self.region_host + "/lol/match/v5/matches/" + match_id)

    def timeline(self, match_id):
        return self.get(self.region_host + "/lol/match/v5/matches/%s/timeline" % match_id)
