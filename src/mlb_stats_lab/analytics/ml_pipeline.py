import argparse
import pandas as pd
import xgboost as xgb
from sklearn.model_selection import train_test_split
from sklearn.metrics import accuracy_score, precision_score, classification_report
from rich.console import Console
from rich.progress import track
from sqlalchemy.orm import Session
from sqlalchemy import func

from mlb_stats_lab.db.session import SessionLocal
from mlb_stats_lab.db.models import Game, AtBat, Player, GameLineup
from mlb_stats_lab.analytics.bvp import get_bvp_matchup
from mlb_stats_lab.analytics.rolling import get_player_recent_form, get_pitcher_recent_form
from mlb_stats_lab.analytics.splits import get_batter_platoon_splits
from mlb_stats_lab.analytics.bullpen import get_late_inning_bullpen_ba
from mlb_stats_lab.analytics.park_factors import get_park_factor

console = Console()

DATASET_PATH = "ml_dataset.csv"

def build_dataset(start_date: str, end_date: str):
    """Generates a CSV dataset of historical features and actual hit outcomes."""
    db = SessionLocal()
    games = db.query(Game).filter(
        Game.date >= start_date, Game.date <= end_date, Game.status == "STATUS_FINAL"
    ).all()
    
    if not games:
        console.print(f"[yellow]No finalized games found between {start_date} and {end_date}.[/yellow]")
        db.close()
        return

    dataset = []
    
    console.print(f"[cyan]Extracting ML features from {len(games)} games...[/cyan]")
    for game in track(games, description="Building dataset..."):
        season_year = game.season_year
        date_str = game.date
        park_factor = get_park_factor(game.home_team_id)
        
        top_lineup = db.query(GameLineup).filter(
            GameLineup.game_id == game.espn_id, GameLineup.batting_order <= 4
        ).all()
        
        target_batter_ids = [lu.player_id for lu in top_lineup] if top_lineup else []
        if not target_batter_ids:
            first_abs = db.query(AtBat).filter(AtBat.game_id == game.espn_id).group_by(AtBat.batter_id).all()
            target_batter_ids = [ab.batter_id for ab in first_abs]
            
        for batter_id in target_batter_ids:
            first_ab = db.query(AtBat).filter(AtBat.game_id == game.espn_id, AtBat.batter_id == batter_id).first()
            if not first_ab: continue
            
            pitcher_id = first_ab.pitcher_id
            pitcher = db.query(Player).filter(Player.espn_id == pitcher_id).first()
            p_hand = pitcher.throws if pitcher and pitcher.throws else "R"
            
            # --- Feature Extraction ---
            bvp_df = get_bvp_matchup(db, batter_id=batter_id, pitcher_id=pitcher_id, before_date=date_str)
            bvp_ba = float(bvp_df['BA'].iloc[0]) if not bvp_df.empty else 0.245
                
            bat_form_df = get_player_recent_form(db, batter_id, season_year, before_date=date_str)
            bat_form_ba = 0.245
            if not bat_form_df.empty:
                split_row = bat_form_df[bat_form_df['Split'] == 'Last 14 Games']
                if split_row.empty: split_row = bat_form_df.tail(1)
                bat_form_ba = float(split_row['BA'].iloc[0])
                
            pit_form_df = get_pitcher_recent_form(db, pitcher_id, season_year, before_date=date_str)
            pit_opp_ba = 0.245
            if not pit_form_df.empty:
                split_row = pit_form_df[pit_form_df['Split'] == 'Last 5 App']
                if split_row.empty: split_row = pit_form_df.tail(1)
                pit_opp_ba = min(max(float(split_row['WHIP'].iloc[0]) * 0.18, 0.150), 0.350)
                
            splits_df = get_batter_platoon_splits(db, batter_id, season_year, before_date=date_str)
            split_ba = 0.245
            if not splits_df.empty:
                split_row = splits_df[splits_df['vs. Pitcher'] == p_hand.upper()]
                if not split_row.empty: split_ba = float(split_row['BA'].iloc[0])
                
            opp_team_id = game.home_team_id if first_ab.batter_id != game.home_team_id else game.away_team_id
            bullpen_ba = get_late_inning_bullpen_ba(db, opp_team_id, season_year, before_date=date_str)
            
            # --- Target Variable (Did they get a hit?) ---
            total_game_hits = db.query(func.sum(AtBat.is_hit)).filter(
                AtBat.game_id == game.espn_id, AtBat.batter_id == batter_id
            ).scalar() or 0
            
            is_hit = 1 if total_game_hits > 0 else 0
            
            dataset.append({
                "bat_form_ba": bat_form_ba,
                "split_ba": split_ba,
                "pit_opp_ba": pit_opp_ba,
                "bullpen_ba": bullpen_ba,
                "bvp_ba": bvp_ba,
                "park_factor": park_factor,
                "is_hit": is_hit
            })

    df = pd.DataFrame(dataset)
    df.to_csv(DATASET_PATH, index=False)
    console.print(f"[bold green]Dataset saved to {DATASET_PATH} with {len(df)} records.[/bold green]")
    db.close()


def train_xgboost():
    """Trains an XGBoost classifier on the generated CSV dataset."""
    try:
        df = pd.read_csv(DATASET_PATH)
    except FileNotFoundError:
        console.print(f"[red]Dataset not found at {DATASET_PATH}. Run with --build first.[/red]")
        return
        
    console.print("[cyan]Training XGBoost Model...[/cyan]")
    
    # Separate features (X) and target label (y)
    X = df.drop(columns=['is_hit'])
    y = df['is_hit']
    
    # Split into 80% training data, 20% testing data
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)
    
    # Initialize and configure the XGBoost Classifier
    model = xgb.XGBClassifier(
        n_estimators=100,
        max_depth=4,
        learning_rate=0.05,
        objective='binary:logistic',
        eval_metric='logloss'
    )
    
    # Train the model
    model.fit(X_train, y_train)
    
    # Generate predictions on the unseen test set
    y_pred = model.predict(X_test)
    y_prob = model.predict_proba(X_test)[:, 1] # Get raw probability of a hit
    
    # Evaluate
    acc = accuracy_score(y_test, y_pred)
    
    console.print(f"\n[bold green]XGBoost Model Accuracy: {acc:.1%}[/bold green]")
    console.print("\n[bold]Classification Report:[/bold]")
    console.print(classification_report(y_test, y_pred))
    
    # Display Feature Importance
    importance = model.feature_importances_
    features = X.columns
    console.print("\n[bold]Feature Importance (What the AI values most):[/bold]")
    for feat, imp in zip(features, importance):
        console.print(f"- {feat}: {imp:.1%}")
        
    # Save the trained model to disk for future predictions
    model.save_model("hit_predictor.json")
    console.print("\n[green]Model saved to 'hit_predictor.json'. Ready for daily deployment![/green]")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--build", action="store_true", help="Build the dataset from the database")
    parser.add_argument("--train", action="store_true", help="Train the XGBoost model on the dataset")
    parser.add_argument("--start", type=str, default="20260401", help="Start date for dataset (YYYYMMDD)")
    parser.add_argument("--end", type=str, default="20260801", help="End date for dataset (YYYYMMDD)")
    
    args = parser.parse_args()
    
    if args.build:
        build_dataset(args.start, args.end)
    if args.train:
        train_xgboost()
    
    if not args.build and not args.train:
        console.print("Please specify --build or --train")