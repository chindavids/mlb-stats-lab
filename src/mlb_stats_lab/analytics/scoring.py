def calculate_hit_edge_score(
    bat_form_ba: float, 
    split_ba: float, 
    pit_opp_ba: float, 
    bvp_ba: float
) -> float:
    """
    Calculates expected Batting Average (BA) and normalizes to a 0-100 Hit Edge Score.
    Designed specifically to predict 1+ Hit per game prop outcomes.
    """
    # 1. Sabermetric Contact Weighting
    expected_ba = (
        (0.40 * bat_form_ba) + 
        (0.35 * split_ba) + 
        (0.15 * pit_opp_ba) + 
        (0.10 * bvp_ba)
    )
    
    # 2. Normalize against MLB average Batting Average (~.245)
    # A .245 expected BA maps to 50.0. A .350 expected BA maps to ~71.4.
    edge_score = (expected_ba / 0.245) * 50.0
    
    return round(min(max(edge_score, 0.0), 100.0), 1)