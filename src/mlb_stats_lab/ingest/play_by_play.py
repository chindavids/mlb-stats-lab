from sqlalchemy.orm import Session
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy import or_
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
from mlb_stats_lab.db.models import Game, GameLineup, AtBat, PlayerGameLog
from mlb_stats_lab.ingest.mlb_fallback import fetch_mlb_pbp_fallback

console = Console()

def ingest_pbp_for_season(db: Session, client: ESPNClient, season_year: int, limit: int = None, target_date: str = None) -> int:
    """
    Fetches game summaries for a given season, extracting starting lineups, 
    batter-vs-pitcher events, and official boxscore stats (Game Logs).
    Falls back to MLB Stats API if ESPN play-by-play data is missing.
    """
    # Base query for the season
    query = db.query(Game).filter(
        Game.season_year == season_year,
        Game.season_type == 2
    )

    if target_date:
        query = query.filter(
            Game.date == target_date,
            or_(
                Game.status == "STATUS_FINAL",
                Game.status == "STATUS_SCHEDULED"
            )
        )
    else:
        # Fallback to the original safe behavior for historical bulk ingestion
        query = query.filter(Game.status == "STATUS_FINAL")
        
    if limit:
        query = query.limit(limit)
        
    games = query.all()

    if not games:
        console.print(f"[yellow]No completed regular season games found for {season_year}.[/yellow]")
        return 0

    total_games = len(games)
    games_processed = 0
    skipped_count = 0

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        TimeRemainingColumn(),
        console=console,
    ) as progress:
        task = progress.add_task(f"[cyan]Processing PBP for {season_year}[/cyan]", total=total_games)

        for game in games:
            game_id = game.espn_id
            progress.update(task, description=f"[cyan]PBP Game {game_id}[/cyan]")
            
            try:
                # If we already have AtBats for this game, skip
                existing_pbp = db.query(AtBat.id).filter(AtBat.game_id == game_id).first()
                existing_lineup = db.query(GameLineup.id).filter(GameLineup.game_id == game_id).first()
                
                if existing_pbp:
                    skipped_count += 1
                    progress.advance(task)
                    continue

                data = client.get_game_summary(game_id)
                
                # 1. Parse Lineups, Boxscore Stats, & Map atBatId
                boxscore = data.get("boxscore") or {}
                players_data = boxscore.get("players") or []
                
                lineup_dicts = []
                game_log_dicts = []
                atbat_to_batter = {}
                atbat_to_pitcher = {}
                
                for team_data in players_data:
                    t_id = int((team_data.get("team") or {}).get("id", 0))
                    statistics = team_data.get("statistics") or []
                    
                    for stat_group in statistics:
                        group_name = stat_group.get("name", "").lower()
                        keys = stat_group.get("keys") or []
                        keys_lower = [str(k).lower() for k in keys]
                        
                        is_pitching = "pitching" in group_name or "ip" in keys_lower or "era" in keys_lower
                        is_batting = "batting" in group_name or "ab" in keys_lower or "avg" in keys_lower
                        category = "pitching" if is_pitching else "batting" if is_batting else group_name

                        athletes = stat_group.get("athletes") or []
                        for athlete_node in athletes:
                            p_info = athlete_node.get("athlete") or {}
                            p_id = int(p_info.get("id", 0))
                            if not p_id:
                                continue
                            
                            # Map Boxscore Stats into Game Logs
                            stats_array = athlete_node.get("stats") or []
                            if stats_array and keys:
                                stats_dict = dict(zip(keys, stats_array))
                                game_log_dicts.append({
                                    "player_id": p_id,
                                    "game_id": game_id,
                                    "season_year": season_year,
                                    "category": category,
                                    "stats": stats_dict
                                })
                            
                            bat_order = athlete_node.get("batOrder") or athlete_node.get("battingOrder")
                            position_info = athlete_node.get("position") or {}
                            position = position_info.get("abbreviation")
                            
                            if bat_order and is_batting:
                                lineup_dicts.append({
                                    "game_id": game_id,
                                    "player_id": p_id,
                                    "team_id": t_id,
                                    "batting_order": int(bat_order) if str(bat_order).isdigit() else None,
                                    "position": position
                                })
                                
                            at_bats = athlete_node.get("atBats") or []
                            for ab in at_bats:
                                ab_id = ab.get("atBatId")
                                if ab_id:
                                    if is_pitching:
                                        atbat_to_pitcher[ab_id] = p_id
                                    elif is_batting:
                                        atbat_to_batter[ab_id] = p_id

                if not existing_lineup and lineup_dicts:
                    db.execute(insert(GameLineup).values(lineup_dicts))
                
                # Insert official Boxscore Game Logs
                if game_log_dicts:
                    db.execute(insert(PlayerGameLog).values(game_log_dicts))

                # 2. Parse Play-by-Play with Deduplication
                plays = data.get("plays") or []
                
                # --- TRIGGER MLB STATS API FALLBACK IF ESPN PBP IS MISSING ---
                # Only trigger if the game is actually over
                if not plays and game.status == "STATUS_FINAL":
                    header_competitors = (data.get("header") or {}).get("competitions", [{}])[0].get("competitors", [])
                    away_team = ""
                    home_team = ""
                    for comp in header_competitors:
                        t_name = (comp.get("team") or {}).get("displayName", "")
                        if comp.get("homeAway") == "away":
                            away_team = t_name
                        elif comp.get("homeAway") == "home":
                            home_team = t_name

                    fallback_success = fetch_mlb_pbp_fallback(
                        db=db,
                        espn_game_id=game_id,
                        date_str=str(game.date),
                        away_team=away_team,
                        home_team=home_team
                    )
                    
                    if fallback_success:
                        games_processed += 1
                    
                    progress.advance(task)
                    continue

                # --- ESPN STANDARD PLAY-BY-PLAY PARSER ---
                at_bat_dicts = []
                seen_at_bat_ids = set()
                
                for play in plays:
                    if not isinstance(play, dict):
                        continue
                        
                    ab_id = play.get("atBatId")
                    
                    if ab_id and ab_id in seen_at_bat_ids:
                        continue
                        
                    period = play.get("period") or {}
                    inning = period.get("number")
                    
                    play_type_obj = play.get("type") or {}
                    play_type = play_type_obj.get("text", "")
                    play_desc = play.get("text", "")
                    combined_text = (play_type + " " + play_desc).lower()
                    
                    is_hit = any(term in combined_text for term in ["single", "double", "triple", "home run"])
                    is_ab = is_hit or any(term in combined_text for term in [
                        "strikeout", "strikes out", "struck out", "ground out", "fly out", 
                        "line out", "pop out", "fielders choice", "double play", "force out", "out"
                    ])
                    is_walk_or_hbp = any(term in combined_text for term in ["walk", "hit by pitch", "base on balls"])
                    is_sac = "sacrifice" in combined_text or "sac fly" in combined_text or "sac bunt" in combined_text
                    
                    if not (is_ab or is_walk_or_hbp or is_sac):
                        continue
                    
                    batter_id = 0
                    pitcher_id = 0
                    
                    participants = play.get("participants") or []
                    for participant in participants:
                        p_type = participant.get("type")
                        p_id = int((participant.get("athlete") or {}).get("id", 0))
                        if p_type == "batter":
                            batter_id = p_id
                        elif p_type == "pitcher":
                            pitcher_id = p_id
                            
                    if not batter_id and ab_id:
                        batter_id = atbat_to_batter.get(ab_id, 0)
                    if not pitcher_id and ab_id:
                        pitcher_id = atbat_to_pitcher.get(ab_id, 0)
                        
                    if not batter_id or not pitcher_id:
                        matchup = play.get("matchup") or {}
                        if matchup:
                            batter_id = batter_id or int((matchup.get("batter") or {}).get("id", 0))
                            pitcher_id = pitcher_id or int((matchup.get("pitcher") or {}).get("id", 0))
                            
                    if batter_id and pitcher_id:
                        if play_type in ["Play Result", "Play", ""] or not play_type:
                            final_event_type = play_desc
                        else:
                            final_event_type = play_type
                            
                        at_bat_dicts.append({
                            "game_id": game_id,
                            "batter_id": batter_id,
                            "pitcher_id": pitcher_id,
                            "inning": inning,
                            "event_type": final_event_type,
                            "is_at_bat": is_ab,
                            "is_hit": is_hit
                        })
                        if ab_id:
                            seen_at_bat_ids.add(ab_id)
                
                if at_bat_dicts:
                    db.execute(insert(AtBat).values(at_bat_dicts))
                
                db.commit()
                games_processed += 1

            except Exception as e:
                db.rollback()
                console.print(f"[red]Error fetching PBP for game {game_id}: {e}[/red]")
            
            progress.advance(task)

    console.print(
        f"[green]Completed PBP ingestion for {season_year}. "
        f"Newly Processed: {games_processed}, Skipped (Already Ingested): {skipped_count}[/green]"
    )
    return games_processed