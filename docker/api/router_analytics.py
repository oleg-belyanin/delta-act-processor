import asyncio
import io
import os

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from database import get_pool, _decode_json
from utils.auth import require_role

router = APIRouter()
_require_view = Depends(require_role("admin", "manager"))


@router.get("/analytics/summary", dependencies=[_require_view])
async def analytics_summary():
    pool = await get_pool()
    if pool is None:
        return {
            "total_acts": 0,
            "by_status": {},
            "by_engineer": [],
            "by_type": [],
            "trend": [],
        }

    async with pool.acquire() as conn:
        # total
        total = await conn.fetchval("SELECT COUNT(*) FROM acts")

        # by status
        status_rows = await conn.fetch(
            "SELECT status, COUNT(*) as cnt FROM acts GROUP BY status"
        )
        by_status = {r["status"]: r["cnt"] for r in status_rows}

        # by engineer
        eng_rows = await conn.fetch("""
            SELECT
                engineer_id,
                COUNT(*) as total,
                ROUND(100.0 * COUNT(*) FILTER (WHERE status = 'REJECTED') / GREATEST(COUNT(*), 1), 1) as rejected_percent,
                ROUND(AVG(confidence_score)::numeric, 2) as avg_confidence
            FROM acts
            WHERE engineer_id IS NOT NULL
            GROUP BY engineer_id
            ORDER BY total DESC
            LIMIT 20
        """)
        by_engineer = [
            {
                "engineer_id": r["engineer_id"],
                "total": r["total"],
                "rejected_percent": float(r["rejected_percent"]) if r["rejected_percent"] else 0,
                "avg_confidence": float(r["avg_confidence"]) if r["avg_confidence"] else None,
            }
            for r in eng_rows
        ]

        # by type
        type_rows = await conn.fetch(
            "SELECT act_type, COUNT(*) as cnt, COUNT(*) FILTER (WHERE status = 'REJECTED') as rejected FROM acts WHERE act_type IS NOT NULL GROUP BY act_type"
        )
        by_type = [
            {
                "act_type": r["act_type"],
                "total": r["cnt"],
                "rejected_percent": round(100.0 * r["rejected"] / max(r["cnt"], 1), 1),
            }
            for r in type_rows
        ]

        # trend (last 30 days)
        trend_rows = await conn.fetch("""
            SELECT
                created_at::date as date,
                COUNT(*) as total,
                COUNT(*) FILTER (WHERE status = 'ACCEPTED') as accepted,
                COUNT(*) FILTER (WHERE status = 'REJECTED') as rejected,
                COUNT(*) FILTER (WHERE status = 'PENDING_REVIEW') as pending
            FROM acts
            WHERE created_at >= NOW() - INTERVAL '30 days'
            GROUP BY created_at::date
            ORDER BY date
        """)
        trend = [
            {
                "date": str(r["date"]),
                "total": r["total"],
                "accepted": r["accepted"],
                "rejected": r["rejected"],
                "pending": r["pending"],
            }
            for r in trend_rows
        ]

        # время распознавания (мс): считается только по актам, обработанным после появления замера
        timing = await conn.fetchrow(
            "SELECT COUNT(processing_ms) AS n, AVG(processing_ms) AS avg_ms, "
            "PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY processing_ms) AS p95_ms FROM acts WHERE processing_ms IS NOT NULL"
        )
        processing = {
            "measured": timing["n"],
            "avg_ms": round(float(timing["avg_ms"])) if timing["avg_ms"] is not None else None,
            "p95_ms": round(float(timing["p95_ms"])) if timing["p95_ms"] is not None else None,
        }

        return {
            "total_acts": total,
            "processing_time": processing,
            "by_status": by_status,
            "by_engineer": by_engineer,
            "by_type": by_type,
            "trend": trend,
        }


@router.get("/analytics/engineers/{engineer_id}", dependencies=[_require_view])
async def engineer_analytics(engineer_id: str):
    pool = await get_pool()
    if pool is None:
        return {"total": 0, "rejected_percent": 0, "avg_confidence": None, "common_errors": []}

    async with pool.acquire() as conn:
        total = await conn.fetchval(
            "SELECT COUNT(*) FROM acts WHERE engineer_id = $1", engineer_id
        )
        rejected = await conn.fetchval(
            "SELECT COUNT(*) FROM acts WHERE engineer_id = $1 AND status = 'REJECTED'", engineer_id
        )
        avg_conf = await conn.fetchval(
            "SELECT AVG(confidence_score) FROM acts WHERE engineer_id = $1 AND confidence_score IS NOT NULL", engineer_id
        )
        errors = await conn.fetch(
            "SELECT rejection_reasons FROM acts WHERE engineer_id = $1 AND rejection_reasons IS NOT NULL ORDER BY created_at DESC LIMIT 50",
            engineer_id,
        )
        common_errors: list[str] = []
        for e in errors:
            reasons = _decode_json(e["rejection_reasons"])
            if isinstance(reasons, list):
                common_errors.extend(str(r) for r in reasons)

        return {
            "total": total,
            "rejected_percent": round(100.0 * (rejected or 0) / max(total or 1, 1), 1),
            "avg_confidence": round(float(avg_conf), 2) if avg_conf else None,
            "common_errors": common_errors[:10],
        }


@router.get("/analytics/export", dependencies=[_require_view])
async def analytics_export(format: str = Query("xlsx")):
    pool = await get_pool()
    if pool is None:
        return {"detail": "DB unavailable"}

    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, request_id, act_type, act_number, status,
                   confidence_score, engineer_id, created_at,
                   recognized_data->>'client' as client,
                   recognized_data->>'address' as address
            FROM acts
            ORDER BY created_at DESC
            LIMIT 5000
        """)

    # генерация файлов — CPU/IO-тяжёлая, выносим в thread, чтобы не морозить event loop
    if format == "pdf":
        buf = await asyncio.to_thread(_build_pdf, rows)
        return StreamingResponse(buf, media_type="application/pdf",
                                 headers={"Content-Disposition": "attachment; filename=acts_report.pdf"})
    else:
        buf = await asyncio.to_thread(_build_xlsx, rows)
        return StreamingResponse(buf,
                                 media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                 headers={"Content-Disposition": "attachment; filename=acts_report.xlsx"})


def _build_xlsx(rows):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Акты"
    ws.append(["ID", "Request ID", "Тип", "Номер", "Статус", "Уверенность", "Инженер", "Клиент", "Адрес", "Дата"])

    for r in rows:
        ws.append([
            r["id"], r["request_id"], r["act_type"], r["act_number"],
            r["status"], r["confidence_score"], r["engineer_id"],
            r.get("client"), r.get("address"),
            r["created_at"].isoformat() if r.get("created_at") else "",
        ])

    # summary sheet
    ws2 = wb.create_sheet("Сводка")
    status_counts = {}
    for r in rows:
        s = r["status"]
        status_counts[s] = status_counts.get(s, 0) + 1
    ws2.append(["Статус", "Количество"])
    for k, v in status_counts.items():
        ws2.append([k, v])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _build_pdf(rows):
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    # Helvetica не содержит кириллицу — регистрируем DejaVuSans, если он есть в образе
    font_name = "Helvetica"
    for candidate in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        "/usr/local/share/fonts/DejaVuSans.ttf",
    ):
        if os.path.exists(candidate):
            try:
                pdfmetrics.registerFont(TTFont("DejaVuSans", candidate))
                font_name = "DejaVuSans"
            except Exception:
                pass
            break

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), topMargin=20, bottomMargin=20)

    data = [["ID", "Request", "Тип", "Номер", "Статус", "Инженер", "Дата"]]
    for r in rows:
        data.append([
            str(r["id"]), r["request_id"] or "", r["act_type"] or "",
            r["act_number"] or "", r["status"] or "", r["engineer_id"] or "",
            r["created_at"].strftime("%d.%m.%Y") if r.get("created_at") else "",
        ])

    t = Table(data, repeatRows=1)
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), font_name),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#334155")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.HexColor("#0f172a"), colors.HexColor("#111827")]),
        ("TEXTCOLOR", (0, 1), (-1, -1), colors.HexColor("#e2e8f0")),
    ]))

    doc.build([t])
    buf.seek(0)
    return buf
