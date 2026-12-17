"""Reporting Agent & Export Service (JSON & PDF).

Synthesizes completed multi-agent orchestration or evidence-weighted runs into:
1. A structured Corporate Financial Risk & Performance Improvement JSON report.
2. A formatted multi-section PDF report rendered via ReportLab.
"""
from __future__ import annotations

import io
from datetime import datetime, timezone
from typing import Any, Dict, List
from xml.sax.saxutils import escape as xml_escape


def _safe_text(value: Any, default: str = "Unavailable") -> str:
    if value is None or value == "":
        return default
    return str(value)


def _xml(value: Any, default: str = "Unavailable") -> str:
    return xml_escape(_safe_text(value, default))


def build_json_report(dossier: Dict[str, Any]) -> Dict[str, Any]:
    """Build a canonical JSON Corporate Financial Risk & Performance Improvement Report
    from either an OrchestratorAgent dossier or an EvidenceSupervisor run payload.
    """
    ticker = str(dossier.get("ticker") or "UNKNOWN").upper()
    run_id = str(dossier.get("run_id") or "unknown")
    is_evidence = "agents" in dossier and "recommendation" in dossier

    if is_evidence:
        rec = dossier.get("recommendation") or {}
        rec_res = rec.get("results") or {}
        posture = rec_res.get("performance_posture") or rec_res.get("stance") or "INSUFFICIENT_EVIDENCE"
        abstained = bool(rec_res.get("abstained") or posture == "INSUFFICIENT_EVIDENCE")
        abstention_reasons = rec_res.get("abstention_reasons") or []
        disagreement = rec_res.get("disagreement_metrics") or {}
        eq_comp = rec_res.get("equal_weight_comparison") or {}
        exec_summary = (
            f"Evidence-weighted assessment for {ticker} ({run_id}): "
            f"Corporate Performance Posture is {posture.replace('_', ' ')}."
        )
        if abstained and abstention_reasons:
            exec_summary += " Abstained due to: " + "; ".join(abstention_reasons)
        scored_risks = dossier.get("scored_risks") or rec_res.get("scored_risks") or []
        recommendations = (
            dossier.get("performance_recommendations")
            or rec_res.get("performance_recommendations")
            or []
        )
        rag_pipeline = dossier.get("rag_pipeline") or {}
        handoffs = dossier.get("context_handoffs") or []
        telemetry = dossier.get("telemetry") or {}
        agents_list = [
            {
                "agent": a.get("agent"),
                "status": a.get("status"),
                "signal": a.get("signal"),
                "evidence_quality": a.get("evidence_quality"),
                "data_completeness": a.get("data_completeness"),
                "uncertainty": a.get("prediction_uncertainty"),
                "data_freshness": a.get("data_freshness"),
                "execution_time_ms": a.get("execution_time_ms"),
                "limitations": a.get("limitations") or [],
            }
            for a in (dossier.get("agents") or [])
        ]
        explain_summary = next(
            (a.get("results") for a in (dossier.get("agents") or []) if a.get("agent") == "explainability"),
            {},
        )
    else:
        findings = dossier.get("agent_findings") or {}
        recom_data = (findings.get("recommendation") or {}).get("data") or {}
        exp_data = (findings.get("explainability") or {}).get("data") or {}
        consensus = dossier.get("consensus") or {}
        posture = (
            dossier.get("performance_posture")
            or dossier.get("consensus_stance")
            or recom_data.get("performance_posture")
            or recom_data.get("strategic_stance")
            or "INSUFFICIENT_EVIDENCE"
        )
        abstained = bool(dossier.get("abstained") or posture == "INSUFFICIENT_EVIDENCE")
        abstention_reasons = recom_data.get("abstention_reasons") or consensus.get("abstention_reasons") or []
        disagreement = recom_data.get("disagreement_metrics") or consensus.get("disagreement_metrics") or {}
        eq_comp = recom_data.get("equal_weight_comparison") or {}
        exec_summary = str(dossier.get("executive_summary") or "")
        scored_risks = dossier.get("scored_risks") or recom_data.get("scored_risks") or []
        recommendations = (
            dossier.get("performance_recommendations")
            or recom_data.get("performance_recommendations")
            or []
        )
        rag_pipeline = dossier.get("rag_pipeline") or {}
        handoffs = dossier.get("context_handoffs") or []
        telemetry = dossier.get("telemetry") or {}
        agents_list = [
            {
                "agent": f.get("agent_id") or k,
                "status": f.get("status"),
                "signal": f.get("signal"),
                "evidence_quality": f.get("evidence_quality"),
                "data_completeness": f.get("data_completeness"),
                "confidence_score": f.get("confidence_score"),
                "data_freshness": f.get("data_freshness"),
                "execution_time_ms": f.get("execution_time_ms"),
                "limitations": f.get("limitations") or [],
            }
            for k, f in findings.items()
        ]
        explain_summary = {
            "factor_attribution": exp_data.get("factor_attribution") or [],
            "counterfactual_triggers": exp_data.get("counterfactual_triggers") or [],
            "faithfulness_gap_pts": exp_data.get("faithfulness_gap_pts"),
        }

    return {
        "report_metadata": {
            "report_type": "Corporate Financial Risk & Performance Improvement Report",
            "ticker": ticker,
            "run_id": run_id,
            "pipeline_mode": "evidence_weighted" if is_evidence else "orchestrator_v2",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "advisory_scope": "Corporate financial performance optimization and risk mitigation (not equity buy/sell/hold advice).",
        },
        "executive_summary": {
            "performance_posture": posture,
            "abstained": abstained,
            "abstention_reasons": abstention_reasons,
            "summary": exec_summary,
            "disagreement_metrics": disagreement,
            "equal_weight_comparison": eq_comp,
        },
        "rag_knowledge_layer": rag_pipeline,
        "inter_agent_context_handoffs": handoffs,
        "scored_risks": scored_risks,
        "performance_improvement_recommendations": recommendations,
        "explainability": explain_summary,
        "agent_telemetry": telemetry,
        "agents": agents_list,
        "disclosures": [
            "Outputs represent evidence-grounded corporate financial risk and operational performance recommendations.",
            "No Buy/Sell/Hold equity market trading recommendations are issued.",
            "Missing or stale inputs lower evidence quality/completeness and trigger INSUFFICIENT_EVIDENCE abstention when gates are violated.",
        ],
    }


def build_pdf_report(report_json: Dict[str, Any]) -> bytes:
    """Render a structured JSON Risk & Performance Report into formatted PDF bytes via ReportLab."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=letter,
        leftMargin=0.6 * inch,
        rightMargin=0.6 * inch,
        topMargin=0.6 * inch,
        bottomMargin=0.6 * inch,
        title=f"FinIntel Risk & Performance Report - {report_json.get('report_metadata', {}).get('ticker', '')}",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "FinTitle", parent=styles["Heading1"], fontSize=16, leading=20, textColor=colors.HexColor("#1e293b"), spaceAfter=4
    )
    subtitle_style = ParagraphStyle(
        "FinSub", parent=styles["Normal"], fontSize=9, leading=12, textColor=colors.HexColor("#475569"), spaceAfter=12
    )
    h2_style = ParagraphStyle(
        "FinH2", parent=styles["Heading2"], fontSize=11, leading=14, textColor=colors.HexColor("#312e81"), spaceBefore=10, spaceAfter=6
    )
    body_style = ParagraphStyle(
        "FinBody", parent=styles["Normal"], fontSize=8.5, leading=11.5, textColor=colors.HexColor("#1e293b"), spaceAfter=4
    )
    cell_style = ParagraphStyle(
        "FinCell", parent=styles["Normal"], fontSize=7.5, leading=10, textColor=colors.HexColor("#1e293b")
    )

    meta = report_json.get("report_metadata") or {}
    exec_sum = report_json.get("executive_summary") or {}
    rag = report_json.get("rag_knowledge_layer") or {}
    handoffs: List[Dict[str, Any]] = report_json.get("inter_agent_context_handoffs") or []
    risks: List[Dict[str, Any]] = report_json.get("scored_risks") or []
    recs: List[Dict[str, Any]] = report_json.get("performance_improvement_recommendations") or []
    disclosures: List[str] = report_json.get("disclosures") or []

    story: List[Any] = []
    story.append(Paragraph(f"FinIntel Corporate Financial Risk &amp; Performance Report: {_xml(meta.get('ticker'))}", title_style))
    story.append(
        Paragraph(
            f"Run ID: {_xml(meta.get('run_id'))} | Mode: {_xml(meta.get('pipeline_mode'))} | "
            f"Generated: {_xml(meta.get('generated_at'))}",
            subtitle_style,
        )
    )

    # 1. Executive Summary
    story.append(Paragraph("1. Executive Financial Performance Posture", h2_style))
    posture = _safe_text(exec_sum.get("performance_posture"), "INSUFFICIENT_EVIDENCE").replace("_", " ")
    story.append(Paragraph(f"<b>Posture:</b> {_xml(posture)} | <b>Abstained:</b> {_xml(exec_sum.get('abstained'))}", body_style))
    story.append(Paragraph(_xml(exec_sum.get("summary")), body_style))
    if exec_sum.get("abstention_reasons"):
        story.append(
            Paragraph(
                "<b>Abstention Gates:</b> " + _xml("; ".join(str(r) for r in exec_sum["abstention_reasons"])),
                body_style,
            )
        )

    # 2. RAG Knowledge Layer
    story.append(Paragraph("2. RAG Knowledge Layer &amp; Retrieved Evidence", h2_style))
    rag_line = (
        f"<b>Embedding Model:</b> {_xml(rag.get('embedding_model', 'BAAI/bge-small-en-v1.5'))} | "
        f"<b>Indexed Docs:</b> {_xml(rag.get('indexed_documents_count', 'N/A'))} | "
        f"<b>Stored Chunks:</b> {_xml(rag.get('total_chunks_stored', 'N/A'))} | "
        f"<b>Citations Retrieved:</b> {_xml(rag.get('retrieved_citations_count', len(rag.get('citations') or [])))}"
    )
    story.append(Paragraph(rag_line, body_style))
    for cite in (rag.get("citations") or [])[:4]:
        cite_title = cite.get("title") or cite.get("document_title") or "Document"
        sim = cite.get("similarity") or cite.get("similarity_score")
        sim_txt = f" (sim {float(sim):.2f})" if isinstance(sim, (int, float)) else ""
        excerpt = str(cite.get("snippet") or cite.get("text") or "")[:180]
        story.append(Paragraph(f"&bull; <b>{_xml(cite_title)}{_xml(sim_txt)}:</b> {_xml(excerpt)}", body_style))

    # 3. Inter-Agent Context Handoffs
    story.append(Paragraph("3. Inter-Agent Communication &amp; Context Handoffs", h2_style))
    if handoffs:
        h_rows = [[
            Paragraph("<b>Step</b>", cell_style),
            Paragraph("<b>From -&gt; To</b>", cell_style),
            Paragraph("<b>Context Artifact</b>", cell_style),
            Paragraph("<b>Fields &amp; Summary</b>", cell_style),
        ]]
        for h in handoffs:
            fields_str = ", ".join(str(f) for f in (h.get("fields_passed") or [])[:6])
            detail = f"{_safe_text(h.get('summary'), '')}"
            if fields_str:
                detail += f" [Fields: {fields_str}]"
            h_rows.append([
                Paragraph(_xml(h.get("step")), cell_style),
                Paragraph(f"{_xml(h.get('from_agent'))} -&gt; {_xml(h.get('to_agent'))}", cell_style),
                Paragraph(_xml(h.get("context_artifact")), cell_style),
                Paragraph(_xml(detail[:240]), cell_style),
            ])
        t = Table(h_rows, colWidths=[0.45 * inch, 1.85 * inch, 1.45 * inch, 3.55 * inch])
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e0e7ff")),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(t)
    else:
        story.append(Paragraph("No inter-agent context handoffs recorded.", body_style))

    # 4. Scored Risk Matrix
    story.append(Paragraph("4. Quantitative Scored Risk Matrix", h2_style))
    if risks:
        r_rows = [[
            Paragraph("<b>Risk Factor</b>", cell_style),
            Paragraph("<b>Score (0-100)</b>", cell_style),
            Paragraph("<b>Severity</b>", cell_style),
            Paragraph("<b>Metric Basis</b>", cell_style),
        ]]
        for r in risks:
            sc = r.get("score_0_100")
            r_rows.append([
                Paragraph(_xml(r.get("risk_name")), cell_style),
                Paragraph(_xml(f"{sc:.1f}" if isinstance(sc, (int, float)) else "N/A"), cell_style),
                Paragraph(_xml(r.get("severity")), cell_style),
                Paragraph(_xml(r.get("metric_basis")), cell_style),
            ])
        rt = Table(r_rows, colWidths=[2.1 * inch, 0.9 * inch, 0.95 * inch, 3.35 * inch])
        rt.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(rt)
    else:
        story.append(Paragraph("Risk matrix unavailable.", body_style))

    # 5. Corporate Financial Performance Improvement Recommendations
    story.append(Paragraph("5. Corporate Financial Performance &amp; Risk Mitigation Recommendations", h2_style))
    if recs:
        for rec in recs:
            story.append(
                Paragraph(
                    f"<b>#{_xml(rec.get('priority_rank', ''))} [{_xml(rec.get('priority'))} | "
                    f"Score {_xml(rec.get('priority_score'))}] {_xml(rec.get('title'))}</b>",
                    body_style,
                )
            )
            story.append(
                Paragraph(
                    f"<i>Lever:</i> {_xml(rec.get('lever'))} | "
                    f"<i>Target KPI:</i> {_xml(rec.get('target_kpi'))} | "
                    f"<i>Baseline:</i> {_xml(rec.get('current_baseline'))}",
                    cell_style,
                )
            )
            for step_txt in (rec.get("action_steps") or [])[:3]:
                story.append(Paragraph(f"&nbsp;&nbsp;&bull; {_xml(step_txt)}", cell_style))
            story.append(Spacer(1, 4))
    else:
        story.append(
            Paragraph(
                "No prioritized performance improvement recommendations issued (evidence abstention or unavailable).",
                body_style,
            )
        )

    # 6. Methodology & Disclosures
    story.append(Paragraph("6. Disclosures &amp; Scope", h2_style))
    for d in disclosures:
        story.append(Paragraph(f"&bull; {_xml(d)}", cell_style))

    doc.build(story)
    return buf.getvalue()
