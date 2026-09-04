import pandas as pd
from xgboost import XGBClassifier
from rich.console import Console
from sqlalchemy import create_engine, text
import datetime
from sklearn.base import BaseEstimator, ClassifierMixin

from mlb_stats_lab.db.session import SessionLocal
import pandas as pd
from sqlalchemy import func, select, and_
from sqlalchemy.orm import Session

# Import your database session and ORM models
from mlb_stats_lab.db.session import engine, SessionLocal
from mlb_stats_lab.db.models import Game, GameLineup, Player, Team, PlayerGameLog, AtBat
from mlb_stats_lab.analytics.feature_extraction import get_daily_features

# Make sure to import or paste your ThresholdXGBClassifier here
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

console = Console()

def predict_today(target_date: str = None, optimal_threshold: float = 0.44):
    # 1. Determine target date (default to yesterday if not provided)
    if not target_date:
        today = datetime.date.today()
        target_date = today.strftime("%Y%m%d")

    console.print(f"[cyan]Generating daily features for {target_date}...[/cyan]")
    
    # 1. Fetch daily features directly from DB
    df_today = get_daily_features(target_date=target_date)
    
    if df_today.empty:
        return "Nothing "

    # 2. Separate metadata from model inputs
    meta_cols = ['game_id', 'game_date', 'player_name', 'player_id', 'team', 'opposing_pitcher']
    player_info = df_today[meta_cols]
    
    # Drop non-feature columns
    X_today = df_today.drop(columns=meta_cols)

    # 3. Load trained model weights
    base_xgb = XGBClassifier()
    base_xgb.load_model("hit_predictor.json")
    
    # Wrap with your tuned threshold
    model = ThresholdXGBClassifier(model=base_xgb, threshold=optimal_threshold)

    # 4. Predict
    predictions = model.predict(X_today)
    probabilities = model.predict_proba(X_today)[:, 1]

    # 5. Build output results table
    results = player_info.copy()
    results['Predicted_Hit'] = predictions
    results['Hit_Probability'] = probabilities

    # Display top hit predictions sorted by model confidence
    top_picks = results[results['Predicted_Hit'] == 1].sort_values(
        by='Hit_Probability', ascending=False
    )

    console.print(f"\n[bold green]Top Hit Predictions for {target_date}:[/bold green]")
    console.print(top_picks[['player_name', 'team', 'opposing_pitcher', 'Hit_Probability']].to_string(index=False))

#if __name__ == "__main__":
#    predict_today(target_date='20260903')