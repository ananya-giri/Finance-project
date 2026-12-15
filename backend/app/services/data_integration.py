"""Roadmap Phase 3 real-world data connectors with provenance.

Connectors return evidence records, not bare values. Every record carries
source, source identifier/URL, publication/filing date where available,
retrieval timestamp, units/currency where applicable and connector version.
No API key is hard-coded; FRED uses FRED_API_KEY when configured and otherwise
falls back to the public fredgraph CSV endpoint, labelled as such.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

import requests

from backend.app.config import DATA_DIR, SEC_EDGAR_USER_AGENT

CONNECTOR_VERSION = "roadmap-phase3-v1"
CACHE_DIR = DATA_DIR / "connector_cache"
SEC_CONCEPTS = {
    "Revenue": ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet"],
    "NetIncome": ["NetIncomeLoss"],
    "GrossProfit": ["GrossProfit"],
    "OperatingIncome": ["OperatingIncomeLoss"],
    "Assets": ["Assets"],
    "Liabilities": ["Liabilities"],
    "Equity": ["StockholdersEquity"],
    "OperatingCashFlow": ["NetCashProvidedByUsedInOperatingActivities"],
    "CostOfRevenue": ["CostOfRevenue", "CostOfGoodsAndServicesSold"],
    "OperatingExpenses": ["OperatingExpenses"],
    "SellingGeneralAdministrative": ["SellingGeneralAndAdministrativeExpense"],
    "ResearchDevelopment": ["ResearchAndDevelopmentExpense"],
    "NonOperatingIncome": ["NonoperatingIncomeExpense"],
    "InterestExpense": ["InterestExpense"],
    "PretaxIncome": ["IncomeBeforeTaxExpenseBenefit"],
    "IncomeTax": ["IncomeTaxExpenseBenefit"],
    "ContinuingOperations": ["IncomeLossFromContinuingOperations"],
    "CurrentAssets": ["AssetsCurrent"],
    "NoncurrentAssets": ["AssetsNoncurrent"],
    "CurrentLiabilities": ["LiabilitiesCurrent"],
    "NoncurrentLiabilities": ["LiabilitiesNoncurrent"],
    "InvestingCashFlow": ["NetCashProvidedByUsedInInvestingActivities"],
    "DividendsPaid": ["PaymentsOfDividendsCommonStock", "PaymentsOfDividends"],
}
FRED_SERIES = {
    "CPIAUCSL": "Consumer Price Index for All Urban Consumers",
    "FEDFUNDS": "Federal Funds Effective Rate",
    "DGS10": "10-Year Treasury Constant Maturity Rate",
    "UNRATE": "Unemployment Rate",
    "SP500": "S&P 500",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _cache_path(key: str) -> Path:
    digest = hashlib.sha256(key.encode()).hexdigest()
    return CACHE_DIR / f"{digest}.json"


def _read_cache(key: str, ttl_seconds: int) -> Any | None:
    path = _cache_path(key)
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text())
        age = time.time() - payload["cached_at_epoch"]
        if age <= ttl_seconds:
            return payload["value"]
    except Exception:
        return None
    return None


def _write_cache(key: str, value: Any) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _cache_path(key).write_text(json.dumps(
        {"cached_at_epoch": time.time(), "value": value}, default=str))


def fetch_json(url: str, *, headers: dict | None = None, ttl_seconds: int = 3600,
               retries: int = 3, session: requests.Session | None = None) -> Any:
    cached = _read_cache(url, ttl_seconds)
    if cached is not None:
        return cached
    client = session or requests
    last_error = None
    for attempt in range(retries):
        try:
            response = client.get(url, headers=headers or {}, timeout=30)
            if response.status_code == 429:
                raise requests.HTTPError("rate limited", response=response)
            response.raise_for_status()
            value = response.json()
            _write_cache(url, value)
            return value
        except Exception as exc:  # retry transient provider failures
            last_error = exc
            if attempt < retries - 1:
                time.sleep(min(2 ** attempt, 8))
    raise RuntimeError(f"GET failed after {retries} attempts: {url}: {last_error}")


def fetch_text(url: str, *, headers: dict | None = None, ttl_seconds: int = 3600,
               retries: int = 3, session: requests.Session | None = None) -> str:
    cached = _read_cache(url, ttl_seconds)
    if isinstance(cached, str):
        return cached
    client = session or requests
    last_error = None
    for attempt in range(retries):
        try:
            response = client.get(url, headers=headers or {}, timeout=30)
            response.raise_for_status()
            _write_cache(url, response.text)
            return response.text
        except Exception as exc:
            last_error = exc
            if attempt < retries - 1:
                time.sleep(min(2 ** attempt, 8))
    raise RuntimeError(f"GET failed after {retries} attempts: {url}: {last_error}")


def provenance(source: str, source_id: str, url: str, **extra) -> dict:
    return {
        "source": source,
        "source_id": source_id,
        "source_url": url,
        "retrieved_at": utc_now(),
        "connector_version": CONNECTOR_VERSION,
        **extra,
    }


class SECConnector:
    def __init__(self, fetcher: Callable[..., Any] = fetch_json):
        self.fetcher = fetcher
        self.headers = {"User-Agent": SEC_EDGAR_USER_AGENT,
                        "Accept-Encoding": "gzip, deflate", "Host": "www.sec.gov"}

    def cik_for_ticker(self, ticker: str) -> int | None:
        url = "https://www.sec.gov/files/company_tickers.json"
        payload = self.fetcher(url, headers=self.headers, ttl_seconds=86400)
        wanted = ticker.upper()
        for item in payload.values():
            if str(item.get("ticker", "")).upper() == wanted:
                return int(item["cik_str"])
        return None

    def submissions(self, ticker: str, limit: int = 20) -> dict:
        cik = self.cik_for_ticker(ticker)
        if cik is None:
            return {"status": "not_found", "ticker": ticker.upper()}
        url = f"https://data.sec.gov/submissions/CIK{cik:010d}.json"
        headers = {**self.headers, "Host": "data.sec.gov"}
        payload = self.fetcher(url, headers=headers, ttl_seconds=3600)
        recent = payload.get("filings", {}).get("recent", {})
        filings = []
        for i in range(min(limit, len(recent.get("accessionNumber", [])))):
            accession = recent["accessionNumber"][i]
            filings.append({
                "form": recent.get("form", [None] * (i + 1))[i],
                "filing_date": recent.get("filingDate", [None] * (i + 1))[i],
                "report_date": recent.get("reportDate", [None] * (i + 1))[i],
                "accession_number": accession,
                "primary_document": recent.get("primaryDocument", [None] * (i + 1))[i],
                "provenance": provenance(
                    "SEC EDGAR submissions", accession,
                    f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/",
                    ticker=ticker.upper(), cik=cik),
            })
        return {"status": "ok", "ticker": ticker.upper(), "cik": cik,
                "company_name": payload.get("name"), "filings": filings}

    def company_facts(self, ticker: str, limit_per_concept: int = 12) -> dict:
        cik = self.cik_for_ticker(ticker)
        if cik is None:
            return {"status": "not_found", "ticker": ticker.upper()}
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
        headers = {**self.headers, "Host": "data.sec.gov"}
        payload = self.fetcher(url, headers=headers, ttl_seconds=21600)
        gaap = payload.get("facts", {}).get("us-gaap", {})
        concepts = {}
        for label, candidates in SEC_CONCEPTS.items():
            records = []
            for concept in candidates:
                units = gaap.get(concept, {}).get("units", {})
                for unit, values in units.items():
                    for item in values:
                        if item.get("form") not in {"10-K", "10-Q"}:
                            continue
                        records.append({
                            "concept": concept, "value": item.get("val"),
                            "unit": unit, "currency": unit if len(unit) == 3 else None,
                            "period_end": item.get("end"), "fiscal_year": item.get("fy"),
                            "fiscal_period": item.get("fp"), "form": item.get("form"),
                            "filed_date": item.get("filed"),
                            "accession_number": item.get("accn"),
                            "frame": item.get("frame"),
                            "provenance": provenance(
                                "SEC EDGAR Company Facts", str(item.get("accn")), url,
                                ticker=ticker.upper(), cik=cik),
                        })
                if records:
                    break
            records.sort(key=lambda x: (x["period_end"] or "", x["filed_date"] or ""), reverse=True)
            concepts[label] = records[:limit_per_concept]
        return {"status": "ok", "ticker": ticker.upper(), "cik": cik,
                "entity_name": payload.get("entityName"), "concepts": concepts}


class FREDConnector:
    def __init__(self, json_fetcher: Callable[..., Any] = fetch_json,
                 text_fetcher: Callable[..., str] = fetch_text):
        self.json_fetcher = json_fetcher
        self.text_fetcher = text_fetcher

    def observations(self, series_id: str, limit: int = 24) -> dict:
        series_id = series_id.upper()
        if series_id not in FRED_SERIES:
            return {"status": "invalid_series", "allowed_series": sorted(FRED_SERIES)}
        api_key = os.getenv("FRED_API_KEY")
        if api_key:
            url = ("https://api.stlouisfed.org/fred/series/observations"
                   f"?series_id={series_id}&api_key={quote(api_key)}&file_type=json"
                   f"&sort_order=desc&limit={limit}")
            payload = self.json_fetcher(url, ttl_seconds=21600)
            records = [{
                "date": item.get("date"),
                "value": None if item.get("value") in {".", None} else float(item["value"]),
                "realtime_start": item.get("realtime_start"),
                "realtime_end": item.get("realtime_end"),
                "provenance": provenance("FRED API", series_id,
                                         f"https://fred.stlouisfed.org/series/{series_id}"),
            } for item in payload.get("observations", [])]
            method = "FRED API"
        else:
            url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
            text = self.text_fetcher(url, ttl_seconds=21600)
            rows = list(csv.DictReader(io.StringIO(text)))
            records = []
            for item in rows[-limit:]:
                raw = item.get(series_id)
                records.append({
                    "date": item.get("observation_date") or item.get("DATE"),
                    "value": None if raw in {".", "", None} else float(raw),
                    "realtime_start": None, "realtime_end": None,
                    "provenance": provenance(
                        "FRED fredgraph CSV (no API key configured)", series_id,
                        f"https://fred.stlouisfed.org/series/{series_id}"),
                })
            records.reverse()
            method = "fredgraph CSV fallback"
        return {"status": "ok", "series_id": series_id,
                "title": FRED_SERIES[series_id], "method": method,
                "observations": records,
                "freshness": records[0]["date"] if records else None}


class GDELTConnector:
    def __init__(self, fetcher: Callable[..., Any] = fetch_json):
        self.fetcher = fetcher

    def search(self, query: str, limit: int = 20, timespan: str = "7d") -> dict:
        url = ("https://api.gdeltproject.org/api/v2/doc/doc"
               f"?query={quote(query)}&mode=artlist&format=json"
               f"&maxrecords={max(1, min(limit, 250))}&timespan={quote(timespan)}&sort=datedesc")
        try:
            payload = self.fetcher(url, ttl_seconds=900, retries=1)
        except Exception as exc:
            return {"status": "unavailable", "query": query, "articles": [],
                    "reason": str(exc),
                    "limitations": ["Provider unavailable or rate-limited; no fabricated events returned"]}
        articles = []
        for item in payload.get("articles", []):
            articles.append({
                "title": item.get("title"), "url": item.get("url"),
                "domain": item.get("domain"), "language": item.get("language"),
                "source_country": item.get("sourcecountry"),
                "published_at": item.get("seendate"),
                "provenance": provenance("GDELT DOC API", str(item.get("url")), url,
                                         query=query),
            })
        return {"status": "ok", "query": query, "articles": articles,
                "freshness": articles[0]["published_at"] if articles else None,
                "limitations": ["Discovery source only; verify material events against primary sources"]}


def connector_status() -> dict:
    cache_files = list(CACHE_DIR.glob("*.json")) if CACHE_DIR.exists() else []
    return {
        "connector_version": CONNECTOR_VERSION,
        "connectors": {
            "sec_edgar": {"status": "configured", "auth": "User-Agent header",
                          "user_agent_configured": bool(SEC_EDGAR_USER_AGENT)},
            "fred": {"status": "configured",
                     "method": "FRED API" if os.getenv("FRED_API_KEY") else "fredgraph CSV fallback",
                     "api_key_configured": bool(os.getenv("FRED_API_KEY"))},
            "gdelt": {"status": "configured", "auth": "none"},
            "stooq_market_prices": {"status": "configured", "auth": "none",
                                    "note": "Research/demo daily OHLCV; not a licensed institutional feed"},
            "yahoo_news_market": {"status": "existing", "auth": "none",
                                  "note": "Existing RSS/chart paths remain; licensed provider still required for backtesting"},
        },
        "cache": {"directory": str(CACHE_DIR), "entries": len(cache_files)},
        "guardrails": [
            "No fabricated values on provider failure",
            "Every record carries provenance and retrieval timestamp",
            "GDELT is discovery only, not primary evidence",
            "API keys come from environment variables only",
        ],
    }


class MarketPriceConnector:
    """Daily OHLCV from Stooq public CSV.

    This is a configured market-data source for research/demo use. It is not
    a licensed institutional feed and must not be represented as one for
    backtesting or redistribution.
    """
    def __init__(self, text_fetcher: Callable[..., str] = fetch_text):
        self.text_fetcher = text_fetcher

    def daily_prices(self, ticker: str, limit: int = 30) -> dict:
        symbol = f"{ticker.lower()}.us"
        url = f"https://stooq.com/q/d/l/?s={quote(symbol)}&i=d"
        try:
            text = self.text_fetcher(url, ttl_seconds=3600, retries=1)
            rows = list(csv.DictReader(io.StringIO(text)))
        except Exception as exc:
            return {"status": "unavailable", "ticker": ticker.upper(), "prices": [],
                    "reason": str(exc),
                    "limitations": ["Market price provider unavailable; no fabricated prices returned"]}
        prices = []
        for item in rows[-limit:]:
            try:
                prices.append({
                    "date": item.get("Date"), "open": float(item["Open"]),
                    "high": float(item["High"]), "low": float(item["Low"]),
                    "close": float(item["Close"]), "volume": float(item["Volume"]),
                    "provenance": provenance("Stooq daily CSV (research/demo, not licensed institutional feed)",
                                             symbol, url, ticker=ticker.upper()),
                })
            except Exception:
                continue
        prices.reverse()
        return {"status": "ok" if prices else "unavailable", "ticker": ticker.upper(),
                "prices": prices, "freshness": prices[0]["date"] if prices else None,
                "limitations": ["Stooq public CSV is not a licensed institutional market-data feed"]}
