#!/usr/bin/env python3
"""Data quality / divergence check for GAM/BRD dashboard database.

Goal: detect when a base was refreshed with a wrong source (e.g., Compra fed with Pagamento file)
by checking:
- volume (row count) vs previous snapshot
- % of non-null primary date column
- min/max dates
- presence of key tags

Snapshots are persisted in Postgres table dq_snapshots.

Run inside the app container (has deps) so it can use DATABASE_URL.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import create_engine, text


DATABASE_URL = os.environ.get("DATABASE_URL")
if not DATABASE_URL:
    raise SystemExit("DATABASE_URL env is required")

engine = create_engine(DATABASE_URL, pool_pre_ping=True)


@dataclass
class TableSpec:
    name: str
    primary_date_col: str
    required_tags: list[str]
    min_nonnull_pct: float


SPECS: list[TableSpec] = [
    TableSpec("pagamentos", "pgto_date", ["Receitas", "Gastos_Variaveis"], 0.60),
    TableSpec("pagamentos_gam", "pgto_date", ["Receitas", "Gastos_Variaveis"], 0.60),
    TableSpec("provisionamentos", "venc_date", ["Gastos_Variaveis"], 0.95),
    TableSpec("provisionamentos_gam", "venc_date", ["Gastos_Variaveis"], 0.95),
    TableSpec("compras", "comp_date", ["Gastos_Variaveis"], 0.70),
    TableSpec("compras_gam", "comp_date", ["Gastos_Variaveis"], 0.70),
]


def ensure_schema():
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS dq_snapshots (
                  id BIGSERIAL PRIMARY KEY,
                  created_at TIMESTAMPTZ NOT NULL,
                  tbl TEXT NOT NULL,
                  rows BIGINT NOT NULL,
                  min_date DATE,
                  max_date DATE,
                  nonnull_primary_pct NUMERIC(5,2) NOT NULL,
                  sum_valor NUMERIC(18,2) NOT NULL,
                  sum_abs_valor NUMERIC(18,2) NOT NULL,
                  tags_json JSONB NOT NULL,
                  notes TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_dq_snapshots_tbl_created_at ON dq_snapshots(tbl, created_at DESC);
                """
            )
        )


def snapshot_table(spec: TableSpec) -> dict[str, Any]:
    tbl = spec.name
    dc = spec.primary_date_col

    q = text(
        f"""
        SELECT
          COUNT(*)::bigint as rows,
          MIN({dc}) as min_date,
          MAX({dc}) as max_date,
          (SUM(CASE WHEN {dc} IS NOT NULL THEN 1 ELSE 0 END)::numeric / NULLIF(COUNT(*)::numeric,0) * 100.0) as nonnull_primary_pct,
          COALESCE(SUM(valor),0) as sum_valor,
          COALESCE(SUM(ABS(valor)),0) as sum_abs_valor
        FROM {tbl};
        """
    )

    q_tags = text(
        f"""
        SELECT tag, COUNT(*)::bigint as rows, COALESCE(SUM(valor),0) as sum_valor
        FROM {tbl}
        WHERE tag IS NOT NULL
        GROUP BY 1
        ORDER BY rows DESC
        LIMIT 50;
        """
    )

    with engine.connect() as conn:
        r = conn.execute(q).mappings().one()
        tags = []
        for x in conn.execute(q_tags).mappings().all():
            d = dict(x)
            # normaliza para JSON
            d["rows"] = int(d.get("rows") or 0)
            try:
                d["sum_valor"] = float(d.get("sum_valor") or 0)
            except Exception:
                d["sum_valor"] = 0.0
            tags.append(d)

    return {
        "tbl": tbl,
        "rows": int(r["rows"] or 0),
        "min_date": (r["min_date"].isoformat() if r["min_date"] else None),
        "max_date": (r["max_date"].isoformat() if r["max_date"] else None),
        "nonnull_primary_pct": float(r["nonnull_primary_pct"] or 0.0),
        "sum_valor": float(r["sum_valor"] or 0.0),
        "sum_abs_valor": float(r["sum_abs_valor"] or 0.0),
        "tags": tags,
    }


def prev_snapshot(tbl: str) -> dict[str, Any] | None:
    q = text(
        """
        SELECT created_at, rows, min_date, max_date, nonnull_primary_pct, sum_valor, sum_abs_valor, tags_json
        FROM dq_snapshots
        WHERE tbl = :tbl
        ORDER BY created_at DESC
        LIMIT 1;
        """
    )
    with engine.connect() as conn:
        row = conn.execute(q, {"tbl": tbl}).mappings().first()
        if not row:
            return None
        return {
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
            "rows": int(row["rows"]),
            "min_date": row["min_date"].isoformat() if row["min_date"] else None,
            "max_date": row["max_date"].isoformat() if row["max_date"] else None,
            "nonnull_primary_pct": float(row["nonnull_primary_pct"]),
            "sum_valor": float(row["sum_valor"]),
            "sum_abs_valor": float(row["sum_abs_valor"]),
            "tags": row["tags_json"],
        }


def insert_snapshot(snap: dict[str, Any], notes: str = ""):
    q = text(
        """
        INSERT INTO dq_snapshots(
          created_at, tbl, rows, min_date, max_date, nonnull_primary_pct, sum_valor, sum_abs_valor, tags_json, notes
        ) VALUES (
          :created_at, :tbl, :rows, :min_date, :max_date, :nonnull_primary_pct, :sum_valor, :sum_abs_valor, CAST(:tags_json AS jsonb), :notes
        );
        """
    )
    created_at = datetime.now(timezone.utc)
    params = {
        "created_at": created_at,
        "tbl": snap["tbl"],
        "rows": snap["rows"],
        "min_date": snap["min_date"],
        "max_date": snap["max_date"],
        "nonnull_primary_pct": round(snap["nonnull_primary_pct"], 2),
        "sum_valor": snap["sum_valor"],
        "sum_abs_valor": snap["sum_abs_valor"],
        "tags_json": json.dumps(snap["tags"], ensure_ascii=False),
        "notes": notes,
    }
    with engine.begin() as conn:
        conn.execute(q, params)


def tag_present(tags: list[dict[str, Any]], tag: str) -> bool:
    for t in tags:
        if str(t.get("tag")) == tag:
            return True
    return False


def check(spec: TableSpec, snap: dict[str, Any], prev: dict[str, Any] | None):
    alerts: list[str] = []

    if snap["rows"] <= 0:
        alerts.append("tabela ficou vazia (0 linhas)")

    if snap["nonnull_primary_pct"] < spec.min_nonnull_pct * 100:
        alerts.append(
            f"% de datas preenchidas em {spec.primary_date_col} caiu para {snap['nonnull_primary_pct']:.1f}% (mín esperado {spec.min_nonnull_pct*100:.0f}%)"
        )

    for rt in spec.required_tags:
        if not tag_present(snap["tags"], rt):
            alerts.append(f"TAG obrigatória ausente: {rt}")

    if prev and prev.get("rows"):
        delta = snap["rows"] - int(prev["rows"])
        pct = (delta / int(prev["rows"])) * 100.0
        if abs(pct) >= 40.0:
            alerts.append(f"volume mudou forte: {prev['rows']}→{snap['rows']} ({pct:+.0f}%)")

    return alerts


def main():
    ensure_schema()

    all_alerts: dict[str, list[str]] = {}

    for spec in SPECS:
        prev = prev_snapshot(spec.name)
        snap = snapshot_table(spec)
        alerts = check(spec, snap, prev)

        note = "OK" if not alerts else "ALERT"
        insert_snapshot(snap, notes=note)

        if alerts:
            all_alerts[spec.name] = alerts

    if not all_alerts:
        print("DQ_OK")
        return

    print("DQ_ALERT")
    for tbl, alerts in all_alerts.items():
        print(f"- {tbl}: " + "; ".join(alerts))


if __name__ == "__main__":
    main()
