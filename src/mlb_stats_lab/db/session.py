from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from mlb_stats_lab.config import DATABASE_URL

# Using standard SQLite connection configurations
engine = create_engine(
    DATABASE_URL, 
    connect_args={"check_same_thread": False},
    echo=False  # Set to True if you want to inspect the generated SQL later
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    """Generator to provide a transactional database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()