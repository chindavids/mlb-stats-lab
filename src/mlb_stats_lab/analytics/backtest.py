import pandas as pd
from rich.console import Console
from rich.progress import track
from sqlalchemy.orm import Session
from sqlalchemy import func

from mlb_stats_lab.db.session import SessionLocal
from mlb_stats_lab.db.models import Game, AtBat, Player, GameLineup
from mlb_stats_lab.analytics.scoring import calculate_hit_edge_score
from mlb_stats_lab.analytics.bvp import get_bvp_matchup
from mlb_stats_lab.analytics.rolling import get_player_recent_form, get_pitcher_recent_form
from mlb_stats_lab.analytics.splits import get_batter_platoon_splits

console = Console()

def run_regression_test(start_date: str, end_date: str):
    db = SessionLocal()
    
    games = db.query(Game).filter(
        Game.date >= start_date, 
        Game.date <= end_date,
        Game.status == "STATUS_FINAL"
    ).all()
    
    if not games:
        console.print(f"[yellow]No finalized games found between {start_date} and {end_date}.[/yellow]")
        db.close()
        return

    total_predictions = 0
    game_hits_predicted = 0
    
    console.print(f"[cyan]Running Top-of-Order Contact Model Backtest for {len(games)} games...[/cyan]")
    
    for game in track(games, description="Simulating historical slate..."):
        season_year = game.season_year
        date_str = game.date
        
        # 1. Fetch only top-of-the-order batters (Batting Order 1 through 4)
        top_lineup = db.query(GameLineup).filter(
            GameLineup.game_id == game.espn_id,
            GameLineup.batting_order <= 4
        ).all()
        
        # Fallback to first at-bats if lineup data isn't present
        if top_lineup:
            target_batter_ids = [lu.player_id for lu in top_lineup]
        else:
            first_abs = db.query(AtBat).filter(AtBat.game_id == game.espn_id).group_by(AtBat.batter_id).all()
            target_batter_ids = [ab.batter_id for ab in first_abs]
            
        for batter_id in target_batter_ids:
            # Get the starting pitcher faced by this batter in their first AB
            first_ab = db.query(AtBat).filter(
                AtBat.game_id == game.espn_id, 
                AtBat.batter_id == batter_id
            ).first()
            
            if not first_ab:
                continue
                
            pitcher_id = first_ab.pitcher_id
            
            pitcher = db.query(Player).filter(Player.espn_id == pitcher_id).first()
            p_hand = pitcher.throws if pitcher and pitcher.throws else "R"
            
            # --- 1. BVP Batting Average ---
            bvp_df = get_bvp_matchup(db, batter_id=batter_id, pitcher_id=pitcher_id, before_date=date_str)
            bvp_ba = float(bvp_df['BA'].iloc[0]) if not bvp_df.empty else 0.245
                
            # --- 2. Batter Recent Form BA (Last 14 Games) ---
            bat_form_df = get_player_recent_form(db, batter_id, season_year, before_date=date_str)
            bat_form_ba = 0.245
            if not bat_form_df.empty:
                split_row = bat_form_df[bat_form_df['Split'] == 'Last 14 Games']
                if split_row.empty: 
                    split_row = bat_form_df.tail(1)
                bat_form_ba = float(split_row['BA'].iloc[0])
                
            # --- 3. Pitcher Opponent BA Approximation ---
            pit_form_df = get_pitcher_recent_form(db, pitcher_id, season_year, before_date=date_str)
            pit_opp_ba = 0.245
            if not pit_form_df.empty:
                split_row = pit_form_df[pit_form_df['Split'] == 'Last 5 App']
                if split_row.empty: 
                    split_row = pit_form_df.tail(1)
                whip = float(split_row['WHIP'].iloc[0])
                pit_opp_ba = min(max(whip * 0.18, 0.150), 0.350)
                
            # --- 4. Platoon Split BA ---
            splits_df = get_batter_platoon_splits(db, batter_id, season_year, before_date=date_str)
            split_ba = 0.245
            if not splits_df.empty:
                split_row = splits_df[splits_df['vs. Pitcher'] == p_hand.upper()]
                if not split_row.empty:
                    split_ba = float(split_row['BA'].iloc[0])
                    
            # Compute Hit Edge Score
            edge = calculate_hit_edge_score(bat_form_ba, split_ba, pit_opp_ba, bvp_ba)
            
            # Raise Threshold to 60.0+ for high-confidence picks
            if edge >= 60.0:
                total_predictions += 1
                
                # Check if batter achieved 1+ hits in the full game
                total_game_hits = db.query(func.sum(AtBat.is_hit)).filter(
                    AtBat.game_id == game.espn_id,
                    AtBat.batter_id == batter_id
                ).scalar() or 0
                
                if total_game_hits > 0:
                    game_hits_predicted += 1

    if total_predictions > 0:
        accuracy = game_hits_predicted / total_predictions
        console.print(f"\n[bold green]High-Volume Contact Model Accuracy (1+ Hits): {accuracy:.1%}[/bold green] ({game_hits_predicted}/{total_predictions} correct predictions)")
    else:
        console.print("\n[yellow]No matchups met the elevated Edge Score threshold.[/yellow]")
        
    db.close()

if __name__ == "__main__":
    run_regression_test("20260701", "20260801")