"""Step 2: read the downloaded games and report what wins and loses them.

Works offline from data/raw/ (run python -m soloq.fetch first). Writes
data/games.json (one record per game) and data/report.json (every number in
the printed report), so you can dig further in a notebook or spreadsheet.

    python -m soloq.analyze
    python -m soloq.analyze --role jungle --since 2026-11-01
    python -m soloq.analyze --account "Account 2" --champion Viego

Accounts are shown as "Account 1", "Account 2", ... (in the order they were
first downloaded), so the report and its files can be shared. --show-names
prints the real names for your own use.

Win rates come with a 95% range: with 20 games, 60% could easily be anywhere
from about 39% to 78%. Rows marked "few games" are mostly noise.
"""

import argparse
import math
import os
import sys
import time
from collections import defaultdict

from . import config, storage
from .features import EARLY_MINUTES, build_game

SITTING_GAP_MS = 30 * 60000  # a break longer than this starts a new sitting
ROLE_ALIASES = {
    "TOP": "TOP",
    "JUNGLE": "JUNGLE",
    "JG": "JUNGLE",
    "MID": "MIDDLE",
    "MIDDLE": "MIDDLE",
    "ADC": "BOTTOM",
    "BOT": "BOTTOM",
    "BOTTOM": "BOTTOM",
    "SUPPORT": "UTILITY",
    "SUP": "UTILITY",
    "UTILITY": "UTILITY",
}


# --- loading ----------------------------------------------------------------


def account_labels(store, show_names=False):
    """Real account name -> the name used in the report."""
    return {a: a if show_names else "Account %d" % i for i, a in enumerate(store, 1)}


def load_games(store, labels, accounts=None):
    games, missing = [], 0
    for account, entry in store.items():
        if accounts and account not in accounts and labels[account] not in accounts:
            continue
        for match_id in entry.get("match_ids", []):
            match = storage.read_json(storage.match_path(match_id))
            timeline = storage.read_json(storage.timeline_path(match_id))
            if match is None or timeline is None:
                missing += 1
                continue
            game = build_game(match, timeline, entry["puuid"])
            if game:
                game["account"] = labels[account]
                games.append(game)
    games.sort(key=lambda g: g["start_ms"])
    return games, missing


# --- small statistics helpers ----------------------------------------------


def mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def wilson(wins, n, z=1.96):
    """95% range for a win rate: where the true rate plausibly is."""
    if n == 0:
        return 0.0, 0.0
    p = wins / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centre - half), min(1.0, centre + half)


def win_rate(games):
    return sum(g["win"] for g in games) / len(games) if games else None


def num(x, digits=1, signed=False):
    if x is None:
        return "-"
    return ("%+.*f" if signed else "%.*f") % (digits, x)


class Report:
    def __init__(self, min_games):
        self.min_games = min_games
        self.sections = []
        self.highlights = []

    def section(self, title, note=None):
        self.sections.append({"title": title, "note": note, "rows": []})

    def row(self, label, text, **data):
        self.sections[-1]["rows"].append(dict(label=label, text=text, **data))

    def winrate(self, label, games):
        n = len(games)
        if n == 0:
            self.row(label, "no games", games=0)
            return
        wins = sum(g["win"] for g in games)
        lo, hi = wilson(wins, n)
        small = n < self.min_games
        text = "%3d-%-3d %3.0f%%   range %2.0f-%2.0f%%%s" % (
            wins,
            n - wins,
            100 * wins / n,
            100 * lo,
            100 * hi,
            "   few games" if small else "",
        )
        self.row(
            label,
            text,
            games=n,
            wins=wins,
            win_rate=round(wins / n, 3),
            range=[round(lo, 3), round(hi, 3)],
            few_games=small,
        )

    def compare(self, label, getter, games, digits=1, signed=False):
        """Average of a value in wins, in losses, and overall."""
        wins = mean(getter(g) for g in games if g["win"])
        losses = mean(getter(g) for g in games if not g["win"])
        overall = mean(getter(g) for g in games)
        self.row(
            label,
            "%9s %9s %9s"
            % (
                num(wins, digits, signed),
                num(losses, digits, signed),
                num(overall, digits, signed),
            ),
            wins=wins,
            losses=losses,
            all=overall,
        )

    def header(self):
        self.row("", "%9s %9s %9s" % ("wins", "losses", "all"))

    def print(self):
        if self.highlights:
            print("\n== Worth a look ==")
            for h in self.highlights:
                print("  * " + h)
        for s in self.sections:
            print("\n== %s ==" % s["title"])
            if s["note"]:
                print("   " + s["note"])
            for r in s["rows"]:
                print("  %-40s %s" % (r["label"], r["text"]))

    def as_dict(self):
        return {"highlights": self.highlights, "sections": self.sections}


# --- sections ---------------------------------------------------------------


def overview(r, games, store, labels):
    r.section("Overview", "%s to %s" % (games[0]["played"][:10], games[-1]["played"][:10]))
    r.winrate("All games", games)
    accounts = sorted({g["account"] for g in games})
    if len(accounts) > 1:
        for a in accounts:
            r.winrate(a, [g for g in games if g["account"] == a])
    by_label = {label: store[name] for name, label in labels.items()}
    for a in accounts:
        history = by_label.get(a, {}).get("rank_history") or []
        if history:
            now = history[-1]
            text = "%s %s %d LP, season %d-%d" % (
                now["tier"],
                now["division"],
                now["lp"],
                now["wins"],
                now["losses"],
            )
            if len(history) > 1:
                text += "  (first seen %s: %s %s %d LP)" % (
                    history[0]["at"][:10],
                    history[0]["tier"],
                    history[0]["division"],
                    history[0]["lp"],
                )
            r.row("Rank " + a, text, history=history)


def roles_and_champions(r, games):
    groups = defaultdict(list)
    for g in games:
        groups[g["role"]].append(g)
    r.section("By role")
    for role, gs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        r.winrate(role, gs)

    groups = defaultdict(list)
    for g in games:
        groups[g["champion"] + " " + g["role"]].append(g)
    r.section(
        "By champion (%d+ games)" % r.min_games,
        "fewer games than that tell you very little, so they are pooled",
    )
    other = []
    for name, gs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        if len(gs) >= r.min_games:
            r.winrate(name, gs)
        else:
            other += gs
    if other:
        r.winrate("Everything else (%d champions)" % len({g["champion"] for g in other}), other)


def laning(r, games):
    r.section("Laning: you minus your lane opponent", "supports are left out of CS")
    r.header()
    for minute, key, label in (
        ("10", "cs", "CS at 10"),
        ("10", "gold", "Gold at 10"),
        ("15", "gold", "Gold at 15"),
        ("15", "xp", "XP at 15"),
        ("15", "level", "Levels at 15"),
    ):
        gs = [
            g for g in games if g["lane"][minute] and not (key == "cs" and g["role"] == "UTILITY")
        ]
        r.compare(label, lambda g, m=minute, k=key: g["lane"][m][k], gs, signed=True)

    gs = [g for g in games if g["lane"]["15"]]
    r.section("Win rate by lane state at 15 min")
    ahead = [g for g in gs if g["lane"]["15"]["gold"] >= 500]
    behind = [g for g in gs if g["lane"]["15"]["gold"] <= -500]
    even = [g for g in gs if -500 < g["lane"]["15"]["gold"] < 500]
    r.winrate("Ahead 500+ gold", ahead)
    r.winrate("Within 500", even)
    r.winrate("Behind 500+ gold", behind)


def versus_opponent(r, games):
    gs = [g for g in games if g["opponent"]]
    r.section("Whole game: you minus your lane opponent")
    r.header()
    for key, label, scale, digits in (
        ("cs_per_min", "CS per min", 1, 1),
        ("gold_per_min", "Gold per min", 1, 0),
        ("damage_share", "Share of team damage (pts)", 100, 1),
        ("vision_per_min", "Vision per min", 1, 2),
        ("deaths", "Deaths", 1, 1),
    ):
        r.compare(
            label,
            lambda g, k=key, s=scale: (g["me"][k] - g["opponent"][k]) * s,
            gs,
            digits=digits,
            signed=True,
        )


DEATH_KINDS = [
    ("All deaths", lambda d: True),
    ("Before %d min" % EARLY_MINUTES, lambda d: d["min"] < EARLY_MINUTES),
    ("  ganked (enemy jungler involved)", lambda d: d["min"] < EARLY_MINUTES and d["jungler"]),
    ("Killed 1v1 (one champion, no assists)", lambda d: d.get("solo")),
    ("Hit by enemy tower (dive/overstay)", lambda d: d.get("tower_hit")),
    ("Collapsed on (3+ enemies)", lambda d: d["attackers"] >= 3),
    ("No ally within a screen (approx.)", lambda d: d["allies_near"] == 0),
    ("While your team was 1.5k+ gold ahead", lambda d: (d["team_gold_diff"] or 0) >= 1500),
    ("Then lost dragon/baron/etc. <90s", lambda d: d["epic_lost"]),
    ("Then lost a tower/inhib <90s", lambda d: d["objective_lost"] and not d["epic_lost"]),
]


def deaths(r, games):
    r.section("Your deaths, per game")
    r.header()
    rates = {}
    for label, test in DEATH_KINDS:
        r.compare(label, lambda g, t=test: sum(1 for d in g["deaths"] if t(d)), games)
        rates[label] = mean(sum(1 for d in g["deaths"] if test(d)) for g in games)
    isolated = rates["No ally within a screen (approx.)"]
    ganked = rates["  ganked (enemy jungler involved)"]
    if isolated is not None and isolated >= 1.5:
        r.highlights.append(
            "You die with no ally nearby %.1f times a game. Many of these are "
            "side-lane or vision deaths; check where your wards are when you push "
            "alone." % isolated
        )
    if ganked is not None and ganked >= 0.7:
        r.highlights.append(
            "The enemy jungler gets you %.1f times a game before %d min. Track "
            "their start and look at where you are standing when they show up."
            % (ganked, EARLY_MINUTES)
        )


ZONES = [
    "top lane",
    "mid lane",
    "bot lane",
    "river",
    "your jungle",
    "enemy jungle",
    "your base",
    "enemy base",
]


def death_zones(r, games):
    r.section(
        "Where you die, per game",
        "map areas are approximate; x/y for each death " "is in data/games.json",
    )
    r.header()
    for zone in ZONES:
        if any(d.get("zone") == zone for g in games for d in g["deaths"]):
            r.compare(
                zone, lambda g, z=zone: sum(1 for d in g["deaths"] if d.get("zone") == z), games
            )


def leads(r, games):
    r.section("Team gold at 15 min, and what happens to leads")
    gs = [g for g in games if len(g["team_gold_diff"]) > 15]
    r.winrate("Team 2k+ ahead at 15", [g for g in gs if g["team_gold_diff"][15] >= 2000])
    r.winrate("Within 2k at 15", [g for g in gs if -2000 < g["team_gold_diff"][15] < 2000])
    r.winrate("Team 2k+ behind at 15", [g for g in gs if g["team_gold_diff"][15] <= -2000])
    led = [g for g in games if max(d for d in g["team_gold_diff"] if d is not None) >= 3000]
    trailed = [g for g in games if min(d for d in g["team_gold_diff"] if d is not None) <= -3000]
    r.winrate("Led by 3k+ at some point", led)
    r.winrate("Trailed by 3k+ at some point", trailed)
    if len(led) >= r.min_games and win_rate(led) < 0.75:
        lost = sum(not g["win"] for g in led)
        r.highlights.append(
            "You lost %d of %d games where your team led by 3k+. Look at what "
            "happened around objectives and side lanes after the lead in those "
            "games." % (lost, len(led))
        )


def objectives(r, games):
    r.section("Objectives", "these go with winning; taking one does not cause the win by itself")
    for key, label in (
        ("tower", "First tower"),
        ("dragon", "First dragon"),
        ("horde", "Voidgrubs, first"),
        ("riftHerald", "Rift Herald, first"),
        ("baron", "First baron"),
    ):
        have = [g for g in games if key in g["objectives"]]
        if not have:
            continue
        r.winrate(label + ": your team", [g for g in have if g["objectives"][key]["first"] == "us"])
        r.winrate(
            label + ": enemy team", [g for g in have if g["objectives"][key]["first"] == "them"]
        )
    gs = [g for g in games if "dragon" in g["objectives"]]
    r.row(
        "Dragons per game",
        "%s yours, %s theirs"
        % (
            num(mean(g["objectives"]["dragon"]["ours"] for g in gs)),
            num(mean(g["objectives"]["dragon"]["theirs"] for g in gs)),
        ),
    )


def sittings(r, games):
    """Group games into sittings and look for tilt and fatigue."""
    nth, after_win, after_loss, after_two = defaultdict(list), [], [], []
    hours = defaultdict(list)
    prev, index, losses = None, 0, 0
    for g in games:  # sorted by start time, across accounts
        if prev is None or g["start_ms"] - prev["end_ms"] > SITTING_GAP_MS:
            index, losses = 1, 0
        else:
            index += 1
            (after_win if prev["win"] else after_loss).append(g)
            if losses >= 2:
                after_two.append(g)
        nth[min(index, 4)].append(g)
        hour = time.localtime(g["start_ms"] / 1000).tm_hour
        hours[
            (
                "Late night (0-6)"
                if hour < 6
                else (
                    "Morning (6-12)"
                    if hour < 12
                    else "Afternoon (12-18)" if hour < 18 else "Evening (18-24)"
                )
            )
        ].append(g)
        losses = 0 if g["win"] else losses + 1
        prev = g

    r.section("Sittings (a break of %d+ min starts a new one)" % (SITTING_GAP_MS // 60000))
    for i in (1, 2, 3, 4):
        r.winrate("Game %d%s of a sitting" % (i, "+" if i == 4 else ""), nth[i])
    r.winrate("Right after a win", after_win)
    r.winrate("Right after a loss", after_loss)
    r.winrate("After 2+ losses in a row", after_two)
    r.section("Time of day")
    for label in ("Morning (6-12)", "Afternoon (12-18)", "Evening (18-24)", "Late night (0-6)"):
        if hours[label]:
            r.winrate(label, hours[label])

    overall = win_rate(games)
    if len(after_two) >= r.min_games and win_rate(after_two) <= overall - 0.08:
        r.highlights.append(
            "After two losses in a row you win %.0f%% (%d games) against %.0f%% "
            "overall. Stopping after two losses is worth trying."
            % (100 * win_rate(after_two), len(after_two), 100 * overall)
        )
    late = nth[4]
    early = nth[1] + nth[2] + nth[3]
    if len(late) >= r.min_games and win_rate(late) <= win_rate(early) - 0.08:
        r.highlights.append(
            "Your 4th+ game of a sitting wins %.0f%% (%d games) against %.0f%% "
            "for games 1-3." % (100 * win_rate(late), len(late), 100 * win_rate(early))
        )


def wins_vs_losses(r, games):
    def ch(key):
        return lambda g: g["challenges"].get(key)

    roles = {g["role"] for g in games}
    r.section(
        "Your stats in wins vs losses", "this mixes roles; try --role" if len(roles) > 1 else None
    )
    r.header()
    for label, getter, digits in (
        ("CS per min", lambda g: g["me"]["cs_per_min"], 1),
        ("Lane minions by 10 min", ch("laneMinionsFirst10Minutes"), 0),
        ("Gold per min", lambda g: g["me"]["gold_per_min"], 0),
        ("Share of team damage %", lambda g: 100 * g["me"]["damage_share"], 1),
        ("Kill participation %", lambda g: 100 * g["kill_participation"], 0),
        ("Kills", lambda g: g["me"]["kills"], 1),
        ("Deaths", lambda g: g["me"]["deaths"], 1),
        ("Solo kills", ch("soloKills"), 1),
        ("Turret plates you helped take", ch("turretPlatesTaken"), 1),
        ("Max CS lead on lane opponent", ch("maxCsAdvantageOnLaneOpponent"), 0),
        ("Vision score per min", lambda g: g["me"]["vision_per_min"], 2),
        ("Control wards bought", lambda g: g["me"]["control_wards"], 1),
        ("Wards cleared", ch("wardTakedowns"), 1),
        ("Skillshots dodged", ch("skillshotsDodged"), 0),
        ("Game length (min)", lambda g: g["minutes"], 1),
    ):
        r.compare(label, getter, games, digits=digits)


def teammates(r, games):
    r.section(
        "Deaths per player per game",
        "a sanity check: over many games your teammates and enemies even out, "
        "and you are the only constant",
    )
    for side in ("me", "ally", "enemy"):
        group = [p for g in games for p in g["players"] if p["side"] == side]
        r.row(
            {"me": "You", "ally": "Teammates", "enemy": "Enemies"}[side],
            "%.1f   (%.1f before 15 min)"
            % (mean(p["deaths"] for p in group), mean(p["deaths_before_15"] for p in group)),
        )


# --- main -------------------------------------------------------------------


def main():
    ap = argparse.ArgumentParser(description="Analyze downloaded solo queue games.")
    ap.add_argument(
        "--account",
        action="append",
        metavar="ACCOUNT",
        help='only these accounts: "Account 1" or Name#TAG',
    )
    ap.add_argument("--role", help="top, jungle, mid, adc or support")
    ap.add_argument("--champion", help="only games on this champion")
    ap.add_argument("--since", metavar="YYYY-MM-DD", help="only games on or after this date")
    ap.add_argument(
        "--min-games",
        type=int,
        default=10,
        help="fewer games than this are flagged as noise (default 10)",
    )
    ap.add_argument(
        "--show-names",
        action="store_true",
        help="show real account names instead of Account 1, 2, ...",
    )
    args = ap.parse_args()

    store = storage.load_accounts()
    if not store:
        sys.exit("No downloaded games in %s. Run python -m soloq.fetch first." % config.RAW_DIR)
    labels = account_labels(store, args.show_names)
    games, missing = load_games(store, labels, args.account)
    if missing:
        print(
            "%d games are listed but not fully downloaded; run fetch again to finish them."
            % missing
        )
    if args.role:
        role = ROLE_ALIASES.get(args.role.upper())
        if not role:
            ap.error("unknown role: " + args.role)
        games = [g for g in games if g["role"] == role]
    if args.champion:
        games = [g for g in games if g["champion"].lower() == args.champion.lower()]
    if args.since:
        games = [g for g in games if g["played"][:10] >= args.since]
    if not games:
        sys.exit("No solo queue games match.")

    r = Report(args.min_games)
    overview(r, games, store, labels)
    roles_and_champions(r, games)
    laning(r, games)
    versus_opponent(r, games)
    deaths(r, games)
    death_zones(r, games)
    leads(r, games)
    objectives(r, games)
    sittings(r, games)
    wins_vs_losses(r, games)
    teammates(r, games)
    r.print()

    filters = {k: v for k, v in vars(args).items() if v and k not in ("min_games", "show_names")}
    if args.account:  # never write real names to the output files unless asked to
        filters["account"] = [labels.get(a, a) for a in args.account]
    storage.write_json(config.GAMES_FILE, {"filters": filters, "games": games})
    storage.write_json(
        config.REPORT_FILE, dict(r.as_dict(), filters=filters, games=len(games)), compact=False
    )
    print(
        "\nSaved %s and %s"
        % (os.path.abspath(config.GAMES_FILE), os.path.abspath(config.REPORT_FILE))
    )


if __name__ == "__main__":
    main()
