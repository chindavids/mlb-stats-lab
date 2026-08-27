import requests
import urllib.parse
from sqlalchemy.orm import Session
from rich.progress import track
from rich.console import Console

from mlb_stats_lab.db.session import SessionLocal
from mlb_stats_lab.db.models import Player

console = Console()

def backfill_handedness():
    db = SessionLocal()
    
    # 1. Find all players missing handedness data
    players = db.query(Player).filter((Player.throws == None) | (Player.bats == None)).all()
    
    if not players:
        console.print("[green]All players already have handedness data![/green]")
        db.close()
        return
        
    console.print(f"[cyan]Backfilling handedness for {len(players)} players using Official MLB API...[/cyan]")
    
    updates = 0
    not_found = []
    
    # 2. Loop through players and hit the MLB Stats API by name
    for player in track(players, description="Fetching from MLB..."):
        # URL encode the player's name (e.g. "Pedro Martinez" -> "Pedro%20Martinez")
        safe_name = urllib.parse.quote(player.full_name)
        url = f"https://statsapi.mlb.com/api/v1/people/search?names={safe_name}"
        
        try:
            resp = requests.get(url, timeout=5)
            if resp.status_code == 200:
                data = resp.json()
                people = data.get("people") or []
                
                if people:
                    # Grab the first match from the search results
                    person = people[0]
                    bats = (person.get("batSide") or {}).get("code")
                    throws = (person.get("pitchHand") or {}).get("code")
                    
                    if bats or throws:
                        player.bats = bats
                        player.throws = throws
                        updates += 1
                    else:
                        not_found.append(player.full_name)
                else:
                    not_found.append(player.full_name)
                    
        except Exception:
            not_found.append(player.full_name)
            
    # 3. Save the updates to SQLite
    db.commit()
    db.close()
    
    console.print(f"[green]Successfully updated {updates} players![/green]")
    if not_found:
        console.print(f"[yellow]Could not find data for {len(not_found)} players. Run again later or update manually.[/yellow]")

if __name__ == "__main__":
    backfill_handedness()