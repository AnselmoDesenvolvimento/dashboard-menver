import json
import logging
import os
import random
import statistics
import subprocess
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.responses import JSONResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import create_engine, text

from financial_data_repositories import (
    build_financial_data_repository,
)
from integrations.omie.dashboard_views import ensure_dashboard_compatibility_views
from integrations.omie.audit import build_omie_audit_snapshot
from integrations.omie.webhooks import enqueue_webhook_event
from integrations.omie.shadow_compare import compare_shadow_period

import plotly.graph_objects as go
import plotly.io as pio

DATABASE_URL = os.environ.get("DATABASE_URL")
engine = create_engine(DATABASE_URL, pool_pre_ping=True)
APP_DATA_SOURCE = os.environ.get("APP_DATA_SOURCE", "google_sheet")
OMIE_SHADOW_MODE = os.environ.get("OMIE_SHADOW_MODE", "false").strip().lower() == "true"
OMIE_WEBHOOK_ENABLED = os.environ.get("OMIE_WEBHOOK_ENABLED", "false").strip().lower() == "true"
financial_data_repository = build_financial_data_repository(APP_DATA_SOURCE)
logger = logging.getLogger(__name__)

if APP_DATA_SOURCE.strip().lower() == "omie_database":
    ensure_dashboard_compatibility_views(engine)

app = FastAPI()

from fastapi.staticfiles import StaticFiles
app.mount('/static', StaticFiles(directory='.'), name='static')

templates = Jinja2Templates(directory="templates")


@app.get("/health")
def health():
    return {
        "ok": True,
        "app_name": os.environ.get("APP_NAME", "dashboard-menver"),
        "app_env": os.environ.get("APP_ENV", "development"),
        "app_data_source": APP_DATA_SOURCE,
    }


@app.get("/internal/omie-shadow/compare")
def omie_shadow_compare(start_date: str, end_date: str, business: str = "brd"):
    if not OMIE_SHADOW_MODE:
        raise HTTPException(status_code=404, detail="OMIE shadow mode is disabled.")
    report = compare_shadow_period(DATABASE_URL, start_date, end_date, business_slug=business)
    logger.info(
        "omie_shadow_compare start_date=%s end_date=%s google_sheet_total=%s omie_total=%s difference_total=%s",
        start_date,
        end_date,
        report["google_sheet_total"],
        report["omie_total"],
        report["difference_total"],
    )
    return report


@app.get("/admin/omie-audit", response_class=HTMLResponse)
def admin_omie_audit(
    request: Request,
    token: Optional[str] = None,
    business: str = "brd",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
):
    if not _is_authorized(token):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    start = _parse_date(start_date)
    end = _parse_date(end_date)
    audit = build_omie_audit_snapshot(
        DATABASE_URL,
        business_slug=business,
        start_date=start,
        end_date=end,
    )
    return templates.TemplateResponse(
        request=request,
        name="omie_audit.html",
        context={"audit": audit, "business_slug": business},
    )


@app.post("/omie/webhooks")
async def omie_webhook(request: Request, business: str = "brd"):
    if not OMIE_WEBHOOK_ENABLED:
        raise HTTPException(status_code=404, detail="Omie webhook is disabled.")
    payload = await request.json()
    event_id = enqueue_webhook_event(DATABASE_URL, payload, business_slug=business)
    return {"ok": True, "event_id": event_id}

# Admin update runner
ADMIN_UPDATE_TOKEN = os.environ.get("ADMIN_UPDATE_TOKEN", "")
ALLOW_UNAUTH_UPDATE = os.environ.get("ALLOW_UNAUTH_UPDATE", "false").lower() in ("1", "true", "yes", "on")
UPDATE_WORKDIR = os.environ.get("UPDATE_WORKDIR", "/app")
UPDATE_COMMAND = os.environ.get("UPDATE_COMMAND", "./scripts/update_from_drive.sh")
UPDATE_TIMEOUT_SEC = int(os.environ.get("UPDATE_TIMEOUT_SEC", "1800"))
UPDATE_LOCK_PATH = Path(os.environ.get("UPDATE_LOCK_PATH", "/tmp/brd_update.lock"))
UPDATE_LOG_DIR = Path(os.environ.get("UPDATE_LOG_DIR", "/tmp"))
UPDATE_LOG_DIR.mkdir(parents=True, exist_ok=True)
SP_TZ = ZoneInfo("America/Sao_Paulo")


def _now_sp() -> datetime:
    return datetime.now(SP_TZ)

_update_state = {
    "running": False,
    "started_at": None,
    "finished_at": None,
    "returncode": None,
    "message": "idle",
    "log_path": None,
}


def _is_authorized(token: Optional[str]) -> bool:
    if ALLOW_UNAUTH_UPDATE:
        return True
    return bool(ADMIN_UPDATE_TOKEN) and token == ADMIN_UPDATE_TOKEN


def _run_update_async(log_path: Path):
    try:
        with open(log_path, "a", encoding="utf-8") as logf:
            logf.write(f"\n=== UPDATE START {_now_sp().isoformat()} ===\n")
            proc = subprocess.run(
                ["/bin/bash", "-lc", UPDATE_COMMAND],
                cwd=UPDATE_WORKDIR,
                stdout=logf,
                stderr=subprocess.STDOUT,
                timeout=UPDATE_TIMEOUT_SEC,
                env=os.environ.copy(),
            )
            _update_state["returncode"] = proc.returncode
            _update_state["message"] = "success" if proc.returncode == 0 else "error"
    except subprocess.TimeoutExpired:
        _update_state["returncode"] = 124
        _update_state["message"] = "timeout"
        with open(log_path, "a", encoding="utf-8") as logf:
            logf.write("\n[ERROR] Update timeout\n")
    except Exception as e:
        _update_state["returncode"] = 1
        _update_state["message"] = f"exception: {e}"
    finally:
        _update_state["running"] = False
        _update_state["finished_at"] = _now_sp().isoformat()
        try:
            UPDATE_LOCK_PATH.unlink(missing_ok=True)
        except Exception:
            pass


@app.post("/admin/update-data/start")
def admin_update_start(token: Optional[str] = None):
    if not _is_authorized(token):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)

    if _update_state["running"] or UPDATE_LOCK_PATH.exists():
        return JSONResponse({"ok": False, "error": "update already running"}, status_code=409)

    UPDATE_LOCK_PATH.write_text(str(_now_sp().isoformat()), encoding="utf-8")
    log_path = UPDATE_LOG_DIR / f"update_{_now_sp().strftime('%Y%m%d_%H%M%S')}.log"

    _update_state["running"] = True
    _update_state["started_at"] = _now_sp().isoformat()
    _update_state["finished_at"] = None
    _update_state["returncode"] = None
    _update_state["message"] = "running"
    _update_state["log_path"] = str(log_path)

    th = threading.Thread(target=_run_update_async, args=(log_path,), daemon=True)
    th.start()

    return JSONResponse({"ok": True, "message": "update started", "log_path": str(log_path)})


@app.get("/admin/update-data/status")
def admin_update_status(token: Optional[str] = None, lines: int = 80):
    if not _is_authorized(token):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)

    state = dict(_update_state)
    log_tail = []
    lp = state.get("log_path")
    if lp and os.path.exists(lp):
        with open(lp, "r", encoding="utf-8", errors="ignore") as f:
            all_lines = f.readlines()
            log_tail = all_lines[-max(1, min(lines, 300)):]

    return JSONResponse({"ok": True, "state": state, "log_tail": ''.join(log_tail)})


# Layout sizing: reduzir ~7% a altura de todos os gráficos (exceto cards)
HEIGHT_SCALE = 0.93

def _h(px: int) -> int:
    return max(120, int(round(px * HEIGHT_SCALE)))


def _month_label_pt(ym: str) -> str:
    # ym: 'YYYY-MM' or 'YYYY-MM-DD'
    if len(ym) >= 7:
        y = int(ym[0:4])
        m = int(ym[5:7])
    else:
        return ym
    nomes = [
        'jan', 'fev', 'mar', 'abr', 'mai', 'jun',
        'jul', 'ago', 'set', 'out', 'nov', 'dez'
    ]
    mm = nomes[m-1] if 1 <= m <= 12 else str(m)
    return f"{mm} {y}"


def _apply_month_ticks(fig, months: list[str]):
    # Mantém o valor do eixo (YYYY-MM) para cliques (Pareto), mas exibe em PT-BR.
    fig.update_xaxes(
        tickmode='array',
        tickvals=months,
        ticktext=[_month_label_pt(m) for m in months],
        automargin=True,
    )
    return fig


def _parse_date(s: Optional[str]) -> Optional[date]:
    if not s:
        return None
    return datetime.strptime(s, "%Y-%m-%d").date()


def _parse_optional_int(s: Optional[str]) -> Optional[int]:
    if s is None:
        return None
    t = str(s).strip()
    if not t:
        return None
    try:
        return int(t)
    except Exception:
        return None


def _parse_optional_float(s: Optional[str]) -> Optional[float]:
    if s is None:
        return None
    t = str(s).strip().replace('.', '').replace(',', '.') if ',' in str(s) else str(s).strip()
    if not t:
        return None
    try:
        return float(t)
    except Exception:
        return None


def _filters_sql(start: Optional[date], end: Optional[date], plano: Optional[str]):
    where = []
    params = {}
    if start:
        where.append("pgto_date >= :start")
        params["start"] = start
    if end:
        where.append("pgto_date <= :end")
        params["end"] = end
    if plano and plano != "__ALL__":
        where.append("plano_contas = :plano")
        params["plano"] = plano
    sql_where = ("WHERE " + " AND ".join(where)) if where else ""
    return sql_where, params


def _format_br(v: float) -> str:
    s = f"{v:,.2f}"
    # US -> BR
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def _format_dt_br(dt_value) -> str:
    if dt_value is None:
        return "-"
    if isinstance(dt_value, str):
        try:
            dt_value = datetime.fromisoformat(dt_value.replace('Z', '+00:00'))
        except Exception:
            return dt_value
    if isinstance(dt_value, datetime):
        if dt_value.tzinfo is None:
            dt_value = dt_value.replace(tzinfo=SP_TZ)
        dt_sp = dt_value.astimezone(SP_TZ)
        return dt_sp.strftime('%d/%m/%Y %H:%M')
    return str(dt_value)


def _tables(business: str):
    tables = financial_data_repository.get_transactions(business)
    return tables.pagamentos, tables.provisionamentos, tables.compras


def _get_planos(pagamentos_table: str):
    with engine.connect() as conn:
        rows = conn.execute(text(f"SELECT DISTINCT plano_contas FROM {pagamentos_table} WHERE plano_contas IS NOT NULL ORDER BY plano_contas"))
        return [r[0] for r in rows]


def _total(pagamentos_table: str, tag: str, start: Optional[date], end: Optional[date], plano: Optional[str], *, positive: bool=False) -> float:
    sql_where, params = _filters_sql(start, end, plano)
    q = f"""
        SELECT COALESCE(SUM(valor),0) as total
        FROM {pagamentos_table}
        {sql_where}
          {"AND" if sql_where else "WHERE"} tag = :tag
    """
    params = dict(params)
    params['tag'] = tag
    with engine.connect() as conn:
        total = conn.execute(text(q), params).scalar() or 0
    total = float(total)
    return abs(total) if positive else total


def _monthly_series(pagamentos_table: str, tag: str, start: Optional[date], end: Optional[date], plano: Optional[str]):
    sql_where, params = _filters_sql(start, end, plano)
    q = f"""
        SELECT date_trunc('month', pgto_date)::date as mes,
               SUM(valor) as total
        FROM {pagamentos_table}
        {sql_where}
          {"AND" if sql_where else "WHERE"} tag = :tag
        GROUP BY 1
        ORDER BY 1
    """
    params = dict(params)
    params["tag"] = tag
    with engine.connect() as conn:
        rows = conn.execute(text(q), params).fetchall()
    meses = [r[0].strftime("%Y-%m") for r in rows if r[0] is not None]
    totais = [float(r[1] or 0) for r in rows if r[0] is not None]
    return meses, totais


def _filters_sql_venc(start: Optional[date], end: Optional[date], plano: Optional[str]):
    where = ["venc_date IS NOT NULL", "status = :status"]
    params = {"status": "Provisionado"}
    if start:
        where.append("venc_date >= :start")
        params["start"] = start
    if end:
        where.append("venc_date <= :end")
        params["end"] = end
    if plano and plano != "__ALL__":
        where.append("plano_contas = :plano")
        params["plano"] = plano
    sql_where = "WHERE " + " AND ".join(where)
    return sql_where, params


def _monthly_series_provisionado(prov_table: str, tag: str, start: Optional[date], end: Optional[date], plano: Optional[str]):
    sql_where, params = _filters_sql_venc(start, end, plano)
    q = f"""
        SELECT date_trunc('month', venc_date)::date as mes,
               SUM(valor) as total
        FROM {prov_table}
        {sql_where}
          AND tag = :tag
        GROUP BY 1
        ORDER BY 1
    """
    params = dict(params)
    params["tag"] = tag
    with engine.connect() as conn:
        rows = conn.execute(text(q), params).fetchall()
    meses = [r[0].strftime("%Y-%m") for r in rows if r[0] is not None]
    totais = [float(r[1] or 0) for r in rows if r[0] is not None]
    return meses, totais


def _filters_sql_comp(start: Optional[date], end: Optional[date], plano: Optional[str]):
    where = ["comp_date IS NOT NULL"]
    params = {}
    if start:
        where.append("comp_date >= :start")
        params["start"] = start
    if end:
        where.append("comp_date <= :end")
        params["end"] = end
    if plano and plano != "__ALL__":
        where.append("plano_contas = :plano")
        params["plano"] = plano
    sql_where = "WHERE " + " AND ".join(where)
    return sql_where, params


def _monthly_series_compra(comp_table: str, tag: str, start: Optional[date], end: Optional[date], plano: Optional[str]):
    sql_where, params = _filters_sql_comp(start, end, plano)
    q = f"""
        SELECT date_trunc('month', comp_date)::date as mes,
               SUM(valor) as total
        FROM {comp_table}
        {sql_where}
          AND tag = :tag
        GROUP BY 1
        ORDER BY 1
    """
    params = dict(params)
    params["tag"] = tag
    with engine.connect() as conn:
        rows = conn.execute(text(q), params).fetchall()
    meses = [r[0].strftime("%Y-%m") for r in rows if r[0] is not None]
    totais = [float(r[1] or 0) for r in rows if r[0] is not None]
    return meses, totais


def _monthly_series_abs_by_date(table: str, date_col: str, tag: str, start: Optional[date], end: Optional[date], plano: Optional[str], *, status_provisionado: bool = False):
    where = [f"{date_col} IS NOT NULL", "tag = :tag"]
    params = {"tag": tag}
    if start:
        where.append(f"{date_col} >= :start")
        params["start"] = start
    if end:
        where.append(f"{date_col} <= :end")
        params["end"] = end
    if plano and plano != "__ALL__":
        where.append("plano_contas = :plano")
        params["plano"] = plano
    if status_provisionado:
        where.append("status = :status")
        params["status"] = "Provisionado"

    q = f"""
        SELECT date_trunc('month', {date_col})::date as mes,
               SUM(ABS(valor)) as total
        FROM {table}
        WHERE {' AND '.join(where)}
        GROUP BY 1
        ORDER BY 1
    """
    with engine.connect() as conn:
        rows = conn.execute(text(q), params).fetchall()
    meses = [r[0].strftime("%Y-%m") for r in rows if r[0] is not None]
    totais = [float(r[1] or 0) for r in rows if r[0] is not None]
    return meses, totais


def _total_abs_by_date(
    table: str,
    date_col: str,
    tag: str,
    start: Optional[date],
    end: Optional[date],
    plano: Optional[str],
    *,
    status_provisionado: bool = False,
) -> float:
    where = [f"{date_col} IS NOT NULL", "tag = :tag"]
    params = {"tag": tag}
    if start:
        where.append(f"{date_col} >= :start")
        params["start"] = start
    if end:
        where.append(f"{date_col} <= :end")
        params["end"] = end
    if plano and plano != "__ALL__":
        where.append("plano_contas = :plano")
        params["plano"] = plano
    if status_provisionado:
        where.append("status = :status")
        params["status"] = "Provisionado"

    q = f"""
        SELECT COALESCE(SUM(ABS(COALESCE(valor,0))), 0) as total
        FROM {table}
        WHERE {' AND '.join(where)}
    """
    with engine.connect() as conn:
        total = conn.execute(text(q), params).scalar() or 0
    return float(total or 0.0)


def _bar_monthly_provisionado(prov_table: str, tag: str, title: str, start: Optional[date], end: Optional[date], plano: Optional[str]):
    x, y = _monthly_series_provisionado(prov_table, tag, start, end, plano)
    y = [abs(v) for v in y]

    fig = go.Figure(data=[go.Bar(
        x=x,
        y=y,
        text=y,
        textposition='outside',
        cliponaxis=False,
        marker=dict(color='#0f172a', line=dict(color='rgba(15,23,42,.35)', width=1)),
    )])
    fig.update_traces(
        texttemplate='%{text:,.2f}',
        textfont=dict(size=11, color='#111'),
    )

    # headroom p/ evitar corte de rótulo no topo
    ymax = max(y) if y else 0
    fig.update_layout(
        title=title,
        template="plotly_white",
        separators='.,',
        uniformtext_minsize=9,
        uniformtext_mode='hide',
        margin=dict(l=30, r=20, t=70, b=50),
        height=_h(300),
        yaxis=dict(range=[0, ymax * 1.15 if ymax else 1]),
    )
    fig.update_yaxes(tickformat=",.2f", automargin=True)
    fig.update_xaxes(automargin=True)
    return fig


@app.get('/pareto')
def pareto(tag: str, month: str, business: str = 'brd', plano: str = '__ALL__', graphs_start: Optional[str] = None, graphs_end: Optional[str] = None):
    """Retorna Pareto por Plano de Contas para um TAG e um mês, usando pgto_date.

    month pode vir como:
    - 'YYYY-MM' (ex.: 2026-01)
    - 'YYYY-MM-DD' (ex.: 2026-01-01) — alguns cliques do Plotly retornam assim
    """
    from datetime import timedelta

    # month -> range [m_start, m_end)
    if len(month) == 7:
        dt = datetime.strptime(month + '-01', '%Y-%m-%d').date()
    else:
        dt = datetime.strptime(month, '%Y-%m-%d').date()

    m_start = dt.replace(day=1)
    if dt.month == 12:
        m_end = date(dt.year + 1, 1, 1)
    else:
        m_end = date(dt.year, dt.month + 1, 1)

    # aplica filtros gerais de gráficos (janela) + interseção com mês
    g_start = _parse_date(graphs_start)
    g_end = _parse_date(graphs_end)

    start = m_start
    if g_start is not None and g_start > start:
        start = g_start

    end_excl = m_end
    if g_end is not None:
        g_end_excl = g_end + timedelta(days=1)  # g_end inclusivo
        if g_end_excl < end_excl:
            end_excl = g_end_excl

    where = ["pgto_date IS NOT NULL", "pgto_date >= :start", "pgto_date < :end_excl", "tag = :tag"]
    params = {"start": start, "end_excl": end_excl, "tag": tag}
    if plano and plano != '__ALL__':
        where.append("plano_contas = :plano")
        params['plano'] = plano

    pagamentos_table, _, _ = _tables(business)

    q = f"""
      SELECT COALESCE(NULLIF(plano_contas,''),'(Sem plano)') as plano_contas,
             SUM(ABS(valor)) as total
      FROM {pagamentos_table}
      WHERE {' AND '.join(where)}
      GROUP BY 1
      ORDER BY total DESC
    """

    with engine.connect() as conn:
        rows = conn.execute(text(q), params).fetchall()

    items = [(r[0], float(r[1] or 0.0)) for r in rows]

    # pareto with top N + Outros
    TOP_N = 12
    top = items[:TOP_N]
    rest = items[TOP_N:]
    if rest:
        top.append(('Outros', sum(v for _, v in rest)))

    total = sum(v for _, v in top) or 0.0
    cum = 0.0
    out = []
    for name, v in top:
        cum += v
        out.append({
            'plano_contas': name,
            'total': v,
            'cum_pct': (cum / total) * 100 if total else 0.0,
        })

    return JSONResponse({'tag': tag, 'month': month, 'total': total, 'items': out})


@app.get('/pareto_items')
def pareto_items(
    tag: str,
    month: str,
    plano_contas: str,
    business: str = 'brd',
    plano: str = '__ALL__',
    graphs_start: Optional[str] = None,
    graphs_end: Optional[str] = None,
):
    """Drilldown do Pareto por item dentro de um Plano de Contas no mês selecionado.

    Referência principal: colunas plano_contas e valor.
    """
    from datetime import timedelta

    if len(month) == 7:
        dt = datetime.strptime(month + '-01', '%Y-%m-%d').date()
    else:
        dt = datetime.strptime(month, '%Y-%m-%d').date()

    m_start = dt.replace(day=1)
    if dt.month == 12:
        m_end = date(dt.year + 1, 1, 1)
    else:
        m_end = date(dt.year, dt.month + 1, 1)

    g_start = _parse_date(graphs_start)
    g_end = _parse_date(graphs_end)

    start = m_start
    if g_start is not None and g_start > start:
        start = g_start

    end_excl = m_end
    if g_end is not None:
        g_end_excl = g_end + timedelta(days=1)
        if g_end_excl < end_excl:
            end_excl = g_end_excl

    where = [
        "pgto_date IS NOT NULL",
        "pgto_date >= :start",
        "pgto_date < :end_excl",
        "tag = :tag",
        "COALESCE(NULLIF(plano_contas,''),'(Sem plano)') = :plano_contas",
    ]
    params = {
        "start": start,
        "end_excl": end_excl,
        "tag": tag,
        "plano_contas": plano_contas,
    }

    if plano and plano != '__ALL__':
        where.append("plano_contas = :plano")
        params['plano'] = plano

    pagamentos_table, _, _ = _tables(business)

    q = f"""
      SELECT
        COALESCE(NULLIF(destino,''), NULLIF(observacoes,''), '(Sem item)') as item,
        SUM(ABS(valor)) as total
      FROM {pagamentos_table}
      WHERE {' AND '.join(where)}
      GROUP BY 1
      ORDER BY total DESC
    """

    with engine.connect() as conn:
        rows = conn.execute(text(q), params).fetchall()

    items = [{'item': r[0], 'total': float(r[1] or 0.0)} for r in rows]
    total = float(sum(x['total'] for x in items))

    return JSONResponse({
        'tag': tag,
        'month': month,
        'plano_contas': plano_contas,
        'total': total,
        'items': items,
    })


def _bar_monthly(pagamentos_table: str, tag: str, title: str, start: Optional[date], end: Optional[date], plano: Optional[str], *, positive: bool = False):
    x, y = _monthly_series(pagamentos_table, tag, start, end, plano)
    if positive:
        y = [abs(v) for v in y]

    # rótulos: fora quando possível, sem corte
    fig = go.Figure(data=[go.Bar(
        x=x,
        y=y,
        text=y,
        textposition='auto',
        cliponaxis=False,
        marker=dict(color='#0f172a', line=dict(color='rgba(15,23,42,.35)', width=1)),
    )])
    fig.update_traces(
        texttemplate='%{text:,.2f}',
        textfont=dict(size=11, color='#111'),
        insidetextfont=dict(color='white'),
        outsidetextfont=dict(color='#111'),
        insidetextanchor='middle'
    )

    fig.update_layout(
        title=title,
        template="plotly_white",
        separators='.,',
        uniformtext_minsize=9,
        uniformtext_mode='hide',
        margin=dict(l=30, r=20, t=70, b=50),
        height=_h(300),
    )
    fig.update_yaxes(tickformat=",.2f", automargin=True)
    fig.update_xaxes(automargin=True)
    return fig


def _line_monthly(pagamentos_table: str, tag: str, title: str, start: Optional[date], end: Optional[date], plano: Optional[str]):
    x, y = _monthly_series(pagamentos_table, tag, start, end, plano)
    fig = go.Figure(data=[go.Scatter(x=x, y=y, mode="lines+markers+text", text=y, textposition="top center")])
    fig.update_traces(texttemplate='%{text:,.2f}', textfont=dict(size=12, color='#111'))
    fig.update_layout(
        title=title,
        template="plotly_white",
        separators='.,',
        uniformtext_minsize=10,
        uniformtext_mode='hide',
        margin=dict(l=30, r=20, t=60, b=40),
        height=_h(340),
    )
    fig.update_yaxes(tickformat=",.2f", automargin=True)
    fig.update_xaxes(automargin=True)
    return fig


def _safe_std(values: list[float], fallback_ratio: float = 0.08) -> float:
    clean = [float(v) for v in values if v is not None]
    if len(clean) >= 2:
        st = statistics.pstdev(clean)
        if st > 0:
            return st
    avg = abs(statistics.fmean(clean)) if clean else 0.0
    return max(1.0, avg * fallback_ratio)


def _safe_corr(a: list[float], b: list[float], default: float = 0.35) -> float:
    n = min(len(a), len(b))
    if n < 3:
        return default
    xa = [float(v) for v in a[-n:]]
    xb = [float(v) for v in b[-n:]]
    ma = statistics.fmean(xa)
    mb = statistics.fmean(xb)
    va = sum((v - ma) ** 2 for v in xa)
    vb = sum((v - mb) ** 2 for v in xb)
    if va <= 0 or vb <= 0:
        return default
    cov = sum((xa[i] - ma) * (xb[i] - mb) for i in range(n))
    corr = cov / ((va ** 0.5) * (vb ** 0.5))
    return max(-0.9, min(0.9, float(corr)))


def _month_num(ym: str) -> int:
    return int(ym[5:7]) if len(ym) >= 7 else 1


def _seasonality_index(months: list[str], series: list[float]) -> dict[int, float]:
    buckets = {i: [] for i in range(1, 13)}
    for k, v in zip(months, series):
        if v is None:
            continue
        m = _month_num(k)
        buckets[m].append(float(v))

    global_avg = statistics.fmean([float(v or 0.0) for v in series]) if series else 0.0
    if global_avg <= 0:
        return {i: 1.0 for i in range(1, 13)}

    out = {}
    for m in range(1, 13):
        if buckets[m]:
            out[m] = max(0.5, min(1.8, statistics.fmean(buckets[m]) / global_avg))
        else:
            out[m] = 1.0
    return out


def _ensure_forecast_tables():
    ddl = [
        """
        CREATE TABLE IF NOT EXISTS forecast_runs (
          id BIGSERIAL PRIMARY KEY,
          created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          business TEXT NOT NULL,
          plano TEXT,
          horizon_months INTEGER NOT NULL,
          iterations INTEGER NOT NULL,
          target_revenue DOUBLE PRECISION NOT NULL,
          margin_floor DOUBLE PRECISION NOT NULL,
          payload_json JSONB NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS forecast_sensitivity (
          id BIGSERIAL PRIMARY KEY,
          run_id BIGINT NOT NULL REFERENCES forecast_runs(id) ON DELETE CASCADE,
          metric TEXT NOT NULL,
          variable TEXT NOT NULL,
          impact DOUBLE PRECISION NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS forecast_backtest_reviews (
          id BIGSERIAL PRIMARY KEY,
          created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          business TEXT NOT NULL,
          plano TEXT,
          coverage DOUBLE PRECISION NOT NULL,
          label TEXT NOT NULL,
          samples INTEGER NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS budget_targets (
          id BIGSERIAL PRIMARY KEY,
          business TEXT NOT NULL,
          plano TEXT,
          forecast_revenue DOUBLE PRECISION,
          meta_variaveis_pct DOUBLE PRECISION NOT NULL DEFAULT 48.0,
          meta_fixos_pct DOUBLE PRECISION NOT NULL DEFAULT 33.0,
          meta_invest_pct DOUBLE PRECISION NOT NULL DEFAULT 12.0,
          created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
    ]
    with engine.begin() as conn:
        for q in ddl:
            conn.execute(text(q))


def _default_forecast_revenue_from_history(pagamentos_table: str, plano: Optional[str]) -> Optional[float]:
    x_r, r = _monthly_series(pagamentos_table, 'Receitas', None, None, plano)
    x_no, no = _monthly_series(pagamentos_table, 'Receita_Nao_Operacional', None, None, plano)
    r_map = {k: float(v or 0.0) for k, v in zip(x_r, r)}
    no_map = {k: float(v or 0.0) for k, v in zip(x_no, no)}
    months = sorted(set(list(r_map.keys()) + list(no_map.keys())))
    if not months:
        return None
    totals = [(r_map.get(m, 0.0) + no_map.get(m, 0.0)) for m in months[-2:]]
    totals = [float(v or 0.0) for v in totals if v is not None]
    if not totals:
        return None
    return statistics.fmean(totals)


def _get_budget_target(business: str, plano: Optional[str], pagamentos_table: str) -> dict:
    _ensure_forecast_tables()
    with engine.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT forecast_revenue, meta_variaveis_pct, meta_fixos_pct, meta_invest_pct
                FROM budget_targets
                WHERE business = :business AND COALESCE(plano,'__ALL__') = COALESCE(:plano,'__ALL__')
                ORDER BY id DESC
                LIMIT 1
                """
            ),
            {"business": business, "plano": plano},
        ).mappings().first()
    if row:
        return {
            "forecast_revenue": row.get('forecast_revenue'),
            "meta_variaveis_pct": float(row.get('meta_variaveis_pct') or 48.0),
            "meta_fixos_pct": float(row.get('meta_fixos_pct') or 33.0),
            "meta_invest_pct": float(row.get('meta_invest_pct') or 12.0),
        }
    return {
        "forecast_revenue": _default_forecast_revenue_from_history(pagamentos_table, plano),
        "meta_variaveis_pct": 48.0,
        "meta_fixos_pct": 33.0,
        "meta_invest_pct": 12.0,
    }


def _save_budget_target(
    business: str,
    plano: Optional[str],
    forecast_revenue: Optional[float],
    meta_variaveis_pct: float,
    meta_fixos_pct: float,
    meta_invest_pct: float,
):
    _ensure_forecast_tables()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO budget_targets (business, plano, forecast_revenue, meta_variaveis_pct, meta_fixos_pct, meta_invest_pct, updated_at)
                VALUES (:business, :plano, :forecast_revenue, :meta_variaveis_pct, :meta_fixos_pct, :meta_invest_pct, now())
                """
            ),
            {
                "business": business,
                "plano": plano,
                "forecast_revenue": forecast_revenue,
                "meta_variaveis_pct": meta_variaveis_pct,
                "meta_fixos_pct": meta_fixos_pct,
                "meta_invest_pct": meta_invest_pct,
            },
        )


def _macro_account_distribution(table: str, tag: str, date_col: str, plano: Optional[str], start: Optional[date], end: Optional[date]):
    where = [f"{date_col} IS NOT NULL", "tag = :tag"]
    params = {"tag": tag}
    if start:
        where.append(f"{date_col} >= :start")
        params["start"] = start
    if end:
        where.append(f"{date_col} <= :end")
        params["end"] = end
    if plano and plano != '__ALL__':
        where.append("plano_contas = :plano")
        params["plano"] = plano

    sql = f"""
        SELECT COALESCE(NULLIF(plano_contas,''),'(Sem plano)') AS conta,
               SUM(ABS(COALESCE(valor,0))) AS total
        FROM {table}
        WHERE {' AND '.join(where)}
        GROUP BY 1
        HAVING SUM(ABS(COALESCE(valor,0))) > 0
        ORDER BY total DESC, conta ASC
    """
    with engine.connect() as conn:
        rows = conn.execute(text(sql), params).mappings().all()
    total = sum(float(r['total'] or 0.0) for r in rows)
    out = []
    for r in rows:
        val = float(r['total'] or 0.0)
        share = (val / total) if total else 0.0
        out.append({"conta": r['conta'], "realizado": val, "share": share})
    return out, total


def _account_totals_by_account(
    table: str,
    tag: str,
    date_col: str,
    plano: Optional[str],
    start: Optional[date],
    end: Optional[date],
    *,
    status: Optional[str] = None,
):
    where = [f"{date_col} IS NOT NULL", "tag = :tag"]
    params = {"tag": tag}
    if start:
        where.append(f"{date_col} >= :start")
        params["start"] = start
    if end:
        where.append(f"{date_col} <= :end")
        params["end"] = end
    if plano and plano != '__ALL__':
        where.append("plano_contas = :plano")
        params["plano"] = plano
    if status is not None:
        where.append("status = :status")
        params["status"] = status

    sql = f"""
        SELECT COALESCE(NULLIF(plano_contas,''),'(Sem plano)') AS conta,
               SUM(ABS(COALESCE(valor,0))) AS total
        FROM {table}
        WHERE {' AND '.join(where)}
        GROUP BY 1
        HAVING SUM(ABS(COALESCE(valor,0))) > 0
        ORDER BY total DESC, conta ASC
    """
    with engine.connect() as conn:
        rows = conn.execute(text(sql), params).mappings().all()
    return {str(r["conta"]): float(r["total"] or 0.0) for r in rows}


def _build_budget_account_rows(
    pagamentos_table: str,
    prov_table: str,
    tag: str,
    plano: Optional[str],
    start: Optional[date],
    end: Optional[date],
    meta_total: float,
):
    realizado_rows, _ = _macro_account_distribution(
        pagamentos_table,
        tag,
        'pgto_date',
        plano,
        start,
        end,
    )
    provisionado_map = _account_totals_by_account(
        prov_table,
        tag,
        'venc_date',
        plano,
        start,
        end,
        status='Provisionado',
    )

    realizado_map = {str(item["conta"]): float(item["realizado"] or 0.0) for item in realizado_rows}
    contas = sorted(set(realizado_map.keys()) | set(provisionado_map.keys()))
    total_base = sum((realizado_map.get(conta, 0.0) + provisionado_map.get(conta, 0.0)) for conta in contas)

    rows = []
    for conta in contas:
        realizado_pago = float(realizado_map.get(conta, 0.0) or 0.0)
        provisionado = float(provisionado_map.get(conta, 0.0) or 0.0)
        pago_mais_prov = realizado_pago + provisionado
        share = (pago_mais_prov / total_base) if total_base else 0.0
        rows.append(
            {
                "conta": conta,
                "realizado": realizado_pago,
                "share": share,
                "meta_valor": float(meta_total or 0.0) * share,
                "realizado_pago": realizado_pago,
                "provisionado": provisionado,
                "pago_mais_prov": pago_mais_prov,
            }
        )

    rows.sort(key=lambda row: (-float(row["pago_mais_prov"] or 0.0), row["conta"]))
    return rows


def _persist_forecast_run(
    business: str,
    plano: Optional[str],
    horizon: int,
    iterations: int,
    target_revenue: float,
    margin_floor: float,
    payload: dict,
    sensitivity: list[tuple[str, str, float]],
) -> Optional[int]:
    try:
        _ensure_forecast_tables()
        with engine.begin() as conn:
            run_id = conn.execute(
                text(
                    """
                    INSERT INTO forecast_runs
                      (business, plano, horizon_months, iterations, target_revenue, margin_floor, payload_json)
                    VALUES
                      (:business, :plano, :horizon, :iterations, :target_revenue, :margin_floor, CAST(:payload AS JSONB))
                    RETURNING id
                    """
                ),
                {
                    "business": business,
                    "plano": plano,
                    "horizon": horizon,
                    "iterations": iterations,
                    "target_revenue": target_revenue,
                    "margin_floor": margin_floor,
                    "payload": json.dumps(payload),
                },
            ).scalar()
            for metric, variable, impact in sensitivity:
                conn.execute(
                    text("INSERT INTO forecast_sensitivity (run_id, metric, variable, impact) VALUES (:run_id, :metric, :variable, :impact)"),
                    {
                        "run_id": int(run_id),
                        "metric": metric,
                        "variable": variable,
                        "impact": float(impact),
                    },
                )
        return int(run_id)
    except Exception:
        return None


def _monte_carlo_forecast(
    pagamentos_table: str,
    plano: Optional[str],
    horizon_months: int = 3,
    iterations: int = 10000,
    paths_lines: int = 10,
):
    x_r, r = _monthly_series(pagamentos_table, 'Receitas', None, None, plano)
    x_no, no = _monthly_series(pagamentos_table, 'Receita_Nao_Operacional', None, None, plano)
    x_f, f = _monthly_series(pagamentos_table, 'Gastos_Fixos', None, None, plano)
    x_v, v = _monthly_series(pagamentos_table, 'Gastos_Variaveis', None, None, plano)
    x_i, inv = _monthly_series(pagamentos_table, 'Investimentos', None, None, plano)

    r_map = {k: float(val or 0.0) for k, val in zip(x_r, r)}
    no_map = {k: float(val or 0.0) for k, val in zip(x_no, no)}
    f_map = {k: abs(float(val or 0.0)) for k, val in zip(x_f, f)}
    v_map = {k: abs(float(val or 0.0)) for k, val in zip(x_v, v)}
    i_map = {k: abs(float(val or 0.0)) for k, val in zip(x_i, inv)}

    months = sorted(set(list(r_map.keys()) + list(no_map.keys()) + list(f_map.keys()) + list(v_map.keys()) + list(i_map.keys())))
    if len(months) < 3:
        return None

    total_rev = [r_map.get(m, 0.0) + no_map.get(m, 0.0) for m in months]
    fix_cost = [f_map.get(m, 0.0) for m in months]
    var_cost = [v_map.get(m, 0.0) for m in months]
    inv_cost = [i_map.get(m, 0.0) for m in months]

    rev_base = statistics.fmean(total_rev[-6:]) if total_rev else 0.0
    fix_base = statistics.fmean(fix_cost[-6:]) if fix_cost else 0.0
    var_base = statistics.fmean(var_cost[-6:]) if var_cost else 0.0
    inv_base = statistics.fmean(inv_cost[-6:]) if inv_cost else 0.0

    rev_std = _safe_std(total_rev[-12:])
    fix_std = _safe_std(fix_cost[-12:], fallback_ratio=0.05)
    var_std = _safe_std(var_cost[-12:], fallback_ratio=0.06)
    inv_std = _safe_std(inv_cost[-12:], fallback_ratio=0.1)

    season_rev = _seasonality_index(months, total_rev)
    season_fix = _seasonality_index(months, fix_cost)
    season_var = _seasonality_index(months, var_cost)
    season_inv = _seasonality_index(months, inv_cost)

    corr_rev_var = _safe_corr(total_rev[-24:], var_cost[-24:], default=0.45)
    corr_rev_fix = _safe_corr(total_rev[-24:], fix_cost[-24:], default=0.15)
    corr_rev_inv = _safe_corr(total_rev[-24:], inv_cost[-24:], default=0.10)

    profits = []
    revenues = []
    margins = []

    paths_lines = max(0, min(200, int(paths_lines or 0)))
    profit_paths: list[list[float]] = []
    paths_x: list[str] = []

    # eixo X do gráfico (mês a mês do horizonte)
    base_dt = datetime.now(SP_TZ).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    for step in range(max(1, horizon_months)):
        dt = (base_dt + timedelta(days=32 * step)).replace(day=1)
        paths_x.append(dt.strftime('%m/%y'))

    curr_m = datetime.now(SP_TZ).month

    for it_idx in range(max(1000, iterations)):
        run_profit = 0.0
        run_rev = 0.0
        month_profits: list[float] = []

        for step in range(max(1, horizon_months)):
            m = ((curr_m - 1 + step) % 12) + 1
            common_shock = random.gauss(0.0, 1.0)

            sim_rev = max(
                0.0,
                random.gauss(rev_base * season_rev.get(m, 1.0), rev_std)
            )

            sim_var = max(
                0.0,
                random.gauss(var_base * season_var.get(m, 1.0), var_std)
                + common_shock * corr_rev_var * var_std
            )

            sim_fix = max(
                0.0,
                random.gauss(fix_base * season_fix.get(m, 1.0), fix_std)
                + common_shock * corr_rev_fix * fix_std
            )

            sim_inv = max(
                0.0,
                random.gauss(inv_base * season_inv.get(m, 1.0), inv_std)
                + common_shock * corr_rev_inv * inv_std
            )

            run_rev += sim_rev
            month_profit = (sim_rev - (sim_fix + sim_var + sim_inv))
            run_profit += month_profit
            month_profits.append(month_profit)

        if paths_lines and it_idx < paths_lines:
            profit_paths.append(month_profits)

        revenues.append(run_rev)
        profits.append(run_profit)
        margins.append((run_profit / run_rev) * 100 if run_rev else 0.0)

    revenues.sort()
    profits.sort()
    margins.sort()

    def p(vs: list[float], pct: float) -> float:
        idx = int((len(vs) - 1) * pct)
        return float(vs[idx])

    return {
        "assumptions": {
            "rev_base": rev_base,
            "fix_base": fix_base,
            "var_base": var_base,
            "inv_base": inv_base,
            "rev_std": rev_std,
            "fix_std": fix_std,
            "var_std": var_std,
            "inv_std": inv_std,
            "corr_rev_var": corr_rev_var,
            "corr_rev_fix": corr_rev_fix,
            "corr_rev_inv": corr_rev_inv,
            "seasonality_revenue": season_rev,
            "history_months": len(months),
        },
        "revenue": {"p10": p(revenues, 0.10), "p50": p(revenues, 0.50), "p90": p(revenues, 0.90), "mean": statistics.fmean(revenues)},
        "profit": {"p10": p(profits, 0.10), "p50": p(profits, 0.50), "p90": p(profits, 0.90), "mean": statistics.fmean(profits)},
        "margin": {"p10": p(margins, 0.10), "p50": p(margins, 0.50), "p90": p(margins, 0.90), "mean": statistics.fmean(margins)},
        "series": {
            "revenues": revenues,
            "profits": profits,
            "margins": margins,
            "paths_x": paths_x,
            "profit_paths": profit_paths,
        }
    }


def _profit_p50_from_bases(
    rev_base: float,
    fix_base: float,
    var_base: float,
    inv_base: float,
    horizon: int,
) -> float:
    return (rev_base - (fix_base + var_base + inv_base)) * max(1, horizon)


def _build_sensitivity(ass: dict, horizon: int) -> list[tuple[str, str, float]]:
    rev = float(ass.get('rev_base', 0.0))
    fix = float(ass.get('fix_base', 0.0))
    var = float(ass.get('var_base', 0.0))
    inv = float(ass.get('inv_base', 0.0))

    baseline = _profit_p50_from_bases(rev, fix, var, inv, horizon)
    out: list[tuple[str, str, float]] = []
    for name, mults in {
        'Faturamento': (1.10, 1.0, 1.0, 1.0),
        'Gasto Fixo': (1.0, 1.10, 1.0, 1.0),
        'Gasto Variável': (1.0, 1.0, 1.10, 1.0),
        'Investimento': (1.0, 1.0, 1.0, 1.10),
    }.items():
        scenario = _profit_p50_from_bases(rev * mults[0], fix * mults[1], var * mults[2], inv * mults[3], horizon)
        out.append(('profit_p50', name, scenario - baseline))

    out.sort(key=lambda x: abs(x[2]), reverse=True)
    return out


def _backtest_reliability(pagamentos_table: str, plano: Optional[str]) -> dict:
    x_r, r = _monthly_series(pagamentos_table, 'Receitas', None, None, plano)
    x_no, no = _monthly_series(pagamentos_table, 'Receita_Nao_Operacional', None, None, plano)
    x_f, f = _monthly_series(pagamentos_table, 'Gastos_Fixos', None, None, plano)
    x_v, v = _monthly_series(pagamentos_table, 'Gastos_Variaveis', None, None, plano)
    x_i, inv = _monthly_series(pagamentos_table, 'Investimentos', None, None, plano)

    r_map = {k: float(val or 0.0) for k, val in zip(x_r, r)}
    no_map = {k: float(val or 0.0) for k, val in zip(x_no, no)}
    f_map = {k: abs(float(val or 0.0)) for k, val in zip(x_f, f)}
    v_map = {k: abs(float(val or 0.0)) for k, val in zip(x_v, v)}
    i_map = {k: abs(float(val or 0.0)) for k, val in zip(x_i, inv)}

    months = sorted(set(list(r_map.keys()) + list(no_map.keys()) + list(f_map.keys()) + list(v_map.keys()) + list(i_map.keys())))
    if len(months) < 10:
        return {"score": 0.0, "label": "Baixa", "coverage": 0.0, "samples": 0}

    actual_profit = []
    for m in months:
        rev = r_map.get(m, 0.0) + no_map.get(m, 0.0)
        costs = f_map.get(m, 0.0) + v_map.get(m, 0.0) + i_map.get(m, 0.0)
        actual_profit.append(rev - costs)

    hits = 0
    samples = 0
    for idx in range(6, len(months)):
        train = actual_profit[max(0, idx-6):idx]
        if len(train) < 3:
            continue
        mu = statistics.fmean(train)
        sd = _safe_std(train, fallback_ratio=0.10)
        low = mu - 1.2816 * sd
        high = mu + 1.2816 * sd
        real = actual_profit[idx]
        hits += 1 if (low <= real <= high) else 0
        samples += 1

    coverage = (hits / samples) * 100 if samples else 0.0
    if coverage >= 75:
        label = "Alta"
    elif coverage >= 55:
        label = "Média"
    else:
        label = "Baixa"

    return {"score": coverage, "label": label, "coverage": coverage, "samples": samples}


def _persist_monthly_backtest_review(business: str, plano: Optional[str], rel: dict):
    try:
        _ensure_forecast_tables()
        with engine.begin() as conn:
            exists = conn.execute(
                text(
                    """
                    SELECT 1
                    FROM forecast_backtest_reviews
                    WHERE business = :business
                      AND COALESCE(plano,'__ALL__') = COALESCE(:plano,'__ALL__')
                      AND date_trunc('month', created_at) = date_trunc('month', now())
                    LIMIT 1
                    """
                ),
                {"business": business, "plano": plano},
            ).first()
            if exists:
                return
            conn.execute(
                text(
                    """
                    INSERT INTO forecast_backtest_reviews (business, plano, coverage, label, samples)
                    VALUES (:business, :plano, :coverage, :label, :samples)
                    """
                ),
                {
                    "business": business,
                    "plano": plano,
                    "coverage": float(rel.get('coverage', 0.0)),
                    "label": str(rel.get('label', 'Baixa')),
                    "samples": int(rel.get('samples', 0)),
                },
            )
    except Exception:
        pass


def _get_recent_runs(
    business: str,
    plano: Optional[str],
    limit: int = 10,
    start: Optional[date] = None,
    end: Optional[date] = None,
    run_id: Optional[int] = None,
    profit_min: Optional[float] = None,
    profit_max: Optional[float] = None,
) -> list[dict]:
    _ensure_forecast_tables()
    where = ["business = :business", "COALESCE(plano,'__ALL__') = COALESCE(:plano,'__ALL__')"]
    params = {"business": business, "plano": plano, "limit": max(1, min(200, int(limit)))}
    if start:
        where.append("created_at >= :start_ts")
        params["start_ts"] = datetime.combine(start, datetime.min.time(), tzinfo=SP_TZ)
    if end:
        where.append("created_at < :end_ts")
        params["end_ts"] = datetime.combine(end, datetime.max.time(), tzinfo=SP_TZ)
    if run_id:
        where.append("id = :run_id")
        params["run_id"] = int(run_id)
    if profit_min is not None:
        where.append("(payload_json->'profit'->>'p50')::double precision >= :profit_min")
        params["profit_min"] = float(profit_min)
    if profit_max is not None:
        where.append("(payload_json->'profit'->>'p50')::double precision <= :profit_max")
        params["profit_max"] = float(profit_max)

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                f"""
                SELECT id, created_at, horizon_months, iterations, target_revenue, margin_floor,
                       (payload_json->'revenue'->>'p50')::double precision AS revenue_p50,
                       (payload_json->'profit'->>'p50')::double precision AS profit_p50,
                       (payload_json->'margin'->>'p50')::double precision AS margin_p50
                FROM forecast_runs
                WHERE {' AND '.join(where)}
                ORDER BY id DESC
                LIMIT :limit
                """
            ),
            params,
        ).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        if d.get('created_at') is not None:
            d['created_at'] = str(d['created_at'])
        out.append(d)
    return out


def _get_latest_backtest_review(business: str, plano: Optional[str]) -> Optional[dict]:
    _ensure_forecast_tables()
    with engine.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT id, created_at, coverage, label, samples
                FROM forecast_backtest_reviews
                WHERE business = :business AND COALESCE(plano,'__ALL__') = COALESCE(:plano,'__ALL__')
                ORDER BY id DESC
                LIMIT 1
                """
            ),
            {"business": business, "plano": plano},
        ).mappings().first()
    return dict(row) if row else None


def _get_previous_run_snapshot(business: str, plano: Optional[str]) -> Optional[dict]:
    try:
        _ensure_forecast_tables()
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT id, created_at, payload_json
                    FROM forecast_runs
                    WHERE business = :business AND COALESCE(plano,'__ALL__') = COALESCE(:plano,'__ALL__')
                    ORDER BY id DESC
                    OFFSET 1 LIMIT 1
                    """
                ),
                {"business": business, "plano": plano},
            ).mappings().first()
            if not row:
                return None
            payload = row.get('payload_json') or {}
            if isinstance(payload, str):
                payload = json.loads(payload)
            return {
                "run_id": int(row['id']),
                "created_at": str(row['created_at']),
                "revenue_p50": float(payload.get('revenue', {}).get('p50', 0.0)),
                "profit_p50": float(payload.get('profit', {}).get('p50', 0.0)),
                "margin_p50": float(payload.get('margin', {}).get('p50', 0.0)),
            }
    except Exception:
        return None


@app.get('/forecast/sensitivity/latest')
def forecast_sensitivity_latest(business: str = 'brd', plano: Optional[str] = '__ALL__'):
    _ensure_forecast_tables()
    with engine.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT id, created_at
                FROM forecast_runs
                WHERE business = :business AND COALESCE(plano,'__ALL__') = COALESCE(:plano,'__ALL__')
                ORDER BY id DESC
                LIMIT 1
                """
            ),
            {"business": business, "plano": plano},
        ).mappings().first()
        if not row:
            return JSONResponse({"ok": False, "error": "Nenhuma simulação registrada ainda."}, status_code=404)

        items = conn.execute(
            text("SELECT metric, variable, impact FROM forecast_sensitivity WHERE run_id = :run_id ORDER BY ABS(impact) DESC"),
            {"run_id": int(row['id'])},
        ).mappings().all()

    return JSONResponse({
        "ok": True,
        "run_id": int(row['id']),
        "created_at": str(row['created_at']),
        "items": [dict(x) for x in items],
    })


@app.get('/forecast/runs')
def forecast_runs(
    business: str = 'brd',
    plano: Optional[str] = '__ALL__',
    limit: int = 10,
    start: Optional[str] = None,
    end: Optional[str] = None,
    run_id: Optional[str] = None,
    profit_min: Optional[str] = None,
    profit_max: Optional[str] = None,
):
    rows = _get_recent_runs(
        business,
        plano,
        limit,
        _parse_date(start),
        _parse_date(end),
        run_id=_parse_optional_int(run_id),
        profit_min=_parse_optional_float(profit_min),
        profit_max=_parse_optional_float(profit_max),
    )
    return JSONResponse({"ok": True, "items": rows})


@app.get('/forecast/runs.csv')
def forecast_runs_csv(
    business: str = 'brd',
    plano: Optional[str] = '__ALL__',
    limit: int = 500,
    start: Optional[str] = None,
    end: Optional[str] = None,
    run_id: Optional[str] = None,
    profit_min: Optional[str] = None,
    profit_max: Optional[str] = None,
):
    rows = _get_recent_runs(
        business,
        plano,
        limit,
        _parse_date(start),
        _parse_date(end),
        run_id=_parse_optional_int(run_id),
        profit_min=_parse_optional_float(profit_min),
        profit_max=_parse_optional_float(profit_max),
    )
    header = "run_id;data_hora;horizonte_meses;iteracoes;meta_faturamento;piso_margem;faturamento_p50;lucro_p50;margem_p50\n"
    lines = [header]
    for r in rows:
        lines.append(
            f"{r.get('id','')};{_format_dt_br(r.get('created_at'))};{r.get('horizon_months','')};{r.get('iterations','')};"
            f"{_format_br(float(r.get('target_revenue') or 0.0))};{_format_br(float(r.get('margin_floor') or 0.0))};"
            f"{_format_br(float(r.get('revenue_p50') or 0.0))};{_format_br(float(r.get('profit_p50') or 0.0))};"
            f"{_format_br(float(r.get('margin_p50') or 0.0))}\n"
        )
    csv_data = ''.join(lines)
    filename = f"forecast_runs_{business}_{datetime.now(SP_TZ).strftime('%Y%m%d_%H%M')}.csv"
    return Response(
        content=csv_data,
        media_type='text/csv; charset=utf-8',
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@app.get('/forecast/reliability/latest')
def forecast_reliability_latest(business: str = 'brd', plano: Optional[str] = '__ALL__'):
    item = _get_latest_backtest_review(business, plano)
    if not item:
        return JSONResponse({"ok": False, "error": "Nenhuma revisão de confiabilidade registrada."}, status_code=404)
    if item.get('created_at') is not None:
        item['created_at'] = str(item['created_at'])
    return JSONResponse({"ok": True, "item": item})


@app.get('/forecast/summary')
def forecast_summary(
    business: str = 'brd',
    plano: Optional[str] = '__ALL__',
    horizon: int = 3,
    iterations: int = 10000,
    target_revenue: float = 0.0,
    margin_floor: float = 0.0,
):
    pagamentos_table, _, _ = _tables(business)
    out = _monte_carlo_forecast(pagamentos_table, plano, horizon_months=horizon, iterations=iterations)
    if not out:
        return JSONResponse({"ok": False, "error": "Dados insuficientes para previsão (mínimo: 3 meses)."}, status_code=400)

    revs = out["series"]["revenues"]
    margins = out["series"]["margins"]
    if target_revenue <= 0:
        target_revenue = out["revenue"]["p50"]
    prob_rev = (sum(1 for v in revs if v >= target_revenue) / len(revs)) * 100 if revs else 0.0
    prob_margin_floor = (sum(1 for v in margins if v < margin_floor) / len(margins)) * 100 if margins else 0.0

    reliability = _backtest_reliability(pagamentos_table, plano)
    _persist_monthly_backtest_review(business, plano, reliability)

    sensitivity = _build_sensitivity(out.get('assumptions', {}), horizon)

    out["inputs"] = {
        "horizon": horizon,
        "iterations": iterations,
        "target_revenue": target_revenue,
        "margin_floor": margin_floor,
    }
    out["probabilities"] = {
        "revenue_target_hit_pct": prob_rev,
        "margin_below_floor_pct": prob_margin_floor,
    }
    out["sensitivity"] = [
        {"metric": m, "variable": v, "impact": i} for (m, v, i) in sensitivity
    ]
    out["reliability"] = reliability

    run_id = _persist_forecast_run(
        business=business,
        plano=plano,
        horizon=horizon,
        iterations=iterations,
        target_revenue=target_revenue,
        margin_floor=margin_floor,
        payload=out,
        sensitivity=sensitivity,
    )

    return JSONResponse({"ok": True, "run_id": run_id, "result": out})


@app.get("/v2-test", response_class=HTMLResponse)
def dashboard_v2_test(
    request: Request,
    business: str = "brd",
    plano: Optional[str] = "__ALL__",
    page: str = "1",
    p5_forecast_revenue: Optional[str] = None,
    p5_meta_variaveis_pct: Optional[str] = None,
    p5_meta_fixos_pct: Optional[str] = None,
    p5_meta_invest_pct: Optional[str] = None,
    p5_save: Optional[str] = None,
):
    return dashboard(
        request,
        template_name="dashboard_v2.html",
        business=business,
        plano=plano,
        page=page,
        p5_forecast_revenue=p5_forecast_revenue,
        p5_meta_variaveis_pct=p5_meta_variaveis_pct,
        p5_meta_fixos_pct=p5_meta_fixos_pct,
        p5_meta_invest_pct=p5_meta_invest_pct,
        p5_save=p5_save,
    )


@app.get("/", response_class=HTMLResponse)
def dashboard(
    request: Request,
    template_name: str = "dashboard.html",
    business: str = "brd",
    plano: Optional[str] = "__ALL__",
    page: str = "1",
    # Página 1 (Resultados): cards + gráficos de apuração
    p1_cards_start: Optional[str] = None,
    p1_cards_end: Optional[str] = None,
    p1_cards_preset: Optional[str] = None,  # 'current' | 'previous'
    p1_start: Optional[str] = None,
    p1_end: Optional[str] = None,
    # Página 2 (Operacional) — períodos separados
    p2_charts_start: Optional[str] = None,
    p2_charts_end: Optional[str] = None,
    p2_vel_start: Optional[str] = None,
    p2_vel_end: Optional[str] = None,
    p2_vel_preset: Optional[str] = None,  # 'current' | 'previous'
    # Página 3 (Provisionamentos)
    p3_start: Optional[str] = None,
    p3_end: Optional[str] = None,
    p3_pe_mode: str = 'total',  # 'total' (inclui não operacional) | 'vendas'
    # Página 4 (Endividamento)
    p4_start: Optional[str] = None,
    p4_end: Optional[str] = None,
    # Página 5 (Metas)
    p5_forecast_revenue: Optional[str] = None,
    p5_meta_variaveis_pct: Optional[str] = None,
    p5_meta_fixos_pct: Optional[str] = None,
    p5_meta_invest_pct: Optional[str] = None,
    p5_save: Optional[str] = None,
    # Página 6 (Previsibilidade)
    p6_horizon: int = 3,
    p6_iterations: int = 10000,
    p6_target_revenue: Optional[str] = None,
    p6_margin_floor: Optional[str] = None,
    p6_runs_start: Optional[str] = None,
    p6_runs_end: Optional[str] = None,
    p6_runs_limit: int = 10,
    p6_paths_lines: int = 10,
    p6_run_id: Optional[str] = None,
    p6_profit_min: Optional[str] = None,
    p6_profit_max: Optional[str] = None,
    p6_execute: Optional[str] = None,
):
    import calendar

    if page not in ('1', '2', '3', '4', '5', '6'):
        page = '1'

    def month_range(d: date):
        first = d.replace(day=1)
        last_day = calendar.monthrange(d.year, d.month)[1]
        last = d.replace(day=last_day)
        return first, last

    def rolling_12m_range(ref: Optional[date] = None):
        ref = ref or date.today()
        end = ref.replace(day=calendar.monthrange(ref.year, ref.month)[1])
        y = ref.year
        m = ref.month - 11
        while m <= 0:
            m += 12
            y -= 1
        start = date(y, m, 1)
        return start, end

    # Página 1: resolve cards period
    if p1_cards_preset in ("current", "previous"):
        today = date.today()
        if p1_cards_preset == "previous":
            y = today.year
            m = today.month - 1
            if m == 0:
                m = 12
                y -= 1
            ref = date(y, m, 1)
        else:
            ref = today
        p1c_start, p1c_end = month_range(ref)
    else:
        p1c_start = _parse_date(p1_cards_start)
        p1c_end = _parse_date(p1_cards_end)

    # resolve períodos por página
    p1_start_d = _parse_date(p1_start)
    p1_end_d = _parse_date(p1_end)
    if not p1_start_d and not p1_end_d:
        p1_start_d, p1_end_d = rolling_12m_range()
    # Página 2: resolve charts period
    p2_start_d = _parse_date(p2_charts_start)
    p2_end_d = _parse_date(p2_charts_end)
    if not p2_start_d and not p2_end_d:
        p2_start_d, p2_end_d = rolling_12m_range()

    # Página 2: resolve velocímetros period
    if p2_vel_preset in ("current", "previous"):
        today = date.today()
        if p2_vel_preset == "previous":
            y = today.year
            m = today.month - 1
            if m == 0:
                m = 12
                y -= 1
            ref = date(y, m, 1)
        else:
            ref = today
        p2v_start_d, p2v_end_d = month_range(ref)
    else:
        p2v_start_d = _parse_date(p2_vel_start)
        p2v_end_d = _parse_date(p2_vel_end)
    p3_start_d = _parse_date(p3_start)
    p3_end_d = _parse_date(p3_end)
    if not p3_start_d and not p3_end_d:
        p3_start_d, p3_end_d = rolling_12m_range()
    p4_start_d = _parse_date(p4_start)
    p4_end_d = _parse_date(p4_end)
    if not p4_start_d and not p4_end_d:
        p4_start_d, p4_end_d = rolling_12m_range()

    current_month_start, current_month_end = month_range(_now_sp().date())

    pagamentos_table, prov_table, comp_table = _tables(business)

    planos = _get_planos(pagamentos_table)

    budget_target = _get_budget_target(business, plano, pagamentos_table)
    p5_forecast_revenue_v = _parse_optional_float(p5_forecast_revenue)
    p5_meta_variaveis_pct_v = _parse_optional_float(p5_meta_variaveis_pct)
    p5_meta_fixos_pct_v = _parse_optional_float(p5_meta_fixos_pct)
    p5_meta_invest_pct_v = _parse_optional_float(p5_meta_invest_pct)

    if p5_forecast_revenue_v is None:
        p5_forecast_revenue_v = budget_target.get('forecast_revenue')
    if p5_meta_variaveis_pct_v is None:
        p5_meta_variaveis_pct_v = float(budget_target.get('meta_variaveis_pct') or 48.0)
    if p5_meta_fixos_pct_v is None:
        p5_meta_fixos_pct_v = float(budget_target.get('meta_fixos_pct') or 33.0)
    if p5_meta_invest_pct_v is None:
        p5_meta_invest_pct_v = float(budget_target.get('meta_invest_pct') or 12.0)

    if (p5_save or '').strip() == '1':
        _save_budget_target(
            business,
            plano,
            p5_forecast_revenue_v,
            p5_meta_variaveis_pct_v,
            p5_meta_fixos_pct_v,
            p5_meta_invest_pct_v,
        )
        budget_target = _get_budget_target(business, plano, pagamentos_table)
        p5_forecast_revenue_v = budget_target.get('forecast_revenue')
        p5_meta_variaveis_pct_v = float(budget_target.get('meta_variaveis_pct') or 48.0)
        p5_meta_fixos_pct_v = float(budget_target.get('meta_fixos_pct') or 33.0)
        p5_meta_invest_pct_v = float(budget_target.get('meta_invest_pct') or 12.0)

    p5_gv_pago = _total_abs_by_date(
        pagamentos_table, 'pgto_date', 'Gastos_Variaveis', current_month_start, current_month_end, plano
    )
    p5_gv_prov = _total_abs_by_date(
        prov_table, 'venc_date', 'Gastos_Variaveis', current_month_start, current_month_end, plano, status_provisionado=True
    )
    p5_gf_pago = _total_abs_by_date(
        pagamentos_table, 'pgto_date', 'Gastos_Fixos', current_month_start, current_month_end, plano
    )
    p5_gf_prov = _total_abs_by_date(
        prov_table, 'venc_date', 'Gastos_Fixos', current_month_start, current_month_end, plano, status_provisionado=True
    )
    p5_inv_pago = _total_abs_by_date(
        pagamentos_table, 'pgto_date', 'Investimentos', current_month_start, current_month_end, plano
    )
    p5_inv_prov = _total_abs_by_date(
        prov_table, 'venc_date', 'Investimentos', current_month_start, current_month_end, plano, status_provisionado=True
    )

    # KPI cards (Página 1)
    receita_vendas = _total(pagamentos_table, 'Receitas', p1c_start, p1c_end, plano)
    receita_nao_op = _total(pagamentos_table, 'Receita_Nao_Operacional', p1c_start, p1c_end, plano)
    receita_acum = receita_vendas + receita_nao_op

    gasto_fixo = _total(pagamentos_table, 'Gastos_Fixos', p1c_start, p1c_end, plano, positive=True)
    gasto_var = _total(pagamentos_table, 'Gastos_Variaveis', p1c_start, p1c_end, plano, positive=True)
    invest = _total(pagamentos_table, 'Investimentos', p1c_start, p1c_end, plano, positive=True)
    gastos_totais = gasto_fixo + gasto_var + invest

    # Charts requested
    # despesas/investimentos aparecem como valores negativos na base; para apresentação, exibimos como positivo
    # === Página 2 (Operacional): gastos + velocímetros + receita vs margem (usa p2_start/p2_end) ===
    fig_fixos = _bar_monthly(pagamentos_table, "Gastos_Fixos", "Gastos fixos — por mês", p2_start_d, p2_end_d, plano, positive=True)
    fig_variaveis = _bar_monthly(pagamentos_table, "Gastos_Variaveis", "Gastos variáveis — por mês", p2_start_d, p2_end_d, plano, positive=True)
    fig_invest = _bar_monthly(pagamentos_table, "Investimentos", "Investimentos — por mês", p2_start_d, p2_end_d, plano, positive=True)

    # linha (Página 1) permanece usando pagamentos_table via série mensal abaixo

    # === Página 3 (Provisionamentos): (usa p3_start/p3_end) ===
    fig_fixos_prov = _bar_monthly_provisionado(prov_table, "Gastos_Fixos", "Gastos Fixos — Provisionado (Venc.)", p3_start_d, p3_end_d, plano)
    fig_variaveis_prov = _bar_monthly_provisionado(prov_table, "Gastos_Variaveis", "Gastos Variáveis — Provisionado (Venc.)", p3_start_d, p3_end_d, plano)
    fig_invest_prov = _bar_monthly_provisionado(prov_table, "Investimentos", "Investimentos — Provisionado (Venc.)", p3_start_d, p3_end_d, plano)

    # Página 3: Receita total vs Ponto de Equilíbrio
    x3_r, r3 = _monthly_series(pagamentos_table, 'Receitas', p3_start_d, p3_end_d, plano)
    x3_no, no3 = _monthly_series(pagamentos_table, 'Receita_Nao_Operacional', p3_start_d, p3_end_d, plano)
    x3_f, f3 = _monthly_series(pagamentos_table, 'Gastos_Fixos', p3_start_d, p3_end_d, plano)
    x3_i, i3 = _monthly_series(pagamentos_table, 'Investimentos', p3_start_d, p3_end_d, plano)
    x3_v, v3 = _monthly_series(pagamentos_table, 'Gastos_Variaveis', p3_start_d, p3_end_d, plano)

    r3m = {k: float(v or 0.0) for k, v in zip(x3_r, r3)}
    no3m = {k: float(v or 0.0) for k, v in zip(x3_no, no3)}
    f3m = {k: float(v or 0.0) for k, v in zip(x3_f, f3)}
    i3m = {k: float(v or 0.0) for k, v in zip(x3_i, i3)}
    v3m = {k: float(v or 0.0) for k, v in zip(x3_v, v3)}

    months3 = sorted(set(list(r3m.keys()) + list(no3m.keys()) + list(f3m.keys()) + list(i3m.keys()) + list(v3m.keys())))

    receita_total_3 = [r3m.get(m, 0.0) + no3m.get(m, 0.0) for m in months3]
    receita_vendas_3 = [r3m.get(m, 0.0) for m in months3]

    receita_base_3 = receita_total_3 if (p3_pe_mode or 'total') == 'total' else receita_vendas_3
    gv_3 = [abs(v3m.get(m, 0.0)) for m in months3]
    gf_3 = [abs(f3m.get(m, 0.0)) for m in months3]
    inv_3 = [abs(i3m.get(m, 0.0)) for m in months3]

    ponto_eq = []
    for i, m in enumerate(months3):
        rec = float(receita_base_3[i] or 0.0)
        mc_val = rec - float(gv_3[i] or 0.0)
        mc_ratio = (mc_val / rec) if rec else 0.0
        custo_fix = float(gf_3[i] + inv_3[i])
        ponto_eq.append((custo_fix / mc_ratio) if mc_ratio > 0 else 0.0)

    fig_pe = go.Figure()
    fig_pe.add_trace(go.Bar(
        x=months3,
        y=receita_base_3,
        name=('Receita total' if (p3_pe_mode or 'total') == 'total' else 'Receita (vendas)'),
        marker_color='#2563eb',
        marker_line=dict(color='rgba(15,23,42,.25)', width=1),
        text=receita_base_3,
        textposition='outside',
        cliponaxis=False,
    ))
    fig_pe.add_trace(go.Scatter(
        x=months3,
        y=ponto_eq,
        name='Ponto de equilíbrio',
        mode='lines+markers+text',
        line=dict(color='#16a34a', width=3),
        marker=dict(color='#16a34a', size=7),
        text=ponto_eq,
        textposition='top center',
    ))
    fig_pe.update_traces(selector=dict(type='bar'), texttemplate='%{text:,.2f}', textfont=dict(size=10, color='#0f172a'))
    fig_pe.update_traces(selector=dict(type='scatter'), texttemplate='%{text:,.2f}', textfont=dict(size=10, color='#0f172a'))
    fig_pe.update_layout(
        title='Receita total vs Ponto de equilíbrio — por mês',
        template='plotly_white',
        separators='.,',
        margin=dict(l=30, r=20, t=70, b=60),
        height=_h(340),
        legend=dict(orientation='h', yanchor='bottom', y=1.02, xanchor='left', x=0),
    )
    fig_pe.update_yaxes(tickformat=",.2f", automargin=True)
    _apply_month_ticks(fig_pe, months3)

    # === Página 1 (Resultados): base series para apuração (usa p1_start/p1_end) ===
    x_r, receita_m = _monthly_series(pagamentos_table, 'Receitas', p1_start_d, p1_end_d, plano)
    x_no, receita_nao_m = _monthly_series(pagamentos_table, 'Receita_Nao_Operacional', p1_start_d, p1_end_d, plano)
    x_f, fixo_m = _monthly_series(pagamentos_table, 'Gastos_Fixos', p1_start_d, p1_end_d, plano)
    x_v, var_m = _monthly_series(pagamentos_table, 'Gastos_Variaveis', p1_start_d, p1_end_d, plano)
    x_i, inv_m = _monthly_series(pagamentos_table, 'Investimentos', p1_start_d, p1_end_d, plano)

    # Align by month key (union)
    def to_map(x, y):
        return {k: float(v or 0) for k, v in zip(x, y)}

    rmap = to_map(x_r, receita_m)
    nomap = to_map(x_no, receita_nao_m)
    fmap = to_map(x_f, fixo_m)
    vmap = to_map(x_v, var_m)
    imap = to_map(x_i, inv_m)

    months = sorted(set(list(rmap.keys()) + list(nomap.keys()) + list(fmap.keys()) + list(vmap.keys()) + list(imap.keys())))

    # Receita total = Receitas + Receita_Nao_Operacional
    receita_total_m = [rmap.get(m, 0.0) + nomap.get(m, 0.0) for m in months]
    receita_only_m = [rmap.get(m, 0.0) for m in months]

    # Evolução do faturamento: duas linhas (Receitas e Receita total)
    fig_receitas = go.Figure()
    # Linha de Receitas (sem rótulo de dados para evitar poluição)
    fig_receitas.add_trace(go.Scatter(
        x=months,
        y=receita_only_m,
        name='Receitas',
        mode='lines+markers',
        line=dict(color='#2563eb', width=3),
        marker=dict(color='#2563eb', size=6),
    ))
    # Linha de Receita total (com rótulo acima)
    fig_receitas.add_trace(go.Scatter(
        x=months,
        y=receita_total_m,
        name='Receita total',
        mode='lines+markers+text',
        text=receita_total_m,
        textposition='top center',
        line=dict(color='#16a34a', width=3),
        marker=dict(color='#16a34a', size=6),
    ))
    # aplica texttemplate apenas às traces que têm texto
    # reduz um pouco a fonte dos rótulos para evitar embolo
    fig_receitas.update_traces(selector=dict(mode='lines+markers+text'), texttemplate='%{text:,.2f}', textfont=dict(size=10, color='#111'))
    # headroom para rótulo no topo (evita corte)
    ymax = max(receita_total_m) if receita_total_m else 0

    fig_receitas.update_layout(
        title='Evolução do faturamento — por mês',
        template='plotly_white',
        separators='.,',
        uniformtext_minsize=9,
        uniformtext_mode='hide',
        margin=dict(l=30, r=20, t=80, b=55),
        height=_h(300),
        legend=dict(orientation='h', yanchor='bottom', y=1.02, xanchor='left', x=0),
        yaxis=dict(range=[0, ymax * 1.12 if ymax else 1]),
    )
    fig_receitas.update_yaxes(tickformat=",.2f", automargin=True)
    _apply_month_ticks(fig_receitas, months)

    # Resultado = Receita total - Gastos Totais
    resultado_m = []
    gastos_tot_m = []
    for m in months:
        gastos_tot = abs(fmap.get(m, 0.0)) + abs(vmap.get(m, 0.0)) + abs(imap.get(m, 0.0))
        gastos_tot_m.append(gastos_tot)
        resultado_m.append((rmap.get(m, 0.0) + nomap.get(m, 0.0)) - gastos_tot)

    # Resultado com rótulos: positivos fora, negativos dentro
    textpos = ['outside' if v >= 0 else 'inside' for v in resultado_m]

    fig_resultado = go.Figure(data=[go.Bar(
        x=months,
        y=resultado_m,
        text=resultado_m,
        textposition=textpos,
        cliponaxis=False,
        marker=dict(color='#0f172a', line=dict(color='rgba(15,23,42,.35)', width=1)),
    )])
    fig_resultado.update_traces(
        texttemplate='%{text:,.2f}',
        textfont=dict(size=11, color='#111'),
        insidetextfont=dict(color='white'),
        outsidetextfont=dict(color='#111'),
    )

    # Velocímetros: % de cada gasto sobre faturamento (Receita total) no período da Página 2
    x2_r, r2 = _monthly_series(pagamentos_table, 'Receitas', p2v_start_d, p2v_end_d, plano)
    x2_no, no2 = _monthly_series(pagamentos_table, 'Receita_Nao_Operacional', p2v_start_d, p2v_end_d, plano)
    x2_f, f2 = _monthly_series(pagamentos_table, 'Gastos_Fixos', p2v_start_d, p2v_end_d, plano)
    x2_v, v2 = _monthly_series(pagamentos_table, 'Gastos_Variaveis', p2v_start_d, p2v_end_d, plano)
    x2_i, i2 = _monthly_series(pagamentos_table, 'Investimentos', p2v_start_d, p2v_end_d, plano)
    # por período (soma)
    receita_total_periodo = float(sum(r2) + sum(no2))
    gasto_fixo_periodo = float(sum(abs(x) for x in f2))
    gasto_var_periodo = float(sum(abs(x) for x in v2))
    invest_periodo = float(sum(abs(x) for x in i2))

    def pct(part, total):
        return (part / total) * 100 if total else 0.0

    pct_fixo = pct(gasto_fixo_periodo, receita_total_periodo)
    pct_var = pct(gasto_var_periodo, receita_total_periodo)
    pct_inv = pct(invest_periodo, receita_total_periodo)

    def gauge_fig(value_pct: float, meta_pct: float, title: str):
        # faixas: verde até a meta; amarelo +10pp; vermelho acima
        green_end = meta_pct
        yellow_end = min(100.0, meta_pct + 10.0)
        fig = go.Figure(go.Indicator(
            mode='gauge+number',
            value=value_pct,
            number={'suffix': '%', 'font': {'size': 26, 'color': '#0f172a'}},
            title={'text': title, 'font': {'size': 14, 'color': '#475569'}},
            gauge={
                'axis': {'range': [0, 100], 'tickwidth': 1, 'tickcolor': '#94a3b8'},
                'bar': {'color': '#64748b'},
                'bgcolor': 'white',
                'borderwidth': 1,
                'bordercolor': '#e5e7eb',
                'steps': [
                    {'range': [0, green_end], 'color': '#16a34a'},
                    {'range': [green_end, yellow_end], 'color': '#f59e0b'},
                    {'range': [yellow_end, 100], 'color': '#dc2626'},
                ],
                'threshold': {
                    'line': {'color': '#0f172a', 'width': 3},
                    'thickness': 0.75,
                    'value': meta_pct,
                },
            },
        ))
        fig.update_layout(
            template='plotly_white',
            height=_h(250),
            margin=dict(l=20, r=20, t=50, b=28),
            annotations=[
                dict(
                    x=0.5, y=-0.18, xref='paper', yref='paper',
                    text=f"Meta: {meta_pct:.0f}%",
                    showarrow=False,
                    font=dict(size=12, color='#0f172a'),
                )
            ]
        )
        return fig

    fig_gauge_fixo = gauge_fig(pct_fixo, p5_meta_fixos_pct_v, '(%) Gastos Fixos por Faturamento')
    fig_gauge_var = gauge_fig(pct_var, p5_meta_variaveis_pct_v, '(%) Gastos Variáveis por Faturamento')
    fig_gauge_inv = gauge_fig(pct_inv, p5_meta_invest_pct_v, '(%) Investimentos por Faturamento')
    fig_resultado.update_layout(
        title='Resultado (Receita total − Gastos totais) — por mês',
        template='plotly_white',
        separators='.,',
        uniformtext_minsize=9,
        uniformtext_mode='hide',
        margin=dict(l=30, r=20, t=70, b=50),
        height=_h(300),
    )
    fig_resultado.update_yaxes(tickformat=",.2f", automargin=True)
    _apply_month_ticks(fig_resultado, months)

    # Receita (vendas) vs Margem de Contribuição (%) — Página 2
    x2_rv, rv = _monthly_series(pagamentos_table, 'Receitas', p2_start_d, p2_end_d, plano)
    x2_vv, vv = _monthly_series(pagamentos_table, 'Gastos_Variaveis', p2_start_d, p2_end_d, plano)
    # alinha meses
    rvmap = {k: float(v or 0.0) for k, v in zip(x2_rv, rv)}
    vvmap = {k: float(v or 0.0) for k, v in zip(x2_vv, vv)}
    months2 = sorted(set(list(rvmap.keys()) + list(vvmap.keys())))

    receita_vendas_m = [rvmap.get(m, 0.0) for m in months2]
    gasto_var_m = [abs(vvmap.get(m, 0.0)) for m in months2]

    margem_pct = []
    for i, m in enumerate(months2):
        rec = float(receita_vendas_m[i] or 0.0)
        var = float(gasto_var_m[i] or 0.0)
        resultado_mc = rec - var
        margem_pct.append((resultado_mc / rec) * 100 if rec else 0.0)

    fig_receita_margem = go.Figure()
    # barra: receita
    fig_receita_margem.add_trace(go.Bar(
        x=months2,
        y=receita_vendas_m,
        name='Receita (vendas)',
        marker_color='#2563eb',
        text=receita_vendas_m,
        textposition='outside',
        cliponaxis=False,
    ))
    # linha: margem de contribuição
    fig_receita_margem.add_trace(go.Scatter(
        x=months2,
        y=margem_pct,
        name='Margem de contribuição',
        mode='lines+markers+text',
        yaxis='y2',
        line=dict(color='#16a34a', width=3),
        marker=dict(color='#16a34a', size=7),
        text=[round(v, 2) for v in margem_pct],
        textposition='top center',
    ))
    # rótulos: receita (valor) e margem (percentual)
    fig_receita_margem.update_traces(selector=dict(type='bar'), texttemplate='%{text:,.2f}', textfont=dict(size=11, color='#111'))
    fig_receita_margem.update_traces(selector=dict(type='scatter'), texttemplate='%{text:,.2f}%', textfont=dict(size=11, color='#111'))
    fig_receita_margem.update_layout(
        title='Receita (vendas) vs Margem de Contribuição — por mês',
        template='plotly_white',
        separators='.,',
        margin=dict(l=30, r=40, t=60, b=40),
        height=_h(340),
        legend=dict(orientation='h', yanchor='bottom', y=1.02, xanchor='left', x=0),
        yaxis=dict(tickformat=',.2f', automargin=True),
        yaxis2=dict(overlaying='y', side='right', tickformat=',.2f', ticksuffix='%', automargin=True),
    )

    # === Página 4 (Endividamento) ===
    x4_r, r4 = _monthly_series(pagamentos_table, 'Receitas', p4_start_d, p4_end_d, plano)
    x4_pg, gv_pg = _monthly_series_abs_by_date(pagamentos_table, 'pgto_date', 'Gastos_Variaveis', p4_start_d, p4_end_d, plano)
    x4_cp, gv_cp = _monthly_series_abs_by_date(comp_table, 'comp_date', 'Gastos_Variaveis', p4_start_d, p4_end_d, plano)
    x4_vc, gv_vc = _monthly_series_abs_by_date(prov_table, 'venc_date', 'Gastos_Variaveis', p4_start_d, p4_end_d, plano)

    r4m = {k: float(v or 0.0) for k, v in zip(x4_r, r4)}
    pg4m = {k: float(v or 0.0) for k, v in zip(x4_pg, gv_pg)}
    cp4m = {k: float(v or 0.0) for k, v in zip(x4_cp, gv_cp)}
    vc4m = {k: float(v or 0.0) for k, v in zip(x4_vc, gv_vc)}
    months4 = sorted(set(list(r4m.keys()) + list(pg4m.keys()) + list(cp4m.keys()) + list(vc4m.keys())))

    rec4 = [r4m.get(m, 0.0) for m in months4]
    gv_comp4 = [cp4m.get(m, 0.0) for m in months4]
    gv_pg4 = [pg4m.get(m, 0.0) for m in months4]
    gv_venc4 = [vc4m.get(m, 0.0) for m in months4]

    fig_e1 = go.Figure()
    fig_e1.add_trace(go.Bar(x=months4, y=gv_comp4, name='GV-Compra', marker_color='#60a5fa', text=gv_comp4, textposition='outside', cliponaxis=False))
    fig_e1.add_trace(go.Bar(x=months4, y=gv_pg4, name='GV-Pagamento', marker_color='#2563eb', text=gv_pg4, textposition='outside', cliponaxis=False))
    fig_e1.add_trace(go.Bar(x=months4, y=gv_venc4, name='GV-Vencimento', marker_color='#1d4ed8', text=gv_venc4, textposition='outside', cliponaxis=False))
    fig_e1.add_trace(go.Scatter(x=months4, y=rec4, name='Receita (vendas)', mode='lines+markers+text', text=rec4, textposition='top center', line=dict(color='#16a34a', width=3)))
    fig_e1.update_traces(selector=dict(type='bar'), texttemplate='%{text:,.2f}', textfont=dict(size=9, color='#0f172a'))
    fig_e1.update_traces(selector=dict(type='scatter'), texttemplate='%{text:,.2f}', textfont=dict(size=9, color='#0f172a'))
    fig_e1.update_layout(
        title='Receita vs Gastos Variáveis (Compra · Pagamento · Vencimento) — por mês',
        barmode='group',
        template='plotly_white',
        separators='.,',
        uniformtext_minsize=8,
        uniformtext_mode='hide',
        margin=dict(l=30, r=20, t=70, b=50),
        height=_h(390),
        legend=dict(orientation='h', yanchor='bottom', y=1.02, xanchor='left', x=0),
    )
    fig_e1.update_yaxes(tickformat=',.2f', automargin=True)
    _apply_month_ticks(fig_e1, months4)

    def _mc_series(rec: list[float], gv: list[float]) -> list[float]:
        out = []
        for i in range(len(rec)):
            rv = float(rec[i] or 0.0)
            vv = float(gv[i] or 0.0)
            out.append(((rv - vv) / rv) * 100 if rv else 0.0)
        return out

    mc_comp4 = _mc_series(rec4, gv_comp4)
    mc_pg4 = _mc_series(rec4, gv_pg4)
    mc_venc4 = _mc_series(rec4, gv_venc4)

    fig_e2 = go.Figure()
    fig_e2.add_trace(go.Bar(x=months4, y=rec4, name='Receita (vendas)', marker_color='#2563eb', text=rec4, textposition='outside', cliponaxis=False))
    fig_e2.add_trace(go.Scatter(x=months4, y=mc_comp4, name='MC - Compra', mode='lines+markers+text', yaxis='y2', text=[round(v, 2) for v in mc_comp4], textposition='top center', line=dict(color='#0ea5e9', width=3)))
    fig_e2.add_trace(go.Scatter(x=months4, y=mc_pg4, name='MC - Pagamento', mode='lines+markers+text', yaxis='y2', text=[round(v, 2) for v in mc_pg4], textposition='top center', line=dict(color='#16a34a', width=3)))
    fig_e2.add_trace(go.Scatter(x=months4, y=mc_venc4, name='MC - Vencimento', mode='lines+markers+text', yaxis='y2', text=[round(v, 2) for v in mc_venc4], textposition='top center', line=dict(color='#f59e0b', width=3)))
    fig_e2.update_traces(selector=dict(type='bar'), texttemplate='%{text:,.2f}', textfont=dict(size=9, color='#0f172a'))
    fig_e2.update_traces(selector=dict(type='scatter'), texttemplate='%{text:,.2f}%', textfont=dict(size=9, color='#0f172a'))
    fig_e2.update_layout(
        title='Receitas vs Margem de Contribuição (%) — por mês',
        template='plotly_white',
        separators='.,',
        uniformtext_minsize=8,
        uniformtext_mode='hide',
        margin=dict(l=30, r=50, t=70, b=50),
        height=_h(390),
        legend=dict(orientation='h', yanchor='bottom', y=1.02, xanchor='left', x=0),
        yaxis=dict(tickformat=',.2f', automargin=True),
        yaxis2=dict(overlaying='y', side='right', tickformat=',.2f', ticksuffix='%', automargin=True),
    )
    _apply_month_ticks(fig_e2, months4)

    saldo_pg_comp = [gv_pg4[i] - gv_comp4[i] for i in range(len(months4))]
    saldo_acum = []
    acc = 0.0
    for s in saldo_pg_comp:
        acc += s
        saldo_acum.append(acc)

    fig_e3 = go.Figure()
    fig_e3.add_trace(go.Bar(x=months4, y=saldo_pg_comp, name='Pagamento - Compra (GV)', marker_color='#334155', text=saldo_pg_comp, textposition='outside', cliponaxis=False))
    fig_e3.add_trace(go.Scatter(
        x=months4,
        y=saldo_acum,
        name='Endividamento acumulado',
        mode='lines+markers',
        line=dict(color='#dc2626', width=3),
        marker=dict(color='#dc2626', size=7),
    ))
    fig_e3.update_traces(selector=dict(type='bar'), texttemplate='%{text:,.2f}', textfont=dict(size=9, color='#0f172a'))
    fig_e3.update_traces(selector=dict(type='scatter'), texttemplate='%{text:,.2f}', textfont=dict(size=9, color='#0f172a'))
    fig_e3.update_layout(
        title='Relação de endividamento (Gastos Variáveis) — por mês',
        template='plotly_white',
        separators='.,',
        uniformtext_minsize=8,
        uniformtext_mode='hide',
        margin=dict(l=30, r=20, t=70, b=50),
        height=_h(380),
        legend=dict(orientation='h', yanchor='bottom', y=1.02, xanchor='left', x=0),
    )
    fig_e3.update_yaxes(tickformat=',.2f', automargin=True)
    _apply_month_ticks(fig_e3, months4)
    for xm, ym in zip(months4, saldo_acum):
        fig_e3.add_annotation(
            x=xm,
            y=ym,
            text=f"{ym:,.2f}",
            showarrow=False,
            yshift=10,
            font=dict(size=9, color='#000000'),
            bgcolor='rgba(255,255,255,0.92)',
            bordercolor='rgba(0,0,0,0.35)',
            borderwidth=1,
        )

    def _mc_media(rec_vals: list[float], gv_vals: list[float]) -> float:
        rec_t = float(sum(rec_vals))
        gv_t = float(sum(gv_vals))
        return (((rec_t - gv_t) / rec_t) * 100) if rec_t else 0.0

    mc_media_comp = round(_mc_media(rec4, gv_comp4), 2)
    mc_media_pgto = round(_mc_media(rec4, gv_pg4), 2)
    mc_media_venc = round(_mc_media(rec4, gv_venc4), 2)

    # Derived indicators (monthly): lucratividade e rentabilidade
    lucr = []
    rent = []
    for i, m in enumerate(months):
        receita = receita_only_m[i]
        resultado = resultado_m[i]
        gastos_tot = gastos_tot_m[i]
        lucr.append((resultado / receita) * 100 if receita else 0.0)
        rent.append((resultado / gastos_tot) * 100 if gastos_tot else 0.0)

    lucr_textpos = ['top center' if v >= 0 else 'bottom center' for v in lucr]
    rent_textpos = ['top center' if v >= 0 else 'bottom center' for v in rent]

    def _pct_axis_range(values: list[float]) -> list[float]:
        if not values:
            return [-1, 1]
        vmin = min(values)
        vmax = max(values)
        span = max(vmax - vmin, 8.0)
        pad = max(span * 0.14, 3.5)
        return [vmin - pad, vmax + pad]

    fig_lucr = go.Figure(data=[go.Scatter(
        x=months,
        y=lucr,
        mode='lines+markers+text',
        text=[round(v, 2) for v in lucr],
        textposition=lucr_textpos,
        cliponaxis=False,
    )])
    fig_lucr.update_traces(texttemplate='%{text:,.2f}%', textfont=dict(size=12, color='#111'))
    fig_lucr.update_layout(
        title='Lucratividade — por mês (%)',
        template='plotly_white',
        separators='.,',
        margin=dict(l=34, r=24, t=78, b=58),
        height=_h(320),
        yaxis=dict(range=_pct_axis_range(lucr)),
    )
    fig_lucr.update_yaxes(tickformat=",.2f", ticksuffix='%', automargin=True)
    fig_lucr.update_xaxes(automargin=True)
    _apply_month_ticks(fig_lucr, months)

    fig_rent = go.Figure(data=[go.Scatter(
        x=months,
        y=rent,
        mode='lines+markers+text',
        text=[round(v, 2) for v in rent],
        textposition=rent_textpos,
        cliponaxis=False,
    )])
    fig_rent.update_traces(texttemplate='%{text:,.2f}%', textfont=dict(size=12, color='#111'))
    fig_rent.update_layout(
        title='Rentabilidade — por mês (%)',
        template='plotly_white',
        separators='.,',
        margin=dict(l=34, r=24, t=78, b=58),
        height=_h(320),
        yaxis=dict(range=_pct_axis_range(rent)),
    )
    fig_rent.update_yaxes(tickformat=",.2f", ticksuffix='%', automargin=True)
    fig_rent.update_xaxes(automargin=True)
    _apply_month_ticks(fig_rent, months)

    p6_horizon = max(1, min(12, int(p6_horizon or 3)))
    p6_iterations = max(1000, min(50000, int(p6_iterations or 10000)))
    p6_margin_floor_v = _parse_optional_float(p6_margin_floor)
    if p6_margin_floor_v is None:
        p6_margin_floor_v = 12.0
    p6_target_revenue_v = _parse_optional_float(p6_target_revenue)
    if p6_target_revenue_v is None:
        p6_target_revenue_v = 0.0

    p6_paths_lines = int(p6_paths_lines or 10)
    if p6_paths_lines not in (10, 20, 50):
        p6_paths_lines = 10

    forecast = _monte_carlo_forecast(
        pagamentos_table,
        plano,
        horizon_months=p6_horizon,
        iterations=p6_iterations,
        paths_lines=p6_paths_lines,
    )
    forecast_error = ""
    forecast_cards = []
    forecast_scenarios = []
    forecast_sensitivity = []
    forecast_compare = None
    p6_runs_start_d = _parse_date(p6_runs_start)
    p6_runs_end_d = _parse_date(p6_runs_end)
    p6_runs_limit = int(p6_runs_limit or 10)
    if p6_runs_limit not in (10, 20, 50):
        p6_runs_limit = 10

    forecast_reliability = _backtest_reliability(pagamentos_table, plano)
    forecast_review_latest = _get_latest_backtest_review(business, plano)
    if forecast_review_latest:
        forecast_review_latest['created_at_br'] = _format_dt_br(forecast_review_latest.get('created_at'))
    p6_run_id_v = _parse_optional_int(p6_run_id)
    p6_profit_min_v = _parse_optional_float(p6_profit_min)
    p6_profit_max_v = _parse_optional_float(p6_profit_max)

    forecast_runs_recent = _get_recent_runs(
        business,
        plano,
        limit=p6_runs_limit,
        start=p6_runs_start_d,
        end=p6_runs_end_d,
        run_id=p6_run_id_v,
        profit_min=p6_profit_min_v,
        profit_max=p6_profit_max_v,
    )
    for row in forecast_runs_recent:
        row['created_at_br'] = _format_dt_br(row.get('created_at'))
    fig_forecast_profit = go.Figure()
    fig_forecast_tornado = go.Figure()
    fig_forecast_spaghetti = go.Figure()

    if forecast:
        revs = forecast['series']['revenues']
        margins = forecast['series']['margins']
        if p6_target_revenue_v <= 0:
            p6_target_revenue_v = forecast['revenue']['p50']

        prob_rev = (sum(1 for v in revs if v >= p6_target_revenue_v) / len(revs)) * 100 if revs else 0.0
        prob_margin_floor = (sum(1 for v in margins if v < p6_margin_floor_v) / len(margins)) * 100 if margins else 0.0

        forecast_cards = [
            ("Chance de bater meta de faturamento", f"{prob_rev:.1f}%"),
            ("Risco de margem abaixo do piso", f"{prob_margin_floor:.1f}%"),
            ("Lucro provável (P50)", f"R$ {_format_br(forecast['profit']['p50'])}"),
            ("Faixa lucro (P10–P90)", f"R$ {_format_br(forecast['profit']['p10'])} → R$ {_format_br(forecast['profit']['p90'])}"),
        ]

        forecast_scenarios = [
            ("Pessimista (P10)", forecast['revenue']['p10'], forecast['profit']['p10'], forecast['margin']['p10']),
            ("Base (P50)", forecast['revenue']['p50'], forecast['profit']['p50'], forecast['margin']['p50']),
            ("Otimista (P90)", forecast['revenue']['p90'], forecast['profit']['p90'], forecast['margin']['p90']),
        ]
        forecast_sensitivity = _build_sensitivity(forecast.get('assumptions', {}), p6_horizon)

        if (p6_execute or '').strip() == '1':
            prev = _get_previous_run_snapshot(business, plano)
            if prev:
                forecast_compare = {
                    "run_id": prev["run_id"],
                    "created_at": prev["created_at"],
                    "delta_revenue_p50": forecast['revenue']['p50'] - prev.get('revenue_p50', 0.0),
                    "delta_profit_p50": forecast['profit']['p50'] - prev.get('profit_p50', 0.0),
                    "delta_margin_p50": forecast['margin']['p50'] - prev.get('margin_p50', 0.0),
                }

            _persist_forecast_run(
                business=business,
                plano=plano,
                horizon=p6_horizon,
                iterations=p6_iterations,
                target_revenue=p6_target_revenue_v,
                margin_floor=p6_margin_floor_v,
                payload={
                    "revenue": forecast.get('revenue', {}),
                    "profit": forecast.get('profit', {}),
                    "margin": forecast.get('margin', {}),
                    "probabilities": {
                        "revenue_target_hit_pct": prob_rev,
                        "margin_below_floor_pct": prob_margin_floor,
                    },
                },
                sensitivity=forecast_sensitivity,
            )

        fig_forecast_profit = go.Figure()
        fig_forecast_profit.add_trace(go.Histogram(x=forecast['series']['profits'], nbinsx=35, marker_color='#2563eb', opacity=0.85, name='Distribuição do lucro'))
        fig_forecast_profit.update_layout(
            title='Distribuição de lucro (Monte Carlo)',
            template='plotly_white',
            separators='.,',
            margin=dict(l=30, r=20, t=60, b=40),
            height=_h(340),
            showlegend=False,
        )
        fig_forecast_profit.update_xaxes(tickformat=",.2f", automargin=True)
        fig_forecast_profit.update_yaxes(automargin=True)

        if forecast_sensitivity:
            labels = [x[1] for x in reversed(forecast_sensitivity)]
            impacts = [x[2] for x in reversed(forecast_sensitivity)]
            colors = ['#16a34a' if v >= 0 else '#dc2626' for v in impacts]
            fig_forecast_tornado = go.Figure()
            fig_forecast_tornado.add_trace(go.Bar(
                x=impacts,
                y=labels,
                orientation='h',
                marker_color=colors,
                text=[round(v, 2) for v in impacts],
                textposition='auto',
            ))
            fig_forecast_tornado.update_traces(texttemplate='%{text:,.2f}', textfont=dict(size=10, color='#111'))
            fig_forecast_tornado.update_layout(
                title='Tornado de sensibilidade (impacto no lucro P50)',
                template='plotly_white',
                separators='.,',
                margin=dict(l=60, r=20, t=60, b=40),
                height=_h(320),
                showlegend=False,
            )
            fig_forecast_tornado.update_xaxes(tickformat=",.2f", automargin=True)
            fig_forecast_tornado.update_yaxes(automargin=True)

        # Gráfico espaguete (amostra de trajetórias do lucro por mês)
        paths_x = forecast.get('series', {}).get('paths_x') or []
        profit_paths = forecast.get('series', {}).get('profit_paths') or []
        if paths_x and profit_paths:
            fig_forecast_spaghetti = go.Figure()
            for path in profit_paths:
                fig_forecast_spaghetti.add_trace(
                    go.Scatter(
                        x=paths_x,
                        y=path,
                        mode='lines',
                        line=dict(width=1, color='rgba(37,99,235,0.35)'),
                        hoverinfo='skip',
                        showlegend=False,
                    )
                )
            fig_forecast_spaghetti.update_layout(
                title='Lucro por mês — amostra de simulações',
                template='plotly_white',
                separators='.,',
                margin=dict(l=30, r=20, t=60, b=40),
                height=_h(340),
                showlegend=False,
            )
            fig_forecast_spaghetti.update_yaxes(tickformat=",.2f", automargin=True)
    else:
        forecast_error = "Dados insuficientes para previsão (mínimo de 3 meses consolidados)."

    # recarrega trilha para refletir o run recém-gravado (quando houver execução)
    forecast_runs_recent = _get_recent_runs(
        business,
        plano,
        limit=p6_runs_limit,
        start=p6_runs_start_d,
        end=p6_runs_end_d,
        run_id=p6_run_id_v,
        profit_min=p6_profit_min_v,
        profit_max=p6_profit_max_v,
    )
    for row in forecast_runs_recent:
        row['created_at_br'] = _format_dt_br(row.get('created_at'))

    return templates.TemplateResponse(
        template_name,
        {
            "request": request,
            "business": business,
            "business_name": ("GAM Asian Bar" if business.lower() in ('gam','gamasian','gamasianbar') else "Bar Rua Direita"),
            "plano": plano or "__ALL__",
            "page": page,
            # Página 1
            "p1_cards_start": p1_cards_start or (p1c_start.isoformat() if p1c_start else ""),
            "p1_cards_end": p1_cards_end or (p1c_end.isoformat() if p1c_end else ""),
            "p1_cards_preset": p1_cards_preset or "",
            "p1_start": p1_start or (p1_start_d.isoformat() if p1_start_d else ""),
            "p1_end": p1_end or (p1_end_d.isoformat() if p1_end_d else ""),
            # Página 2
            "p2_charts_start": p2_charts_start or (p2_start_d.isoformat() if p2_start_d else ""),
            "p2_charts_end": p2_charts_end or (p2_end_d.isoformat() if p2_end_d else ""),
            "p2_vel_start": p2_vel_start or (p2v_start_d.isoformat() if p2v_start_d else ""),
            "p2_vel_end": p2_vel_end or (p2v_end_d.isoformat() if p2v_end_d else ""),
            "p2_vel_preset": p2_vel_preset or "",
            # Página 3
            "p3_start": p3_start or (p3_start_d.isoformat() if p3_start_d else ""),
            "p3_end": p3_end or (p3_end_d.isoformat() if p3_end_d else ""),
            "p3_pe_mode": p3_pe_mode or 'total',
            "p4_start": p4_start or (p4_start_d.isoformat() if p4_start_d else ""),
            "p4_end": p4_end or (p4_end_d.isoformat() if p4_end_d else ""),
            "planos": planos,
            "cards": [
                ("Receita de vendas total", _format_br(receita_vendas)),
                ("Receitas não operacionais total", _format_br(receita_nao_op)),
                ("Receitas acumuladas", _format_br(receita_acum)),
                ("Gasto fixo total", _format_br(gasto_fixo)),
                ("Gasto variável total", _format_br(gasto_var)),
                ("Investimento total", _format_br(invest)),
                ("Gastos totais", _format_br(gastos_totais)),
            ],
            "fig_receitas": fig_receitas.to_html(include_plotlyjs="cdn", full_html=False),
            "fig_fixos": fig_fixos.to_html(include_plotlyjs=False, full_html=False),
            "fig_variaveis": fig_variaveis.to_html(include_plotlyjs=False, full_html=False),
            "fig_invest": fig_invest.to_html(include_plotlyjs=False, full_html=False),
            "fig_fixos_json": pio.to_json(fig_fixos),
            "fig_variaveis_json": pio.to_json(fig_variaveis),
            "fig_invest_json": pio.to_json(fig_invest),
            "p2_ctx_start": p2_charts_start or "",
            "p2_ctx_end": p2_charts_end or "",
            "fig_fixos_prov": fig_fixos_prov.to_html(include_plotlyjs=False, full_html=False),
            "fig_variaveis_prov": fig_variaveis_prov.to_html(include_plotlyjs=False, full_html=False),
            "fig_invest_prov": fig_invest_prov.to_html(include_plotlyjs=False, full_html=False),
            "fig_pe": fig_pe.to_html(include_plotlyjs=False, full_html=False),
            "fig_lucr": fig_lucr.to_html(include_plotlyjs=False, full_html=False),
            "fig_rent": fig_rent.to_html(include_plotlyjs=False, full_html=False),
            "fig_resultado": fig_resultado.to_html(include_plotlyjs=False, full_html=False),
            "fig_gauge_fixo": fig_gauge_fixo.to_html(include_plotlyjs=False, full_html=False),
            "fig_gauge_var": fig_gauge_var.to_html(include_plotlyjs=False, full_html=False),
            "fig_gauge_inv": fig_gauge_inv.to_html(include_plotlyjs=False, full_html=False),
            "fig_receita_margem": fig_receita_margem.to_html(include_plotlyjs=False, full_html=False),
            "fig_e1": fig_e1.to_html(include_plotlyjs=False, full_html=False),
            "fig_e2": fig_e2.to_html(include_plotlyjs=False, full_html=False),
            "fig_e3": fig_e3.to_html(include_plotlyjs=False, full_html=False),
            "mc_media_comp": _format_br(mc_media_comp),
            "mc_media_pgto": _format_br(mc_media_pgto),
            "mc_media_venc": _format_br(mc_media_venc),
            "p5_forecast_revenue": ("" if p5_forecast_revenue_v is None else _format_br(p5_forecast_revenue_v)),
            "p5_meta_variaveis_pct": _format_br(p5_meta_variaveis_pct_v),
            "p5_meta_fixos_pct": _format_br(p5_meta_fixos_pct_v),
            "p5_meta_invest_pct": _format_br(p5_meta_invest_pct_v),
            "p5_macro_rows": [
                {
                    "grupo": "Gastos Variáveis",
                    "pct": p5_meta_variaveis_pct_v,
                    "valor": (float(p5_forecast_revenue_v or 0.0) * p5_meta_variaveis_pct_v / 100.0),
                    "realizado_pago": p5_gv_pago,
                    "provisionado": p5_gv_prov,
                    "pago_mais_prov": p5_gv_pago + p5_gv_prov,
                },
                {
                    "grupo": "Gastos Fixos",
                    "pct": p5_meta_fixos_pct_v,
                    "valor": (float(p5_forecast_revenue_v or 0.0) * p5_meta_fixos_pct_v / 100.0),
                    "realizado_pago": p5_gf_pago,
                    "provisionado": p5_gf_prov,
                    "pago_mais_prov": p5_gf_pago + p5_gf_prov,
                },
                {
                    "grupo": "Investimentos",
                    "pct": p5_meta_invest_pct_v,
                    "valor": (float(p5_forecast_revenue_v or 0.0) * p5_meta_invest_pct_v / 100.0),
                    "realizado_pago": p5_inv_pago,
                    "provisionado": p5_inv_prov,
                    "pago_mais_prov": p5_inv_pago + p5_inv_prov,
                },
            ],
            "p5_contas_variaveis": _build_budget_account_rows(
                pagamentos_table,
                prov_table,
                'Gastos_Variaveis',
                plano,
                current_month_start,
                current_month_end,
                float(p5_forecast_revenue_v or 0.0) * p5_meta_variaveis_pct_v / 100.0,
            ),
            "p5_contas_fixos": _build_budget_account_rows(
                pagamentos_table,
                prov_table,
                'Gastos_Fixos',
                plano,
                current_month_start,
                current_month_end,
                float(p5_forecast_revenue_v or 0.0) * p5_meta_fixos_pct_v / 100.0,
            ),
            "p5_contas_invest": _build_budget_account_rows(
                pagamentos_table,
                prov_table,
                'Investimentos',
                plano,
                current_month_start,
                current_month_end,
                float(p5_forecast_revenue_v or 0.0) * p5_meta_invest_pct_v / 100.0,
            ),
            "p6_horizon": p6_horizon,
            "p6_iterations": p6_iterations,
            "p6_target_revenue": _format_br(p6_target_revenue_v),
            "p6_margin_floor": _format_br(p6_margin_floor_v),
            "p6_runs_start": p6_runs_start or "",
            "p6_runs_end": p6_runs_end or "",
            "p6_runs_limit": p6_runs_limit,
            "p6_paths_lines": p6_paths_lines,
            "p6_run_id": p6_run_id or "",
            "p6_profit_min": ("" if p6_profit_min_v is None else _format_br(p6_profit_min_v)),
            "p6_profit_max": ("" if p6_profit_max_v is None else _format_br(p6_profit_max_v)),
            "forecast_error": forecast_error,
            "forecast_cards": forecast_cards,
            "forecast_scenarios": forecast_scenarios,
            "forecast_sensitivity": forecast_sensitivity,
            "forecast_compare": forecast_compare,
            "forecast_reliability": forecast_reliability,
            "forecast_review_latest": forecast_review_latest,
            "forecast_runs_recent": forecast_runs_recent,
            "fig_forecast_profit": fig_forecast_profit.to_html(include_plotlyjs=False, full_html=False),
            "fig_forecast_tornado": fig_forecast_tornado.to_html(include_plotlyjs=False, full_html=False),
            "fig_forecast_spaghetti": fig_forecast_spaghetti.to_html(include_plotlyjs=False, full_html=False),
            "update_enabled": True,
            "update_requires_token": (not ALLOW_UNAUTH_UPDATE),
        },
    )
