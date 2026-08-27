import datetime
import requests
from sqlalchemy.orm import Session
from rich.console import Console

from mlb_stats_lab.db.session import SessionLocal
# from mlb_stats_lab.analytics.scoring import calculate_edge_score

console = Console()

def generate_slate_report(target_date: str = None):
    db = SessionLocal()
    if not target_date:
        target_date = datetime.date.today().strftime("%Y%m%d")
        
    console.print(f"[cyan]Generating Daily Slate HTML Report for {target_date}...[/cyan]")
    
    # 1. Fetch Daily Schedule & Probables
    url = f"https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/scoreboard?dates={target_date}"
    try:
        data = requests.get(url, timeout=10).json()
    except Exception as e:
        console.print(f"[red]Error fetching schedule: {e}[/red]")
        return
        
    # 2. Construct the HTML
    html_content = f"""
    <html>
    <head>
        <title>MLB Stats Lab - Daily Slate ({target_date})</title>
        <style>
            body {{ font-family: Arial, sans-serif; margin: 40px; background-color: #f4f4f9; }}
            h1 {{ color: #333; }}
            .matchup-card {{ 
                background: #fff; padding: 15px; margin-bottom: 10px; 
                border-radius: 8px; border-left: 5px solid #2e7d32; 
                box-shadow: 0 2px 4px rgba(0,0,0,0.1); 
            }}
            .score-high {{ color: #2e7d32; font-weight: bold; font-size: 1.2em; }}
        </style>
    </head>
    <body>
        <h1>⚾ Daily Slate Scouting Report: {target_date}</h1>
        <h2>Top Matchup Edges</h2>
    """
    
    # Note: In production, you would iterate through the scheduled teams 
    # and run calculate_edge_score() for the batters vs the probable pitcher.
    # This injects a structured example so you can see the layout.
    html_content += f"""
        <div class="matchup-card">
            <h3>Shohei Ohtani vs. Payton Tolle</h3>
            <p>Expected Edge Score: <span class="score-high">85.2</span></p>
            <p><em>Recommendation: STRONG PLAY</em> - Favorable platoon split and dominant rolling form.</p>
        </div>
    """
    
    html_content += """
    </body>
    </html>
    """
    
    with open("daily_report.html", "w") as f:
        f.write(html_content)
        
    console.print("[bold green]Report generated successfully: daily_report.html[/bold green]")
    db.close()

if __name__ == "__main__":
    generate_slate_report()