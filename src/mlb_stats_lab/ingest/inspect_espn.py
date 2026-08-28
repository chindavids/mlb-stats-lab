import sys
import json
import requests
from rich.console import Console

console = Console()

def inspect_game(game_id: str):
    url = f"https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/summary?event={game_id}"
    console.print(f"[cyan]Fetching game {game_id} from ESPN...[/cyan]")
    
    resp = requests.get(url, timeout=10)
    if resp.status_code != 200:
        console.print(f"[red]HTTP Error {resp.status_code}: Game payload unavailable.[/red]")
        return

    data = resp.json()
    
    # Save full JSON to inspect structure
    filename = f"debug_game_{game_id}.json"
    with open(filename, "w") as f:
        json.dump(data, f, indent=2)
    console.print(f"[green]Saved full raw JSON to {filename}[/green]")

    # Check key structures for ingestion failure points
    header = data.get("header", {}).get("competitions", [{}])[0]
    status_type = header.get("status", {}).get("type", {}).get("name")
    plays = data.get("plays", [])
    boxscore = data.get("boxscore", {})
    
    console.print(f"Status: [yellow]{status_type}[/yellow]")
    console.print(f"Play-by-Play Events: [yellow]{len(plays)}[/yellow]")
    console.print(f"Has Boxscore Teams: [yellow]{'teams' in boxscore}[/yellow]")

if __name__ == "__main__":
    if len(sys.argv) > 1:
        inspect_game(sys.argv[1])
    else:
        console.print("[red]Please provide a game_id. Example: python inspect_espn.py 401234567[/red]")