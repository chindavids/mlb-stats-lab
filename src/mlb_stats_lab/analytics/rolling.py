import pandas as pd
from sqlalchemy.orm import Session
from typing import Optional
from mlb_stats_lab.db.models import AtBat, Game, PlayerSeasonStat, PlayerGameLog

def get_player_recent_form(db: Session, player_id: int, season_year: int, before_date: Optional[str] = None) -> pd.DataFrame:
    """
    Calculates 7-game, 14-game, and 30-game rolling performance for a batter
    using ingested play-by-play AtBat records, comparing against season totals.
    """
    query = db.query(
        Game.espn_id.label("game_id"),
        Game.date,
        AtBat.event_type,
        AtBat.is_at_bat,
        AtBat.is_hit
    ).join(
        Game, AtBat.game_id == Game.espn_id
    ).filter(
        AtBat.batter_id == player_id,
        Game.season_year == season_year,
        Game.season_type == 2
    )

    # <--- 2. Add this block BEFORE .order_by()
    if before_date:
        query = query.filter(Game.date < before_date)

    query = query.order_by(Game.date.asc())

    df_pbp = pd.read_sql(query.statement, db.bind)

    metrics = []

    if not df_pbp.empty:
        df_pbp['event_lower'] = df_pbp['event_type'].astype(str).str.lower()
        df_pbp['is_hr'] = df_pbp['event_lower'].str.contains('home run', na=False).astype(int)
        df_pbp['is_k'] = df_pbp['event_lower'].str.contains(r'strikeout|strikes out|struck out', regex=True, na=False).astype(int)
        df_pbp['is_bb'] = df_pbp['event_lower'].str.contains(r'walk|base on balls', regex=True, na=False).astype(int)

        game_totals = df_pbp.groupby(['game_id', 'date'], as_index=False).agg(
            AB=('is_at_bat', 'sum'),
            H=('is_hit', 'sum'),
            HR=('is_hr', 'sum'),
            K=('is_k', 'sum'),
            BB=('is_bb', 'sum')
        ).sort_values('date')

        for window in [7, 14, 30]:
            if len(game_totals) >= window:
                window_df = game_totals.tail(window)
            else:
                window_df = game_totals

            ab = int(window_df['AB'].sum())
            hits = int(window_df['H'].sum())
            hr = int(window_df['HR'].sum())
            k = int(window_df['K'].sum())
            bb = int(window_df['BB'].sum())
            ba = hits / ab if ab > 0 else 0.0

            split_label = f"Last {len(window_df)} Games"
            if not any(m['Split'] == split_label for m in metrics):
                metrics.append({
                    "Split": split_label,
                    "AB": ab,
                    "H": hits,
                    "HR": hr,
                    "K": k,
                    "BB": bb,
                    "BA": round(ba, 3)
                })

        total_ab = int(df_pbp['is_at_bat'].sum())
        total_hits = int(df_pbp['is_hit'].sum())
        total_hr = int(df_pbp['is_hr'].sum())
        total_k = int(df_pbp['is_k'].sum())
        total_bb = int(df_pbp['is_bb'].sum())
        total_ba = total_hits / total_ab if total_ab > 0 else 0.0

        metrics.append({
            "Split": f"{season_year} Season Total",
            "AB": total_ab,
            "H": total_hits,
            "HR": total_hr,
            "K": total_k,
            "BB": total_bb,
            "BA": round(total_ba, 3)
        })
    else:
        season_stats = db.query(PlayerSeasonStat).filter(
            PlayerSeasonStat.player_id == player_id,
            PlayerSeasonStat.season_year == season_year
        ).first()

        if season_stats:
            metrics.append({
                "Split": f"{season_year} Season Total",
                "AB": getattr(season_stats, 'at_bats', 0) or 0,
                "H": getattr(season_stats, 'hits', 0) or 0,
                "HR": getattr(season_stats, 'home_runs', 0) or 0,
                "K": getattr(season_stats, 'strikeouts', 0) or 0,
                "BB": getattr(season_stats, 'walks', 0) or 0,
                "BA": round(getattr(season_stats, 'avg', 0.0) or 0.0, 3)
            })

    return pd.DataFrame(metrics)


def _parse_ip(ip_str: str) -> float:
    """Converts baseball innings string (e.g. '5.1' or '5.2') to decimal math (5.333, 5.666)."""
    try:
        if not ip_str or str(ip_str).lower() == 'none': 
            return 0.0
        parts = str(ip_str).split('.')
        full = int(parts[0]) if parts[0] else 0
        part = int(parts[1]) if len(parts) > 1 else 0
        
        # In baseball, .1 means 1/3 of an inning, .2 means 2/3
        return full + (part / 3.0)
    except Exception:
        return 0.0


def get_pitcher_recent_form(db: Session, player_id: int, season_year: int, before_date: Optional[str] = None) -> pd.DataFrame:
    """
    Calculates 3-game, 5-game, and 10-game rolling ERA and WHIP for a pitcher
    using official boxscore game logs, comparing against season totals.
    """
    # Query the official boxscore Game Logs
    query = db.query(
        Game.espn_id.label("game_id"),
        Game.date,
        PlayerGameLog.stats
    ).join(
        Game, PlayerGameLog.game_id == Game.espn_id
    ).filter(
        PlayerGameLog.player_id == player_id,
        Game.season_year == season_year,
        Game.season_type == 2,
        PlayerGameLog.category == 'pitching'
    ).order_by(Game.date.asc())

    logs = db.execute(query.statement).fetchall()

    metrics = []

    if logs:
        game_stats = []
        for row in logs:
            stats = row.stats or {}
            
            # Map ESPN's JSON keys to variables
            ip_str = stats.get('fullInnings.partInnings', '0')
            ip = _parse_ip(ip_str)
            er = int(stats.get('earnedRuns', 0))
            h = int(stats.get('hits', 0))
            bb = int(stats.get('walks', 0))
            k = int(stats.get('strikeouts', 0))
            
            game_stats.append({
                'game_id': row.game_id,
                'date': row.date,
                'IP': ip,
                'ER': er,
                'H': h,
                'BB': bb,
                'K': k
            })

        df_logs = pd.DataFrame(game_stats)

        # Calculate Rolling Windows (Last 3, 5, and 10 Appearances)
        for window in [3, 5, 10]:
            if len(df_logs) >= window:
                window_df = df_logs.tail(window)
            else:
                window_df = df_logs

            total_ip = window_df['IP'].sum()
            total_er = window_df['ER'].sum()
            total_h = window_df['H'].sum()
            total_bb = window_df['BB'].sum()
            total_k = window_df['K'].sum()

            # The formulas for ERA and WHIP
            era = (total_er / total_ip * 9) if total_ip > 0 else 0.0
            whip = ((total_h + total_bb) / total_ip) if total_ip > 0 else 0.0

            split_label = f"Last {len(window_df)} App"
            if not any(m['Split'] == split_label for m in metrics):
                metrics.append({
                    "Split": split_label,
                    "IP": round(total_ip, 1),
                    "H": int(total_h),
                    "ER": int(total_er),
                    "BB": int(total_bb),
                    "K": int(total_k),
                    "ERA": round(era, 2),
                    "WHIP": round(whip, 2)
                })

        # Calculate Season-Long Totals
        total_ip = df_logs['IP'].sum()
        total_er = df_logs['ER'].sum()
        total_h = df_logs['H'].sum()
        total_bb = df_logs['BB'].sum()
        total_k = df_logs['K'].sum()

        era = (total_er / total_ip * 9) if total_ip > 0 else 0.0
        whip = ((total_h + total_bb) / total_ip) if total_ip > 0 else 0.0

        metrics.append({
            "Split": f"{season_year} Season Total",
            "IP": round(total_ip, 1),
            "H": int(total_h),
            "ER": int(total_er),
            "BB": int(total_bb),
            "K": int(total_k),
            "ERA": round(era, 2),
            "WHIP": round(whip, 2)
        })

    return pd.DataFrame(metrics)