import pandas as pd
from datetime import datetime

# Import DB session and ORM models
from mlb_stats_lab.db.session import SessionLocal
from mlb_stats_lab.db.models import Game, GameLineup, Player, Team, AtBat

# Import all analytics modules used in the training pipeline
from mlb_stats_lab.analytics.bvp import get_bvp_matchup
from mlb_stats_lab.analytics.rolling import get_player_recent_form, get_pitcher_recent_form
from mlb_stats_lab.analytics.splits import get_batter_platoon_splits
from mlb_stats_lab.analytics.bullpen import get_late_inning_bullpen_ba
from mlb_stats_lab.analytics.park_factors import get_park_factor


def get_daily_features(target_date: str = None) -> pd.DataFrame:
    """
    Generates a DataFrame of player features for a specific date (YYYYMMDD)
    using the exact same feature engineering logic as the training dataset.
    """
    if target_date is None:
        target_date = datetime.now().strftime("%Y%m%d")

    season_year = int(target_date[:4])
    session = SessionLocal()
    
    try:
        # 1. Fetch scheduled games for target_date
        #games = session.query(Game).filter(Game.date == target_date, Game.status == "STATUS_FINAL").all()
        games = session.query(Game).filter(
            Game.date == target_date,
            Game.status == "STATUS_FINAL"
        ).all()

        if not games:
            print(f"No games found in database for date: {target_date}")
            return pd.DataFrame()
            
        records = []
        
        for game in games:
            # Mirror training data: get park factor for the home team
            park_factor = get_park_factor(game.home_team_id)
            
            # Fetch starting lineups
            lineups = (
                session.query(GameLineup, Player, Team)
                .join(Player, Player.espn_id == GameLineup.player_id)
                .join(Team, Team.espn_id == GameLineup.team_id)
                .filter(GameLineup.game_id == game.espn_id)
                .all()
            )
            
            # Map starting pitchers for home and away teams
            starting_pitchers = {
                entry.GameLineup.team_id: entry.Player
                for entry in lineups if entry.GameLineup.position in ['P', 'SP', '1']
            }

            for lineup_item, batter, team in lineups:
                if lineup_item.position in ['P', 'SP']:
                    continue
                    
                opp_team_id = game.away_team_id if team.espn_id == game.home_team_id else game.home_team_id
                opp_pitcher = starting_pitchers.get(opp_team_id)
                
                # Default to Lineup data
                pitcher_id = opp_pitcher.espn_id if opp_pitcher else None             
                p_name = opp_pitcher.full_name if opp_pitcher else "TBD"
                p_hand = opp_pitcher.throws if opp_pitcher and opp_pitcher.throws else "R"
                
                # NEW FALLBACK: If TBD, check the AtBat table (fixes past games)
                if not pitcher_id:
                    first_ab = session.query(AtBat).filter(
                        AtBat.game_id == game.espn_id, 
                        AtBat.batter_id == batter.espn_id
                    ).first()
                    
                    if first_ab:
                        pitcher_id = first_ab.pitcher_id
                        pit_player = session.query(Player).filter(Player.espn_id == pitcher_id).first()
                        if pit_player:
                            p_name = pit_player.full_name
                            p_hand = pit_player.throws if pit_player.throws else "R"

                # --- Feature Extraction (Matched to build_dataset logic) ---
                
                # 1. Batter vs Pitcher (BVP) BA
                bvp_ba = 0.245
                if pitcher_id:
                    bvp_df = get_bvp_matchup(session, batter_id=batter.espn_id, pitcher_id=pitcher_id, before_date=target_date)
                    if not bvp_df.empty:
                        bvp_ba = float(bvp_df['BA'].iloc[0])
                
                # 2. Batter Recent Form BA (Last 14 Games)
                bat_form_ba = 0.245
                bat_form_df = get_player_recent_form(session, batter.espn_id, season_year, before_date=target_date)
                if not bat_form_df.empty:
                    split_row = bat_form_df[bat_form_df['Split'] == 'Last 14 Games']
                    if split_row.empty: 
                        split_row = bat_form_df.tail(1)
                    bat_form_ba = float(split_row['BA'].iloc[0])
                
                # 3. Pitcher Opponent BA (Last 5 Appearances WHIP conversion)
                pit_opp_ba = 0.245
                if pitcher_id:
                    pit_form_df = get_pitcher_recent_form(session, pitcher_id, season_year, before_date=target_date)
                    if not pit_form_df.empty:
                        split_row = pit_form_df[pit_form_df['Split'] == 'Last 5 App']
                        if split_row.empty: 
                            split_row = pit_form_df.tail(1)
                        pit_opp_ba = min(max(float(split_row['WHIP'].iloc[0]) * 0.18, 0.150), 0.350)
                
                # 4. Platoon Splits BA
                split_ba = 0.245
                splits_df = get_batter_platoon_splits(session, batter.espn_id, season_year, before_date=target_date)
                if not splits_df.empty:
                    split_row = splits_df[splits_df['vs. Pitcher'] == p_hand.upper()]
                    if not split_row.empty: 
                        split_ba = float(split_row['BA'].iloc[0])
                
                # 5. Bullpen BA
                bullpen_ba = get_late_inning_bullpen_ba(session, opp_team_id, season_year, before_date=target_date)
                
                # --- Construct Feature Record ---
                records.append({
                    # Display Metadata (Dropped before model prediction)
                    "game_id": game.espn_id,
                    "game_date": game.date,
                    "player_id": batter.espn_id,  
                    "player_name": batter.full_name,
                    "team": team.abbreviation,
                    "opposing_pitcher": p_name,   
                    
                    # Model Inputs (Strictly ordered to match training data)
                    "bat_form_ba": bat_form_ba,
                    "split_ba": split_ba,
                    "pit_opp_ba": pit_opp_ba,
                    "bullpen_ba": bullpen_ba,
                    "bvp_ba": bvp_ba,
                    "park_factor": park_factor
                })
                
        return pd.DataFrame(records)
        
    finally:
        session.close()