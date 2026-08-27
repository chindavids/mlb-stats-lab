import os
from pathlib import Path
from dotenv import load_dotenv

# Reaches up to the root directory to find .env
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
env_path = ROOT_DIR / ".env"
load_dotenv(dotenv_path=env_path)

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{ROOT_DIR / 'data' / 'mlb_stats.db'}")
ESPN_REQUEST_DELAY_SEC = float(os.getenv("ESPN_REQUEST_DELAY_SEC", 1.0))

# Parse comma-separated seasons into a list of integers
_seasons_str = os.getenv("SEASONS", "2021,2022,2023,2024,2025")
SEASONS = [int(s.strip()) for s in _seasons_str.split(",")]

SEASON_TYPE = int(os.getenv("SEASON_TYPE", 2))
SPORT = os.getenv("SPORT", "baseball")
LEAGUE = os.getenv("LEAGUE", "mlb")

# Ensure data directory exists
if DATABASE_URL.startswith("sqlite:///"):
    db_path = DATABASE_URL.replace("sqlite:///", "")
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)