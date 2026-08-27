from sqlalchemy.orm import Session
from sqlalchemy.dialects.sqlite import insert
from mlb_stats_lab.client.espn_client import ESPNClient
from mlb_stats_lab.db.models import Team

def ingest_teams(db: Session, client: ESPNClient) -> int:
    """
    Fetches all teams from ESPN and upserts them into the database.
    Returns the number of teams processed.
    """
    data = client.get_teams()
    
    # ESPN nests the actual team data inside 'sports' -> 'leagues' -> 'teams'
    try:
        sports = data.get("sports", [])
        leagues = sports[0].get("leagues", [])
        teams_data = leagues[0].get("teams", [])
    except IndexError:
        return 0

    processed_count = 0

    for item in teams_data:
        t_info = item.get("team", {})
        espn_id = int(t_info.get("id", 0))
        
        if not espn_id:
            continue

        team_dict = {
            "espn_id": espn_id,
            "abbreviation": t_info.get("abbreviation", "UNK"),
            "display_name": t_info.get("displayName", "Unknown Team"),
            "division_id": None # Can be enriched later if needed
        }

        # Pythonic Upsert: Insert, and if espn_id exists, update the other columns
        stmt = insert(Team).values(**team_dict)
        stmt = stmt.on_conflict_do_update(
            index_elements=["espn_id"],
            set_={
                "abbreviation": stmt.excluded.abbreviation,
                "display_name": stmt.excluded.display_name
            }
        )
        
        db.execute(stmt)
        processed_count += 1

    db.commit()
    return processed_count