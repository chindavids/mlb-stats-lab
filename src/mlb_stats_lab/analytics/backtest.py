import argparse
import os
import re
from bs4 import BeautifulSoup
import pandas as pd
from rich.console import Console
from rich.progress import track
from rich.table import Table
from sqlalchemy.orm import Session
from sqlalchemy import func

from mlb_stats_lab.db.session import SessionLocal
from mlb_stats_lab.db.models import Game, AtBat, Player, GameLineup
from mlb_stats_lab.analytics.scoring import calculate_hit_edge_score
from mlb_stats_lab.analytics.bvp import get_bvp_matchup
from mlb_stats_lab.analytics.rolling import get_player_recent_form, get_pitcher_recent_form
from mlb_stats_lab.analytics.splits import get_batter_platoon_splits
from mlb_stats_lab.analytics.bullpen import get_late_inning_bullpen_ba
from mlb_stats_lab.analytics.park_factors import get_park_factor

console = Console()

def evaluate_single_date(target_date: str, min_edge: float = 60.0):
    """Runs the contact edge model for a single day and outputs a itemized scoreboard."""
    db = SessionLocal()
    season_year = int(target_date[:4])
    
    games = db.query(Game).filter(
        Game.date == target_date,
        Game.status == "STATUS_FINAL"
    ).all()
    
    if not games:
        console.print(f"[yellow]No completed games found in database for date: {target_date}[/yellow]")
        db.close()
        return

    results = []
    
    for game in games:
        top_lineup = db.query(GameLineup).filter(
            GameLineup.game_id == game.espn_id,
            GameLineup.batting_order <= 4
        ).all()
        
        target_batter_ids = [lu.player_id for lu in top_lineup] if top_lineup else []
        if not target_batter_ids:
            first_abs = db.query(AtBat).filter(AtBat.game_id == game.espn_id).group_by(AtBat.batter_id).all()
            target_batter_ids = [ab.batter_id for ab in first_abs]
            
        for batter_id in target_batter_ids:
            first_ab = db.query(AtBat).filter(
                AtBat.game_id == game.espn_id, 
                AtBat.batter_id == batter_id
            ).first()
            if not first_ab:
                continue
                
            pitcher_id = first_ab.pitcher_id
            batter = db.query(Player).filter(Player.espn_id == batter_id).first()
            pitcher = db.query(Player).filter(Player.espn_id == pitcher_id).first()
            if not batter or not pitcher:
                continue
                
            p_hand = pitcher.throws if pitcher.throws else "R"
            
            # --- Analytics Calculations ---
            bvp_df = get_bvp_matchup(db, batter_id=batter_id, pitcher_id=pitcher_id, before_date=target_date)
            bvp_ba = float(bvp_df['BA'].iloc[0]) if not bvp_df.empty else 0.245
                
            bat_form_df = get_player_recent_form(db, batter_id, season_year, before_date=target_date)
            bat_form_ba = 0.245
            if not bat_form_df.empty:
                split_row = bat_form_df[bat_form_df['Split'] == 'Last 14 Games']
                if split_row.empty: split_row = bat_form_df.tail(1)
                bat_form_ba = float(split_row['BA'].iloc[0])
                
            pit_form_df = get_pitcher_recent_form(db, pitcher_id, season_year, before_date=target_date)
            pit_opp_ba = 0.245
            if not pit_form_df.empty:
                split_row = pit_form_df[pit_form_df['Split'] == 'Last 5 App']
                if split_row.empty: split_row = pit_form_df.tail(1)
                pit_opp_ba = min(max(float(split_row['WHIP'].iloc[0]) * 0.18, 0.150), 0.350)
                
            splits_df = get_batter_platoon_splits(db, batter_id, season_year, before_date=target_date)
            split_ba = 0.245
            if not splits_df.empty:
                split_row = splits_df[splits_df['vs. Pitcher'] == p_hand.upper()]
                if not split_row.empty: split_ba = float(split_row['BA'].iloc[0])
                
            # Opponent Bullpen
            opp_team_id = game.home_team_id if first_ab.batter_id != game.home_team_id else game.away_team_id
            bullpen_ba = get_late_inning_bullpen_ba(db, opp_team_id, season_year, before_date=target_date)
            park_factor = get_park_factor(game.home_team_id)
            #park_factor = 1.0
            edge = calculate_hit_edge_score(bat_form_ba, split_ba, pit_opp_ba, bullpen_ba, bvp_ba, park_factor)
            
            if edge >= min_edge:
                total_game_hits = db.query(func.sum(AtBat.is_hit)).filter(
                    AtBat.game_id == game.espn_id, AtBat.batter_id == batter_id
                ).scalar() or 0
                
                total_game_abs = db.query(func.sum(AtBat.is_at_bat)).filter(
                    AtBat.game_id == game.espn_id, AtBat.batter_id == batter_id
                ).scalar() or 0
                
                results.append({
                    "batter": batter.full_name,
                    "pitcher": pitcher.full_name,
                    "edge": edge,
                    "hits": total_game_hits,
                    "abs": total_game_abs,
                    "hit_success": total_game_hits > 0
                })

    db.close()
    
    # --- Display Summary Table ---
    if not results:
        console.print(f"[yellow]No matchups met the {min_edge} threshold on {target_date}.[/yellow]")
        return

    table = Table(title=f"Lookback Audit for {target_date}")
    table.add_column("Batter", style="bold cyan")
    table.add_column("Opp. Pitcher", style="magenta")
    table.add_column("Edge Score", justify="right")
    table.add_column("Performance (H/AB)", justify="center")
    table.add_column("Outcome", justify="center")

    hits_count = 0
    for r in results:
        success = r["hit_success"]
        if success: hits_count += 1
        status_str = "[bold green]HIT[/bold green]" if success else "[bold red]MISS[/bold red]"
        table.add_row(
            r["batter"], r["pitcher"], f"{r['edge']:.1f}", 
            f"{r['hits']}/{r['abs']}", status_str
        )

    console.print(table)
    acc = (hits_count / len(results)) * 100
    console.print(f"[bold]Daily Accuracy: {acc:.1f}% ({hits_count}/{len(results)})[/bold]\n")


def audit_html_report(report_path: str):
    """Parses a generated daily_report_YYYYMMDD.html file and audits the picks against actual DB outcomes."""
    if not os.path.exists(report_path):
        console.print(f"[red]Report file not found: {report_path}[/red]")
        return
        
    # Extract date from filename (e.g. daily_report_20260715.html -> 20260715)
    date_match = re.search(r"(\d{8})", os.path.basename(report_path))
    if not date_match:
        console.print("[red]Could not determine date from filename. Expected format: daily_report_YYYYMMDD.html[/red]")
        return
    
    target_date = date_match.group(1)
    
    with open(report_path, "r", encoding="utf-8") as f:
        soup = BeautifulSoup(f.read(), "html.parser")
        
    cards = soup.find_all("div", class_="matchup-card")
    if not cards:
        console.print("[yellow]No matchup cards found in the provided HTML report.[/yellow]")
        return

    db = SessionLocal()
    audits = []

    for card in cards:
        # 1. Flexible Batter Name Extraction
        batter_div = card.find("div", class_="batter-name") or card.find("h3") or card.find(class_=re.compile(r"batter", re.I))
        batter_name = None
        if batter_div:
            raw_name = batter_div.text.strip()
            batter_name = raw_name.split(" vs.")[0].strip() if " vs." in raw_name else raw_name

        if not batter_name:
            continue

        # 2. Resilient Edge Score Extraction
        edge_score = 0.0
        
        score_element = card.find("span", class_="score-high") or card.find(class_=re.compile(r"score|edge", re.I))
        if score_element:
            match = re.search(r"(\d+(?:\.\d+)?)", score_element.text)
            if match:
                edge_score = float(match.group(1))

        if edge_score == 0.0:
            card_text = card.get_text()
            match = re.search(r"(?:Edge|Rating|Score)[:\s]*(\d+(?:\.\d+)?)", card_text, re.I)
            if match:
                edge_score = float(match.group(1))

        # 3. Query DB for Actual Performance
        batter = db.query(Player).filter(Player.full_name == batter_name).first()
        if not batter:
            audits.append({"batter": batter_name, "edge": edge_score, "hits": 0, "abs": 0, "hit_success": False, "status": "Not Found"})
            continue

        game_stats = db.query(
            func.sum(AtBat.is_hit).label("hits"),
            func.sum(AtBat.is_at_bat).label("abs")
        ).join(Game, AtBat.game_id == Game.espn_id)\
         .filter(Game.date == target_date, AtBat.batter_id == batter.espn_id)\
         .first()

        hits = game_stats.hits or 0
        abs_count = game_stats.abs or 0
        
        audits.append({
            "batter": batter_name,
            "edge": edge_score,
            "hits": hits,
            "abs": abs_count,
            "hit_success": hits > 0
        })

    db.close()

    # --- 4. Deduplicate entries to prevent double-counting ---
    unique_audits = {a["batter"]: a for a in audits}
    audits = list(unique_audits.values())

    # --- 5. Sort the audits list by 'edge' in descending order ---
    audits.sort(key=lambda x: x["edge"], reverse=True)

    # 6. Display Audit Table
    table = Table(title=f"HTML Report Audit: {os.path.basename(report_path)}")
    table.add_column("Report Pick", style="bold cyan")
    table.add_column("Predicted Edge", justify="right")
    table.add_column("Performance (H/AB)", justify="center")
    table.add_column("Result", justify="center")

    successes = 0
    for a in audits:
        if a.get("hit_success"):
            successes += 1
            res_str = "[bold green]HIT[/bold green]"
        else:
            res_str = "[bold red]MISS[/bold red]"
            
        table.add_row(a["batter"], f"{a['edge']:.1f}", f"{a['hits']}/{a['abs']}", res_str)

    console.print(table)
    if audits:
        accuracy = (successes / len(audits)) * 100
        console.print(f"[bold green]Report Accuracy: {accuracy:.1f}%[/bold green] ({successes}/{len(audits)} picks converted 1+ hit)\n")
def run_range_backtest(start_date: str, end_date: str, min_edge: float = 60.0):
    """Runs multi-day backtest simulation (existing function)."""
    db = SessionLocal()
    games = db.query(Game).filter(
        Game.date >= start_date, Game.date <= end_date, Game.status == "STATUS_FINAL"
    ).all()
    
    if not games:
        console.print(f"[yellow]No finalized games found between {start_date} and {end_date}.[/yellow]")
        db.close()
        return

    total_predictions = 0
    game_hits_predicted = 0
    
    console.print(f"[cyan]Running Contact Model Backtest from {start_date} to {end_date}...[/cyan]")
    for game in track(games, description="Simulating historical slate..."):
        season_year = game.season_year
        date_str = game.date
        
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
            
            edge = calculate_hit_edge_score(bat_form_ba, split_ba, pit_opp_ba, bullpen_ba, bvp_ba)
            
            if edge >= min_edge:
                total_predictions += 1
                total_game_hits = db.query(func.sum(AtBat.is_hit)).filter(
                    AtBat.game_id == game.espn_id, AtBat.batter_id == batter_id
                ).scalar() or 0
                if total_game_hits > 0: game_hits_predicted += 1

    if total_predictions > 0:
        accuracy = game_hits_predicted / total_predictions
        console.print(f"\n[bold green]Model Accuracy: {accuracy:.1%}[/bold green] ({game_hits_predicted}/{total_predictions} correct predictions)")
    db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="MLB Stats Lab - Backtest & Audit Engine")
    parser.add_argument("--date", "-d", type=str, help="Single target date to evaluate (YYYYMMDD)")
    parser.add_argument("--report", "-r", type=str, help="Path to an exported daily HTML report file to audit")
    parser.add_argument("--start", type=str, default="20260701", help="Start date for range backtest (YYYYMMDD)")
    parser.add_argument("--end", type=str, default="20260801", help="End date for range backtest (YYYYMMDD)")
    
    args = parser.parse_args()
    
    if args.report:
        audit_html_report(args.report)
    elif args.date:
        evaluate_single_date(args.date)
    else:
        run_range_backtest(args.start, args.end)