# Solo queue analysis

Two steps, kept apart on purpose. No third-party packages. Managed with
[uv](https://docs.astral.sh/uv/), which also installs the right Python for you:

```
uv run python -m soloq.fetch      # 1. data acquisition: Riot API -> data/raw/
uv run python -m soloq.analyze    # 2. data analysis:    data/raw/ -> report
```

Plain `python -m soloq.fetch` works too on any Python 3.8+.

**Fetch** is the only code that talks to Riot. It saves the API responses
unchanged and keeps every game it has seen, so each run adds to your history
and records a rank snapshot. Options: `--games`, `--account NAME#TAG`
(repeatable), `--platform` (default `na1`). It asks for your API key unless
`RIOT_API_KEY` is set.

**Analyze** works offline and can be rerun as often as you like. Filters:
`--role`, `--champion`, `--since YYYY-MM-DD`, `--account`, `--min-games`.
It prints the report and writes `data/games.json` (one record per game) and
`data/report.json` (every number in the report).

| Module | Job |
| --- | --- |
| `soloq/config.py` | accounts, platform, paths |
| `soloq/api.py` | Riot client: rate limits, retries, endpoints |
| `soloq/storage.py` | layout of `data/raw/`, the contract between the steps |
| `soloq/features.py` | one raw game -> one record (pure functions) |
| `soloq/fetch.py` | step 1 |
| `soloq/analyze.py` | step 2: report sections |

To add a stat, add it to the record in `features.py`, then add a row in `analyze.py`.
You never need to download again.

`data/` is git-ignored because the raw files contain other players' names.
Set `SOLOQ_DATA` to keep the data somewhere else.
