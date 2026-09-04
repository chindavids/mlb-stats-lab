import argparse
import numpy as np
import pandas as pd
import xgboost as xgb
import matplotlib.pyplot as plt
from sklearn.model_selection import train_test_split
from sklearn.metrics import accuracy_score, precision_score, classification_report, roc_auc_score, precision_recall_curve, f1_score
from sklearn.base import BaseEstimator, ClassifierMixin
from rich.console import Console
from rich.progress import track
from sqlalchemy.orm import Session
from sqlalchemy import func
from xgboost import XGBClassifier


from mlb_stats_lab.db.session import SessionLocal
from mlb_stats_lab.db.models import Game, AtBat, Player, GameLineup
from mlb_stats_lab.analytics.bvp import get_bvp_matchup
from mlb_stats_lab.analytics.rolling import get_player_recent_form, get_pitcher_recent_form
from mlb_stats_lab.analytics.splits import get_batter_platoon_splits
from mlb_stats_lab.analytics.bullpen import get_late_inning_bullpen_ba
from mlb_stats_lab.analytics.park_factors import get_park_factor

console = Console()

DATASET_PATH = "ml_dataset.csv"

class ThresholdXGBClassifier(BaseEstimator, ClassifierMixin):
    def __init__(self, model, threshold=0.5):
        self.model = model
        self.threshold = threshold

    def fit(self, X, y, **kwargs):
        self.model.fit(X, y, **kwargs)
        return self

    def predict(self, X):
        probabilities = self.model.predict_proba(X)[:, 1]
        return (probabilities >= self.threshold).astype(int)
        
    def predict_proba(self, X):
        return self.model.predict_proba(X)
        
    @property
    def feature_importances_(self):
        # Passes the feature importance request to the base model
        return self.model.feature_importances_
        
    def save_model(self, fname):
        # Passes the save request to the base model
        self.model.save_model(fname)
        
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


def train_xgboost(graph: bool = False):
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
    
    # X contains features (including 'bat_form_ba') and y is the binary target (Hit = 1, No Hit = 0)
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.3, random_state=42)

    # 1. Calculate scale_pos_weight
    # It should be set to the ratio of negative instances to positive instances.
    negative_instances = sum(y_train == 0)
    positive_instances = sum(y_train == 1)
    scale_weight = negative_instances / positive_instances 

    console.print(f"\n[bold green]Calculated scale_pos_weight: {scale_weight:.3f}[/bold green]")

    # 2. Initialize the base XGBoost model
    base_xgb = XGBClassifier(
        scale_pos_weight=scale_weight,
        objective='binary:logistic',
        eval_metric='auc',
        random_state=42
    )
    
    # 3. Wrap it with your desired custom threshold
    custom_threshold = 0.44
    model = ThresholdXGBClassifier(model=base_xgb, threshold=custom_threshold)

    # Train the wrapped model
    model.fit(X_train, y_train)

    # 4. Make Predictions
    # The .predict() method now automatically applies the 0.44 threshold
    y_pred_custom = model.predict(X_test)
    
    # We still extract probabilities specifically for the evaluation metrics and graphing
    y_prob = model.predict_proba(X_test)[:, 1]

    # 5. Evaluate the new performance
    roc_auc = roc_auc_score(y_test, y_prob)
    console.print(f"[bold green]ROC-AUC Score: {roc_auc:.3f}[/bold green]\n")
    console.print(f"[bold green]Classification Report (Threshold = {custom_threshold}):[/bold green]")
    console.print(f"[bold]{classification_report(y_test, y_pred_custom)}[/bold]")

    # Display Feature Importance
    importance = model.feature_importances_
    features = X.columns
    console.print("\n[bold]Feature Importance (What the AI values most):[/bold]")
    for feat, imp in zip(features, importance):
        console.print(f"- {feat}: {imp:.1%}")
        
    # Save the trained model to disk for future predictions
    model.save_model("hit_predictor.json")
    console.print("\n[green]Model saved to 'hit_predictor.json'. Ready for daily deployment![/green]")

    if graph:
        # 1. Calculate Precision, Recall, and Thresholds
        precision, recall, thresholds = precision_recall_curve(y_test, y_prob)

        # 2. Calculate Accuracy and F1-Score for each threshold
        accuracies = []
        f1_scores = []

        # Note: precision_recall_curve returns one more precision/recall value than thresholds
        for thresh in thresholds:
            y_pred_thresh = (y_prob >= thresh).astype(int)
            accuracies.append(accuracy_score(y_test, y_pred_thresh))
            f1_scores.append(f1_score(y_test, y_pred_thresh))

        # 3. Create the plots
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(16, 6))

        # Plot 1: Precision, Recall, and F1-Score vs. Threshold
        ax1.plot(thresholds, precision[:-1], label='Precision', color='blue', linewidth=2)
        ax1.plot(thresholds, recall[:-1], label='Recall', color='green', linewidth=2)
        ax1.plot(thresholds, f1_scores, label='F1-Score', color='orange', linestyle='--')
        ax1.axvline(x=0.5, color='gray', linestyle=':', label='Default Threshold (0.5)')
        ax1.set_title('Evaluation Metrics vs. Decision Threshold')
        ax1.set_xlabel('Probability Threshold')
        ax1.set_ylabel('Score')
        ax1.legend()
        ax1.grid(True)

        # Plot 2: Accuracy vs. Threshold
        ax2.plot(thresholds, accuracies, label='Accuracy', color='purple', linewidth=2)
        ax2.axvline(x=0.5, color='gray', linestyle=':', label='Default Threshold (0.5)')

        # Find and mark the threshold with the highest accuracy
        best_acc_idx = np.argmax(accuracies)
        best_acc_thresh = thresholds[best_acc_idx]
        best_acc = accuracies[best_acc_idx]
        ax2.plot(best_acc_thresh, best_acc, marker='o', color='red', markersize=8, 
                 label=f'Max Accuracy: {best_acc:.3f} at Thresh: {best_acc_thresh:.2f}')

        ax2.set_title('Overall Accuracy vs. Decision Threshold')
        ax2.set_xlabel('Probability Threshold')
        ax2.set_ylabel('Accuracy')
        ax2.legend()
        ax2.grid(True)

        plt.tight_layout()
        plt.show()   

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--build", action="store_true", help="Build the dataset from the database")
    parser.add_argument("--train", action="store_true", help="Train the XGBoost model on the dataset")
    parser.add_argument("--start", type=str, default="20260401", help="Start date for dataset (YYYYMMDD)")
    parser.add_argument("--end", type=str, default="20260801", help="End date for dataset (YYYYMMDD)")
    parser.add_argument("--graph", action="store_true", help="Graph the model")
    
    args = parser.parse_args()
    
    if args.build:
        build_dataset(args.start, args.end)
    if args.train:
        train_xgboost(args.graph)
    
    if not args.build and not args.train:
        console.print("Please specify --build or --train")