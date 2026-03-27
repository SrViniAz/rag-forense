"""
PDF Report Service — RAG Forense v2.1
Gera relatórios forenses em PDF para consultas e validações de reunião.
"""
import io
from datetime import datetime
from typing import Optional, Union
from ..models.schemas import QueryResponse, MeetingValidationResponse
from ..config import get_settings

settings = get_settings()


def _build_pdf(elems, buffer):
    """Constrói o PDF a partir dos elementos e retorna bytes."""
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate
    from reportlab.lib.units import cm
    doc = SimpleDocTemplate(
        buffer, pagesize=A4,
        rightMargin=2*cm, leftMargin=2*cm,
        topMargin=2*cm, bottomMargin=2*cm,
    )
    doc.build(elems)
    buffer.seek(0)
    return buffer.read()


def _styles():
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.colors import HexColor, black, white
    from reportlab.lib.enums import TA_LEFT, TA_CENTER
    AZUL        = HexColor("#185FA5")
    AZUL_CLARO  = HexColor("#E6F1FB")
    VERDE       = HexColor("#1D9E75")
    VERDE_CLARO = HexColor("#E4F5EC")
    VERMELHO    = HexColor("#A32D2D")
    VERM_CLARO  = HexColor("#FDEAEA")
    AMARELO     = HexColor("#854F0B")
    AMAR_CLARO  = HexColor("#FEF3DC")
    CINZA       = HexColor("#5F5E5A")
    CINZA_CLARO = HexColor("#F1EFE8")
    AMBER       = HexColor("#EF9F27")

    base = getSampleStyleSheet()
    s = {}
    s["title"]     = ParagraphStyle("title",    parent=base["Normal"], fontSize=20, textColor=AZUL,    fontName="Helvetica-Bold", spaceAfter=4,  leading=24)
    s["subtitle"]  = ParagraphStyle("subtitle", parent=base["Normal"], fontSize=11, textColor=CINZA,   spaceAfter=14)
    s["section"]   = ParagraphStyle("section",  parent=base["Normal"], fontSize=13, textColor=AZUL,    fontName="Helvetica-Bold", spaceBefore=16, spaceAfter=6)
    s["subsec"]    = ParagraphStyle("subsec",   parent=base["Normal"], fontSize=11, textColor=AZUL,    fontName="Helvetica-Bold", spaceBefore=10, spaceAfter=4)
    s["body"]      = ParagraphStyle("body",     parent=base["Normal"], fontSize=10, textColor=black,   leading=14, spaceAfter=5)
    s["mono"]      = ParagraphStyle("mono",     parent=base["Normal"], fontSize=9,  fontName="Courier",textColor=CINZA, backColor=CINZA_CLARO, leftIndent=8, spaceAfter=4)
    s["viol"]      = ParagraphStyle("viol",     parent=base["Normal"], fontSize=10, textColor=black,   leading=13, spaceAfter=4)
    s["footer"]    = ParagraphStyle("footer",   parent=base["Normal"], fontSize=8,  textColor=CINZA,   spaceBefore=6)
    s["center"]    = ParagraphStyle("center",   parent=base["Normal"], fontSize=12, textColor=AZUL,    fontName="Helvetica-Bold", alignment=TA_CENTER, spaceAfter=8)
    s["badge_ok"]  = ParagraphStyle("badge_ok", parent=base["Normal"], fontSize=11, textColor=VERDE,   fontName="Helvetica-Bold", alignment=TA_CENTER)
    s["badge_warn"]= ParagraphStyle("badge_w",  parent=base["Normal"], fontSize=11, textColor=AMARELO, fontName="Helvetica-Bold", alignment=TA_CENTER)
    s["badge_fail"]= ParagraphStyle("badge_f",  parent=base["Normal"], fontSize=11, textColor=VERMELHO,fontName="Helvetica-Bold", alignment=TA_CENTER)
    colors = dict(AZUL=AZUL, AZUL_CLARO=AZUL_CLARO, VERDE=VERDE, VERDE_CLARO=VERDE_CLARO,
                  VERMELHO=VERMELHO, VERM_CLARO=VERM_CLARO, AMARELO=AMARELO, AMAR_CLARO=AMAR_CLARO,
                  CINZA=CINZA, CINZA_CLARO=CINZA_CLARO, AMBER=AMBER, black=black, white=white)
    return s, colors


def _header_block(elems, s, c, title, subtitle):
    from reportlab.platypus import Paragraph, Spacer, HRFlowable
    from reportlab.lib.units import cm
    elems.append(Paragraph("RAG Forense", s["title"]))
    elems.append(Paragraph(title, s["subtitle"]))
    if subtitle:
        elems.append(Paragraph(subtitle, s["subtitle"]))
    elems.append(HRFlowable(width="100%", thickness=2, color=c["AZUL"]))
    elems.append(Spacer(1, 0.3*cm))


def _meta_table(elems, s, c, rows):
    from reportlab.platypus import Table
    from reportlab.platypus.flowables import TableStyle
    from reportlab.lib.units import cm
    t = Table(rows, colWidths=[4*cm, 13*cm])
    t.setStyle(TableStyle([
        ("FONTNAME",    (0,0),(0,-1), "Helvetica-Bold"),
        ("FONTSIZE",    (0,0),(-1,-1), 9),
        ("TEXTCOLOR",   (0,0),(0,-1), c["AZUL"]),
        ("TEXTCOLOR",   (1,0),(1,-1), c["CINZA"]),
        ("ROWBACKGROUNDS",(0,0),(-1,-1), [c["white"], c["CINZA_CLARO"]]),
        ("TOPPADDING",  (0,0),(-1,-1), 4),
        ("BOTTOMPADDING",(0,0),(-1,-1), 4),
    ]))
    elems.append(t)


def _violations_block(elems, s, c, violations):
    from reportlab.platypus import Paragraph, Spacer, Table
    from reportlab.platypus.flowables import TableStyle
    from reportlab.lib.units import cm
    if not violations:
        return
    elems.append(Paragraph(f"Violações identificadas ({len(violations)})", s["section"]))
    sev_colors = {"high": c["VERMELHO"], "medium": c["AMARELO"], "low": c["AZUL"]}
    sev_bgs    = {"high": c["VERM_CLARO"], "medium": c["AMAR_CLARO"], "low": c["AZUL_CLARO"]}
    sev_labels = {"high": "ALTA", "medium": "MÉDIA", "low": "BAIXA"}
    for i, v in enumerate(violations):
        sev = v.severity.value if hasattr(v.severity, "value") else str(v.severity)
        cor = sev_colors.get(sev, c["CINZA"])
        bg  = sev_bgs.get(sev, c["CINZA_CLARO"])
        lbl = sev_labels.get(sev, sev.upper())
        rows = [
            [Paragraph(f"<b>{i+1}. {v.clause_reference}</b>", s["viol"]),
             Paragraph(f"<font color='{cor.hexval()}'><b>{lbl}</b></font>", s["viol"])],
            [Paragraph(v.violation_description or "", s["viol"]), ""],
        ]
        if v.recommendation:
            rows.append([Paragraph(f"&#128161; <i>{v.recommendation}</i>", s["viol"]), ""])
        if v.legal_basis:
            rows.append([Paragraph(f"Base: {v.legal_basis}", s["mono"]), ""])
        vt = Table(rows, colWidths=[13*cm, 4*cm])
        vt.setStyle(TableStyle([
            ("SPAN",           (0,1),(-1,1)),
            ("SPAN",           (0,2),(-1,-1)),
            ("BACKGROUND",     (0,0),(-1,-1), bg),
            ("BOX",            (0,0),(-1,-1), 1, cor),
            ("TOPPADDING",     (0,0),(-1,-1), 5),
            ("BOTTOMPADDING",  (0,0),(-1,-1), 5),
            ("LEFTPADDING",    (0,0),(-1,-1), 8),
            ("RIGHTPADDING",   (0,0),(-1,-1), 8),
        ]))
        elems.append(vt)
        elems.append(Spacer(1, 0.2*cm))


def _fragments_block(elems, s, c, fragments):
    from reportlab.platypus import Paragraph
    if not fragments:
        return
    elems.append(Paragraph("Fontes consultadas", s["section"]))
    for f in fragments[:10]:
        score = int(f.relevance_score * 100) if hasattr(f, "relevance_score") else 0
        line  = f"{f.fragment_id} · {f.document_name}"
        if f.page_number:
            line += f" · p.{f.page_number}"
        if f.section:
            line += f" · {f.section[:60]}"
        line += f" (relevância: {score}%)"
        elems.append(Paragraph(line, s["mono"]))


def _footer_block(elems, s, c, note=None):
    from reportlab.platypus import Spacer, HRFlowable, Paragraph
    from reportlab.lib.units import cm
    elems.append(Spacer(1, 0.5*cm))
    elems.append(HRFlowable(width="100%", thickness=0.5, color=c["CINZA"]))
    base_note = (
        "Este relatório foi gerado automaticamente pelo RAG Forense. "
        "As análises são baseadas exclusivamente nos documentos indexados e têm caráter informativo. "
        "Decisões de impacto legal, financeiro ou regulatório devem ser validadas por profissional habilitado."
    )
    elems.append(Paragraph(note or base_note, s["footer"]))


# ── PDF de Consulta Forense ───────────────────────────────────────────────────
def generate_forensic_pdf(response: QueryResponse, title: Optional[str] = None) -> bytes:
    """Gera PDF profissional do relatório de consulta forense."""
    try:
        from reportlab.platypus import Paragraph, Spacer, Table, HRFlowable
        from reportlab.platypus.flowables import TableStyle
        from reportlab.lib.units import cm

        buffer = io.BytesIO()
        s, c = _styles()
        elems = []

        _header_block(elems, s, c,
            title or "Relatório de Análise Forense",
            f"ConstrutécBR Infraestrutura S.A. · {datetime.now().strftime('%d/%m/%Y')}")

        _meta_table(elems, s, c, [
            ["ID da consulta",    response.query_id],
            ["Data/hora",         response.timestamp.strftime("%d/%m/%Y %H:%M:%S UTC")],
            ["Agentes ativados",  ", ".join([a.value for a in (response.metrics.agents_activated or [])])],
            ["Score de confiança",f"{int(response.metrics.confidence_score * 100)}%"],
            ["Risco de alucinação", str(response.metrics.hallucination_risk).replace("RiskLevel.", "").upper()],
            ["Latência",          f"{response.processing_time_ms}ms"],
        ])
        elems.append(Spacer(1, 0.4*cm))

        elems.append(Paragraph("Consulta realizada", s["section"]))
        elems.append(Paragraph(response.query, s["body"]))

        elems.append(Paragraph("Análise forense", s["section"]))
        for line in response.answer.split("\n"):
            clean = line.replace("**", "").replace("##", "").replace("#", "").strip()
            if clean:
                style = s["subsec"] if line.strip().startswith("#") else s["body"]
                elems.append(Paragraph(clean, style))
        elems.append(Spacer(1, 0.3*cm))

        _violations_block(elems, s, c, response.violations_found)

        if response.conflicts_found:
            elems.append(Paragraph(f"Conflitos entre agentes ({len(response.conflicts_found)})", s["section"]))
            for cf in response.conflicts_found:
                ct = Table([
                    [Paragraph(f"<b>{cf.description}</b>", s["viol"]), ""],
                    [Paragraph(f"{cf.agent_a.value}: {cf.claim_a}", s["viol"]),
                     Paragraph(f"{cf.agent_b.value}: {cf.claim_b}", s["viol"])],
                    [Paragraph(f"<i>Resolução: {cf.resolution}</i>", s["viol"]), ""],
                ], colWidths=[8.5*cm, 8.5*cm])
                ct.setStyle(TableStyle([
                    ("SPAN",(0,0),(-1,0)), ("SPAN",(0,2),(-1,2)),
                    ("BACKGROUND",(0,0),(-1,-1), c["AMAR_CLARO"]),
                    ("BOX",(0,0),(-1,-1), 1, c["AMARELO"]),
                    ("TOPPADDING",(0,0),(-1,-1), 4), ("BOTTOMPADDING",(0,0),(-1,-1), 4),
                    ("LEFTPADDING",(0,0),(-1,-1), 8),
                ]))
                elems.append(ct)
                elems.append(Spacer(1, 0.2*cm))

        _fragments_block(elems, s, c, response.source_fragments)

        elems.append(Paragraph("Métricas de qualidade", s["section"]))
        mt = Table([
            ["Métrica", "Valor"],
            ["Confiança composta",    f"{int(response.metrics.confidence_score*100)}%"],
            ["Fidelidade às fontes",  f"{int(response.metrics.faithfulness_score*100)}%"],
            ["Relevância do contexto",f"{int(response.metrics.context_relevance_score*100)}%"],
            ["Relevância da resposta",f"{int(response.metrics.answer_relevance_score*100)}%"],
            ["Risco de alucinação",   str(response.metrics.hallucination_risk).replace("RiskLevel.","").upper()],
            ["Chunks recuperados",    str(response.metrics.chunks_retrieved)],
        ], colWidths=[8*cm, 9*cm])
        mt.setStyle(TableStyle([
            ("BACKGROUND",(0,0),(-1,0), c["AZUL"]), ("TEXTCOLOR",(0,0),(-1,0), c["white"]),
            ("FONTNAME",(0,0),(-1,0),"Helvetica-Bold"), ("FONTSIZE",(0,0),(-1,-1), 9),
            ("ROWBACKGROUNDS",(0,1),(-1,-1), [c["white"], c["CINZA_CLARO"]]),
            ("TOPPADDING",(0,0),(-1,-1), 4), ("BOTTOMPADDING",(0,0),(-1,-1), 4),
            ("LEFTPADDING",(0,0),(-1,-1), 8),
            ("BOX",(0,0),(-1,-1), 0.5, c["CINZA"]), ("INNERGRID",(0,0),(-1,-1), 0.25, c["CINZA"]),
        ]))
        elems.append(mt)
        _footer_block(elems, s, c)

        return _build_pdf(elems, buffer)

    except ImportError:
        content = (
            f"RAG FORENSE — RELATÓRIO DE ANÁLISE FORENSE\n{'='*60}\n"
            f"ID: {response.query_id}\nData: {response.timestamp.strftime('%d/%m/%Y %H:%M:%S UTC')}\n"
            f"Confiança: {int(response.metrics.confidence_score*100)}%\n\n"
            f"CONSULTA:\n{response.query}\n\nANÁLISE:\n{response.answer}\n"
        )
        return content.encode("utf-8")


# ── PDF de Validação de Reunião ───────────────────────────────────────────────
def generate_meeting_pdf(response: MeetingValidationResponse) -> bytes:
    """Gera PDF do relatório de conformidade de reunião."""
    try:
        from reportlab.platypus import Paragraph, Spacer, Table, HRFlowable
        from reportlab.platypus.flowables import TableStyle
        from reportlab.lib.units import cm
        from reportlab.lib.colors import HexColor

        buffer = io.BytesIO()
        s, c = _styles()
        elems = []

        _header_block(elems, s, c,
            "Relatório de Conformidade de Reunião",
            f"ConstrutécBR Infraestrutura S.A. · {datetime.now().strftime('%d/%m/%Y')}")

        _meta_table(elems, s, c, [
            ["ID da análise",   response.query_id],
            ["Título",          response.meeting_title or "—"],
            ["Data/hora",       response.timestamp.strftime("%d/%m/%Y %H:%M:%S UTC")],
            ["Agentes ativados",", ".join([a.value for a in (response.metrics.agents_activated or [])])],
            ["Confiança",       f"{int(response.metrics.confidence_score*100)}%"],
        ])
        elems.append(Spacer(1, 0.4*cm))

        # Conformidade geral
        elems.append(Paragraph("Resultado da Conformidade", s["section"]))
        overall = response.overall_compliance or "Análise concluída"
        is_ok   = "CONFORME" in overall and "NÃO" not in overall
        is_warn = "ATENÇÃO" in overall
        badge_s = s["badge_ok"] if is_ok else (s["badge_warn"] if is_warn else s["badge_fail"])
        bg_col  = c["VERDE_CLARO"] if is_ok else (c["AMAR_CLARO"] if is_warn else c["VERM_CLARO"])
        bd_col  = c["VERDE"] if is_ok else (c["AMARELO"] if is_warn else c["VERMELHO"])
        badge_t = Table([[Paragraph(overall, badge_s)]], colWidths=[17*cm])
        badge_t.setStyle(TableStyle([
            ("BACKGROUND",(0,0),(-1,-1), bg_col),
            ("BOX",(0,0),(-1,-1), 1.5, bd_col),
            ("TOPPADDING",(0,0),(-1,-1), 10), ("BOTTOMPADDING",(0,0),(-1,-1), 10),
        ]))
        elems.append(badge_t)
        elems.append(Spacer(1, 0.4*cm))

        # Resumo
        elems.append(Paragraph("Resumo da análise", s["section"]))
        for line in (response.summary or "").split("\n"):
            clean = line.replace("**","").replace("##","").replace("#","").strip()
            if clean:
                elems.append(Paragraph(clean, s["body"]))
        elems.append(Spacer(1, 0.3*cm))

        # Violações de política
        _violations_block(elems, s, c, response.policy_violations)

        # Decisões analisadas
        if response.decisions_analyzed:
            elems.append(Paragraph(f"Decisões analisadas ({len(response.decisions_analyzed)})", s["section"]))
            for i, d in enumerate(response.decisions_analyzed):
                sev = str(d.get("compliance_status","")).lower()
                cor = c["VERMELHO"] if sev=="high" else (c["AMARELO"] if sev=="medium" else c["AZUL"])
                bg  = c["VERM_CLARO"] if sev=="high" else (c["AMAR_CLARO"] if sev=="medium" else c["AZUL_CLARO"])
                issues = "; ".join(d.get("issues", []))
                recs   = "; ".join(d.get("recommendations", []))
                rows = [
                    [Paragraph(f"<b>{i+1}. {d.get('decision','')}</b>", s["viol"]),
                     Paragraph(f"<font color='{cor.hexval()}'><b>{sev.upper()}</b></font>", s["viol"])],
                ]
                if issues:
                    rows.append([Paragraph(f"Questão: {issues}", s["viol"]), ""])
                if recs:
                    rows.append([Paragraph(f"&#128161; {recs}", s["viol"]), ""])
                dt = Table(rows, colWidths=[13*cm, 4*cm])
                dt.setStyle(TableStyle([
                    ("SPAN",(0,1),(-1,-1)),
                    ("BACKGROUND",(0,0),(-1,-1), bg),
                    ("BOX",(0,0),(-1,-1), 1, cor),
                    ("TOPPADDING",(0,0),(-1,-1), 5), ("BOTTOMPADDING",(0,0),(-1,-1), 5),
                    ("LEFTPADDING",(0,0),(-1,-1), 8),
                ]))
                elems.append(dt)
                elems.append(Spacer(1, 0.2*cm))

        _fragments_block(elems, s, c, response.source_fragments)

        # Métricas
        elems.append(Paragraph("Métricas de qualidade", s["section"]))
        mt = Table([
            ["Métrica", "Valor"],
            ["Confiança composta",    f"{int(response.metrics.confidence_score*100)}%"],
            ["Fidelidade às fontes",  f"{int(response.metrics.faithfulness_score*100)}%"],
            ["Risco de alucinação",   str(response.metrics.hallucination_risk).replace("RiskLevel.","").upper()],
            ["Latência",              f"{response.metrics.latency_ms}ms"],
        ], colWidths=[8*cm, 9*cm])
        mt.setStyle(TableStyle([
            ("BACKGROUND",(0,0),(-1,0), c["AZUL"]), ("TEXTCOLOR",(0,0),(-1,0), c["white"]),
            ("FONTNAME",(0,0),(-1,0),"Helvetica-Bold"), ("FONTSIZE",(0,0),(-1,-1), 9),
            ("ROWBACKGROUNDS",(0,1),(-1,-1), [c["white"], c["CINZA_CLARO"]]),
            ("TOPPADDING",(0,0),(-1,-1), 4), ("BOTTOMPADDING",(0,0),(-1,-1), 4),
            ("LEFTPADDING",(0,0),(-1,-1), 8),
            ("BOX",(0,0),(-1,-1), 0.5, c["CINZA"]), ("INNERGRID",(0,0),(-1,-1), 0.25, c["CINZA"]),
        ]))
        elems.append(mt)
        _footer_block(elems, s, c)

        return _build_pdf(elems, buffer)

    except ImportError:
        content = (
            f"RAG FORENSE — RELATÓRIO DE CONFORMIDADE DE REUNIÃO\n{'='*60}\n"
            f"ID: {response.query_id}\nTítulo: {response.meeting_title or '—'}\n"
            f"Conformidade: {response.overall_compliance}\n\n"
            f"RESUMO:\n{response.summary}\n"
        )
        return content.encode("utf-8")
