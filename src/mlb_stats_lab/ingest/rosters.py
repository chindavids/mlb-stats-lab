from sqlalchemy.orm import Session
from sqlalchemy.dialects.sqlite import insert
from mlb_stats_lab.client.espn_client import ESPNClient
from mlb_stats_lab.db.models import Team, Player

def ingest_rosters(db: Session, client: ESPNClient) -> int:
    """
    Fetches rosters for all teams currently stored in the database 
    and upserts players into the players table.
    Returns total players processed.
    """
    # Fetch all team IDs from our database
    teams = db.query(Team.espn_id).all()
    if not teams:
        print("No teams found in database. Run `ingest teams` first.")
        return 0

    total_players = 0

    for (team_id,) in teams:
        try:
            data = client.get_team_roster(team_id)
            athletes_groups = data.get("athletes", [])
            
            # ESPN usually groups athletes by position category (pitchers, catchers, infielders, etc.)
            for group in athletes_groups:
                roster_items = group.get("items", [])
                for player_info in roster_items:
                    player_id = int(player_info.get("id", 0))
                    if not player_id:
                        continue
                    
                    full_name = player_info.get("displayName") or player_info.get("fullName") or "Unknown Player"
                    
                    # Extract position if available
                    position_info = player_info.get("position", {})
                    position = position_info.get("abbreviation") or position_info.get("name")

                    player_dict = {
                        "espn_id": player_id,
                        "full_name": full_name,
                        "position": position,
                        "team_id": team_id
                    }

                    # Pythonic SQLite Upsert
                    stmt = insert(Player).values(**player_dict)
                    stmt = stmt.on_conflict_do_update(
                        index_elements=["espn_id"],
                        set_={
                            "full_name": stmt.excluded.full_name,
                            "position": stmt.excluded.position,
                            "team_id": stmt.excluded.team_id
                        }
                    )
                    
                    db.execute(stmt)
                    total_players += 1

            db.commit()
            print(f"Ingested roster for team ID {team_id}")
            
        except Exception as e:
            db.rollback()
            print(f"Error fetching roster for team ID {team_id}: {e}")

    return total_players