import argparse
import sys
from sqlalchemy import func, case
from rich.console import Console
from rich.table import Table

from mlb_stats_lab.analytics.bvp import get_bvp_matchup
from mlb_stats_lab.analytics.rolling import get_player_recent_form, get_pitcher_recent_form
from mlb_stats_lab.analytics.report import generate_slate_report

from mlb_stats_lab.db.models import Player
from mlb_stats_lab.db.session import SessionLocal
from mlb_stats_lab.db.models import init_db  # <-- Fixed import location
from mlb_stats_lab.db.models import (
    Team,
    Player,
    Game,
    GameLineup,
    AtBat,
    PlayerSeasonStat,
    PlayerGameLog,
    IngestRun,
)
from mlb_stats_lab.client.espn_client import ESPNClient
from mlb_stats_lab.ingest.teams import ingest_teams
from mlb_stats_lab.ingest.rosters import ingest_rosters  # <-- Add import
from mlb_stats_lab.ingest.games import ingest_games_for_season  # <-- Add import
from mlb_stats_lab.ingest.play_by_play import ingest_pbp_for_season  # <-- Add import
from mlb_stats_lab.ingest.season_stats import ingest_season_stats
from mlb_stats_lab.ingest.gamelogs import ingest_gamelogs_for_season
from mlb_stats_lab.ingest.daily import run_daily_sync
from mlb_stats_lab.analytics.predict_today import predict_today

console = Console()

def cmd_init_db(args):
    console.print("[cyan]Initializing database tables...[/cyan]")
    init_db()
    console.print("[green]Database initialized successfully.[/green]")

def cmd_ingest_teams(args):
    console.print("[cyan]Starting Phase 1: Ingesting Teams...[/cyan]")
    client = ESPNClient()
    db = SessionLocal()
    
    try:
        count = ingest_teams(db, client)
        console.print(f"[green]Successfully ingested/upserted {count} teams.[/green]")
    except Exception as e:
        console.print(f"[red]Error during ingestion: {e}[/red]")
    finally:
        db.close()
        client.close()

def cmd_ingest_daily(args):
    db = SessionLocal()
    client = ESPNClient()
    try:
        run_daily_sync(db=db, client=client, target_date=args.date)
    finally:
        db.close()

def get_player_by_name(db, name_search: str) -> Player:
    """Helper to resolve a player by full or partial name match."""
    return db.query(Player).filter(Player.full_name.ilike(f"%{name_search}%")).first()

def cmd_status_db(args):
    db = SessionLocal()
    season = getattr(args, "season", None)
    
    try:
        if season:
            console.print(f"[bold cyan]Database Status Report (Season {season}):[/bold cyan]")
            
            teams_count = db.query(func.count(Team.espn_id)).scalar()
            
            # Players with recorded season stats or game logs for this season
            players_count = db.query(
                func.count(func.distinct(PlayerSeasonStat.player_id))
            ).filter(PlayerSeasonStat.season_year == season).scalar()
            
            games_count = db.query(func.count(Game.espn_id)).filter(
                Game.season_year == season
            ).scalar()
            
            lineups_count = db.query(func.count(GameLineup.id)).join(
                Game, GameLineup.game_id == Game.espn_id
            ).filter(Game.season_year == season).scalar()
            
            at_bats_count = db.query(func.count(AtBat.id)).join(
                Game, AtBat.game_id == Game.espn_id
            ).filter(Game.season_year == season).scalar()
            
            season_stats_count = db.query(func.count(PlayerSeasonStat.id)).filter(
                PlayerSeasonStat.season_year == season
            ).scalar()
            
            gamelogs_count = db.query(func.count(PlayerGameLog.id)).filter(
                PlayerGameLog.season_year == season
            ).scalar()
            
            ingest_runs_count = db.query(func.count(IngestRun.id)).filter(
                IngestRun.season == season
            ).scalar()

            console.print(f"  • Teams (Total):       [green]{teams_count:,}[/green]")
            console.print(f"  • Active Players:      [green]{players_count:,}[/green]")
            console.print(f"  • Games ({season}):        [green]{games_count:,}[/green]")
            console.print(f"  • Game Lineups:        [green]{lineups_count:,}[/green]")
            console.print(f"  • At-Bats (BVP):       [green]{at_bats_count:,}[/green]")
            console.print(f"  • Player Season Stats: [green]{season_stats_count:,}[/green]")
            console.print(f"  • Player Game Logs:    [green]{gamelogs_count:,}[/green]")
            console.print(f"  • Ingest Runs Tracker: [green]{ingest_runs_count:,}[/green]")
        else:
            console.print("[bold cyan]Database Status Report (All Seasons):[/bold cyan]")
            teams_count = db.query(func.count(Team.espn_id)).scalar()
            players_count = db.query(func.count(Player.espn_id)).scalar()
            games_count = db.query(func.count(Game.espn_id)).scalar()
            lineups_count = db.query(func.count(GameLineup.id)).scalar()
            at_bats_count = db.query(func.count(AtBat.id)).scalar()
            season_stats_count = db.query(func.count(PlayerSeasonStat.id)).scalar()
            gamelogs_count = db.query(func.count(PlayerGameLog.id)).scalar()
            ingest_runs_count = db.query(func.count(IngestRun.id)).scalar()

            console.print(f"  • Teams:               [green]{teams_count:,}[/green]")
            console.print(f"  • Players:             [green]{players_count:,}[/green]")
            console.print(f"  • Games:               [green]{games_count:,}[/green]")
            console.print(f"  • Game Lineups:        [green]{lineups_count:,}[/green]")
            console.print(f"  • At-Bats (BVP):       [green]{at_bats_count:,}[/green]")
            console.print(f"  • Player Season Stats: [green]{season_stats_count:,}[/green]")
            console.print(f"  • Player Game Logs:    [green]{gamelogs_count:,}[/green]")
            console.print(f"  • Ingest Runs Tracker: [green]{ingest_runs_count:,}[/green]")
    finally:
        db.close()

def audit_database_coverage():
    db = SessionLocal()
    
    # 1. Seasons & Games
    seasons = db.query(
        Game.season_year, 
        func.count(Game.espn_id).label("total_games"),
        # Fixed: wrapped condition and default value inside case()
        func.sum(case((Game.status == "STATUS_FINAL", 1), else_=0)).label("final_games")
    ).group_by(Game.season_year).all()
    
    print("\n📊 Database Coverage Summary:")
    print("-" * 40)
    for year, total, final in seasons:
        print(f"Season {year}: {final} finalized games ({total} scheduled)")
        
    # 2. Total Records
    total_players = db.query(func.count(Player.espn_id)).scalar()
    total_at_bats = db.query(func.count(AtBat.id)).scalar()
    
    print("-" * 40)
    print(f"Total Players Tracked: {total_players}")
    print(f"Total PBP At-Bats/Events: {total_at_bats}")
    print("-" * 40)
    
    db.close()

def cmd_analyze_bvp(args):
    db = SessionLocal()
    try:
        batter_id = None
        pitcher_id = None
        batter_name = args.batter
        pitcher_name = args.pitcher

        if not batter_name and not pitcher_name:
            console.print("[red]Error: You must provide at least a --batter or a --pitcher name.[/red]")
            return

        if batter_name:
            batter = get_player_by_name(db, batter_name)
            if not batter:
                console.print(f"[red]Could not find batter matching '{batter_name}' in database.[/red]")
                return
            batter_id = batter.espn_id
            console.print(f"  • Batter:  [green]{batter.full_name}[/green] (ID: {batter_id})")

        if pitcher_name:
            pitcher = get_player_by_name(db, pitcher_name)
            if not pitcher:
                console.print(f"[red]Could not find pitcher matching '{pitcher_name}' in database.[/red]")
                return
            pitcher_id = pitcher.espn_id
            console.print(f"  • Pitcher: [green]{pitcher.full_name}[/green] (ID: {pitcher_id})")

        console.print(f"\n[cyan]Fetching Batter-vs-Pitcher stats (Min PA: {args.min_pa})...[/cyan]\n")

        df = get_bvp_matchup(
            db=db,
            batter_id=batter_id,
            pitcher_id=pitcher_id,
            min_pa=args.min_pa
        )

        if df.empty:
            console.print("[yellow]No matchup records found matching those criteria.[/yellow]")
            return

        # Render output cleanly using Rich Table
        table = Table(title="Batter-vs-Pitcher Head-to-Head Stats", show_header=True, header_style="bold magenta")
        
        for col in df.columns:
            table.add_column(col, justify="right" if col not in ['batter_name', 'pitcher_name'] else "left")

        for _, row in df.iterrows():
            table.add_row(*[str(val) for val in row.values])

        console.print(table)

    finally:
        db.close()

def cmd_analyze_form(args):
    db = SessionLocal()
    try:
        player_name = args.player
        season = args.season

        player = get_player_by_name(db, player_name)
        if not player:
            console.print(f"[red]Could not find player matching '{player_name}' in database.[/red]")
            return

        console.print(f"\n[cyan]Fetching Recent Form for[/cyan] [green]{player.full_name}[/green] [cyan]({season})...[/cyan]\n")

        df = get_player_recent_form(db=db, player_id=player.espn_id, season_year=season)

        if df.empty:
            console.print("[yellow]No game logs or season stats found for this player and season.[/yellow]")
            return

        # Render output cleanly using Rich Table
        table = Table(show_header=True, header_style="bold blue")
        
        for col in df.columns:
            table.add_column(col, justify="right" if col != 'Split' else "left")

        for _, row in df.iterrows():
            table.add_row(*[str(val) for val in row.values])

        console.print(table)

    finally:
        db.close()

def cmd_analyze_pitcher_form(args):
    db = SessionLocal()
    try:
        player_name = args.pitcher
        season = args.season

        player = get_player_by_name(db, player_name)
        if not player:
            console.print(f"[red]Could not find pitcher matching '{player_name}' in database.[/red]")
            return

        console.print(f"\n[cyan]Fetching Recent Form for[/cyan] [green]{player.full_name}[/green] [cyan]({season})...[/cyan]\n")

        df = get_pitcher_recent_form(db=db, player_id=player.espn_id, season_year=season)

        if df.empty:
            console.print("[yellow]No play-by-play data found for this pitcher and season.[/yellow]")
            return

        table = Table(show_header=True, header_style="bold red")
        
        for col in df.columns:
            table.add_column(col, justify="right" if col != 'Split' else "left")

        for _, row in df.iterrows():
            table.add_row(*[str(val) for val in row.values])

        console.print(table)

    finally:
        db.close()

def cmd_analyze_matchup(args):
    db = SessionLocal()
    try:
        batter_name = args.batter
        pitcher_name = args.pitcher
        season = args.season

        batter = get_player_by_name(db, batter_name)
        pitcher = get_player_by_name(db, pitcher_name)

        if not batter or not pitcher:
            console.print("[red]Could not find one or both players in the database.[/red]")
            return

        console.print(f"\n[bold cyan]Matchup Analysis: {batter.full_name} vs {pitcher.full_name} ({season})[/bold cyan]\n")

        # 1. Head-to-Head BVP
        console.print("[bold magenta]1. Head-to-Head History (All Seasons)[/bold magenta]")
        bvp_df = get_bvp_matchup(db=db, batter_id=batter.espn_id, pitcher_id=pitcher.espn_id, min_pa=1)
        if not bvp_df.empty:
            bvp_table = Table(show_header=True, header_style="bold magenta")
            for col in bvp_df.columns:
                bvp_table.add_column(col, justify="right")
            for _, row in bvp_df.iterrows():
                bvp_table.add_row(*[str(val) for val in row.values])
            console.print(bvp_table)
        else:
            console.print("[yellow]No historical matchups found between these two players.[/yellow]")

        # 2. Batter Recent Form
        console.print("\n[bold blue]2. Batter Recent Form[/bold blue]")
        batter_df = get_player_recent_form(db=db, player_id=batter.espn_id, season_year=season)
        if not batter_df.empty:
            b_table = Table(show_header=True, header_style="bold blue")
            for col in batter_df.columns:
                b_table.add_column(col, justify="right" if col != 'Split' else "left")
            for _, row in batter_df.iterrows():
                b_table.add_row(*[str(val) for val in row.values])
            console.print(b_table)
        else:
            console.print("[yellow]No recent game logs found for the batter.[/yellow]")

        # 3. Pitcher Recent Form
        console.print("\n[bold red]3. Pitcher Recent Form[/bold red]")
        pitcher_df = get_pitcher_recent_form(db=db, player_id=pitcher.espn_id, season_year=season)
        if not pitcher_df.empty:
            p_table = Table(show_header=True, header_style="bold red")
            for col in pitcher_df.columns:
                p_table.add_column(col, justify="right" if col != 'Split' else "left")
            for _, row in pitcher_df.iterrows():
                p_table.add_row(*[str(val) for val in row.values])
            console.print(p_table)
        else:
            console.print("[yellow]No recent game logs found for the pitcher.[/yellow]")

    finally:
        db.close()

def main():
    parser = argparse.ArgumentParser(description="MLB Stats Ingestion Pipeline")
    subparsers = parser.add_subparsers(dest="command", required=True)
    
    # init-db command
    subparsers.add_parser("init-db", help="Initialize the database schema")

    # ingest command
    ingest_parser = subparsers.add_parser("ingest", help="Ingest data from ESPN")
    ingest_subparsers = ingest_parser.add_subparsers(dest="target", required=True)
    ingest_subparsers.add_parser("rosters", help="Ingest current rosters for all teams")

    # games command
    games_parser = ingest_subparsers.add_parser("games", help="Ingest daily game scoreboards")
    games_parser.add_argument("--season", type=int, required=True, help="Season year (e.g., 2024)")

    # pbp command
    pbp_parser = ingest_subparsers.add_parser("pbp", help="Ingest play-by-play and lineups for a season")
    pbp_parser.add_argument("--season", type=int, required=True, help="Season year")
    pbp_parser.add_argument("--limit", type=int, default=None, help="Limit number of games to process (for testing)")

    # Daily Sync subparser
    daily_parser = ingest_subparsers.add_parser("daily", help="Sync yesterday's completed games and PBP data")
    daily_parser.add_argument("--date", "-d", type=str, required=False, help="Target date in YYYYMMDD format (defaults to yesterday)")

    # season stats command
    season_stats_parser = ingest_subparsers.add_parser("season-stats", help="Ingest bulk season stats")
    season_stats_parser.add_argument("--season", type=int, required=True, help="Season year")

    # gamelogs command
    gamelogs_parser = ingest_subparsers.add_parser("gamelogs", help="Ingest per-player game logs with resume tracking")
    gamelogs_parser.add_argument("--season", type=int, required=True, help="Season year")
    gamelogs_parser.add_argument("--batch-size", type=int, default=50, help="Number of players to process before saving progress")

    # Analyze subparser
    analyze_parser = subparsers.add_parser("analyze", help="Run data analytics and matchup queries")
    analyze_subparsers = analyze_parser.add_subparsers(dest="analyze_command")

    # BVP subparser
    bvp_parser = analyze_subparsers.add_parser("bvp", help="Query head-to-head Batter-vs-Pitcher stats")
    bvp_parser.add_argument("--batter", "-b", type=str, required=False, help="Batter full or partial name")
    bvp_parser.add_argument("--pitcher", "-p", type=str, required=False, help="Pitcher full or partial name")
    bvp_parser.add_argument("--min-pa", type=int, default=1, help="Minimum Plate Appearances requirement (default: 1)")

    # Form / Rolling Averages subparser
    form_parser = analyze_subparsers.add_parser("form", help="Check player recent rolling averages and season stats")
    form_parser.add_argument("--player", "-p", type=str, required=True, help="Player full or partial name")
    form_parser.add_argument("--season", "-s", type=int, required=True, help="Season year to evaluate")

    # Pitcher Form subparser
    pitcher_form_parser = analyze_subparsers.add_parser("pitcher-form", help="Check pitcher recent rolling stats")
    pitcher_form_parser.add_argument("--pitcher", "-p", type=str, required=True, help="Pitcher full or partial name")
    pitcher_form_parser.add_argument("--season", "-s", type=int, required=True, help="Season year to evaluate")

    # Status command parser
    status_parser = subparsers.add_parser("status", help="Show database status report")
    status_parser.add_argument("--season", "-s", type=int, required=False, help="Filter status counts by season year")   
    status_parser.add_argument("--audit", "-a", action="store_true", help="Audit database coverage")

    # Matchup Predictor subparser
    matchup_parser = analyze_subparsers.add_parser("matchup", help="Integrated game matchup predictor")
    matchup_parser.add_argument("--batter", "-b", type=str, required=True, help="Batter full or partial name")
    matchup_parser.add_argument("--pitcher", "-p", type=str, required=True, help="Pitcher full or partial name")
    matchup_parser.add_argument("--season", "-s", type=int, required=True, help="Season year to evaluate")

    # Predict subparser
    predict_parser = subparsers.add_parser("predict", help="ML Prediction")
    predict_parser.add_argument("--date",'-d',type=str,required=False,help='Target date (YYYYMMDD)')

    report_parser = analyze_subparsers.add_parser("report", help="Generate the daily slate HTML report")
    report_parser.add_argument("--date", "-d", type=str, required=False, help="Target date (YYYYMMDD)")

    ingest_subparsers.add_parser("teams", help="Ingest all 30 MLB franchises")

    args = parser.parse_args()

    if args.command == "init-db":
        cmd_init_db(args)
    elif args.command == "status":
        if args.audit:
            audit_database_coverage()
        else:
            cmd_status_db(args)
    elif args.command == "predict":
        predict_today(target_date=args.date)
    elif args.command == "analyze":
        if args.analyze_command == "bvp":
            cmd_analyze_bvp(args)
        elif args.analyze_command == "form":
            cmd_analyze_form(args)
        elif args.analyze_command == "pitcher-form":
            cmd_analyze_pitcher_form(args)
        elif args.analyze_command == "matchup":
            cmd_analyze_matchup(args)
        elif args.analyze_command == "report":
            generate_slate_report(args.date)
        else:
            analyze_parser.print_help()
    elif args.command == "ingest":
        if args.target == "teams":
            cmd_ingest_teams(args)
        elif args.target == "rosters":
            console.print("[cyan]Starting Phase 1: Ingesting Team Rosters...[/cyan]")
            client = ESPNClient()
            db = SessionLocal()
            try:
                count = ingest_rosters(db, client)
                console.print(f"[green]Successfully ingested/upserted {count} player records.[/green]")
            except Exception as e:
                console.print(f"[red]Error during roster ingestion: {e}[/red]")
            finally:
                db.close()
                client.close()
        elif args.target == "games":
            console.print(f"[cyan]Starting Phase 2: Ingesting Games for Season {args.season}...[/cyan]")
            client = ESPNClient()
            db = SessionLocal()
            try:
                ingest_games_for_season(db, client, args.season)
                console.print(f"[green]Successfully completed games ingestion for {args.season}.[/green]")
            except Exception as e:
                console.print(f"[red]Error during games ingestion: {e}[/red]")
            finally:
                db.close()
                client.close()
        elif args.target == "pbp":
            console.print(f"[cyan]Starting Phase 3: Ingesting Play-by-Play for {args.season}...[/cyan]")
            client = ESPNClient()
            db = SessionLocal()
            try:
                count = ingest_pbp_for_season(db, client, args.season, args.limit)
                console.print(f"[green]Successfully processed {count} game summaries.[/green]")
            except Exception as e:
                console.print(f"[red]Error during PBP ingestion: {e}[/red]")
            finally:
                db.close()
                client.close()
        elif args.target == "daily":
            cmd_ingest_daily(args)
        elif args.target == "season-stats":
            console.print(f"[cyan]Starting Phase 4: Ingesting Season Stats for {args.season}...[/cyan]")
            client = ESPNClient()
            db = SessionLocal()
            try:
                count = ingest_season_stats(db, client, args.season)
                console.print(f"[green]Successfully processed {count} stat records.[/green]")
            except Exception as e:
                console.print(f"[red]Error during season stats ingestion: {e}[/red]")
            finally:
                db.close()
                client.close()
        elif args.target == "gamelogs":
            console.print(f"[cyan]Starting Phase 5: Ingesting Game Logs for {args.season}...[/cyan]")
            client = ESPNClient()
            db = SessionLocal()
            try:
                count = ingest_gamelogs_for_season(db, client, args.season, args.batch_size)
                console.print(f"[green]Successfully processed {count} gamelog entries.[/green]")
            except Exception as e:
                console.print(f"[red]Error during gamelogs ingestion: {e}[/red]")
            finally:
                db.close()
                client.close()
        else:
            console.print(f"[red]Target '{args.target}' not yet implemented.[/red]")
            sys.exit(1)
    

if __name__ == "__main__":
    main()
