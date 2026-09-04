from sqlalchemy import func
from mlb_stats_lab.db.session import SessionLocal
from mlb_stats_lab.db.models import Game, AtBat, Player

def audit_database_coverage():
    db = SessionLocal()
    
    # 1. Seasons & Games
    seasons = db.query(
        Game.season_year, 
        func.count(Game.espn_id).label("total_games"),
        func.sum(func.case((Game.status == "STATUS_FINAL", 1), else_=0)).label("final_games")
    ).group_by(Game.season_year).all()
    
    print("\n📊 Database Coverage Summary:")
    print("-" * 40)
    for year, total, final in seasons:
        print(f"Season {year}: {final} finalized games ({total} scheduled)")
        
    # 2. Total Records
    total_players = db.query(func.count(Player.espn_id)).scalar()
    total_at_bats = db.query(func.count(AtBat.id)).scalar()
    
    print("-" * 40)
    print(f"Total Players Tracked: {total_players}")
    print(f"Total PBP At-Bats/Events: {total_at_bats}")
    print("-" * 40)
    
    db.close()

if __name__ == "__main__":
    audit_database_coverage()