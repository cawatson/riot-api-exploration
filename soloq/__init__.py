"""Ranked solo queue analysis, in two steps.

    python -m soloq.fetch     data acquisition: Riot API -> data/raw/
    python -m soloq.analyze   data analysis:    data/raw/ -> report

Modules: config (settings), api (Riot client), storage (raw data layout, the
contract between the two steps), features (one game -> one record),
fetch and analyze (the two command-line steps).
"""
