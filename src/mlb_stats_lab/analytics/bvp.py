import pandas as pd
from sqlalchemy.orm import Session
from sqlalchemy import select
from typing import Optional

from mlb_stats_lab.db.models import AtBat, Player, Game

def get_bvp_matchup(
    db: Session, 
    batter_id: Optional[int] = None, 
    pitcher_id: Optional[int] = None,
    min_pa: int = 1,
    before_date: Optional[str] = None  # <--- 1. Add optional parameter
) -> pd.DataFrame:
    """
    Calculates head-to-head Batter-vs-Pitcher statistics.
    Filters by batter_id, pitcher_id, or both.
    Returns a pandas DataFrame with aggregated BVP metrics.
    """
    # 1. Build the query dynamically
    query = db.query(
        AtBat.batter_id,
        AtBat.pitcher_id,
        AtBat.event_type,
        AtBat.is_at_bat,
        AtBat.is_hit
    )
    
    if batter_id:
        query = query.filter(AtBat.batter_id == batter_id)
    if pitcher_id:
        query = query.filter(AtBat.pitcher_id == pitcher_id)
    
    # <--- 2. Join Game table and filter by date if before_date is passed
    if before_date:
        query = query.join(Game, AtBat.game_id == Game.espn_id).filter(Game.date < before_date)

    # 2. Load into Pandas DataFrame
    df = pd.read_sql(query.statement, db.bind)
    
    if df.empty:
        return pd.DataFrame()

    # 3. Feature Engineering: Parse event_type strings for specific outcomes
    df['event_lower'] = df['event_type'].str.lower()
    
    df['is_hr'] = df['event_lower'].str.contains('home run', na=False).astype(int)
    df['is_k'] = df['event_lower'].str.contains('strikeout', na=False).astype(int)
    df['is_bb'] = df['event_lower'].str.contains('walk', na=False).astype(int)
    df['is_1b'] = df['event_lower'].str.contains('single', na=False).astype(int)
    df['is_3b'] = df['event_lower'].str.contains('triple', na=False).astype(int)
    
    # Isolate doubles (ensure we don't accidentally count "double play" as a double)
    df['is_2b'] = df['event_lower'].apply(
        lambda x: 1 if 'double' in str(x) and 'play' not in str(x) else 0
    )

    # 4. Group by Batter & Pitcher and Aggregate
    bvp = df.groupby(['batter_id', 'pitcher_id']).agg(
        PA=('event_type', 'count'),
        AB=('is_at_bat', 'sum'),
        H=('is_hit', 'sum'),
        HR=('is_hr', 'sum'),
        K=('is_k', 'sum'),
        BB=('is_bb', 'sum'),
        singles=('is_1b', 'sum'),
        doubles=('is_2b', 'sum'),
        triples=('is_3b', 'sum')
    ).reset_index()
    
    # Apply minimum Plate Appearance filter
    bvp = bvp[bvp['PA'] >= min_pa].copy()
    
    if bvp.empty:
        return pd.DataFrame()

    # 5. Calculate Rates (BA, OBP, SLG, OPS)
    bvp['BA'] = (bvp['H'] / bvp['AB']).fillna(0)
    # Approximation of OBP using available parsed events (H + BB / PA)
    bvp['OBP'] = ((bvp['H'] + bvp['BB']) / bvp['PA']).fillna(0)
    bvp['SLG'] = ((bvp['singles'] + 2 * bvp['doubles'] + 3 * bvp['triples'] + 4 * bvp['HR']) / bvp['AB']).fillna(0)
    bvp['OPS'] = bvp['OBP'] + bvp['SLG']
    
    # 6. Map Player Names for Readability
    players = pd.read_sql(db.query(Player.espn_id, Player.full_name).statement, db.bind)
    
    # Merge Batter Names
    bvp = bvp.merge(players, left_on='batter_id', right_on='espn_id', how='left')
    bvp = bvp.rename(columns={'full_name': 'batter_name'}).drop(columns=['espn_id'])
    
    # Merge Pitcher Names
    bvp = bvp.merge(players, left_on='pitcher_id', right_on='espn_id', how='left')
    bvp = bvp.rename(columns={'full_name': 'pitcher_name'}).drop(columns=['espn_id'])
    
    # 7. Reorder columns for output
    final_cols = [
        'batter_name', 'pitcher_name', 'PA', 'AB', 'H', 'HR', 'K', 'BB',
        'BA', 'OBP', 'SLG', 'OPS'
    ]
    
    # Round floats for clean display
    for col in ['BA', 'OBP', 'SLG', 'OPS']:
        bvp[col] = bvp[col].round(3)
        
    return bvp[final_cols].sort_values(by='PA', ascending=False)