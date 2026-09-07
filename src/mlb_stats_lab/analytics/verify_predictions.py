import pandas as pd
import argparse
from datetime import datetime, timedelta
from rich.console import Console
from sqlalchemy import func
from xgboost import XGBClassifier

# Adjust imports to match your project structure
from mlb_stats_lab.db.session import SessionLocal
from mlb_stats_lab.db.models import AtBat
from feature_extraction import get_daily_features
from ml_pipeline import ThresholdXGBClassifier

console = Console()

def verify_yesterdays_picks(target_date: str = None, threshold: float = 0.44):
    if target_date is None:
        # Default to yesterday
        yesterday = datetime.now() - timedelta(days=1)
        target_date = yesterday.strftime("%Y%m%d")

    console.print(f"[cyan]Verifying model predictions for {target_date}...[/cyan]")
    
    # 1. Generate what the model WOULD have predicted yesterday
    df_yesterday = get_daily_features(target_date)
    if df_yesterday.empty:
        console.print("[yellow]No data available to verify for this date.[/yellow]")
        return
        
    meta_cols = ['game_id', 'game_date', 'player_id', 'player_name', 'team', 'opposing_pitcher']
    player_info = df_yesterday[meta_cols]
    X_yesterday = df_yesterday.drop(columns=meta_cols)
    
    # 2. Load the model and make predictions
    base_xgb = XGBClassifier()
    base_xgb.load_model("hit_predictor.json")
    model = ThresholdXGBClassifier(model=base_xgb, threshold=threshold)
    
    predictions = model.predict(X_yesterday)
    probabilities = model.predict_proba(X_yesterday)[:, 1]
    
    # Filter down to the players the model bet on
    results = player_info.copy()
    results['Predicted_Hit'] = predictions
    results['Hit_Probability'] = probabilities
    
    top_picks = results[results['Predicted_Hit'] == 1].copy()
    
    if top_picks.empty:
        console.print(f"[yellow]The model did not confidently predict any hits on {target_date}.[/yellow]")
        return
        
    # 3. Grade the picks against the actual database outcomes
    session = SessionLocal()
    actual_hits_list = []
    
    try:
        for _, row in top_picks.iterrows():
            total_hits = session.query(func.sum(AtBat.is_hit)).filter(
                AtBat.game_id == row['game_id'],
                AtBat.batter_id == row['player_id']
            ).scalar() or 0
            
            actual_hits_list.append(1 if total_hits > 0 else 0)
            
    finally:
        session.close()
        
    top_picks['Actual_Hit'] = actual_hits_list
    top_picks['Result'] = top_picks['Actual_Hit'].apply(lambda x: "✅ HIT" if x == 1 else "❌ MISS")
    
    # Sort for display
    top_picks = top_picks.sort_values(by='Hit_Probability', ascending=False)
    
    # 4. Display Results
    console.print(f"\n[bold]Model Performance on {target_date} (Threshold: {threshold}):[/bold]")
    display_df = top_picks[['player_name', 'team', 'Hit_Probability', 'Result']]
    console.print(display_df.to_string(index=False))
    
    total_bets = len(top_picks)
    wins = top_picks['Actual_Hit'].sum()
    precision = (wins / total_bets) * 100 if total_bets > 0 else 0
    
    console.print(f"\n[bold green]Final Score: {wins} / {total_bets} ({precision:.1f}% Accuracy)[/bold green]")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Verify predictions by ML analysis")
    parser.add_argument("--date", "-d", type=str, help="Default yeterday. Single target date to evaluate (YYYYMMDD)")
    parser.add_argument("--threshold", "-t", type=float, default=0.44, help="Default 0.44. Custom threshold value for model")
    args = parser.parse_args()

    verify_yesterdays_picks(target_date=args.date,threshold=args.threshold)