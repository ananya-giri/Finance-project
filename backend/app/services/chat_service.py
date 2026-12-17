"""Multilingual financial chat.

- chat interface backend (frontend Chat tab + voice via Web Speech).
- natural-language questions in multiple languages.
- answers in the same language as the question.

Answers are grounded in stored FinIntel data: structured metrics, the ML
forecast status, impact assessment, latest recommendation and RAG
citations. When GOOGLE_API_KEY is configured and langchain-google-genai is
installed, Gemini narrates the grounded context in the user's language;
otherwise local templates answer in the detected language. Unsupported
languages are disclosed, never silently answered in the wrong language.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from backend.app.config import GEMINI_MODEL, GOOGLE_API_KEY
from backend.app.models.company import Company
from backend.app.models.structured_metrics import StructuredMetric

logger = logging.getLogger("chat_service")

SUPPORTED_LANGUAGES = {
    "en": "English",
    "hi": "Hindi",
    "bn": "Bengali",
    "ta": "Tamil",
    "te": "Telugu",
    "mr": "Marathi",
    "ur": "Urdu",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "pt": "Portuguese",
    "it": "Italian",
    "nl": "Dutch",
    "ar": "Arabic",
    "ru": "Russian",
    "zh": "Chinese",
    "ja": "Japanese",
    "ko": "Korean",
}

_SCRIPT_RANGES = [
    ("bn", r"[\u0980-\u09FF]"),
    ("ta", r"[\u0B80-\u0BFF]"),
    ("te", r"[\u0C00-\u0C7F]"),
    ("hi", r"[\u0900-\u097F]"),  # Devanagari: Hindi/Marathi; mr via stopwords below
    ("ur", r"[\u0600-\u06FF]"),
    ("ar", r"[\u0600-\u06FF]"),
    ("ru", r"[\u0400-\u04FF]"),
    ("zh", r"[\u4E00-\u9FFF]"),
    ("ja", r"[\u3040-\u30FF]"),
    ("ko", r"[\uAC00-\uD7AF]"),
]

_STOPWORDS = {
    "es": {"qué", "cuál", "cómo", "empresa", "ingresos", "beneficio", "recomendación", "pronóstico", "riesgo"},
    "fr": {"quel", "quelle", "comment", "entreprise", "revenu", "bénéfice", "recommandation", "prévision", "risque"},
    "de": {"welche", "wie", "unternehmen", "umsatz", "gewinn", "empfehlung", "prognose", "risiko"},
    "pt": {"qual", "como", "empresa", "receita", "lucro", "recomendação", "previsão", "risco"},
    "it": {"quale", "come", "azienda", "ricavi", "profitto", "raccomandazione", "previsione", "rischio"},
    "nl": {"welke", "hoe", "bedrijf", "omzet", "winst", "aanbeveling", "voorspelling", "risico"},
    "hi": {"kya", "kaise", "company", "munafa", "sifarish", "bhavishya", "jokhim", "aay"},
    "mr": {"आहे", "काय", "कंपनी", "नफा", "शिफारस", "अंदाज"},
}

_INTENT_KEYWORDS = {
    "forecast": ["forecast", "predict", "prediction", "future", "next quarter", "growth",
                 "पूर्वानुमान", "भविष्य", "pronóstico", "previsión", "prévision", "prognose", "previsão", "预测", "予測", "예측", "прогноз"],
    "recommendation": ["recommend", "improve", "mitigate", "optimize", "strategy", "performance",
                       "buy", "sell", "hold", "invest", "should i",
                       "सिफारिश", "सुधार", "recomendación", "recommandation", "empfehlung", "recomendação", "推荐", "推奨", "추천", "рекомендация"],
    "impact": ["impact", "effect", "tariff", "event", "news", "risk", "geopolitical",
               "प्रभाव", "जोखिम", "impacto", "riesgo", "risque", "risiko", "risco", "影响", "影響", "영향", "влияние"],
    "evidence": ["document", "evidence", "source", "filing", "report says", "cite",
                 "दस्तावेज़", "स्रोत", "documento", "fuente", "document", "source", "dokument", "文件", "文書", "문서", "документ"],
    "metrics": ["revenue", "profit", "ebitda", "margin", "eps", "debt", "cash flow", "financial health", "performance",
                "आय", "मुनाफा", "ingresos", "beneficio", "revenu", "bénéfice", "umsatz", "gewinn", "receita", "lucro", "收入", "利润", "売上", "利益", "매출", "이익", "выручка", "прибыль"],
}

_TEMPLATES = {
    "en": {
        "no_ticker": "I could not identify a company in your question. Companies in FinIntel: {companies}. Try: “How is AAPL performing?”",
        "metrics": "{name} ({ticker}) latest stored period {period}: revenue {revenue}, EBITDA {ebitda}, net profit {net_profit}, operating margin {margin}, EPS {eps}, debt ratio {debt}.",
        "forecast_ok": "ML forecast for {ticker} ({quarter}): net income growth {growth:+.2f}% (error bar ±{error:.1f} pp, low confidence).",
        "forecast_suppressed": "The ML forecast for {ticker} is currently suppressed as unreliable: {reason}",
        "impact": "Impact assessment for {ticker}: {summary}",
        "evidence": "Evidence from {ticker} documents:",
        "no_evidence": "No indexed document evidence found for {ticker} on that question. Upload or ingest a filing first (Documents/RAG tab).",
        "recommendation": "Corporate financial performance advisory for {ticker} (FinIntel focuses on operational & risk improvements rather than buy/sell/hold stock calls): {stance} (completeness {conviction}). {summary}",
        "no_recommendation": "No stored recommendation for {ticker} yet. Run Orchestration/Recommendations first, then ask me again.",
        "help": "Ask me about a company's financial health, forecast, event impact, documents/evidence, or recommendation — in your own language.",
        "unsupported": "I detected a language I do not fully support yet, so here is the answer in English.",
    },
    "hi": {
        "no_ticker": "आपके प्रश्न में कंपनी पहचान नहीं सका। FinIntel में कंपनियाँ: {companies}। उदाहरण: “AAPL कैसा प्रदर्शन कर रहा है?”",
        "metrics": "{name} ({ticker}) की नवीनतम अवधि {period}: आय {revenue}, EBITDA {ebitda}, शुद्ध लाभ {net_profit}, परिचालन मार्जिन {margin}, EPS {eps}, ऋण अनुपात {debt}।",
        "forecast_ok": "{ticker} का ML पूर्वानुमान ({quarter}): शुद्ध आय वृद्धि {growth:+.2f}% (त्रुटि सीमा ±{error:.1f} अंक, कम विश्वसनीयता)।",
        "forecast_suppressed": "{ticker} का ML पूर्वानुमान अभी अविश्वसनीय होने के कारण रोका गया है: {reason}",
        "impact": "{ticker} का प्रभाव आकलन: {summary}",
        "evidence": "{ticker} के दस्तावेज़ों से साक्ष्य:",
        "no_evidence": "इस प्रश्न पर {ticker} के अनुक्रमित दस्तावेज़ों में साक्ष्य नहीं मिला। पहले दस्तावेज़ अपलोड/इंजेस्ट करें।",
        "recommendation": "{ticker} के लिए कॉर्पोरेट वित्तीय प्रदर्शन और जोखिम सुधार सलाह (यह शेयर खरीद/बिक्री कॉल नहीं है): {stance} (विश्वास {conviction})। {summary}",
        "no_recommendation": "{ticker} के लिए अभी कोई संग्रहीत सिफारिश नहीं है। पहले Orchestration/Recommendations चलाएँ।",
        "help": "किसी कंपनी की वित्तीय स्थिति, पूर्वानुमान, घटना-प्रभाव, दस्तावेज़ या सिफारिश के बारे में अपनी भाषा में पूछें।",
        "unsupported": "यह भाषा अभी पूरी तरह समर्थित नहीं है, इसलिए उत्तर अंग्रेज़ी में है।",
    },
    "es": {
        "no_ticker": "No pude identificar una empresa en tu pregunta. Empresas en FinIntel: {companies}.",
        "metrics": "{name} ({ticker}), último período {period}: ingresos {revenue}, EBITDA {ebitda}, beneficio neto {net_profit}, margen operativo {margin}, EPS {eps}, ratio de deuda {debt}.",
        "forecast_ok": "Pronóstico ML para {ticker} ({quarter}): crecimiento del beneficio neto {growth:+.2f}% (margen de error ±{error:.1f} pp, confianza baja).",
        "forecast_suppressed": "El pronóstico ML de {ticker} está suprimido por no ser fiable: {reason}",
        "impact": "Evaluación de impacto para {ticker}: {summary}",
        "evidence": "Evidencia de los documentos de {ticker}:",
        "no_evidence": "No se encontró evidencia indexada de {ticker} para esa pregunta.",
        "recommendation": "Asesoría de mejora financiera y mitigación de riesgos para {ticker} (sin señales bursátiles de compra/venta): {stance} (confianza {conviction}). {summary}",
        "no_recommendation": "Aún no hay recomendación guardada para {ticker}. Ejecuta primero Orchestration/Recommendations.",
        "help": "Pregúntame por la salud financiera, el pronóstico, el impacto de eventos, documentos o la recomendación de una empresa, en tu idioma.",
        "unsupported": "Detecté un idioma que aún no soporto por completo; aquí está la respuesta en inglés.",
    },
    "fr": {
        "no_ticker": "Je n'ai pas pu identifier d'entreprise dans votre question. Entreprises dans FinIntel : {companies}.",
        "metrics": "{name} ({ticker}), dernière période {period} : revenu {revenue}, EBITDA {ebitda}, bénéfice net {net_profit}, marge opérationnelle {margin}, EPS {eps}, ratio de dette {debt}.",
        "forecast_ok": "Prévision ML pour {ticker} ({quarter}) : croissance du bénéfice net {growth:+.2f}% (marge d'erreur ±{error:.1f} pp, faible confiance).",
        "forecast_suppressed": "La prévision ML de {ticker} est supprimée car non fiable : {reason}",
        "impact": "Évaluation d'impact pour {ticker} : {summary}",
        "evidence": "Preuves tirées des documents de {ticker} :",
        "no_evidence": "Aucune preuve documentaire indexée trouvée pour {ticker} sur cette question.",
        "recommendation": "Conseil d'amélioration de la performance financière et de réduction des risques pour {ticker} (sans avis boursier achat/vente) : {stance} (confiance {conviction}). {summary}",
        "no_recommendation": "Aucune recommandation enregistrée pour {ticker}. Lancez d'abord Orchestration/Recommendations.",
        "help": "Posez-moi des questions sur la santé financière, les prévisions, l'impact des événements, les documents ou la recommandation d'une entreprise, dans votre langue.",
        "unsupported": "J'ai détecté une langue que je ne prends pas encore entièrement en charge ; voici la réponse en anglais.",
    },
    "de": {
        "no_ticker": "Ich konnte kein Unternehmen in Ihrer Frage erkennen. Unternehmen in FinIntel: {companies}.",
        "metrics": "{name} ({ticker}), letzter Zeitraum {period}: Umsatz {revenue}, EBITDA {ebitda}, Nettogewinn {net_profit}, operative Marge {margin}, EPS {eps}, Schuldenquote {debt}.",
        "forecast_ok": "ML-Prognose für {ticker} ({quarter}): Nettogewinnwachstum {growth:+.2f}% (Fehlerbereich ±{error:.1f} pp, niedrige Sicherheit).",
        "forecast_suppressed": "Die ML-Prognose für {ticker} ist als unzuverlässig unterdrückt: {reason}",
        "impact": "Auswirkungsbewertung für {ticker}: {summary}",
        "evidence": "Belege aus den Dokumenten von {ticker}:",
        "no_evidence": "Keine indexierten Dokumentenbelege für {ticker} zu dieser Frage gefunden.",
        "recommendation": "Empfehlung zur Steigerung der Finanzleistung und Risikominderung für {ticker} (keine Aktien-Kauf/Verkauf-Signale): {stance} (Vertrauen {conviction}). {summary}",
        "no_recommendation": "Noch keine gespeicherte Empfehlung für {ticker}. Führen Sie zuerst Orchestration/Recommendations aus.",
        "help": "Fragen Sie mich in Ihrer Sprache nach finanzieller Gesundheit, Prognose, Ereignisauswirkungen, Dokumenten oder Empfehlung eines Unternehmens.",
        "unsupported": "Ich habe eine noch nicht vollständig unterstützte Sprache erkannt; hier ist die Antwort auf Englisch.",
    },
}


def detect_language(text: str) -> str:
    lowered = (text or "").lower()
    words = set(re.findall(r"[^\W\d_]+", lowered, flags=re.UNICODE))
    # Marathi shares Devanagari with Hindi; check its stopwords first.
    if words & _STOPWORDS["mr"]:
        return "mr"
    for code, pattern in _SCRIPT_RANGES:
        if code in {"ar"}:
            continue  # Urdu/Arabic share the block; default to Urdu for this user base
        if re.search(pattern, text or ""):
            return code
    best, best_score = "en", 0
    for code, stopwords in _STOPWORDS.items():
        score = len(words & stopwords)
        if score > best_score:
            best, best_score = code, score
    return best


def detect_intent(text: str) -> str:
    lowered = (text or "").lower()
    for intent, keywords in _INTENT_KEYWORDS.items():
        if any(keyword in lowered for keyword in keywords):
            return intent
    return "metrics"


def _fmt_money(value: Optional[float]) -> str:
    if value is None:
        return "n/a"
    sign = "-" if value < 0 else ""
    value = abs(value)
    if value >= 1e9:
        return f"{sign}${value / 1e9:.2f}B"
    if value >= 1e6:
        return f"{sign}${value / 1e6:.2f}M"
    return f"{sign}${value:,.0f}"


def _fmt_pct(value: Optional[float]) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _templates(language: str) -> Dict[str, str]:
    return _TEMPLATES.get(language, _TEMPLATES["en"])


def _latest_metrics(db: Session, company_id: int) -> Optional[StructuredMetric]:
    for period_type in ("ANNUAL", "QUARTERLY"):
        row = (
            db.query(StructuredMetric)
            .filter(
                StructuredMetric.company_id == company_id,
                StructuredMetric.period_type == period_type,
            )
            .order_by(StructuredMetric.period_end_date.desc())
            .first()
        )
        if row:
            return row
    return None


def _gemini_answer(question: str, language: str, context: Dict[str, Any]) -> Optional[str]:
    if not GOOGLE_API_KEY:
        return None
    try:
        from langchain_google_genai import ChatGoogleGenerativeAI

        llm = ChatGoogleGenerativeAI(
            model=GEMINI_MODEL, google_api_key=GOOGLE_API_KEY, temperature=0.2
        )
        prompt = (
            f"Answer the user's financial question in {SUPPORTED_LANGUAGES.get(language, 'English')} "
            f"(language code {language}), using ONLY the grounded FinIntel context below. "
            "If the context does not contain the answer, say so in that language. "
            "Do not invent numbers. Keep it concise.\n\n"
            f"Question: {question}\n\nContext: {context}"
        )
        response = llm.invoke(prompt)
        text = getattr(response, "content", "") or ""
        return text.strip() or None
    except Exception as exc:
        logger.warning("Gemini chat narration unavailable, using templates: %s", exc)
        return None


class ChatService:
    @staticmethod
    def supported_languages() -> Dict[str, Any]:
        return {
            "languages": [
                {"code": code, "name": name, "template_answers": code in _TEMPLATES}
                for code, name in SUPPORTED_LANGUAGES.items()
            ],
            "voice": "Browser Web Speech API (speech recognition + synthesis) in the Chat tab",
            "gemini_configured": bool(GOOGLE_API_KEY),
                    }

    @staticmethod
    def ask(
        db: Session,
        message: str,
        ticker: Optional[str] = None,
        language: Optional[str] = None,
    ) -> Dict[str, Any]:
        message = (message or "").strip()
        detected = language or detect_language(message)
        intent = detect_intent(message)
        tpl = _templates(detected)
        unsupported_note = None
        if detected not in _TEMPLATES and not GOOGLE_API_KEY:
            unsupported_note = _TEMPLATES["en"]["unsupported"]

        companies = db.query(Company).order_by(Company.ticker).all()
        chosen: Optional[Company] = None
        if ticker:
            chosen = next((c for c in companies if c.ticker.upper() == ticker.upper()), None)
        if chosen is None:
            upper = message.upper()
            for company in companies:
                if re.search(rf"\b{re.escape(company.ticker.upper())}\b", upper) or (
                    company.name and company.name.split()[0].lower() in message.lower()
                ):
                    chosen = company
                    break
        if chosen is None:
            answer = tpl["no_ticker"].format(
                companies=", ".join(c.ticker for c in companies) or "none yet"
            )
            return {
                "answer": answer,
                "language": detected,
                "language_name": SUPPORTED_LANGUAGES.get(detected, detected),
                "intent": intent,
                "ticker": None,
                "citations": [],
                "answer_source": "local_template",
                "unsupported_language_note": unsupported_note,
            }

        metrics = _latest_metrics(db, chosen.id)
        context: Dict[str, Any] = {
            "ticker": chosen.ticker,
            "company": chosen.name,
            "sector": chosen.sector,
        }
        citations: List[Dict[str, Any]] = []
        parts: List[str] = []

        if metrics is not None:
            context["metrics"] = {
                "period": metrics.fiscal_period,
                "revenue": metrics.revenue,
                "ebitda": metrics.ebitda,
                "net_profit": metrics.net_profit,
                "operating_margin": metrics.operating_margin,
                "eps": metrics.eps,
                "debt_ratio": metrics.debt_ratio,
            }

        if intent == "forecast":
            from backend.app.services.ml_forecast import predict_next_quarter_profit_growth

            forecast = predict_next_quarter_profit_growth(db, chosen.ticker)
            context["forecast"] = {
                k: forecast.get(k)
                for k in ("available", "predicted_net_income_growth_pct", "predicts_quarter", "reason", "reliability")
            }
            if forecast.get("available"):
                parts.append(
                    tpl["forecast_ok"].format(
                        ticker=chosen.ticker,
                        quarter=forecast.get("predicts_quarter"),
                        growth=float(forecast["predicted_net_income_growth_pct"]),
                        error=float(forecast.get("error_bar_pct_points", 147.8)),
                    )
                )
            else:
                parts.append(
                    tpl["forecast_suppressed"].format(
                        ticker=chosen.ticker, reason=forecast.get("reason", "unavailable")
                    )
                )
        elif intent == "impact":
            from backend.app.services.impact_assessment import ImpactAssessmentService

            impact = ImpactAssessmentService.assess_company(db, chosen.ticker, persist=False)
            context["impact"] = {
                "summary": impact.get("summary"),
                "aggregate_impact": impact.get("aggregate_impact"),
                "overall_confidence": impact.get("overall_confidence"),
            }
            parts.append(tpl["impact"].format(ticker=chosen.ticker, summary=impact.get("summary", "")))
        elif intent == "evidence":
            from backend.app.services.rag_service import RAGService

            search = RAGService.search_evidence(
                db, query=message, ticker=chosen.ticker, min_similarity=0.30, top_k=3
            )
            evidence = search.get("evidence", [])
            context["evidence"] = [
                {"title": e["title"], "excerpt": e["text"][:400]} for e in evidence
            ]
            citations = [
                {
                    "document_id": e["document_id"],
                    "title": e["title"],
                    "ticker": e["ticker"],
                    "similarity_score": e["similarity_score"],
                    "verification_status": e.get("metadata", {}).get("verification_status"),
                }
                for e in evidence
            ]
            if evidence:
                lines = [tpl["evidence"].format(ticker=chosen.ticker)]
                for item in evidence:
                    lines.append(f"• {item['title']}: {item['text'][:280]}…")
                parts.append("\n".join(lines))
            else:
                parts.append(tpl["no_evidence"].format(ticker=chosen.ticker))
        elif intent == "recommendation":
            from backend.app.models.recommendations import StrategicRecommendationReport as RecommendationReport

            report = (
                db.query(RecommendationReport)
                .filter(RecommendationReport.ticker == chosen.ticker)
                .order_by(RecommendationReport.created_at.desc())
                .first()
            )
            if report is not None:
                context["recommendation"] = {
                    "stance": report.title,
                    "conviction": report.confidence_score,
                    "summary": report.executive_summary,
                }
                parts.append(
                    tpl["recommendation"].format(
                        ticker=chosen.ticker,
                        stance=context["recommendation"]["stance"],
                        conviction=context["recommendation"]["conviction"],
                        summary=context["recommendation"]["summary"] or "",
                    )
                )
            else:
                parts.append(tpl["no_recommendation"].format(ticker=chosen.ticker))
        else:  # metrics / general
            if metrics is not None:
                parts.append(
                    tpl["metrics"].format(
                        name=chosen.name,
                        ticker=chosen.ticker,
                        period=metrics.fiscal_period,
                        revenue=_fmt_money(metrics.revenue),
                        ebitda=_fmt_money(metrics.ebitda),
                        net_profit=_fmt_money(metrics.net_profit),
                        margin=_fmt_pct(metrics.operating_margin),
                        eps="n/a" if metrics.eps is None else f"{metrics.eps:.2f}",
                        debt="n/a" if metrics.debt_ratio is None else f"{metrics.debt_ratio:.2f}",
                    )
                )
            else:
                parts.append(tpl["help"])

        answer = "\n".join(parts)
        answer_source = "local_template"
        gemini = _gemini_answer(message, detected, context)
        if gemini:
            answer = gemini
            answer_source = "gemini_grounded"
            unsupported_note = None

        return {
            "answer": answer,
            "language": detected,
            "language_name": SUPPORTED_LANGUAGES.get(detected, detected),
            "intent": intent,
            "ticker": chosen.ticker,
            "citations": citations,
            "answer_source": answer_source,
            "unsupported_language_note": unsupported_note,
            "grounded_context_keys": sorted(context.keys()),
        }
