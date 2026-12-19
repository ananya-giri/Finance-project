from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker
from backend.app.config import DATABASE_URL

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if "sqlite" in DATABASE_URL else {},
    echo=False
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

_ADDITIVE_SQLITE_COLUMNS = {
    "market_intelligence_events": {
        "sentiment_score": "FLOAT",
        "sentiment_method": "VARCHAR(30)",
    },
    "orchestration_runs": {
        "run_mode": "VARCHAR(40)",
        "success_rate": "FLOAT",
        "schema_validity_rate": "FLOAT",
        "mean_evidence_quality": "FLOAT",
        "mean_completeness": "FLOAT",
        "disagreement_score": "FLOAT",
        "abstained": "BOOLEAN",
    },
    "agent_execution_traces": {
        "evidence_quality": "FLOAT",
        "data_completeness": "FLOAT",
        "data_freshness": "VARCHAR(64)",
        "schema_valid": "BOOLEAN",
    },
}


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
        portfolio,
        user
    )
    Base.metadata.create_all(bind=engine)
    _migrate_sqlite_columns(engine)


def _migrate_sqlite_columns(bind=None):
    """Additive column migrations for existing SQLite databases."""
    target = bind or engine
    dialect_name = getattr(getattr(target, "dialect", None), "name", "")
    if dialect_name != "sqlite":
        return

    inspector = inspect(target)
    table_names = set(inspector.get_table_names())

    def _apply(conn):
        for table, columns in _ADDITIVE_SQLITE_COLUMNS.items():
            if table not in table_names:
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            for name, ddl in columns.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))

    from sqlalchemy.engine import Engine

    if isinstance(target, Engine):
        with target.begin() as conn:
            _apply(conn)
    else:
        _apply(target)


@event.listens_for(Base.metadata, "after_create")
def _auto_migrate_after_create(target, connection, **kwargs):
    _migrate_sqlite_columns(connection)
