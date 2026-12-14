"""Phase 3: real financial-news sentiment via FinBERT.

Primary: ProsusAI FinBERT (quantized ONNX export, Xenova/finbert) run
locally with onnxruntime + tokenizers — no torch needed. Model files are
downloaded from Hugging Face on first use and cached; set
FININTEL_FINBERT_DIR to a local directory containing config.json,
tokenizer.json and onnx/model_quantized.onnx to run fully offline.

Fallback: the previous keyword lexicon, always labelled
method="lexicon_fallback" so no consumer mistakes it for FinBERT.

Scores: label POSITIVE/NEGATIVE/NEUTRAL, probabilities per class, and
score_0_1 = (P(positive) - P(negative) + 1) / 2, matching the 0-1
"Market Sentiment" scale the ML model was trained with.
"""

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_MODEL_REPO = os.getenv("FININTEL_FINBERT_REPO", "Xenova/finbert")
_STATE: Dict[str, Any] = {"loaded": False, "session": None, "tokenizer": None,
                          "labels": None, "error": None}

_POS_WORDS = ["growth", "record", "expansion", "breakthrough", "stimulus",
              "subsidy", "profit", "surge", "approved", "winner", "upside",
              "beats", "upgrade", "gains", "rises", "strong", "bullish",
              "rally", "dividend increase"]
_NEG_WORDS = ["tariff", "sanction", "restriction", "curb", "fine", "penalty",
              "loss", "decline", "crisis", "dispute", "crash", "bear market",
              "struggles", "downgrade", "lawsuit", "probe", "misses", "falls",
              "drops", "weak", "warning", "layoff", "recall", "ban "]


def _load_finbert() -> bool:
    if _STATE["loaded"]:
        return _STATE["session"] is not None
    _STATE["loaded"] = True
    try:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        local_dir = os.getenv("FININTEL_FINBERT_DIR")
        if local_dir:
            base = Path(local_dir)
            config_path = base / "config.json"
            tokenizer_path = base / "tokenizer.json"
            model_path = base / "onnx" / "model_quantized.onnx"
        else:
            from huggingface_hub import hf_hub_download

            config_path = Path(hf_hub_download(_MODEL_REPO, "config.json"))
            tokenizer_path = Path(hf_hub_download(_MODEL_REPO, "tokenizer.json"))
            model_path = Path(hf_hub_download(_MODEL_REPO, "onnx/model_quantized.onnx"))
        config = json.loads(Path(config_path).read_text())
        id2label = config.get("id2label", {"0": "positive", "1": "negative", "2": "neutral"})
        _STATE["labels"] = [id2label[str(i)].upper() for i in range(len(id2label))]
        tokenizer = Tokenizer.from_file(str(tokenizer_path))
        tokenizer.enable_truncation(max_length=256)
        tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
        _STATE["tokenizer"] = tokenizer
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        _STATE["session"] = ort.InferenceSession(
            str(model_path), sess_options=options, providers=["CPUExecutionProvider"]
        )
        logger.info("[Sentiment] FinBERT loaded (%s)", _MODEL_REPO)
        return True
    except Exception as exc:
        _STATE["error"] = str(exc)
        logger.warning("[Sentiment] FinBERT unavailable, lexicon fallback: %s", exc)
        return False


def finbert_status() -> Dict[str, Any]:
    available = _load_finbert()
    return {
        "finbert_available": available,
        "model": "ProsusAI FinBERT (quantized ONNX)" if available else None,
        "fallback": "keyword lexicon (labelled)",
        "error": _STATE["error"],
    }


def _lexicon_one(text: str) -> Dict[str, Any]:
    lower = (text or "").lower()
    pos = sum(1 for w in _POS_WORDS if w in lower)
    neg = sum(1 for w in _NEG_WORDS if w in lower)
    if pos > neg:
        label, score = "POSITIVE", 0.65
    elif neg > pos:
        label, score = "NEGATIVE", 0.35
    else:
        label, score = "NEUTRAL", 0.5
    return {
        "label": label,
        "score_0_1": score,
        "probabilities": None,
        "method": "lexicon_fallback",
        "confidence": 0.5,
    }


def analyse_sentiment(texts: List[str]) -> List[Dict[str, Any]]:
    """Batch sentiment. FinBERT when available, labelled lexicon otherwise."""
    texts = [t or "" for t in texts]
    if not texts:
        return []
    if not _load_finbert():
        return [_lexicon_one(t) for t in texts]
    try:
        import numpy as np

        encodings = _STATE["tokenizer"].encode_batch(texts)
        input_ids = np.array([e.ids for e in encodings], dtype=np.int64)
        attention = np.array([e.attention_mask for e in encodings], dtype=np.int64)
        feeds = {"input_ids": input_ids, "attention_mask": attention}
        input_names = {i.name for i in _STATE["session"].get_inputs()}
        if "token_type_ids" in input_names:
            feeds["token_type_ids"] = np.zeros_like(input_ids)
        logits = _STATE["session"].run(None, feeds)[0]
        exp = np.exp(logits - logits.max(axis=1, keepdims=True))
        probs = exp / exp.sum(axis=1, keepdims=True)
        labels = _STATE["labels"]
        results = []
        for row in probs:
            prob_map = {labels[i]: float(row[i]) for i in range(len(labels))}
            label = max(prob_map, key=prob_map.get)
            score = (prob_map.get("POSITIVE", 0.0) - prob_map.get("NEGATIVE", 0.0) + 1.0) / 2.0
            results.append({
                "label": label,
                "score_0_1": round(float(score), 4),
                "probabilities": {k: round(v, 4) for k, v in prob_map.items()},
                "method": "finbert",
                "confidence": round(float(prob_map[label]), 4),
            })
        return results
    except Exception as exc:
        logger.warning("[Sentiment] FinBERT inference failed, lexicon fallback: %s", exc)
        return [_lexicon_one(t) for t in texts]


def analyse_one(text: str) -> Dict[str, Any]:
    return analyse_sentiment([text])[0]


def ticker_sentiment(db, ticker: str, days: int = 14) -> Dict[str, Any]:
    """Aggregate stored news sentiment for a ticker (sample events excluded).

    Returns mean score_0_1 over recent events affecting the ticker, or
    available=False when there is no recent real news — callers must not
    silently substitute a neutral value without disclosing it.
    """
    import json as _json
    from datetime import datetime, timedelta

    from backend.app.models.market_intelligence import MarketIntelligenceEvent

    cutoff = datetime.utcnow() - timedelta(days=days)
    events = (
        db.query(MarketIntelligenceEvent)
        .filter(
            MarketIntelligenceEvent.event_date >= cutoff,
            MarketIntelligenceEvent.source != "SAMPLE_SEED",
        )
        .all()
    )
    matched = []
    for event in events:
        try:
            tickers = _json.loads(event.affected_tickers or "[]")
        except Exception:
            tickers = []
        if ticker.upper() in [str(t).upper() for t in tickers]:
            matched.append(event)
    if not matched:
        return {"available": False, "ticker": ticker.upper(), "events": 0,
                "reason": f"no real news events for {ticker.upper()} in last {days} days"}
    scores = []
    for event in matched:
        if getattr(event, "sentiment_score", None) is not None:
            scores.append(float(event.sentiment_score))
        else:  # pre-Phase-3 rows without a numeric score
            scores.append({"POSITIVE": 0.75, "NEGATIVE": 0.25}.get(event.sentiment, 0.5))
    return {
        "available": True,
        "ticker": ticker.upper(),
        "events": len(matched),
        "mean_score_0_1": round(sum(scores) / len(scores), 4),
        "positive": sum(1 for e in matched if e.sentiment == "POSITIVE"),
        "negative": sum(1 for e in matched if e.sentiment == "NEGATIVE"),
        "neutral": sum(1 for e in matched if e.sentiment == "NEUTRAL"),
        "window_days": days,
        "note": "Mean of per-event sentiment scores from stored news (FinBERT-labelled at ingestion).",
    }
