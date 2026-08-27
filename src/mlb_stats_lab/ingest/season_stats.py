from typing import Dict, Any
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
from mlb_stats_lab.db.models import PlayerSeasonStat, Player

console = Console()

def normalize_stat_keys(stats_dict: Dict[str, Any]) -> Dict[str, Any]:
    """
    Standardizes ESPN JSON stat keys to consistent baseball acronyms.
    Unmapped keys are passed through identically.
    """
    key_mapping = {
        "battingAverage": "avg",
        "onBasePct": "obp",
        "sluggingPct": "slg",
        "onBasePlusSlugging": "ops",
        "homeRuns": "hr",
        "runsBattedIn": "rbi",
        "stolenBases": "sb",
        "earnedRunAverage": "era",
        "strikeouts": "k",
        "walks": "bb",
        "wins": "w",
        "losses": "l",
        "saves": "sv",
        "inningsPitched": "ip"
    }
    
    normalized = {}
    for key, value in stats_dict.items():
        new_key = key_mapping.get(key, key)
        normalized[new_key] = value
        
    return normalized

def ingest_season_stats(db: Session, client: ESPNClient, season: int) -> int:
    """
    Fetches bulk paginated season stats for batting and pitching, 
    normalizes the keys, and upserts them into the database with live progress tracking.
    """
    total_stats = 0
    categories = ["batting", "pitching"]

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        TimeRemainingColumn(),
        console=console,
    ) as progress:
        
        for category in categories:
            # Start task with indeterminate length (total=None) until we fetch page 1
            task = progress.add_task(f"[cyan]Fetching {category} stats for {season}...[/cyan]", total=None)
            
            page = 1
            has_more = True
            
            while has_more:
                try:
                    data = client.get_statistics_by_athlete(season=season, category=category, page=page, limit=50)
                    
                    # Discover total pages from ESPN metadata and update the progress bar
                    page_info = data.get("pagination", {})
                    total_pages = page_info.get("pages", 1)
                    
                    if progress.tasks[task].total is None:
                        progress.update(task, total=total_pages)
                        
                    progress.update(task, description=f"[cyan]{category.capitalize()} Stats (Page {page}/{total_pages})[/cyan]")
                    
                    athletes = data.get("athletes", [])
                    if not athletes:
                        has_more = False
                        continue
                    
                    stat_dicts = []
                    for athlete_node in athletes:
                        athlete_info = athlete_node.get("athlete", {})
                        p_id = int(athlete_info.get("id", 0))
                        
                        if not p_id:
                            continue
                        
                        # 1. Stub out player if missing
                        p_name = athlete_info.get("displayName", "Unknown Player")
                        player_stmt = insert(Player).values(
                            espn_id=p_id, full_name=p_name
                        ).on_conflict_do_nothing(index_elements=["espn_id"])
                        db.execute(player_stmt)

                        # 2. Extract and Normalize Stats
                        raw_stats = athlete_node.get("statistics", {})
                        if isinstance(raw_stats, list):
                             raw_stats = {k: v for d in raw_stats for k, v in d.items()}

                        clean_stats = normalize_stat_keys(raw_stats)

                        stat_dicts.append({
                            "player_id": p_id,
                            "season_year": season,
                            "season_type": 2,
                            "category": category,
                            "stats": clean_stats
                        })
                    
                    # 3. Upsert the normalized stats
                    if stat_dicts:
                        stmt = insert(PlayerSeasonStat).values(stat_dicts)
                        stmt = stmt.on_conflict_do_update(
                            index_elements=["player_id", "season_year", "category"],
                            set_={"stats": stmt.excluded.stats}
                        )
                        db.execute(stmt)
                        
                    db.commit()
                    total_stats += len(stat_dicts)
                    
                    # 4. Handle Pagination Advance
                    progress.advance(task)
                    
                    if page >= total_pages:
                        has_more = False
                    else:
                        page += 1

                except Exception as e:
                    db.rollback()
                    console.print(f"[red]Error fetching {category} stats for {season} on page {page}: {e}[/red]")
                    has_more = False

    console.print(f"[green]Completed {season} season stats. Ingested {total_stats} records.[/green]")
    return total_stats