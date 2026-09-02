import datetime
import hashlib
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
from mlb_stats_lab.analytics.bullpen import get_late_inning_bullpen_ba

console = Console()

# A fixed palette keeps team colors readable (no near-white/near-black hues)
# and deterministic, so the same team always renders the same color.
_TEAM_COLOR_PALETTE = [
    "#dc2626", "#ea580c", "#d97706", "#65a30d", "#16a34a",
    "#059669", "#0d9488", "#0891b2", "#0284c7", "#2563eb",
    "#4f46e5", "#7c3aed", "#9333ea", "#c026d3", "#db2777",
    "#be123c",
]


def team_color(team_name: str) -> str:
    """Deterministically map a team name to a color from the fixed palette."""
    digest = hashlib.md5(team_name.encode("utf-8")).hexdigest()
    idx = int(digest, 16) % len(_TEAM_COLOR_PALETTE)
    return _TEAM_COLOR_PALETTE[idx]


def render_matchup_card(play: dict, show_game_label: bool = False) -> str:
    """Render a single matchup card. Shared by both the by-game and flat-list views."""
    card_class = " elite" if play["is_elite"] else ""
    badge_class = " score-elite" if play["is_elite"] else " score-normal"
    batting_color = team_color(play["batting_team"])
    opp_color = team_color(play["opp_team"])
    game_label_html = (
        f'<div class="card-game-label">{play["game_label"]}</div>' if show_game_label else ""
    )
    return f"""
        <div class="matchup-card{card_class}">
            {game_label_html}
            <div class="batter-name">{play['batter']}</div>
            <div class="matchup-meta">
                <span class="team-name" style="color: {batting_color};">{play['batting_team']}</span>
                vs. {play['pitcher']}
                (<span class="team-name" style="color: {opp_color};">{play['opp_team']}</span>)
            </div>
            <div>
                <span class="score-badge{badge_class}">Edge Score: {play['edge']:.1f}</span>
            </div>
            <div class="stats-row">
                <div>Form (14G): <b>.3{str(play['bat_form']).replace('0.', '')[:3]}</b></div>
                <div>Split BA: <b>.3{str(play['split_ba']).replace('0.', '')[:3]}</b></div>
            </div>
        </div>
    """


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

    games_slate = []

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
            short_name = comp.get("team", {}).get("shortDisplayName", team_name)
            is_home = comp.get("homeAway") == "home"
            
            probables = comp.get("probables", [])
            pitcher_id = None
            if probables:
                pitcher_id = int(probables[0].get("athlete", {}).get("id", 0))
                
            teams_data["home" if is_home else "away"] = {
                "team_id": team_id,
                "team_name": team_name,
                "short_name": short_name,
                "pitcher_id": pitcher_id
            }

        # 2b. Fetch Daily Lineups from the Database using Team relationships
        active_lineups = {}
        for key in ["home", "away"]:
            t_id = teams_data[key]["team_id"]
            if not t_id:
                continue
            
            latest_game_subq = db.query(GameLineup.game_id).filter(
                GameLineup.team_id == t_id
            ).order_by(GameLineup.id.desc()).first()
            
            top_order_batters = []
            if latest_game_subq:
                latest_game_id = latest_game_subq[0]
                lineup_records = db.query(GameLineup.player_id).filter(
                    GameLineup.team_id == t_id,
                    GameLineup.game_id == latest_game_id,
                    GameLineup.batting_order <= 5
                ).order_by(GameLineup.batting_order.asc()).limit(5).all()
                top_order_batters = [p_id for (p_id,) in lineup_records]
                
            if top_order_batters:
                active_lineups[t_id] = top_order_batters

        # 3. Evaluate Matchups
        matchups_to_evaluate = [
            (teams_data["away"]["team_id"], teams_data["home"]["pitcher_id"], teams_data["home"]["team_name"]),
            (teams_data["home"]["team_id"], teams_data["away"]["pitcher_id"], teams_data["away"]["team_name"])
        ]
        
        away_name = teams_data["away"]["short_name"]
        home_name = teams_data["home"]["short_name"]
        game_label = f"{away_name} @ {home_name}"

        game_plays = []
        for batting_team_id, opp_pitcher_id, opp_team_name in matchups_to_evaluate:
            if not opp_pitcher_id:
                continue
                
            pitcher = db.query(Player).filter(Player.espn_id == opp_pitcher_id).first()
            if not pitcher:
                continue
                
            p_hand = pitcher.throws if pitcher.throws else "R"
            top_hitters_ids = active_lineups.get(batting_team_id, [])
            
            for batter_id in top_hitters_ids:
                batter = db.query(Player).filter(Player.espn_id == batter_id).first()
                if not batter:
                    continue
                    
                # --- CALCULATE EDGE SCORE ---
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
                        
                # NEW: Fetch Opponent Bullpen Vulnerability
                # Note: 'opp_team_id' is the team ID of the opposing pitcher/defense
                opp_team_id = teams_data["home"]["team_id"] if batting_team_id == teams_data["away"]["team_id"] else teams_data["away"]["team_id"]
                bullpen_ba = get_late_inning_bullpen_ba(db, opp_team_id, season_year, before_date=target_date)
                        
                # Pass all 5 metrics to the updated formula
                edge = calculate_hit_edge_score(bat_form_ba, split_ba, pit_opp_ba, bullpen_ba, bvp_ba)
                
                # Only save highly favorable matchups
                game_plays.append({
                    "batter": batter.full_name,
                    "pitcher": pitcher.full_name,
                    "opp_team": opp_team_name,
                    "batting_team": teams_data["away"]["team_name"] if batting_team_id == teams_data["away"]["team_id"] else teams_data["home"]["team_name"],
                    "edge": edge,
                    "bat_form": bat_form_ba,
                    "split_ba": split_ba,
                    "is_elite": edge >= 60.0,
                    "game_label": game_label,
                    "bullpen_ba": bullpen_ba # Optional: Save for the HTML layout
                })

        games_slate.append({
            "game_label": game_label,
            "plays": sorted(game_plays, key=lambda x: x["edge"], reverse=True)
        })

    # 4. Flatten all plays across every game, sorted by edge score descending
    all_plays = sorted(
        (play for game in games_slate for play in game["plays"]),
        key=lambda x: x["edge"],
        reverse=True
    )

    # 5. Generate Tabbed & Grouped HTML Output, plus a flat All-Plays view
    html_content = f"""
    <html>
    <head>
        <title>MLB Stats Lab - Daily Slate ({formatted_date_display})</title>
        <style>
            body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 0; padding: 30px; background-color: #f4f6f8; color: #333; }}
            h1 {{ color: #1e293b; margin-bottom: 5px; }}
            .subtitle {{ color: #64748b; margin-bottom: 25px; }}
            
            /* Top-Level View Toggle (By Game vs. All Plays) */
            .view-toggle {{ display: flex; gap: 8px; margin-bottom: 20px; }}
            .view-btn {{ background: #1e293b; border: none; padding: 10px 20px; font-weight: 700; border-radius: 6px; cursor: pointer; color: #94a3b8; transition: all 0.2s; }}
            .view-btn:hover {{ color: #e2e8f0; }}
            .view-btn.active {{ background: #0f172a; color: #38bdf8; }}
            .view-panel {{ display: none; }}
            .view-panel.active {{ display: block; }}
            
            /* Tab Navigation */
            .tabs-container {{ display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 20px; border-bottom: 2px solid #e2e8f0; padding-bottom: 10px; }}
            .tab-btn {{ background: #e2e8f0; border: none; padding: 10px 18px; font-weight: 600; border-radius: 6px; cursor: pointer; color: #475569; transition: all 0.2s; }}
            .tab-btn:hover {{ background: #cbd5e1; }}
            .tab-btn.active {{ background: #2563eb; color: white; }}
            
            /* Tab Content Panels */
            .tab-content {{ display: none; }}
            .tab-content.active {{ display: block; }}
            
            .card-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 20px; }}
            .matchup-card {{ background: #fff; padding: 20px; border-radius: 8px; border-left: 5px solid #cbd5e1; box-shadow: 0 2px 4px rgba(0,0,0,0.04); }}
            .matchup-card.elite {{ border-left-color: #10b981; }}
            
            .card-game-label {{ font-size: 0.75em; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; color: #94a3b8; margin-bottom: 6px; }}
            .batter-name {{ font-size: 1.25em; font-weight: bold; color: #1e293b; margin-bottom: 2px; }}
            .matchup-meta {{ font-size: 0.9em; color: #64748b; margin-bottom: 12px; }}
            .team-name {{ font-weight: 700; }}
            .score-badge {{ display: inline-block; padding: 4px 10px; border-radius: 4px; font-weight: bold; font-size: 0.9em; }}
            .score-elite {{ background: #d1fae5; color: #065f46; }}
            .score-normal {{ background: #f1f5f9; color: #475569; }}
            
            .stats-row {{ display: flex; justify-content: space-between; margin-top: 15px; padding-top: 10px; border-top: 1px solid #f1f5f9; font-size: 0.85em; color: #475569; }}
        </style>
        <script>
            function openTab(evt, gameId) {{
                let contents = document.getElementsByClassName("tab-content");
                for (let c of contents) {{ c.classList.remove("active"); }}
                let buttons = document.getElementsByClassName("tab-btn");
                for (let b of buttons) {{ b.classList.remove("active"); }}
                document.getElementById(gameId).classList.add("active");
                evt.currentTarget.classList.add("active");
            }}

            function openView(evt, viewId) {{
                let panels = document.getElementsByClassName("view-panel");
                for (let p of panels) {{ p.classList.remove("active"); }}
                let buttons = document.getElementsByClassName("view-btn");
                for (let b of buttons) {{ b.classList.remove("active"); }}
                document.getElementById(viewId).classList.add("active");
                evt.currentTarget.classList.add("active");
            }}
        </script>
    </head>
    <body>
        <h1>⚾ Daily Edge Report</h1>
        <div class="subtitle">Slate for {formatted_date_display}</div>
        <div class="view-toggle">
            <button class="view-btn active" onclick="openView(event, 'view-by-game')">By Game</button>
            <button class="view-btn" onclick="openView(event, 'view-flat')">All Plays (Highest Edge First)</button>
        </div>
    """
    
    if not games_slate or all(not g['plays'] for g in games_slate):
        html_content += "<p><em>No matchup data available for today's slate.</em></p>"
    else:
        # --- View 1: By Game (tabbed) ---
        html_content += '<div id="view-by-game" class="view-panel active">'
        html_content += '<div class="subtitle">Grouped by Game Matchup</div>'

        html_content += '<div class="tabs-container">'
        for idx, game in enumerate(games_slate):
            active_class = " active" if idx == 0 else ""
            html_content += f'<button class="tab-btn{active_class}" onclick="openTab(event, \'game-{idx}\')">{game["game_label"]}</button>'
        html_content += '</div>'

        for idx, game in enumerate(games_slate):
            active_class = " active" if idx == 0 else ""
            html_content += f'<div id="game-{idx}" class="tab-content{active_class}">'
            html_content += f'<h2>{game["game_label"]} Matchups</h2>'

            if not game["plays"]:
                html_content += '<p>No evaluated batters found for this game.</p>'
            else:
                html_content += '<div class="card-grid">'
                for play in game["plays"]:
                    html_content += render_matchup_card(play, show_game_label=False)
                html_content += '</div>'
            html_content += '</div>'
        html_content += '</div>'

        # --- View 2: All Plays, flat list sorted by edge score descending ---
        html_content += '<div id="view-flat" class="view-panel">'
        html_content += '<div class="subtitle">Every evaluated matchup across the slate, highest Edge Score first</div>'

        if not all_plays:
            html_content += '<p>No evaluated batters found for this slate.</p>'
        else:
            html_content += '<div class="card-grid">'
            for play in all_plays:
                html_content += render_matchup_card(play, show_game_label=True)
            html_content += '</div>'
        html_content += '</div>'

    html_content += """
    </body>
    </html>
    """
    
    filename = f"daily_report_{target_date}.html"
    with open(filename, "w", encoding="utf-8") as f:
        f.write(html_content)
        
    console.print(f"[bold green]Tabbed report generated successfully: {filename}[/bold green]")
    db.close()

if __name__ == "__main__":
    generate_slate_report()