def calculate_hit_edge_score(
    bat_form_ba: float, 
    split_ba: float, 
    pit_opp_ba: float, 
    bullpen_ba: float,
    bvp_ba: float,
    park_factor: float = 1.00
) -> float:
    """
    Calculates expected Batting Average (BA) accounting for bullpen exposure 
    and stadium environment, normalized to a 0-100 scale.
    """
    # Sabermetric Contact Weighting
    expected_ba = (
        (0.35 * bat_form_ba) + 
        (0.30 * split_ba) + 
        (0.15 * pit_opp_ba) + 
        (0.15 * bullpen_ba) + 
        (0.05 * bvp_ba)
    )
    
    # Apply Park Factor Multiplier
    adjusted_ba = expected_ba * park_factor
    
    # Normalize against MLB average Batting Average (~.245)
    edge_score = (adjusted_ba / 0.245) * 50.0
    
    return round(min(max(edge_score, 0.0), 100.0), 1)