import datetime
import requests
from sqlalchemy.orm import Session
from sqlalchemy import func
from rich.console import Console

from mlb_stats_lab.db.session import SessionLocal
from mlb_stats_lab.db.models import Player, GameLineup
from mlb_stats_lab.analytics.scoring import calculate_hit_edge_score
from mlb_stats_lab.analytics.bvp import get_bvp_matchup
from mlb_stats_lab.analytics.rolling import get_player_recent_form, get_pitcher_recent_form
from mlb_stats_lab.analytics.splits import get_batter_platoon_splits

console = Console()

def generate_slate_report(target_date: str = None):
    db = SessionLocal()
    
    # 1. Setup Date & Season Context
    if not target_date:
        target_date = datetime.date.today().strftime("%Y%m%d")
    
    season_year = int(target_date[:4])
    formatted_date_display = datetime.datetime.strptime(target_date, "%Y%m%d").strftime("%B %d, %Y")
    
    console.print(f"[cyan]Scanning Daily Slate for {formatted_date_display}...[/cyan]")
    
    # 2. Fetch Daily Schedule & Probable Pitchers
    url = f"https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/scoreboard?dates={target_date}"
    try:
        data = requests.get(url, timeout=10).json()
    except Exception as e:
        console.print(f"[red]Error fetching schedule: {e}[/red]")
        db.close()
        return
        
    events = data.get("events") or []
    if not events:
        console.print(f"[yellow]No games found on the schedule for {target_date}.[/yellow]")
        db.close()
        return

    top_plays = []

    for event in events:
        event_id = event.get("id")
        game_status = event.get("status", {}).get("type", {}).get("name", "")
        if game_status in ["STATUS_POSTPONED", "STATUS_CANCELED"]:
            continue
            
        competitors = event.get("competitions", [{}])[0].get("competitors", [])
        
        # 2a. Extract Teams and Probable Pitchers from Scoreboard
        teams_data = {}
        for comp in competitors:
            team_id = int(comp.get("team", {}).get("id", 0))
            team_name = comp.get("team", {}).get("displayName", "Unknown Team")
            is_home = comp.get("homeAway") == "home"
            
            # Find Probable Pitcher
            probables = comp.get("probables", [])
            pitcher_id = None
            if probables:
                pitcher_id = int(probables[0].get("athlete", {}).get("id", 0))
                
            teams_data["home" if is_home else "away"] = {
                "team_id": team_id,
                "team_name": team_name,
                "pitcher_id": pitcher_id
            }

        # 2b. Fetch Daily Lineups from the Database using Team relationships
        active_lineups = {}
        
        for team_id in [teams_data["home"]["team_id"], teams_data["away"]["team_id"]]:
            if not team_id:
                continue
            
            # Query the GameLineup table for the given team, grabbing the most recent 
            # recorded lineup entries for that team to ensure we get today's active players.
            # We sort by the primary key or insertion order to get the latest game.
            latest_game_subq = db.query(GameLineup.game_id).filter(
                GameLineup.team_id == team_id
            ).order_by(GameLineup.id.desc()).first()
            
            top_order_batters = []
            if latest_game_subq:
                latest_game_id = latest_game_subq[0]
                
                # Fetch the top 1-5 batting order for that specific game
                lineup_records = db.query(GameLineup.player_id).filter(
                    GameLineup.team_id == team_id,
                    GameLineup.game_id == latest_game_id,
                    GameLineup.batting_order <= 5
                ).order_by(GameLineup.batting_order.asc()).limit(5).all()
                
                top_order_batters = [p_id for (p_id,) in lineup_records]
                
            if top_order_batters:
                active_lineups[team_id] = top_order_batters
                            
        # 3. Evaluate Matchups using the API Lineups
        matchups_to_evaluate = [
            (teams_data["away"]["team_id"], teams_data["home"]["pitcher_id"], teams_data["home"]["team_name"]),
            (teams_data["home"]["team_id"], teams_data["away"]["pitcher_id"], teams_data["away"]["team_name"])
        ]
        
        for batting_team_id, opp_pitcher_id, opp_team_name in matchups_to_evaluate:
            if not opp_pitcher_id:
                continue # Skip if no probable pitcher is announced yet
                
            pitcher = db.query(Player).filter(Player.espn_id == opp_pitcher_id).first()
            if not pitcher:
                continue
                
            p_hand = pitcher.throws if pitcher.throws else "R"
            
            # Grab the actual top 5 batters we extracted from the API
            top_hitters_ids = active_lineups.get(batting_team_id, [])
            
            for batter_id in top_hitters_ids:
                batter = db.query(Player).filter(Player.espn_id == batter_id).first()
                if not batter:
                    continue
                    
                bvp_df = get_bvp_matchup(db, batter_id=batter_id, pitcher_id=opp_pitcher_id, before_date=target_date)
                bvp_ba = float(bvp_df['BA'].iloc[0]) if not bvp_df.empty else 0.245
                    
                bat_form_df = get_player_recent_form(db, batter_id, season_year, before_date=target_date)
                bat_form_ba = 0.245
                if not bat_form_df.empty:
                    split_row = bat_form_df[bat_form_df['Split'] == 'Last 14 Games']
                    if split_row.empty: split_row = bat_form_df.tail(1)
                    bat_form_ba = float(split_row['BA'].iloc[0])
                    
                pit_form_df = get_pitcher_recent_form(db, opp_pitcher_id, season_year, before_date=target_date)
                pit_opp_ba = 0.245
                if not pit_form_df.empty:
                    split_row = pit_form_df[pit_form_df['Split'] == 'Last 5 App']
                    if split_row.empty: split_row = pit_form_df.tail(1)
                    pit_opp_ba = min(max(float(split_row['WHIP'].iloc[0]) * 0.18, 0.150), 0.350)
                    
                splits_df = get_batter_platoon_splits(db, batter_id, season_year, before_date=target_date)
                split_ba = 0.245
                if not splits_df.empty:
                    split_row = splits_df[splits_df['vs. Pitcher'] == p_hand.upper()]
                    if not split_row.empty:
                        split_ba = float(split_row['BA'].iloc[0])
                        
                edge = calculate_hit_edge_score(bat_form_ba, split_ba, pit_opp_ba, bvp_ba)
                
                # Only save highly favorable matchups
                if edge >= 60.0:
                    top_plays.append({
                        "batter": batter.full_name,
                        "pitcher": pitcher.full_name,
                        "opp_team": opp_team_name,
                        "edge": edge,
                        "bat_form": bat_form_ba,
                        "split_ba": split_ba
                    })

    # 4. Sort and Generate HTML
    top_plays.sort(key=lambda x: x["edge"], reverse=True)
    
    html_content = f"""
    <html>
    <head>
        <title>MLB Stats Lab - Daily Slate ({formatted_date_display})</title>
        <style>
            body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 40px; background-color: #f8f9fa; color: #333; }}
            h1 {{ border-bottom: 2px solid #2c3e50; padding-bottom: 10px; color: #2c3e50; }}
            .card-container {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(350px, 1fr)); gap: 20px; margin-top: 20px; }}
            .matchup-card {{ background: #fff; padding: 20px; border-radius: 10px; border-left: 6px solid #27ae60; box-shadow: 0 4px 6px rgba(0,0,0,0.05); transition: transform 0.2s; }}
            .matchup-card:hover {{ transform: translateY(-3px); box-shadow: 0 6px 12px rgba(0,0,0,0.1); }}
            .batter-name {{ font-size: 1.4em; font-weight: bold; margin-bottom: 5px; color: #2c3e50; }}
            .pitcher-name {{ font-size: 1em; color: #7f8c8d; margin-bottom: 15px; }}
            .score-high {{ color: #27ae60; font-weight: 800; font-size: 1.5em; }}
            .stats-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; background: #f1f2f6; padding: 10px; border-radius: 6px; font-size: 0.9em; }}
            .stat-label {{ color: #57606f; font-weight: 600; text-transform: uppercase; font-size: 0.8em; }}
            .stat-value {{ font-weight: bold; color: #2f3542; }}
        </style>
    </head>
    <body>
        <h1>⚾ Daily Edge Report: {formatted_date_display}</h1>
        <p>Displaying top-of-the-order matchups with an Edge Score of 60.0 or higher.</p>
        <div class="card-container">
    """
    
    if not top_plays:
        html_content += "<p><em>No matchups met the elite 60.0+ Edge Score threshold today.</em></p>"
    
    for play in top_plays:
        html_content += f"""
            <div class="matchup-card">
                <div class="batter-name">{play['batter']}</div>
                <div class="pitcher-name">vs. {play['pitcher']} ({play['opp_team']})</div>
                <div style="margin-bottom: 15px;">
                    <span class="stat-label">Edge Rating:</span> 
                    <span class="score-high">{play['edge']:.1f}</span>
                </div>
                <div class="stats-grid">
                    <div>
                        <div class="stat-label">Recent Form (14G)</div>
                        <div class="stat-value">.3{str(play['bat_form']).replace('0.', '')[:3]} BA</div>
                    </div>
                    <div>
                        <div class="stat-label">Platoon Split</div>
                        <div class="stat-value">.3{str(play['split_ba']).replace('0.', '')[:3]} BA</div>
                    </div>
                </div>
            </div>
        """
        
    html_content += """
        </div>
    </body>
    </html>
    """
    
    filename = f"daily_report_{target_date}.html"
    with open(filename, "w", encoding="utf-8") as f:
        f.write(html_content)
        
    console.print(f"[bold green]Report generated successfully: {filename}[/bold green]")
    console.print(f"[green]Found {len(top_plays)} elite matchups for today's slate.[/green]")
    db.close()

if __name__ == "__main__":
    generate_slate_report()