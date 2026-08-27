import time
from datetime import datetime, timedelta
from sqlalchemy.orm import Session
from sqlalchemy.dialects.sqlite import insert
from rich.console import Console
from rich.progress import (
    Progress,
    SpinnerColumn,
    TextColumn,
    BarColumn,
    TaskProgressColumn,
    TimeRemainingColumn,
)
from mlb_stats_lab.client.espn_client import ESPNClient
from mlb_stats_lab.db.models import Game, Player

console = Console()

def generate_date_range(season_year: int):
    """
    Generates a list of date strings (YYYYMMDD) for a standard MLB season 
    running from March 1st to November 1st.
    """
    start_date = datetime(season_year, 3, 1)
    end_date = datetime(season_year, 11, 1)
    
    current = start_date
    dates = []
    while current <= end_date:
        dates.append(current.strftime("%Y%m%d"))
        current += timedelta(days=1)
    return dates

def ingest_games_for_season(db: Session, client: ESPNClient, season_year: int) -> int:
    """
    Iterates day-by-day through the season, fetching the scoreboard, 
    upserting games, and stubbing missing players found in boxscores 
    with live terminal progress reporting.
    """
    dates = generate_date_range(season_year)
    total_games = 0

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        TimeRemainingColumn(),
        console=console,
    ) as progress:
        
        task = progress.add_task(f"[cyan]Fetching games for {season_year}[/cyan]", total=len(dates))

        for date_str in dates:
            progress.update(task, description=f"[cyan]Scoreboard: {date_str[:4]}-{date_str[4:6]}-{date_str[6:]}[/cyan]")
            
            try:
                data = client.get_scoreboard(date_str)
                events = data.get("events", [])
                
                if not events:
                    progress.advance(task)
                    continue

                for event in events:
                    game_id = int(event.get("id", 0))
                    if not game_id:
                        continue
                    # Extract real season type (1=Preseason, 2=Regular, 3=Postseason)
                    actual_season_type = event.get("season", {}).get("type", 2)

                    status_type = event.get("status", {}).get("type", {}).get("name", "STATUS_UNKNOWN")
                    venue_id = None
                    
                    competitions = event.get("competitions", [])
                    if not competitions:
                        continue
                    
                    comp = competitions[0]
                    
                    # Extract venue if available
                    venue_info = comp.get("venue", {})
                    if venue_info:
                        venue_id = int(venue_info.get("id", 0)) or None

                    competitors = comp.get("competitors", [])
                    home_team_id, away_team_id = None, None
                    home_score, away_score = 0, 0

                    for c in competitors:
                        t_id = int(c.get("team", {}).get("id", 0))
                        score = int(c.get("score", 0))
                        is_home = c.get("homeAway") == "home"

                        if is_home:
                            home_team_id = t_id
                            home_score = score
                        else:
                            away_team_id = t_id
                            away_score = score

                        # Dynamic Player Stubbing: Capture athletes listed in boxscores/competitors
                        athletes = c.get("roster", [])
                        for athlete_wrap in athletes:
                            athlete = athlete_wrap.get("athlete", {})
                            p_id = int(athlete.get("id", 0))
                            if p_id:
                                p_name = athlete.get("displayName", "Unknown Player")
                                # Upsert stub player if they don't exist yet
                                player_stmt = insert(Player).values(
                                    espn_id=p_id, full_name=p_name, team_id=t_id
                                ).on_conflict_do_nothing(index_elements=["espn_id"])
                                db.execute(player_stmt)

                    game_dict = {
                        "espn_id": game_id,
                        "date": date_str,
                        "season_year": season_year,
                        "season_type": actual_season_type,  # <-- Use the dynamic variable
                        "status": status_type,
                        "venue_id": venue_id,
                        "home_team_id": home_team_id,
                        "away_team_id": away_team_id,
                        "home_score": home_score,
                        "away_score": away_score
                    }

                    stmt = insert(Game).values(**game_dict)
                    stmt = stmt.on_conflict_do_update(
                        index_elements=["espn_id"],
                        set_={
                            "status": stmt.excluded.status,
                            "home_score": stmt.excluded.home_score,
                            "away_score": stmt.excluded.away_score,
                            "season_type": actual_season_type  # <-- Add this line
                        }
                    )
                    db.execute(stmt)
                    total_games += 1

                db.commit()
            except Exception as e:
                db.rollback()
                console.print(f"[red]Error fetching scoreboard for date {date_str}: {e}[/red]")
                
            progress.advance(task)
            #time.sleep(0.5  # <-- Add a half-second pause here to prevent rate-limiting

    console.print(f"[green]Completed games ingestion for {season_year}. Total games processed: {total_games}[/green]")
    return total_games