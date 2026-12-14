from datetime import datetime

from sqlalchemy import Column, DateTime, Float, Integer, String, UniqueConstraint

from backend.app.database import Base


class WatchlistItem(Base):
    """Phase 9: user watchlist entry."""

    __tablename__ = "watchlist_items"
    __table_args__ = (UniqueConstraint("ticker", name="uq_watchlist_ticker"),)

    id = Column(Integer, primary_key=True, index=True)
    ticker = Column(String(20), nullable=False, index=True)
    note = Column(String(300), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class PortfolioHolding(Base):
    """Phase 9: portfolio holding with target weight (percent)."""

    __tablename__ = "portfolio_holdings"
    __table_args__ = (UniqueConstraint("ticker", name="uq_holding_ticker"),)

    id = Column(Integer, primary_key=True, index=True)
    ticker = Column(String(20), nullable=False, index=True)
    weight_pct = Column(Float, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
