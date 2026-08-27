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
from mlb_stats_lab.db.models import PlayerGameLog, Player, IngestRun, Game
from mlb_stats_lab.ingest.season_stats import normalize_stat_keys

console = Console()

def ingest_gamelogs_for_season(db: Session, client: ESPNClient, season: int, batch_size: int = 50) -> int:
    """
    Fetches per-game player logs, normalizes the stats, and upserts them.
    Utilizes transactional checkpointing in the ingest_runs table to allow resuming.
    """
    # 1. Initialize or load the run tracker
    job_name = "gamelogs"
    run_tracker = db.query(IngestRun).filter_by(job_name=job_name, season=season).first()
    
    if not run_tracker:
        run_tracker = IngestRun(job_name=job_name, season=season, last_cursor="0", status="in_progress")
        db.add(run_tracker)
        db.commit()
    elif run_tracker.status == "completed":
        console.print(f"[green]Game logs for {season} are already marked as completed.[/green]")
        return 0

    last_player_id = int(run_tracker.last_cursor or "0")

    # 2. Fetch remaining players to process
    players = db.query(Player.espn_id).filter(Player.espn_id > last_player_id).order_by(Player.espn_id).all()
    if not players:
        run_tracker.status = "completed"
        db.commit()
        console.print(f"[green]No new players to process for {season} gamelogs.[/green]")
        return 0

    total_logs = 0
    
    # Pre-fetch valid game IDs for the season to prevent foreign key constraint failures 
    # if a player has a gamelog for a game missing from our scoreboard
    valid_game_ids = {g[0] for g in db.query(Game.espn_id).filter(Game.season_year == season).all()}

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        TimeRemainingColumn(),
        console=console,
    ) as progress:
        
        task = progress.add_task(f"[cyan]Gamelogs {season}[/cyan]", total=len(players))
        
        current_batch_count = 0
        latest_cursor = last_player_id

        for (player_id,) in players:
            try:
                data = client.get_athlete_gamelog(player_id, season)
                categories = data.get("categories", [])
                
                log_dicts = []
                
                for cat in categories:
                    cat_name = cat.get("name", "unknown")
                    events = cat.get("events", [])
                    
                    for event in events:
                        game_id_str = event.get("eventId")
                        if not game_id_str:
                            continue
                        
                        game_id = int(game_id_str)
                        if game_id not in valid_game_ids:
                            continue # Skip logs for games we don't have
                        
                        raw_stats = event.get("stats", {})
                        if isinstance(raw_stats, list):
                            raw_stats = {k: v for d in raw_stats for k, v in d.items()}
                            
                        clean_stats = normalize_stat_keys(raw_stats)
                        
                        log_dicts.append({
                            "player_id": player_id,
                            "game_id": game_id,
                            "season_year": season,
                            "category": cat_name,
                            "stats": clean_stats
                        })
                
                if log_dicts:
                    stmt = insert(PlayerGameLog).values(log_dicts)
                    stmt = stmt.on_conflict_do_update(
                        index_elements=["player_id", "season_year"],
                        set_={"stats": stmt.excluded.stats}
                    )
                    db.execute(stmt)
                    total_logs += len(log_dicts)
                
                # Update tracker state
                latest_cursor = player_id
                current_batch_count += 1
                
                # Transactional Checkpoint: Commit batch + tracker update together
                if current_batch_count >= batch_size:
                    run_tracker.last_cursor = str(latest_cursor)
                    db.commit()
                    current_batch_count = 0
                    
            except Exception as e:
                db.rollback()
                console.print(f"[red]Error fetching gamelog for player {player_id}: {e}[/red]")
            
            progress.advance(task)
            
        # Final commit for the remaining items in the last batch
        run_tracker.last_cursor = str(latest_cursor)
        run_tracker.status = "completed"
        db.commit()

    console.print(f"[green]Completed {season} game logs. Ingested {total_logs} records.[/green]")
    return total_logs