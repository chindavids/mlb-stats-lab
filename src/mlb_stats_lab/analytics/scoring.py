def calculate_edge_score(split_ops: float, pit_form_ops: float, bat_form_ops: float, bvp_ops: float) -> float:
    """
    Calculates the expected OPS and normalizes to a 100-point Matchup Edge Score.
    Uses typical sabermetric weighting for L/R splits and momentum.
    """
    # Sabermetric expected OPS weighting
    expected_ops = (0.40 * split_ops) + (0.30 * pit_form_ops) + (0.20 * bat_form_ops) + (0.10 * bvp_ops)
    
    # Normalize against league average OPS (~0.720) to create a 0-100 rating
    edge_score = min(max((expected_ops / 0.720) * 50, 0), 100)
    return round(edge_score, 1)