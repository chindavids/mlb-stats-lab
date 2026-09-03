def get_park_factor(home_team_id: int) -> float:
    """
    Returns the MLB Park Hit Factor for a given home team's stadium.
    Values > 1.00 favor hitters, < 1.00 favor pitchers.
    """
    # Map of ESPN Team IDs to Park Factors (Base Hit Multipliers)
    park_factors = {
        18: 1.12,  # Colorado Rockies (Coors Field) - Extremely Hitter Friendly
        2: 1.06,   # Boston Red Sox (Fenway Park)
        17: 1.05,  # Cincinnati Reds (Great American Ball Park)
        7: 1.04,   # Kansas City Royals (Kauffman Stadium)
        1: 1.02,   # Baltimore Orioles (Camden Yards)
        22: 1.01,  # Philadelphia Phillies (Citizens Bank Park)
        19: 1.00,  # Los Angeles Dodgers (Dodger Stadium) - Neutral
        29: 0.99,  # Arizona Diamondbacks (Chase Field)
        14: 0.98,  # Toronto Blue Jays (Rogers Centre)
        10: 0.97,  # New York Yankees (Yankee Stadium)
        25: 0.95,  # San Diego Padres (Petco Park)
        12: 0.93   # Seattle Mariners (T-Mobile Park) - Extremely Pitcher Friendly
    }
    
    # Default to a neutral 1.00 for any unmapped team IDs
    return park_factors.get(home_team_id, 1.00)