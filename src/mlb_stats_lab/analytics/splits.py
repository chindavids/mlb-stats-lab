import pandas as pd
from sqlalchemy.orm import Session
from sqlalchemy import func
from mlb_stats_lab.db.models import AtBat, Game, Player
from typing import Optional

def get_batter_platoon_splits(db: Session, batter_id: int, season_year: int, before_date: Optional[str] = None) -> pd.DataFrame:
    """
    Calculates a batter's performance (AB, H, HR, K, BB, BA) split by the 
    opposing pitcher's handedness (LHP vs RHP).
    """
    # Join AtBats with the Game (for season/date) and Player (to get pitcher handedness)
    query = db.query(
        Player.throws.label("pitcher_hand"), # Assumes a 'throws' column exists ('L' or 'R')
        AtBat.event_type,
        AtBat.is_at_bat,
        AtBat.is_hit
    ).join(
        Game, AtBat.game_id == Game.espn_id
    ).join(
        Player, AtBat.pitcher_id == Player.espn_id
    ).filter(
        AtBat.batter_id == batter_id,
        Game.season_year == season_year,
        Game.season_type == 2
    )
    # <--- 2. Add this block right after the main filter
    if before_date:
        query = query.filter(Game.date < before_date)

    df_pbp = pd.read_sql(query.statement, db.bind)

    if df_pbp.empty or 'pitcher_hand' not in df_pbp.columns:
        return pd.DataFrame()

    # Feature Engineering
    df_pbp['event_lower'] = df_pbp['event_type'].astype(str).str.lower()
    df_pbp['is_hr'] = df_pbp['event_lower'].str.contains('home run', na=False).astype(int)
    df_pbp['is_k'] = df_pbp['event_lower'].str.contains(r'strikeout|strikes out|struck out', regex=True, na=False).astype(int)
    df_pbp['is_bb'] = df_pbp['event_lower'].str.contains(r'walk|base on balls', regex=True, na=False).astype(int)

    # Clean up empty or null handedness
    df_pbp['pitcher_hand'] = df_pbp['pitcher_hand'].fillna('Unknown').apply(lambda x: x.upper() if x else 'Unknown')

    # Group by Pitcher Handedness
    splits = df_pbp.groupby('pitcher_hand').agg(
        AB=('is_at_bat', 'sum'),
        H=('is_hit', 'sum'),
        HR=('is_hr', 'sum'),
        K=('is_k', 'sum'),
        BB=('is_bb', 'sum')
    ).reset_index()

    splits['BA'] = splits.apply(lambda row: round(row['H'] / row['AB'], 3) if row['AB'] > 0 else 0.0, axis=1)
    
    # Rename column for the UI
    splits.rename(columns={'pitcher_hand': 'vs. Pitcher'}, inplace=True)
    return splits