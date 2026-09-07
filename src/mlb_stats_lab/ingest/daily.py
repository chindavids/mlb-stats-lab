import datetime
import requests
from sqlalchemy.orm import Session
from sqlalchemy import update
from rich.console import Console

from mlb_stats_lab.client.espn_client import ESPNClient
from mlb_stats_lab.db.models import Game
from mlb_stats_lab.ingest.play_by_play import ingest_pbp_for_season

console = Console()

def run_daily_sync(db: Session, client: ESPNClient, target_date: str = None):
    """
    Fetches the scoreboard for a specific date (defaults to yesterday),
    updates game statuses in the database, and ingests play-by-play
    for newly finalized games.
    """
    # 1. Determine target date (default to yesterday if not provided)
    if not target_date:
        yesterday = datetime.date.today() - datetime.timedelta(days=1)
        target_date = yesterday.strftime("%Y%m%d")
    
    console.print(f"[bold cyan]Starting Daily Sync for Date: {target_date}[/bold cyan]")
    
    # 2. Fetch the daily scoreboard from ESPN
    url = f"https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/scoreboard?dates={target_date}"
    try:
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        data = response.json()
    except Exception as e:
        console.print(f"[red]Error fetching scoreboard for {target_date}: {e}[/red]")
        return
        
    events = data.get("events") or []
    if not events:
        console.print(f"[yellow]No games found on the schedule for {target_date}.[/yellow]")
        return
        
    season_year = None
    finalized_game_ids = []

    # 3. Update game statuses in the local database
    for event in events:
        game_id = int(event.get("id", 0))
        if not game_id:
            continue
            
        status_info = event.get("status") or {}
        status_name = (status_info.get("type") or {}).get("name", "")
        
        season_info = event.get("season") or {}
        if not season_year:
            season_year = season_info.get("year")
            
        # Update the game record in our database
        stmt = (
            update(Game)
            .where(Game.espn_id == game_id)
            .values(status=status_name)
        )
        db.execute(stmt)
        
        if status_name == "STATUS_FINAL":
            finalized_game_ids.append(game_id)
            
    db.commit()
    console.print(f"[green]Updated statuses for {len(events)} games. Found {len(finalized_game_ids)} finalized games.[/green]")
    
    # 4. Trigger Play-by-Play Ingestion
    # Because ingest_pbp_for_season inherently skips games that already have AtBats,
    # we can safely call it for the season_year, and it will pick up these newly finalized games.
    if season_year and finalized_game_ids:
        console.print(f"\n[cyan]Triggering PBP ingestion to capture new data...[/cyan]")
        ingest_pbp_for_season(db=db, client=client, season_year=season_year, target_date=target_date)
    else:
        console.print("[yellow]No finalized games require PBP ingestion.[/yellow]")