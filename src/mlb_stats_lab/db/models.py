from sqlalchemy import Column, Integer, String, Float, Boolean, ForeignKey, JSON, Index, DateTime
from sqlalchemy.sql import func
from mlb_stats_lab.db.session import Base, engine

class Team(Base):
    __tablename__ = "teams"
    espn_id = Column(Integer, primary_key=True, index=True)
    abbreviation = Column(String, nullable=False)
    display_name = Column(String, nullable=False)
    division_id = Column(Integer)

class Player(Base):
    __tablename__ = "players"
    espn_id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String, nullable=False)
    position = Column(String)
    team_id = Column(Integer, ForeignKey("teams.espn_id"), index=True)
    bats = Column(String)
    throws = Column(String)

class Game(Base):
    __tablename__ = "games"
    espn_id = Column(Integer, primary_key=True, index=True)
    date = Column(String, nullable=False) # Storing as YYYYMMDD string for easy querying
    season_year = Column(Integer, nullable=False)
    season_type = Column(Integer)
    status = Column(String)
    venue_id = Column(Integer)
    home_team_id = Column(Integer, ForeignKey("teams.espn_id"))
    away_team_id = Column(Integer, ForeignKey("teams.espn_id"))
    home_score = Column(Integer)
    away_score = Column(Integer)

    __table_args__ = (Index('ix_games_season_date', 'season_year', 'date'),)

class GameLineup(Base):
    __tablename__ = "game_lineups"
    id = Column(Integer, primary_key=True, autoincrement=True)
    game_id = Column(Integer, ForeignKey("games.espn_id"), index=True)
    player_id = Column(Integer, ForeignKey("players.espn_id"), index=True)
    team_id = Column(Integer, ForeignKey("teams.espn_id"))
    batting_order = Column(Integer)
    position = Column(String)

    __table_args__ = (Index('ix_lineups_game_team', 'game_id', 'team_id'),)

class AtBat(Base):
    __tablename__ = "at_bats"
    id = Column(Integer, primary_key=True, autoincrement=True)
    game_id = Column(Integer, ForeignKey("games.espn_id"), index=True)
    batter_id = Column(Integer, ForeignKey("players.espn_id"))
    pitcher_id = Column(Integer, ForeignKey("players.espn_id"))
    inning = Column(Integer)
    event_type = Column(String)
    is_at_bat = Column(Boolean, default=False)
    is_hit = Column(Boolean, default=False)

    __table_args__ = (Index('ix_atbats_batter_pitcher', 'batter_id', 'pitcher_id'),)

class PlayerSeasonStat(Base):
    __tablename__ = "player_season_stats"
    id = Column(Integer, primary_key=True, autoincrement=True)
    player_id = Column(Integer, ForeignKey("players.espn_id"))
    season_year = Column(Integer, nullable=False)
    season_type = Column(Integer)
    category = Column(String) # 'batting' or 'pitching'
    stats = Column(JSON) # Normalized JSON payload

    __table_args__ = (Index('ix_pss_player_season_cat', 'player_id', 'season_year', 'category', unique=True),)

class PlayerGameLog(Base):
    __tablename__ = "player_game_logs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    player_id = Column(Integer, ForeignKey("players.espn_id"))
    game_id = Column(Integer, ForeignKey("games.espn_id"), index=True)
    season_year = Column(Integer, nullable=False)
    category = Column(String)
    stats = Column(JSON)

    __table_args__ = (Index('ix_pgl_player_season', 'player_id', 'season_year'),)

class IngestRun(Base):
    __tablename__ = "ingest_runs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    job_name = Column(String, nullable=False) # e.g., 'gamelogs'
    season = Column(Integer, nullable=False)
    last_cursor = Column(String) # To track where we left off (e.g., last date or player_id)
    status = Column(String) # 'in_progress', 'completed', 'failed'
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (Index('ix_ingest_job_season', 'job_name', 'season', unique=True),)

def init_db():
    """Creates all tables in the SQLite database."""
    Base.metadata.create_all(bind=engine)
