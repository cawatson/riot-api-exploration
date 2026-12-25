"""Turn one raw match and its timeline into a record about your own play.

Pure functions: no network, no files. Everything the analysis knows about a
game comes from build_game(), so a new stat starts here. Other players appear
only by role and champion, never by name.
"""
import math
import time
from collections import defaultdict

from .config import SOLO_QUEUE

NEARBY = 1500                # map units, roughly one screen: "an ally was close"
OBJECTIVE_WINDOW_MS = 90000  # a death this soon before an enemy objective probably cost it
EARLY_MINUTES = 14           # laning phase; tower plates fall at 14:00
EPIC_MONSTERS = {"DRAGON", "RIFTHERALD", "BARON_NASHOR", "HORDE", "ATAKHAN"}

# Riot computes these per player in match-v5 "challenges".
CHALLENGE_KEYS = [
    "soloKills", "laneMinionsFirst10Minutes", "maxCsAdvantageOnLaneOpponent",
    "maxLevelLeadLaneOpponent", "turretPlatesTaken", "skillshotsDodged", "skillshotsHit",
    "wardTakedowns", "controlWardsPlaced", "damagePerMinute", "visionScorePerMinute",
]
OBJECTIVE_KEYS = ["tower", "dragon", "riftHerald", "horde", "baron", "inhibitor", "atakhan"]


def build_game(match, timeline, puuid):
    """A dict describing the game from this player's side, or None for remakes and other queues."""
    info = match["info"]
    if info.get("queueId") != SOLO_QUEUE:
        return None
    me = next((p for p in info["participants"] if p["puuid"] == puuid), None)
    if me is None or me.get("gameEndedInEarlySurrender") or info["gameDuration"] < 300:
        return None
    return _Game(match, timeline, me).record()


def _distance(a, b):
    return math.hypot(a["x"] - b["x"], a["y"] - b["y"])


class _Game:
    def __init__(self, match, timeline, me):
        self.match_id = match["metadata"]["matchId"]
        self.info = info = match["info"]
        self.frames = timeline["info"]["frames"]
        self.me = me
        self.by_id = {p["participantId"]: p for p in info["participants"]}
        self.my_id, self.my_team = me["participantId"], me["teamId"]
        self.allies = [i for i, p in self.by_id.items() if p["teamId"] == self.my_team and i != self.my_id]
        self.enemies = [i for i, p in self.by_id.items() if p["teamId"] != self.my_team]
        self.minutes = info["gameDuration"] / 60
        role = me.get("teamPosition") or ""
        self.role = role or "UNKNOWN"
        self.opponent = self._enemy_in(role) if role else None
        self.enemy_jungler = self._enemy_in("JUNGLE")
        self.team_damage = defaultdict(int)
        self.team_kills = defaultdict(int)
        for p in info["participants"]:
            self.team_damage[p["teamId"]] += p["totalDamageDealtToChampions"]
            self.team_kills[p["teamId"]] += p["kills"]
        self.kills, self.objective_events = self._read_events()

    def _enemy_in(self, role):
        return next((i for i in self.enemies if self.by_id[i].get("teamPosition") == role), None)

    def _read_events(self):
        kills, objectives = [], []
        for frame in self.frames:
            for ev in frame.get("events", []):
                kind = ev.get("type")
                if kind == "CHAMPION_KILL" and ev.get("victimId") in self.by_id:
                    kills.append(ev)
                elif kind == "ELITE_MONSTER_KILL":
                    objectives.append({"ms": ev.get("timestamp", 0), "what": ev.get("monsterType"),
                                       "by": "us" if ev.get("killerTeamId") == self.my_team else "them"})
                elif kind == "BUILDING_KILL":
                    # teamId is the team that lost the building
                    objectives.append({"ms": ev.get("timestamp", 0), "what": ev.get("buildingType"),
                                       "by": "them" if ev.get("teamId") == self.my_team else "us"})
        return kills, objectives

    # --- timeline helpers -------------------------------------------------

    def _frame(self, minute, pid):
        if minute >= len(self.frames):
            return None
        return self.frames[minute]["participantFrames"].get(str(pid))

    def _team_gold_diff(self, minute):
        if minute >= len(self.frames):
            return None
        pf = self.frames[minute]["participantFrames"]
        return sum(pf[str(i)]["totalGold"] * (1 if i == self.my_id or i in self.allies else -1)
                   for i in self.by_id)

    def _position(self, pid, ms):
        """Position at a moment, interpolated between the once-a-minute frames (approximate)."""
        last = len(self.frames) - 1
        i = min(int(ms // 60000), last)
        j = min(i + 1, last)
        a = (self._frame(i, pid) or {}).get("position")
        b = (self._frame(j, pid) or {}).get("position")
        if not a or not b:
            return a or b
        ta, tb = self.frames[i].get("timestamp", i * 60000), self.frames[j].get("timestamp", j * 60000)
        t = 0.0 if tb == ta else max(0.0, min(1.0, (ms - ta) / (tb - ta)))
        return {"x": a["x"] + (b["x"] - a["x"]) * t, "y": a["y"] + (b["y"] - a["y"]) * t}

    def _lane(self, minute):
        """Me minus my lane opponent at a minute mark."""
        if self.opponent is None:
            return None
        a, b = self._frame(minute, self.my_id), self._frame(minute, self.opponent)
        if not a or not b:
            return None

        def cs(f):
            return f.get("minionsKilled", 0) + f.get("jungleMinionsKilled", 0)

        return {"gold": a["totalGold"] - b["totalGold"], "cs": cs(a) - cs(b),
                "xp": a.get("xp", 0) - b.get("xp", 0), "level": a.get("level", 0) - b.get("level", 0)}

    # --- per-player summaries --------------------------------------------

    def _basics(self, p):
        cs = p["totalMinionsKilled"] + p["neutralMinionsKilled"]
        return {
            "kills": p["kills"], "deaths": p["deaths"], "assists": p["assists"],
            "cs_per_min": round(cs / self.minutes, 2),
            "gold_per_min": round(p["goldEarned"] / self.minutes, 1),
            "damage_share": round(p["totalDamageDealtToChampions"] / max(self.team_damage[p["teamId"]], 1), 3),
            "vision_per_min": round(p.get("visionScore", 0) / self.minutes, 2),
            "control_wards": p.get("visionWardsBoughtInGame", 0),
            "wards_placed": p.get("wardsPlaced", 0),
            "wards_killed": p.get("wardsKilled", 0),
        }

    def _objectives(self):
        teams = {t["teamId"]: t.get("objectives", {}) for t in self.info.get("teams", [])}
        ours = teams.get(self.my_team, {})
        theirs = next((o for t, o in teams.items() if t != self.my_team), {})
        out = {}
        for key in OBJECTIVE_KEYS:
            if key not in ours:
                continue
            o, t = ours[key], theirs.get(key, {})
            out[key] = {"first": "us" if o.get("first") else "them" if t.get("first") else None,
                        "ours": o.get("kills", 0), "theirs": t.get("kills", 0)}
        return out

    def _my_deaths(self):
        deaths = []
        for ev in self.kills:
            if ev["victimId"] != self.my_id:
                continue
            ms = ev.get("timestamp", 0)
            involved = {ev.get("killerId")} | set(ev.get("assistingParticipantIds", []))
            involved |= {d.get("participantId") for d in ev.get("victimDamageReceived", [])}
            attackers = [i for i in self.enemies if i in involved]
            where = ev.get("position")
            near = None
            if where:
                near = 0
                for ally in self.allies:
                    pos = self._position(ally, ms)
                    if pos and _distance(pos, where) <= NEARBY:
                        near += 1
            lost = next((o["what"] for o in self.objective_events
                         if o["by"] == "them" and 0 <= o["ms"] - ms <= OBJECTIVE_WINDOW_MS), None)
            deaths.append({
                "min": round(ms / 60000, 1),
                "attackers": len(attackers),
                "jungler": self.enemy_jungler in attackers,
                "lane_opponent": self.opponent is not None and self.opponent in attackers,
                "allies_near": near,
                "team_gold_diff": self._team_gold_diff(int(ms // 60000)),
                "objective_lost": lost,
                "epic_lost": lost in EPIC_MONSTERS,
            })
        return deaths

    def record(self):
        me, info = self.me, self.info
        start = info.get("gameStartTimestamp") or info["gameCreation"]
        end = info.get("gameEndTimestamp") or start + info["gameDuration"] * 1000
        opp = self.by_id.get(self.opponent)
        early_deaths = defaultdict(int)
        for ev in self.kills:
            if ev.get("timestamp", 0) < 15 * 60000:
                early_deaths[ev["victimId"]] += 1
        challenges = me.get("challenges") or {}
        return {
            "id": self.match_id,
            "start_ms": start,
            "end_ms": end,
            "played": time.strftime("%Y-%m-%d %H:%M", time.localtime(start / 1000)),
            "patch": ".".join(info["gameVersion"].split(".")[:2]),
            "minutes": round(self.minutes, 1),
            "win": bool(me["win"]),
            "champion": me["championName"],
            "role": self.role,
            "opponent_champion": opp["championName"] if opp else None,
            "kill_participation": round((me["kills"] + me["assists"]) / max(self.team_kills[self.my_team], 1), 2),
            "me": self._basics(me),
            "opponent": self._basics(opp) if opp else None,
            "challenges": {k: challenges.get(k) for k in CHALLENGE_KEYS},
            "lane": {"10": self._lane(10), "15": self._lane(15)},
            "team_gold_diff": [self._team_gold_diff(m) for m in range(len(self.frames))],
            "objectives": self._objectives(),
            "deaths": self._my_deaths(),
            "players": [{
                "side": "me" if i == self.my_id else "ally" if i in self.allies else "enemy",
                "role": p.get("teamPosition"),
                "champion": p["championName"],
                "deaths": p["deaths"],
                "deaths_before_15": early_deaths[i],
            } for i, p in self.by_id.items()],
        }
