import requests
import datetime
from sqlalchemy.orm import Session
from rich.console import Console

from mlb_stats_lab.db.models import AtBat, Player

console = Console()

def get_espn_id_by_name(db: Session, full_name: str) -> int:
    """Helper to translate MLB API names into your database ESPN IDs."""
    player = db.query(Player).filter(Player.full_name == full_name).first()
    return player.espn_id if player else None

def fetch_mlb_pbp_fallback(db: Session, espn_game_id: int, date_str: str, away_team: str, home_team: str):
    """
    Acts as a fallback when ESPN play-by-play is missing.
    date_str expected as YYYYMMDD (ESPN's format).
    """
    # 1. Format date for MLB API (YYYYMMDD -> YYYY-MM-DD)
    try:
        formatted_date = datetime.datetime.strptime(str(date_str), "%Y%m%d").strftime("%Y-%m-%d")
    except ValueError:
        formatted_date = date_str # Fallback if already formatted
        
    console.print(f"[yellow]ESPN PBP missing. Falling back to MLB Stats API for game {espn_game_id}...[/yellow]")
    
    # 2. Find the MLB gamePk using the schedule API
    sched_url = f"https://statsapi.mlb.com/api/v1/schedule?sportId=1&date={formatted_date}"
    sched_data = requests.get(sched_url, timeout=10).json()
    
    game_pk = None
    for date_obj in sched_data.get("dates", []):
        for game in date_obj.get("games", []):
            away = game["teams"]["away"]["team"]["name"]
            home = game["teams"]["home"]["team"]["name"]
            
            # Simple substring matching to align ESPN team names with MLB team names
            if away_team.lower() in away.lower() or home.lower() in home_team.lower():
                game_pk = game["gamePk"]
                break
        if game_pk:
            break
            
    if not game_pk:
        console.print(f"[red]Could not match ESPN game {away_team} @ {home_team} to MLB schedule.[/red]")
        return False
        
    # 3. Fetch MLB Play-by-Play
    pbp_url = f"https://statsapi.mlb.com/api/v1.1/game/{game_pk}/feed/live"
    pbp_data = requests.get(pbp_url, timeout=10).json()
    
    all_plays = pbp_data.get("liveData", {}).get("plays", {}).get("allPlays", [])
    if not all_plays:
        console.print("[red]MLB Stats API also missing PBP data for this game.[/red]")
        return False
        
    # 4. Parse Plays and Translate IDs
    inserted = 0
    for play in all_plays:
        result = play.get("result", {})
        matchup = play.get("matchup", {})
        
        event_type = result.get("event", "Unknown")
        
        # MLB defines at-bat outcomes differently than ESPN; calculate standard flags
        is_hit = event_type in ["Single", "Double", "Triple", "Home Run"]
        is_walk = event_type in ["Walk", "Intent Walk"]
        is_sac = "Sac" in event_type
        is_at_bat = not (is_walk or is_sac or event_type == "Hit By Pitch")
        
        batter_name = matchup.get("batter", {}).get("fullName")
        pitcher_name = matchup.get("pitcher", {}).get("fullName")
        
        batter_id = get_espn_id_by_name(db, batter_name)
        pitcher_id = get_espn_id_by_name(db, pitcher_name)
        
        if not batter_id or not pitcher_id:
            continue # Skip play if we can't map players to ESPN IDs
            
        at_bat = AtBat(
            game_id=espn_game_id,
            batter_id=batter_id,
            pitcher_id=pitcher_id,
            event_type=event_type,
            is_hit=is_hit,
            is_at_bat=is_at_bat
        )
        db.add(at_bat)
        inserted += 1
        
    db.commit()
    console.print(f"[green]Successfully recovered {inserted} plays via MLB Stats API.[/green]")
    return True