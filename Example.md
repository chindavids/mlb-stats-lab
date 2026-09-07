# MLB Stats Lab

A standalone Python ingestion pipeline that leverages public ESPN API endpoints to populate a local SQLite database using SQLAlchemy. The database schema is fully normalized and optimized for downstream Batter-vs-Pitcher (BVP) and lineup analytics using pandas.

## Setup & Installation

Ensure your local environment variables are configured in `.env` (copied from `.env.example`). Install the package from the project root (where this README.md is probably):

*   Run `pip install -e .` to install the package in editable mode (recommended).
*   If not using editable mode, install dependencies via `pip install -r requirements.txt` and prefix all execution commands with `PYTHONPATH=src`.

## Pipeline Execution

The pipeline is executed via a CLI and should be run in the following phase order to ensure data integrity during historical backfills.

*   **Initialize Database:** `python -m mlb_stats_lab.cli init-db` (Generates the SQLite schema and composite indexes).
*   **Phase 1 - Teams & Rosters:** 
    *   `python -m mlb_stats_lab.cli ingest teams`
    *   `python -m mlb_stats_lab.cli ingest rosters`
*   **Phase 2 - Games:** `python -m mlb_stats_lab.cli ingest games --season <YYYY>` (Populates daily scoreboards and dynamically stubs unlisted players).
*   **Phase 3 - Play-by-Play:** `python -m mlb_stats_lab.cli ingest pbp --season <YYYY>` (Extracts starting lineups and discrete at-bat BVP matchups).
*   **Phase 4 - Season Stats:** `python -m mlb_stats_lab.cli ingest season-stats --season <YYYY>` (Fetches bulk paginated league batting and pitching leaders).
*   **Database Status:** `python -m mlb_stats_lab.cli status` (Displays current row counts across all tables).

## Planned Implementation

*   **Phase 5 - Game Logs (Pending):** `python -m mlb_stats_lab.cli ingest gamelogs --season <YYYY>` — Will batch process per-player game logs with transactional checkpoint tracking to allow for safe pausing and resuming.

# Example sequential backfill loop for 2021-2024
# 2006 2007 2008 2009 2010 2011 2012 2013 2014 2015 2016 2017 2018 2019 2020 2021 2022
# Injested: 2026 2025 2024 2023 2022 2021 2020 2019 - 2005 2004 2003 2002 2001 2000
```bash
for season in 2026 2015 2016 2017 2018 ; do
    echo "Processing Season: $season"
    python3 -m mlb_stats_lab.cli ingest games --season $season
    python3 -m mlb_stats_lab.cli ingest pbp --season $season
    python3 -m mlb_stats_lab.cli ingest season-stats --season $season
    python3 -m mlb_stats_lab.cli ingest gamelogs --season $season
done
```

# Example injest one specific day instead of an entire season
```bash
python3 -m mlb_stats_lab.cli ingest daily --date 20260820
```

# Create a daily report HTML
```bash
python3 -m mlb_stats_lab.cli analyze report
```