"""Bounded, offline PDF rendering for owner-scoped publication snapshots."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from uuid import UUID
from xml.sax.saxutils import escape

from reportlab import rl_config
from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

_FONT = Path(rl_config.TTFSearchPath[0]) / "Vera.ttf"
if not _FONT.exists():
    _FONT = Path(__import__("reportlab").__file__).parent / "fonts" / "Vera.ttf"
pdfmetrics.registerFont(TTFont("PubTubeVera", str(_FONT)))


def _display_time(value: datetime | str | None) -> str:
    if value is None:
        return "—"
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return "—"
    return value.astimezone(UTC).strftime("%d-%m-%Y %H:%M UTC")


def render_report(
    *,
    report_id: UUID,
    from_at: datetime | None,
    to_at: datetime | None,
    counts: dict[str, int],
    rows: list[dict] | None,
    generated_at: datetime,
    timezone_name: str = "UTC",
    max_bytes: int = 5_000_000,
) -> bytes:
    """Render the complete verified snapshot; None rows means a summary-only source."""
    output = BytesIO()
    styles = getSampleStyleSheet()
    body = ParagraphStyle(
        "PubBody",
        parent=styles["BodyText"],
        fontName="PubTubeVera",
        fontSize=9,
        leading=13,
    )
    heading = ParagraphStyle(
        "PubHeading",
        parent=body,
        fontSize=19,
        leading=24,
        textColor=colors.HexColor("#172554"),
    )
    small = ParagraphStyle("PubSmall", parent=body, fontSize=8, leading=11)
    cell = ParagraphStyle("PubCell", parent=small, wordWrap="CJK")
    center = ParagraphStyle("PubCenter", parent=body, alignment=TA_CENTER)
    story = [Paragraph("PubTube | Informe de publicaciones", heading), Spacer(1, 12)]
    mode = (
        "Resumido: la fuente autorizada proporciona solo conteos."
        if rows is None
        else "Detallado: publicaciones autorizadas incluidas."
    )
    story.append(Paragraph(mode, body))
    period = f"{_display_time(from_at) if from_at else 'Inicio disponible'} — {_display_time(to_at) if to_at else 'Actualidad'}"
    story.extend(
        [
            Paragraph("Período: " + escape(period), body),
            Paragraph(
                "Generado: "
                + escape(generated_at.isoformat())
                + " · Zona horaria: "
                + escape(timezone_name),
                body,
            ),
            Paragraph("ID: " + str(report_id), small),
            Spacer(1, 16),
        ]
    )
    scheduled, published, failed = (
        int(counts.get(key, 0)) for key in ("scheduled", "published", "failed")
    )
    finished = published + failed
    success = (
        f"{published / finished:.1%}" if finished else "Sin publicaciones finalizadas"
    )
    metrics = [
        ("Programadas", scheduled),
        ("Exitosas", published),
        ("Fallidas", failed),
        ("Total de categorías", scheduled + finished),
        ("Tasa de éxito", success),
    ]
    metric_table = Table(
        [
            [Paragraph(escape(str(k)), body), Paragraph(escape(str(v)), body)]
            for k, v in metrics
        ],
        colWidths=[180, 300],
    )
    metric_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#eff6ff")),
                ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#cbd5e1")),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.extend(
        [metric_table, Spacer(1, 16), Paragraph("Distribución por estado", body)]
    )
    chart = Drawing(480, 90)
    maximum = max(1, scheduled, published, failed)
    for index, (label, value, color) in enumerate(
        (
            ("Programadas", scheduled, "#2563eb"),
            ("Exitosas", published, "#16a34a"),
            ("Fallidas", failed, "#dc2626"),
        )
    ):
        y = 65 - index * 28
        chart.add(String(0, y, label, fontName="PubTubeVera", fontSize=8))
        chart.add(
            Rect(
                90,
                y - 3,
                350 * value / maximum,
                14,
                fillColor=colors.HexColor(color),
                strokeColor=None,
            )
        )
        chart.add(String(450, y, str(value), fontName="PubTubeVera", fontSize=8))
    story.extend([chart, Spacer(1, 12)])
    if rows is not None:
        dates = [str(row["scheduled_at"]) for row in rows if row.get("scheduled_at")]
        temporal = Counter(value[:7] for value in dates)
        granularity = "mes"
        if len(temporal) > 24:
            temporal = Counter(value[:4] for value in dates)
            granularity = "año"
        if len(temporal) > 24:
            temporal = Counter(value[:3] + "0s" for value in dates)
            granularity = "década"
        if temporal:
            story.append(Paragraph(f"Distribución temporal por {granularity}", body))
            timeline = Drawing(480, len(temporal) * 20 + 10)
            maximum_time = max(temporal.values())
            for index, (period, value) in enumerate(sorted(temporal.items())):
                y = len(temporal) * 20 - index * 20
                timeline.add(String(0, y, period, fontName="PubTubeVera", fontSize=8))
                timeline.add(
                    Rect(
                        80,
                        y - 3,
                        340 * value / maximum_time,
                        11,
                        fillColor=colors.HexColor("#0f766e"),
                        strokeColor=None,
                    )
                )
                timeline.add(
                    String(445, y, str(value), fontName="PubTubeVera", fontSize=8)
                )
            story.append(timeline)
            story.append(Spacer(1, 12))
        story.append(Paragraph("Publicaciones", body))
        if not rows:
            story.append(
                Paragraph("No hay publicaciones en el período seleccionado.", center)
            )
        else:
            data = [
                [
                    Paragraph(item, cell)
                    for item in (
                        "ID publicación",
                        "Contenido",
                        "Estado",
                        "Programada",
                        "Publicada",
                    )
                ]
            ]
            for row in rows:
                values = [
                    row.get("publication_id", ""),
                    row.get("content_id", ""),
                    {
                        "scheduled": "Programada",
                        "published": "Exitosa",
                        "failed": "Fallida",
                    }.get(row.get("state"), "—"),
                    _display_time(row.get("scheduled_at")),
                    _display_time(row.get("published_at")),
                ]
                data.append(
                    [Paragraph(escape(str(value))[:220], cell) for value in values]
                )
            table = Table(
                data, colWidths=[92, 92, 67, 116, 116], repeatRows=1, hAlign="LEFT"
            )
            table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dbeafe")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
                    ]
                )
            )
            story.append(table)

    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont("PubTubeVera", 8)
        canvas.drawString(45, 28, "PubTube · Informe privado")
        canvas.drawRightString(A4[0] - 45, 28, f"Página {document.page}")
        canvas.restoreState()

    SimpleDocTemplate(
        output,
        pagesize=A4,
        rightMargin=45,
        leftMargin=45,
        topMargin=45,
        bottomMargin=48,
    ).build(story, onFirstPage=footer, onLaterPages=footer)
    pdf = output.getvalue()
    if len(pdf) > max_bytes:
        raise ValueError("PDF_SIZE_LIMIT")
    return pdf
