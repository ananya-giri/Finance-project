from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker
from backend.app.config import DATABASE_URL

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if "sqlite" in DATABASE_URL else {},
    echo=False
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def init_db():
    # Import models to ensure they are registered with Base metadata
    from backend.app.models import (
        company,
        financial_statement,
        structured_metrics,
        unstructured_doc,
        document_chunk,
        update_log,
        market_intelligence,
        multi_agent,
        predictions,
        scenario,
        recommendations,
        explainability,
        impact_assessment,
        portfolio
    )
    Base.metadata.create_all(bind=engine)
    _migrate_sqlite_columns()


def _migrate_sqlite_columns():
    """Additive column migrations for existing SQLite databases."""
    if "sqlite" not in DATABASE_URL:
        return
    from sqlalchemy import inspect, text

    additions = {
        "market_intelligence_events": {
            "sentiment_score": "FLOAT",
            "sentiment_method": "VARCHAR(30)",
        },
    }
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table, columns in additions.items():
            if table not in inspector.get_table_names():
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            for name, ddl in columns.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))

