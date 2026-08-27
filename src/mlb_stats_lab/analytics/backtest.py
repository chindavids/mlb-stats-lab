import pandas as pd
from rich.console import Console
from rich.progress import track
from sqlalchemy.orm import Session
from sqlalchemy import func

from mlb_stats_lab.db.session import SessionLocal
from mlb_stats_lab.db.models import Game, AtBat, Player
from mlb_stats_lab.analytics.scoring import calculate_edge_score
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
    
    console.print(f"[cyan]Running backtest for {len(games)} games...[/cyan]")
    
    for game in track(games, description="Simulating historical slate..."):
        season_year = game.season_year
        date_str = game.date
        
        # 1. Get the starting matchups (First PA for each batter) to calculate the Pre-Game Edge
        first_at_bats = db.query(AtBat).filter(AtBat.game_id == game.espn_id).group_by(AtBat.batter_id).all()
        
        for ab in first_at_bats:
            batter_id = ab.batter_id
            pitcher_id = ab.pitcher_id
            
            pitcher = db.query(Player).filter(Player.espn_id == pitcher_id).first()
            p_hand = pitcher.throws if pitcher and pitcher.throws else "R"
            
            # --- CALCULATE EDGE SCORES (Same as before) ---
            bvp_df = get_bvp_matchup(db, batter_id=batter_id, pitcher_id=pitcher_id, before_date=date_str)
            bvp_ops = float(bvp_df['OPS'].iloc[0]) if not bvp_df.empty else 0.720
                
            bat_form_df = get_player_recent_form(db, batter_id, season_year, before_date=date_str)
            bat_form_ops = 0.720
            if not bat_form_df.empty:
                split_row = bat_form_df[bat_form_df['Split'] == 'Last 14 Games']
                if split_row.empty: split_row = bat_form_df.tail(1)
                bat_form_ops = float(split_row['BA'].iloc[0]) * 2.9
                
            pit_form_df = get_pitcher_recent_form(db, pitcher_id, season_year, before_date=date_str)
            pit_form_ops = 0.720
            if not pit_form_df.empty:
                split_row = pit_form_df[pit_form_df['Split'] == 'Last 5 App']
                if split_row.empty: split_row = pit_form_df.tail(1)
                pit_form_ops = float(split_row['WHIP'].iloc[0]) * 0.55
                
            splits_df = get_batter_platoon_splits(db, batter_id, season_year, before_date=date_str)
            split_ops = 0.720
            if not splits_df.empty:
                split_row = splits_df[splits_df['vs. Pitcher'] == p_hand.upper()]
                if not split_row.empty:
                    split_ops = float(split_row['BA'].iloc[0]) * 2.9
                    
            edge = calculate_edge_score(split_ops, pit_form_ops, bat_form_ops, bvp_ops)
            
            # 2. Evaluate Threshold
            if edge >= 65.0:
                total_predictions += 1
                
                # 3. THE FIX: Did this batter get AT LEAST ONE hit in the ENTIRE game?
                total_game_hits = db.query(func.sum(AtBat.is_hit)).filter(
                    AtBat.game_id == game.espn_id,
                    AtBat.batter_id == batter_id
                ).scalar() or 0
                
                if total_game_hits > 0:
                    game_hits_predicted += 1

    if total_predictions > 0:
        accuracy = game_hits_predicted / total_predictions
        console.print(f"\n[bold green]Model Accuracy (1+ Hits in Game): {accuracy:.1%}[/bold green] ({game_hits_predicted}/{total_predictions} correct predictions)")
    else:
        console.print("\n[yellow]No matchups met the Edge Score threshold (65.0+).[/yellow]")
        
    db.close()

if __name__ == "__main__":
    run_regression_test("20260701", "20260801")