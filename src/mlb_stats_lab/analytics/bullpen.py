import pandas as pd
from sqlalchemy.orm import Session
from sqlalchemy import text

def get_late_inning_bullpen_ba(
    db: Session, 
    team_id: int, 
    season_year: int, 
    before_date: str = None
) -> float:
    """
    Measures a team's bullpen vulnerability by calculating the Batting Average
    they allow in the 7th inning or later over their recent games.
    """
    # We use raw SQL for this complex join to find AtBats where the fielding team is `team_id`
    # and the inning is 7 or higher.
    
    date_filter = f"AND g.date < '{before_date}'" if before_date else ""
    
    query = f"""
        SELECT 
            SUM(ab.is_hit) as late_hits,
            SUM(ab.is_at_bat) as late_abs
        FROM at_bats ab
        JOIN games g ON ab.game_id = g.espn_id
        JOIN game_lineups gl ON ab.game_id = gl.game_id AND ab.batter_id = gl.player_id
        WHERE g.season_year = {season_year}
          AND gl.team_id != {team_id}  -- The batter belongs to the OTHER team (meaning our target team is pitching)
          AND ab.inning >= 7           -- 7th inning or later isolates the bullpen
          {date_filter}
        ORDER BY g.date DESC
        LIMIT 2000 -- Look at roughly the last 15-20 games of at-bats
    """
    
    result = db.execute(text(query)).fetchone()
    
    if result and result.late_abs and result.late_abs > 0:
        return float(result.late_hits) / float(result.late_abs)
        
    return 0.245 # League average fallback if no data