import logging
import json
from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional
from sqlalchemy.orm import Session
import yfinance as yf

from backend.app.models.market_intelligence import EconomicIndicator, MarketIntelligenceEvent
from backend.app.config import ALLOW_SAMPLE_EVENTS
from backend.app.models.update_log import UpdateLog

logger = logging.getLogger("market_intelligence")

# ============================================================================
# Definitions
# ============================================================================

ECONOMIC_INDICATOR_DEFINITIONS = [
    # 1. Exchange Rates
    {
        "category": "EXCHANGE_RATE",
        "name": "EUR / USD",
        "symbol": "EURUSD=X",
        "unit": "USD",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API"
    },
    {
        "category": "EXCHANGE_RATE",
        "name": "GBP / USD",
        "symbol": "GBPUSD=X",
        "unit": "USD",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API"
    },
    {
        "category": "EXCHANGE_RATE",
        "name": "USD / JPY",
        "symbol": "USDJPY=X",
        "unit": "JPY",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API"
    },
    {
        "category": "EXCHANGE_RATE",
        "name": "USD / INR",
        "symbol": "USDINR=X",
        "unit": "INR",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API"
    },
    {
        "category": "EXCHANGE_RATE",
        "name": "USD / CAD",
        "symbol": "CAD=X",
        "unit": "CAD",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API"
    },

    # 2. Inflation Rates
    {
        "category": "INFLATION_RATE",
        "name": "US Headline CPI YoY",
        "symbol": "CPI-US-HEADLINE",
        "unit": "%",
        "frequency": "MONTHLY",
        "source": "FRED fredgraph CSV"
    },
    {
        "category": "INFLATION_RATE",
        "name": "US Core CPI YoY",
        "symbol": "CPI-US-CORE",
        "unit": "%",
        "frequency": "MONTHLY",
        "source": "FRED fredgraph CSV"
    },
    {
        "category": "INFLATION_RATE",
        "name": "Eurozone HICP Inflation",
        "symbol": "CPI-EU-HICP",
        "unit": "%",
        "frequency": "MONTHLY",
        "source": "No live source configured"
    },
    {
        "category": "INFLATION_RATE",
        "name": "UK CPI Inflation YoY",
        "symbol": "CPI-UK-HEADLINE",
        "unit": "%",
        "frequency": "MONTHLY",
        "source": "No live source configured"
    },

    # 3. Interest Rates
    {
        "category": "INTEREST_RATE",
        "name": "US 10-Year Treasury Yield",
        "symbol": "^TNX",
        "unit": "%",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API (^TNX)"
    },
    {
        "category": "INTEREST_RATE",
        "name": "US 13-Week Treasury Bill",
        "symbol": "^IRX",
        "unit": "%",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API (^IRX)"
    },
    {
        "category": "INTEREST_RATE",
        "name": "US Federal Funds Rate (Upper)",
        "symbol": "RATE-FEDFUNDS",
        "unit": "%",
        "frequency": "MONTHLY",
        "source": "FRED fredgraph CSV (FEDFUNDS)"
    },
    {
        "category": "INTEREST_RATE",
        "name": "ECB Main Refinancing Rate",
        "symbol": "RATE-ECB",
        "unit": "%",
        "frequency": "MONTHLY",
        "source": "No live source configured"
    },

    # 4. Commodity Prices
    {
        "category": "COMMODITY_PRICE",
        "name": "Crude Oil WTI",
        "symbol": "CL=F",
        "unit": "$/bbl",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API (CL=F)"
    },
    {
        "category": "COMMODITY_PRICE",
        "name": "Brent Crude Oil",
        "symbol": "BZ=F",
        "unit": "$/bbl",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API (BZ=F)"
    },
    {
        "category": "COMMODITY_PRICE",
        "name": "Gold Spot / Futures",
        "symbol": "GC=F",
        "unit": "$/oz",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API (GC=F)"
    },
    {
        "category": "COMMODITY_PRICE",
        "name": "Natural Gas Futures",
        "symbol": "NG=F",
        "unit": "$/MMBtu",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API (NG=F)"
    },
    {
        "category": "COMMODITY_PRICE",
        "name": "Copper Futures",
        "symbol": "HG=F",
        "unit": "$/lb",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API (HG=F)"
    },

    # 5. Stock Market Indices
    {
        "category": "STOCK_INDEX",
        "name": "S&P 500",
        "symbol": "^GSPC",
        "unit": "pts",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API"
    },
    {
        "category": "STOCK_INDEX",
        "name": "Nasdaq Composite",
        "symbol": "^IXIC",
        "unit": "pts",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API (^IXIC)"
    },
    {
        "category": "STOCK_INDEX",
        "name": "Dow Jones Industrial",
        "symbol": "^DJI",
        "unit": "pts",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API"
    },
    {
        "category": "STOCK_INDEX",
        "name": "FTSE 100",
        "symbol": "^FTSE",
        "unit": "pts",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API (^FTSE)"
    },
    {
        "category": "STOCK_INDEX",
        "name": "Nikkei 225",
        "symbol": "^N225",
        "unit": "pts",
        "frequency": "REALTIME",
        "source": "Yahoo Finance chart API (^N225)"
    },

    # 6. Industry Growth Rates
    {
        "category": "INDUSTRY_GROWTH",
        "name": "Technology & AI Software Growth",
        "symbol": "GROWTH-TECH",
        "unit": "% YoY",
        "frequency": "ANNUAL",
        "source": "XLK ETF 1y price change (proxy, not industry revenue growth)"
    },
    {
        "category": "INDUSTRY_GROWTH",
        "name": "Clean Energy & Renewables Growth",
        "symbol": "GROWTH-CLEAN-ENERGY",
        "unit": "% YoY",
        "frequency": "ANNUAL",
        "source": "ICLN ETF 1y price change (proxy, not industry revenue growth)"
    },
    {
        "category": "INDUSTRY_GROWTH",
        "name": "Semiconductor Manufacturing Growth",
        "symbol": "GROWTH-SEMICONDUCTOR",
        "unit": "% YoY",
        "frequency": "ANNUAL",
        "source": "SMH ETF 1y price change (proxy, not industry revenue growth)"
    },
    {
        "category": "INDUSTRY_GROWTH",
        "name": "Healthcare & Biotech Growth",
        "symbol": "GROWTH-HEALTHCARE",
        "unit": "% YoY",
        "frequency": "ANNUAL",
        "source": "XLV ETF 1y price change (proxy, not industry revenue growth)"
    },
    {
        "category": "INDUSTRY_GROWTH",
        "name": "Financial Services & Fintech Growth",
        "symbol": "GROWTH-FINTECH",
        "unit": "% YoY",
        "frequency": "ANNUAL",
        "source": "XLF ETF 1y price change (proxy, not industry revenue growth)"
    }
]

# Seeded Geopolitical, Regulatory, and News Events
SEED_EVENTS = [
    {
        "title": "US Section 301 EV and Semiconductor Tariff Restructuring",
        "summary": "United States Trade Representative finalized tariff increases to 100% on electric vehicles, 50% on advanced semiconductors, and 25% on lithium-ion EV batteries, impacting global supply chains.",
        "event_type": "TARIFF_CHANGE",
        "impact_category": "SUPPLY_CHAIN",
        "severity": "CRITICAL",
        "sentiment": "NEGATIVE",
        "source": "Office of the US Trade Representative (USTR)",
        "source_url": "https://ustr.gov/issue-areas/enforcement/section-301-investigations",
        "affected_sectors": ["Technology", "Automotive", "Semiconductors"],
        "affected_tickers": ["TSLA", "NVDA", "INTC"]
    },
    {
        "title": "Multilateral Export Controls Imposed on Advanced Gate-All-Around (GAA) Tech",
        "summary": "Coordinated trade restrictions enforce licensing barriers on photolithography and electronic design automation (EDA) software for sub-3nm nodes.",
        "event_type": "TRADE_RESTRICTION",
        "impact_category": "REGULATORY",
        "severity": "HIGH",
        "sentiment": "NEGATIVE",
        "source": "Bureau of Industry and Security (BIS)",
        "source_url": "https://bis.doc.gov",
        "affected_sectors": ["Technology", "Semiconductors"],
        "affected_tickers": ["NVDA", "ASML", "AMD"]
    },
    {
        "title": "OFAC Secondary Financial Sanctions Target Cross-Border Payment Gateways",
        "summary": "Department of Treasury expands secondary sanctions targeting foreign banking institutions that facilitate prohibited transactions for dual-use defense components.",
        "event_type": "SANCTION",
        "impact_category": "FINANCIAL",
        "severity": "CRITICAL",
        "sentiment": "NEGATIVE",
        "source": "US Department of Treasury OFAC",
        "source_url": "https://home.treasury.gov/policy-issues/office-of-foreign-assets-control-sanctions",
        "affected_sectors": ["Financials", "Banking", "Logistics"],
        "affected_tickers": ["JPM", "BAC", "C"]
    },
    {
        "title": "Export Quotas Tightened on Critical Battery Minerals and Rare Earth Elements",
        "summary": "Key mining hubs implement mandatory export approval licenses for refined gallium, germanium, and graphite, driving up EV battery component prices.",
        "event_type": "IMPORT_EXPORT_CURB",
        "impact_category": "SUPPLY_CHAIN",
        "severity": "HIGH",
        "sentiment": "NEGATIVE",
        "source": "Ministry of Commerce Trade Notice",
        "source_url": "https://trade.gov",
        "affected_sectors": ["Materials", "Automotive", "Energy"],
        "affected_tickers": ["TSLA", "ALB", "CAT"]
    },
    {
        "title": "OECD Pillar Two 15% Global Minimum Corporate Tax Enactment",
        "summary": "Over 55 jurisdictions complete transposition of the 15% Global Anti-Base Erosion (GloBE) minimum corporate tax rate for multinational enterprises earning over €750M.",
        "event_type": "TAX_POLICY",
        "impact_category": "FINANCIAL",
        "severity": "HIGH",
        "sentiment": "NEUTRAL",
        "source": "OECD Tax Policy Directorate",
        "source_url": "https://oecd.org/tax/beps/pillar-two",
        "affected_sectors": ["Technology", "Healthcare", "Financials"],
        "affected_tickers": ["AAPL", "MSFT", "GOOGL", "PFE"]
    },
    {
        "title": "European Union Corporate Sustainability Due Diligence Directive (CSDDD)",
        "summary": "EU member states approve landmark regulation mandating large corporations to assess and mitigate human rights and environmental harms across their entire supply chain.",
        "event_type": "GOVERNMENT_REGULATION",
        "impact_category": "REGULATORY",
        "severity": "HIGH",
        "sentiment": "NEUTRAL",
        "source": "European Commission Legal Register",
        "source_url": "https://commission.europa.eu",
        "affected_sectors": ["Consumer Goods", "Manufacturing", "Energy"],
        "affected_tickers": ["NKE", "SHEL", "XOM"]
    },
    {
        "title": "Global Semiconductor Supply Resilience & Capacity Report 2025-2027",
        "summary": "In-depth intelligence report on sovereign foundry subsidies (CHIPS Act, EU Chips) indicating 22% domestic capacity growth by 2027 alongside continued packaging concentration risks.",
        "event_type": "MARKET_REPORT",
        "impact_category": "COMPETITIVE",
        "severity": "MEDIUM",
        "sentiment": "POSITIVE",
        "source": "Semiconductor Industry Intelligence Group",
        "source_url": "https://marketreports.finintel.internal",
        "affected_sectors": ["Semiconductors", "Technology"],
        "affected_tickers": ["TSM", "INTC", "NVDA"]
    },
    {
        "title": "Federal Reserve Monetary Policy Committee Signal & Neutral Rate Assessment",
        "summary": "Economic analysis reviewing terminal neutral interest rates (R-star), labor market tightness, and sovereign bond duration risk following recent FOMC policy deliberations.",
        "event_type": "NEWS_ARTICLE",
        "impact_category": "FINANCIAL",
        "severity": "MEDIUM",
        "sentiment": "NEUTRAL",
        "source": "Financial Markets Wire",
        "source_url": "https://reuters.com",
        "affected_sectors": ["Financials", "Real Estate"],
        "affected_tickers": ["JPM", "SPY"]
    },
    {
        "title": "EPA Clean Power Plan Greenhouse Gas Emission Standards Finalized",
        "summary": "Environmental Protection Agency establishes rigorous carbon capture requirements for baseload fossil power plants, spurring accelerated utility capital expenditures.",
        "event_type": "GOVERNMENT_REGULATION",
        "impact_category": "ENVIRONMENTAL",
        "severity": "HIGH",
        "sentiment": "NEUTRAL",
        "source": "US Environmental Protection Agency",
        "source_url": "https://epa.gov",
        "affected_sectors": ["Utilities", "Energy", "Clean Tech"],
        "affected_tickers": ["NEE", "DUK", "SO"]
    },
    {
        "title": "Breakthrough Generative Enterprise AI Models Intensify Cloud Hyperscaler Rivalry",
        "summary": "Cloud giants unveil next-generation automated reasoning architectures, triggering intense infrastructure spending and price competition in enterprise cloud hosting.",
        "event_type": "NEWS_ARTICLE",
        "impact_category": "COMPETITIVE",
        "severity": "HIGH",
        "sentiment": "POSITIVE",
        "source": "Tech Intelligence Review",
        "source_url": "https://bloomberg.com",
        "affected_sectors": ["Technology", "Cloud Computing"],
        "affected_tickers": ["MSFT", "GOOGL", "AMZN"]
    }
]

# ============================================================================
# Classification Keywords for # ============================================================================
CLASSIFICATION_TAXONOMY = {
    "FINANCIAL": [
        "interest rate", "inflation", "cpi", "liquidity", "yield", "central bank", "forex",
        "currency", "treasury", "debt", "bond", "federal reserve", "ecb", "banking",
        "credit rating", "capital requirement", "monetary policy", "margin call", "tax rate", "pillar two"
    ],
    "REGULATORY": [
        "regulation", "regulator", "antitrust", "sec", "ftc", "compliance", "directive",
        "mandate", "licensing", "legal ruling", "audit", "penalty", "gdpr", "csddd",
        "disclosure", "enforcement", "court", "decree", "rule", "policy guideline"
    ],
    "POLITICAL": [
        "election", "congress", "parliament", "geopolitical", "diplomatic", "treaty",
        "summit", "sovereign", "war", "conflict", "bilateral", "sanction", "cabinet",
        "national security", "foreign policy", "president", "prime minister"
    ],
    "ENVIRONMENTAL": [
        "climate", "carbon", "emission", "greenhouse", "epa", "environmental", "drought",
        "renewable", "solar", "wind", "net-zero", "biodiversity", "esg", "weather",
        "natural disaster", "pollution", "clean energy", "paris agreement"
    ],
    "SUPPLY_CHAIN": [
        "tariff", "trade restriction", "export curb", "import quota", "shipping", "freight",
        "port", "logistics", "bottleneck", "semiconductor shortage", "raw material",
        "mineral", "lithium", "cobalt", "rare earth", "cargo", "manufacturing delay", "reshoring"
    ],
    "COMPETITIVE": [
        "merger", "acquisition", "market share", "antitrust lawsuit", "patent dispute",
        "rivalry", "pricing war", "competitor", "disruption", "hyperscaler", "ai model",
        "product launch", "monopoly", "outsourcing", "disintermediation"
    ]
}

SECTOR_KEYWORDS = {
    "Technology": ["software", "hardware", "semiconductor", "ai", "cloud", "chip", "eda", "cyber"],
    "Financials": ["bank", "interest", "credit", "lending", "insurance", "capital", "yield", "monetary"],
    "Energy": ["oil", "gas", "crude", "drilling", "refinery", "pipeline", "opec", "energy"],
    "Automotive": ["ev", "electric vehicle", "battery", "automaker", "vehicle", "car"],
    "Healthcare": ["biotech", "pharma", "clinical", "drug", "fda", "hospital", "medical"],
    "Materials": ["copper", "gold", "lithium", "graphite", "rare earth", "steel", "aluminum", "mining"]
}

TICKER_KEYWORDS = {
    "AAPL": ["apple", "iphone", "ios", "mac"],
    "MSFT": ["microsoft", "azure", "windows", "copilot"],
    "NVDA": ["nvidia", "gpu", "cuda", "blackwell", "hopper"],
    "TSLA": ["tesla", "musk", "cybertruck", "megapack"],
    "GOOGL": ["google", "alphabet", "youtube", "gemini", "search"],
    "AMZN": ["amazon", "aws", "ecommerce", "prime"],
    "JPM": ["jpmorgan", "chase", "jamie dimon"],
    "XOM": ["exxon", "mobil", "oil giant"]
}


class MarketIntelligenceService:
    """
    Implements External Market Intelligence Collection:
    - Continuous collection of external economic indicators
    - 6 indicator categories (Exchange, Inflation, Interest, Commodities, Indices, Industry)
    - Geopolitical & regulatory events
    - Relevant news articles and market reports
    - Impact classification engine (Financial, Regulatory, Political, Environmental, Supply Chain, Competitive)
    """

    # FRED series for macro indicators (fredgraph.csv needs no API key).
    FRED_SERIES = {
        "CPI-US-HEADLINE": ("CPIAUCSL", "yoy"),
        "CPI-US-CORE": ("CPILFESL", "yoy"),
        "RATE-FEDFUNDS": ("FEDFUNDS", "level"),
    }
    # Industry growth has no free authoritative feed here; use sector ETF
    # 1-year price change as a clearly labelled proxy, never as revenue growth.
    INDUSTRY_PROXY_ETFS = {
        "GROWTH-TECH": "XLK",
        "GROWTH-CLEAN-ENERGY": "ICLN",
        "GROWTH-SEMICONDUCTOR": "SMH",
        "GROWTH-HEALTHCARE": "XLV",
        "GROWTH-FINTECH": "XLF",
    }

    @classmethod
    def _fred_value(cls, series_id: str, mode: str):
        """Latest FRED value (level or YoY %) plus recent history, or None.

        Returns (current, previous, sparkline, observation_date). YoY is
        aligned by calendar date (same month, prior year), never by row
        offset, so a missing month cannot silently shift the comparison.
        Observation dates are period starts, not publication dates.
        """
        import csv
        import io
        from datetime import date as _date

        import requests

        try:
            resp = requests.get(
                f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}&cosd=2022-01-01",
                timeout=20,
            )
            resp.raise_for_status()
            today = _date.today()
            by_date = {}
            for row in csv.reader(io.StringIO(resp.text)):
                if len(row) != 2 or row[0] == "observation_date":
                    continue
                try:
                    obs_date = _date.fromisoformat(row[0])
                    value = float(row[1])
                except ValueError:
                    continue  # "." missing markers and malformed rows stay missing
                if obs_date <= today:
                    by_date[obs_date] = value
            dates = sorted(by_date)
            if len(dates) < 13:
                return None
            if mode == "yoy":
                series = []
                for obs_date in dates:
                    try:
                        prior = obs_date.replace(year=obs_date.year - 1)
                    except ValueError:
                        continue
                    if prior in by_date and by_date[prior]:
                        series.append((obs_date,
                                       (by_date[obs_date] / by_date[prior] - 1.0) * 100.0))
                if len(series) < 2:
                    return None
            else:
                series = [(d, by_date[d]) for d in dates]
            return (round(series[-1][1], 4), round(series[-2][1], 4),
                    [round(v, 3) for _, v in series[-7:]],
                    series[-1][0].isoformat())
        except Exception as e:
            logger.warning(f"FRED fetch failed for {series_id}: {e}")
            return None

    @classmethod
    def _yfinance_value(cls, symbol: str, period: str = "7d"):
        try:
            hist = yf.Ticker(symbol).history(period=period)
            if hist is None or hist.empty:
                return None
            closes = [float(c) for c in hist["Close"].tolist() if c == c]
            if not closes:
                return None
            prev = closes[-2] if len(closes) >= 2 else None
            return (round(closes[-1], 4),
                    round(prev, 4) if prev is not None else None,
                    [round(c, 3) for c in closes[-7:]], None)
        except Exception as e:
            logger.warning(f"yfinance fetch failed for {symbol}: {e}")
            return None

    @classmethod
    def _yfinance_batch(cls, symbols: List[str], period: str = "7d") -> Dict[str, Any]:
        """Fetch closes for many symbols via the Yahoo chart API, concurrently.

        The yfinance library path times out (30s per symbol) behind some
        proxies, which made a full sync take many minutes; direct chart
        calls with a short timeout fail fast and report symbols
        unavailable instead of hanging the request.
        """
        from concurrent.futures import ThreadPoolExecutor
        from urllib.parse import quote

        import requests

        range_map = {"7d": "7d", "1y": "1y"}
        yahoo_range = range_map.get(period, "7d")

        rate_limited = {"hit": False}

        def fetch(symbol: str):
            if rate_limited["hit"]:
                return symbol, None  # a 429 stops this provider, not one symbol
            try:
                url = (
                    "https://query1.finance.yahoo.com/v8/finance/chart/"
                    f"{quote(symbol, safe='')}?range={yahoo_range}&interval=1d"
                )
                resp = requests.get(
                    url,
                    headers={"User-Agent": "Mozilla/5.0 (FinIntel market intelligence)"},
                    timeout=10,
                )
                if resp.status_code == 429:
                    rate_limited["hit"] = True
                    logger.warning("Yahoo chart rate-limited (429); stopping batch")
                    return symbol, None
                resp.raise_for_status()
                result = resp.json()["chart"]["result"][0]
                timestamps = result.get("timestamp") or []
                raw_closes = result["indicators"]["quote"][0]["close"]
                now_epoch = datetime.utcnow().timestamp()
                bars = [
                    (ts, float(c))
                    for ts, c in zip(timestamps, raw_closes)
                    if c is not None and ts is not None and ts <= now_epoch
                ]
                if not bars:
                    return symbol, None
                closes = [c for _, c in bars]
                prev = closes[-2] if len(closes) >= 2 else None
                last_date = datetime.utcfromtimestamp(bars[-1][0]).date().isoformat()
                return symbol, (
                    round(closes[-1], 4),
                    round(prev, 4) if prev is not None else None,
                    [round(c, 3) for c in closes[-7:]],
                    closes,
                    last_date,
                )
            except Exception as e:
                logger.warning(f"Yahoo chart fetch failed for {symbol}: {e}")
                return symbol, None

        results: Dict[str, Any] = {}
        if not symbols:
            return results
        with ThreadPoolExecutor(max_workers=min(8, len(symbols))) as pool:
            for symbol, value in pool.map(fetch, symbols):
                if value is not None:
                    results[symbol] = value
        return results

    @classmethod
    def collect_all_indicators(cls, db: Session) -> Dict[str, Any]:
        """
        Ingests all 6 categories of economic indicators
        from live sources only (yfinance market quotes, FRED macro series,
        sector-ETF proxies for industry growth). Indicators whose live
        source fails are reported unavailable and left untouched — no
        fallback constants or random sparklines are ever stored as data.
        """
        updated_count = 0
        created_count = 0
        unavailable: List[str] = []

        market_symbols = [
            item["symbol"]
            for item in ECONOMIC_INDICATOR_DEFINITIONS
            if item["symbol"] not in cls.FRED_SERIES
            and item["symbol"] not in cls.INDUSTRY_PROXY_ETFS
        ]
        market_batch = cls._yfinance_batch(market_symbols, period="7d")
        etf_batch = cls._yfinance_batch(
            sorted(set(cls.INDUSTRY_PROXY_ETFS.values())), period="1y"
        )

        for item in ECONOMIC_INDICATOR_DEFINITIONS:
            symbol = item["symbol"]
            source = item["source"]
            fetched = None
            is_daily = False
            if symbol in cls.FRED_SERIES:
                series_id, mode = cls.FRED_SERIES[symbol]
                fetched = cls._fred_value(series_id, mode)
                if fetched is not None:
                    source = (f"FRED fredgraph CSV ({series_id}, "
                              f"obs {fetched[3]})")
            elif symbol in cls.INDUSTRY_PROXY_ETFS:
                etf = cls.INDUSTRY_PROXY_ETFS[symbol]
                raw = etf_batch.get(etf)
                if raw is not None:
                    closes = raw[3]
                    if len(closes) >= 2 and closes[0] > 0:
                        yoy = (closes[-1] / closes[0] - 1.0) * 100.0
                        # No previous value is known for this proxy; leave it
                        # missing instead of copying current (which invented
                        # a 0.0 change).
                        fetched = (round(yoy, 4), None, [], raw[4])
                        source = (f"{etf} ETF 1y price change to {raw[4]} "
                                  "(proxy, not industry revenue growth)")
            elif any(symbol.startswith(p) for p in ["^", "CL=", "BZ=", "GC=", "NG=", "HG=", "EURUSD", "GBPUSD", "USDJPY", "USDINR", "CAD="]):
                raw = market_batch.get(symbol)
                if raw is not None:
                    fetched = (raw[0], raw[1], raw[2], raw[4])
                    is_daily = True
                    source = f"Yahoo Finance chart API ({symbol}, bar {raw[4]})"

            if fetched is None:
                unavailable.append(symbol)
                # Mark any pre-existing row stale so old fallback constants
                # are never presented as live data.
                existing_stale = (
                    db.query(EconomicIndicator)
                    .filter(EconomicIndicator.symbol == symbol)
                    .first()
                )
                if existing_stale and "stale" not in (existing_stale.source or ""):
                    existing_stale.source = f"{existing_stale.source} (stale, no live source)"
                continue
            curr_val, prev_val, sparkline = fetched[0], fetched[1], fetched[2]
            # change_24h is only meaningful for daily market series. Monthly
            # FRED values and the annual ETF proxy leave it NULL instead of
            # storing a monthly/annual move under a 24h label, or 0.0.
            if is_daily and prev_val:
                change_24h = round(curr_val - prev_val, 4)
                change_pct = round((change_24h / prev_val) * 100, 2)
            else:
                change_24h = None
                change_pct = None

            existing = db.query(EconomicIndicator).filter(EconomicIndicator.symbol == symbol).first()
            if existing:
                existing.previous_value = prev_val
                existing.current_value = curr_val
                existing.change_24h = change_24h
                existing.change_pct_24h = change_pct
                existing.historical_sparkline = json.dumps(sparkline)
                existing.source = source
                existing.last_updated = datetime.utcnow()
                updated_count += 1
            else:
                db.add(EconomicIndicator(
                    category=item["category"],
                    name=item["name"],
                    symbol=symbol,
                    current_value=curr_val,
                    previous_value=prev_val,
                    unit=item["unit"],
                    change_24h=change_24h,
                    change_pct_24h=change_pct,
                    frequency=item["frequency"],
                    source=source,
                    historical_sparkline=json.dumps(sparkline),
                    last_updated=datetime.utcnow()
                ))
                created_count += 1

        db.commit()
        logger.info(
            f"ingestion: {created_count} created, {updated_count} updated, "
            f"{len(unavailable)} unavailable {unavailable}."
        )
        return {
            "status": "SUCCESS" if not unavailable else "PARTIAL",
            "indicators_created": created_count,
            "indicators_updated": updated_count,
            "indicators_unavailable": unavailable,
            "total_indicators": len(ECONOMIC_INDICATOR_DEFINITIONS)
        }

    @classmethod
    def seed_initial_events_if_empty(cls, db: Session):
        """
        Seeds foundational geopolitical, regulatory, and market reports .
        """
        if not ALLOW_SAMPLE_EVENTS:
            logger.info("Sample seed events disabled (FININTEL_ALLOW_SAMPLE_EVENTS=false).")
            return
        count = db.query(MarketIntelligenceEvent).count()
        if count == 0:
            logger.info("Seeding initial market intelligence events...")
            for idx, ev in enumerate(SEED_EVENTS):
                new_event = MarketIntelligenceEvent(
                    title=ev["title"],
                    summary=ev["summary"],
                    event_type=ev["event_type"],
                    impact_category=ev["impact_category"],
                    severity=ev["severity"],
                    sentiment=ev["sentiment"],
                    confidence_score=0.0,
                    source="SAMPLE_SEED",
                    source_url=ev.get("source_url"),
                    affected_sectors=json.dumps(ev.get("affected_sectors", [])),
                    affected_tickers=json.dumps(ev.get("affected_tickers", [])),
                    # Sample events have no real publication date; leave it
                    # NULL rather than inventing a staggered recent date.
                    event_date=None
                )
                db.add(new_event)
            db.commit()

    @classmethod
    def classify_external_event(cls, text: str) -> Dict[str, Any]:
        """
        Automated Impact Classification Engine
        Classifies incoming headline, memo, or policy into:
        - Financial
        - Regulatory
        - Political
        - Environmental
        - Supply Chain
        - Competitive
        Identifies affected sectors, tickers, severity, and action items.
        """
        lower = text.lower()
        scores: Dict[str, int] = {cat: 0 for cat in CLASSIFICATION_TAXONOMY}

        for cat, keywords in CLASSIFICATION_TAXONOMY.items():
            for kw in keywords:
                if kw in lower:
                    scores[cat] += 2 if " " in kw else 1

        # Determine highest scoring impact category
        sorted_cats = sorted(scores.items(), key=lambda x: x[1], reverse=True)
        primary_category = sorted_cats[0][0] if sorted_cats[0][1] > 0 else "UNCLASSIFIED"
        max_score = sorted_cats[0][1]
        # Keyword-count heuristic, not a calibrated probability. Zero keyword
        # matches means zero confidence, not a 0.65 floor.
        confidence = 0.0 if max_score == 0 else min(0.98, 0.55 + (max_score * 0.08))

        # Determine event type
        detected_event_type = "NEWS_ARTICLE"
        if any(w in lower for w in ["tariff", "duty", "section 301"]):
            detected_event_type = "TARIFF_CHANGE"
        elif any(w in lower for w in ["sanction", "ofac", "blacklist"]):
            detected_event_type = "SANCTION"
        elif any(w in lower for w in ["export control", "trade curb", "restriction", "curb"]):
            detected_event_type = "TRADE_RESTRICTION"
        elif any(w in lower for w in ["import curb", "quota", "export ban"]):
            detected_event_type = "IMPORT_EXPORT_CURB"
        elif any(w in lower for w in ["tax", "pillar two", "corporate tax", "amortization"]):
            detected_event_type = "TAX_POLICY"
        elif any(w in lower for w in ["regulation", "directive", "sec rule", "mandate", "decree"]):
            detected_event_type = "GOVERNMENT_REGULATION"
        elif any(w in lower for w in ["outlook", "research", "industry study", "forecast"]):
            detected_event_type = "MARKET_REPORT"

        # Severity
        critical_words = ["war", "embargo", "sanction", "critical", "crisis", "emergency", "100%", "blacklist", "national security"]
        high_words = ["tariff", "duty", "curb", "ban", "antitrust", "restructure", "investigation", "50%", "countervailing", "export control", "trade restriction", "directive", "quota"]
        if any(w in lower for w in critical_words):
            severity = "CRITICAL"
        elif any(w in lower for w in high_words):
            severity = "HIGH"
        elif any(w in lower for w in ["increase", "decline", "slowdown", "revision", "growth", "interest", "rate", "quarterly", "report"]):
            severity = "MEDIUM"
        else:
            severity = "LOW"

        # Sentiment: FinBERT (Phase 3), labelled lexicon fallback.
        from backend.app.services.sentiment_service import analyse_one

        sentiment_result = analyse_one(text)
        sentiment = sentiment_result["label"]

        # Affected sectors
        affected_sectors = []
        for sec, kws in SECTOR_KEYWORDS.items():
            if any(k in lower for k in kws):
                affected_sectors.append(sec)
        if not affected_sectors:
            affected_sectors = ["Cross-Sector"]

        # Affected tickers
        affected_tickers = []
        for tkr, kws in TICKER_KEYWORDS.items():
            if any(k in lower for k in kws):
                affected_tickers.append(tkr)

        # Title & Summary Extraction
        title = text.strip().split("\n")[0][:140]
        summary = text.strip() if len(text) <= 300 else text.strip()[:297] + "..."

        # Impact Descriptions & Actions
        impact_descriptions = {
            "FINANCIAL": "Affects corporate cost of capital, balance sheet valuation, forex hedging requirements, or treasury liquidity.",
            "REGULATORY": "Triggers immediate compliance overhead, potential administrative fines, mandatory disclosure filings, or audit audits.",
            "POLITICAL": "Introduces heightened sovereign jurisdiction risk, geopolitical friction, policy instability, or bilateral friction.",
            "ENVIRONMENTAL": "Imposes carbon tax liabilities, compliance mandates on emissions, or operational climate disclosure obligations.",
            "SUPPLY_CHAIN": "Causes direct procurement bottlenecks, bill-of-materials cost inflation, freight delays, or dual-sourcing requirements.",
            "COMPETITIVE": "Shifts market share dynamics, threatens core pricing power, or accelerates technology displacement by competitors."
        }

        suggested_actions = [
            f"Review portfolio exposure to {', '.join(affected_sectors)} sector(s).",
            f"Re-evaluate operating margin forecasts based on {primary_category.replace('_', ' ').title()} impact."
        ]
        if severity in ["HIGH", "CRITICAL"]:
            suggested_actions.insert(0, f"Trigger urgent risk committee review for {primary_category.title()} vulnerability.")

        return {
            "title": title,
            "summary": summary,
            "detected_event_type": detected_event_type,
            "impact_category": primary_category,
            "impact_description": impact_descriptions.get(
                primary_category,
                "No impact keywords matched; category is unclassified, not defaulted."),
            "confidence_score": confidence,
            "confidence_method": "keyword_count_heuristic_uncalibrated",
            "severity": severity,
            "sentiment": sentiment,
            "sentiment_score": sentiment_result["score_0_1"],
            "sentiment_method": sentiment_result["method"],
            "sentiment_confidence": sentiment_result["confidence"],
            "affected_sectors": affected_sectors,
            "affected_tickers": affected_tickers,
            "suggested_actions": suggested_actions
        }

    @classmethod
    def collect_live_market_news(cls, db: Session) -> int:
        """
        Fetches relevant market news articles via Yahoo Finance RSS
        for tracked companies plus SPY. (The yfinance news path times out
        behind some proxies; RSS is fast and fails cleanly.)
        """
        import xml.etree.ElementTree as ET
        from email.utils import parsedate_to_datetime

        import requests

        from backend.app.models.company import Company
        from backend.app.security import is_safe_http_url

        MAX_RSS_BYTES = 2 * 1024 * 1024
        collected = 0
        skipped_no_date = 0
        tracked = [c.ticker for c in db.query(Company).all() if c.ticker]
        tickers_to_check = sorted(set(tracked + ["SPY"]))

        for t in tickers_to_check:
            try:
                resp = requests.get(
                    "https://feeds.finance.yahoo.com/rss/2.0/headline",
                    params={"s": t, "region": "US", "lang": "en-US"},
                    headers={"User-Agent": "Mozilla/5.0 (FinIntel market intelligence)"},
                    timeout=15,
                )
                if resp.status_code == 429:
                    logger.warning("Yahoo RSS rate-limited (429); stopping news collection")
                    break
                resp.raise_for_status()
                raw_xml = resp.content or b""
                if len(raw_xml) > MAX_RSS_BYTES:
                    logger.warning(f"RSS feed for {t} exceeded max size ({len(raw_xml)} bytes); skipping.")
                    continue
                if b"<!DOCTYPE" in raw_xml[:4096].upper() or b"<!ENTITY" in raw_xml[:4096].upper():
                    logger.warning(f"RSS feed for {t} contained forbidden XML DTD/ENTITY declaration; skipping.")
                    continue
                root = ET.fromstring(raw_xml)
                items = root.findall(".//item")[:3]
                for item in items:
                    title = (item.findtext("title") or "").strip()
                    if not title:
                        continue
                    existing = (
                        db.query(MarketIntelligenceEvent)
                        .filter(MarketIntelligenceEvent.title == title[:290])
                        .first()
                    )
                    if existing:
                        continue
                    summary = (item.findtext("description") or title).strip()
                    raw_link = (item.findtext("link") or "").strip()
                    link = raw_link if is_safe_http_url(raw_link) else ""
                    pub_date_raw = item.findtext("pubDate")
                    try:
                        ev_date = parsedate_to_datetime(pub_date_raw).replace(tzinfo=None)
                    except Exception:
                        ev_date = None
                    if ev_date is None or ev_date > datetime.utcnow():
                        # Missing/unparseable/future publication dates are
                        # skipped, never replaced with "now" (which would
                        # fabricate freshness).
                        skipped_no_date += 1
                        continue
                    classified = cls.classify_external_event(f"{title}. {summary}")
                    affected = classified["affected_tickers"] or []
                    if t != "SPY" and t not in affected:
                        affected.append(t)
                    db.add(MarketIntelligenceEvent(
                        title=title[:290],
                        summary=summary[:2000],
                        event_type="NEWS_ARTICLE",
                        impact_category=classified["impact_category"],
                        severity=classified["severity"],
                        sentiment=classified["sentiment"],
                        sentiment_score=classified.get("sentiment_score"),
                        sentiment_method=classified.get("sentiment_method"),
                        confidence_score=classified["confidence_score"],
                        source="Yahoo Finance RSS",
                        source_url=link,
                        affected_sectors=json.dumps(classified["affected_sectors"]),
                        affected_tickers=json.dumps(affected),
                        event_date=ev_date,
                    ))
                    collected += 1
            except Exception as e:
                logger.warning(f"Error fetching live news for {t}: {e}")

        if collected > 0:
            db.commit()
            logger.info(f"Collected {collected} live news articles.")
        if skipped_no_date:
            logger.warning(
                f"Skipped {skipped_no_date} RSS item(s) with missing or "
                "future publication dates.")
        return collected

    @classmethod
    def get_dashboard_summary(cls, db: Session) -> Dict[str, Any]:
        """
        Generates macro intelligence overview scorecard.
        """
        cls.seed_initial_events_if_empty(db)

        indicators = db.query(EconomicIndicator).all()
        if not indicators:
            cls.collect_all_indicators(db)
            indicators = db.query(EconomicIndicator).all()

        events = db.query(MarketIntelligenceEvent).all()

        cat_breakdown = {}
        for ind in indicators:
            cat_breakdown[ind.category] = cat_breakdown.get(ind.category, 0) + 1

        impact_dist = {
            "FINANCIAL": 0,
            "REGULATORY": 0,
            "POLITICAL": 0,
            "ENVIRONMENTAL": 0,
            "SUPPLY_CHAIN": 0,
            "COMPETITIVE": 0
        }
        severity_dist = {
            "CRITICAL": 0,
            "HIGH": 0,
            "MEDIUM": 0,
            "LOW": 0
        }

        for ev in events:
            impact_dist[ev.impact_category] = impact_dist.get(ev.impact_category, 0) + 1
            if ev.severity in severity_dist:
                severity_dist[ev.severity] += 1

        critical_events = db.query(MarketIntelligenceEvent).filter(
            MarketIntelligenceEvent.severity.in_(["CRITICAL", "HIGH"])
        ).order_by(MarketIntelligenceEvent.event_date.desc()).limit(6).all()

        from backend.app.config import SCHEDULER_ENABLED

        stale_cutoff = datetime.utcnow() - timedelta(days=7)
        stale_indicators = sum(
            1 for ind in indicators
            if ind.last_updated is None or ind.last_updated < stale_cutoff
        )
        return {
            "total_indicators_tracked": len(indicators),
            "categories_breakdown": cat_breakdown,
            "total_events": len(events),
            "impact_category_distribution": impact_dist,
            "severity_distribution": severity_dist,
            "latest_critical_events": critical_events,
            # Configured on/off only; this endpoint does not verify that the
            # scheduler is actually running or that sources are live.
            "continuous_collection_active": bool(SCHEDULER_ENABLED),
            "indicators_stale_over_7d": stale_indicators,
        }
