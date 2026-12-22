"""
Almacén analítico — convierte todos los JSONs de la simulación en tablas DuckDB.

Tablas disponibles tras build():
  agentes          — cada agente creado (DNA, linaje, generación)
  trades           — cada operación ejecutada (fecha, ticker, P&L)
  portfolio_diario — valor de cartera por agente por día (de historial_trades)
  generaciones     — resultado de cada checkpoint (score, ROI, Sharpe, eliminado)
  decisiones       — resumen diario por agente (trades, tokens, memorias)
  investigaciones  — cada consulta investigar_mercado cacheada

Uso:
  python analytics/warehouse.py                  # construye/actualiza el .db
  python analytics/warehouse.py --query ejemplo  # corre queries de ejemplo
"""
from __future__ import annotations
import sys, json, argparse
from pathlib import Path as _P
sys.path.insert(0, str(_P(__file__).resolve().parents[1]))  # raíz del proyecto

from pathlib import Path
from datetime import datetime
import duckdb
import settings as cfg
from agents.llm import coste as coste_api

DB_PATH = cfg.MEMORY_DIR / "warehouse.duckdb"


# ── ETL principal ─────────────────────────────────────────────────────────────

def build(db_path: Path = DB_PATH, verbose: bool = True) -> duckdb.DuckDBPyConnection:
    """
    Lee todos los JSONs y construye/actualiza el warehouse.
    Idempotente: borra y reconstruye las tablas cada vez.
    """
    con = duckdb.connect(str(db_path))
    t0 = datetime.now()

    _build_agentes(con, verbose)
    _build_trades_y_portfolio(con, verbose)
    _build_generaciones(con, verbose)
    _build_decisiones(con, verbose)
    _build_investigaciones(con, verbose)

    elapsed = (datetime.now() - t0).total_seconds()
    if verbose:
        _print_summary(con, elapsed)

    return con


# ── Tabla: agentes ────────────────────────────────────────────────────────────

def _build_agentes(con, verbose):
    rows = []
    for path in (cfg.MEMORY_DIR / "agents").glob("*.json"):
        if "_portfolio" in path.name:
            continue
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            rows.append({
                "id":             d.get("id", ""),
                "nombre":         d.get("nombre", ""),
                "perfil_riesgo":  d.get("perfil_riesgo", ""),
                "estilo":         d.get("estilo", ""),
                "generacion":     int(d.get("generacion", 0)),
                "padre_a_id":     d.get("padre_a_id") or "",
                "padre_b_id":     d.get("padre_b_id") or "",
                "capital_inicial":float(d.get("capital_inicial", 1000)),
                "score_historico":json.dumps(d.get("score_historico", [])),
                "system_prompt":  d.get("system_prompt", "")[:500],
            })
        except Exception:
            continue

    con.execute("DROP TABLE IF EXISTS agentes")
    con.execute("""
        CREATE TABLE agentes (
            id TEXT PRIMARY KEY,
            nombre TEXT,
            perfil_riesgo TEXT,
            estilo TEXT,
            generacion INTEGER,
            padre_a_id TEXT,
            padre_b_id TEXT,
            capital_inicial DOUBLE,
            score_historico TEXT,
            system_prompt TEXT
        )
    """)
    if rows:
        con.executemany(
            "INSERT INTO agentes VALUES (?,?,?,?,?,?,?,?,?,?)",
            [[r[k] for k in ("id","nombre","perfil_riesgo","estilo","generacion",
                              "padre_a_id","padre_b_id","capital_inicial",
                              "score_historico","system_prompt")] for r in rows]
        )
    if verbose:
        print(f"  agentes:        {len(rows):>6} filas")


# ── Tabla: trades + portfolio_diario ──────────────────────────────────────────

def _build_trades_y_portfolio(con, verbose):
    trades_rows = []
    portfolio_rows = []

    for path in (cfg.MEMORY_DIR / "agents").glob("*_portfolio.json"):
        agente_id = path.stem.replace("_portfolio", "")
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue

        # Trades individuales
        for t in d.get("historial_trades", []):
            trades_rows.append({
                "agente_id": agente_id,
                "fecha":     t.get("fecha", ""),
                "ticker":    t.get("ticker", ""),
                "accion":    t.get("accion", ""),
                "precio":    float(t.get("precio", 0) or 0),
                "importe":   float(t.get("importe", t.get("ingreso", 0)) or 0),
                "pnl_pct":   float(t.get("pnl_pct", 0) or 0),
                "razon":     str(t.get("razon_agente", ""))[:200],
            })

        # Historial de valores (índice = día simulado)
        for i, valor in enumerate(d.get("historial_valores", [])):
            portfolio_rows.append({
                "agente_id": agente_id,
                "dia_idx":   i,
                "valor":     float(valor),
            })

    con.execute("DROP TABLE IF EXISTS trades")
    con.execute("""
        CREATE TABLE trades (
            agente_id TEXT,
            fecha TEXT,
            ticker TEXT,
            accion TEXT,
            precio DOUBLE,
            importe DOUBLE,
            pnl_pct DOUBLE,
            razon TEXT
        )
    """)
    if trades_rows:
        con.executemany(
            "INSERT INTO trades VALUES (?,?,?,?,?,?,?,?)",
            [[r[k] for k in ("agente_id","fecha","ticker","accion","precio","importe","pnl_pct","razon")]
             for r in trades_rows]
        )

    con.execute("DROP TABLE IF EXISTS portfolio_diario")
    con.execute("""
        CREATE TABLE portfolio_diario (
            agente_id TEXT,
            dia_idx INTEGER,
            valor DOUBLE
        )
    """)
    if portfolio_rows:
        con.executemany(
            "INSERT INTO portfolio_diario VALUES (?,?,?)",
            [[r["agente_id"], r["dia_idx"], r["valor"]] for r in portfolio_rows]
        )

    if verbose:
        print(f"  trades:         {len(trades_rows):>6} filas")
        print(f"  portfolio_diario:{len(portfolio_rows):>5} filas")


# ── Tabla: generaciones ───────────────────────────────────────────────────────

def _build_generaciones(con, verbose):
    rows = []
    for path in sorted((cfg.MEMORY_DIR / "generations").glob("*.json")):
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            gen = int(d.get("generacion", 0))
            fecha_ini = d.get("fecha_ini", "")
            fecha_fin = d.get("fecha_fin", "")
            for a in d.get("agentes", []):
                b = a.get("breakdown", {})
                rows.append({
                    "generacion":   gen,
                    "fecha_ini":    fecha_ini,
                    "fecha_fin":    fecha_fin,
                    "agente_id":    a.get("id", ""),
                    "nombre":       a.get("nombre", ""),
                    "perfil_riesgo":a.get("perfil_riesgo", ""),
                    "score":        float(a.get("score", 0)),
                    "roi":          float(b.get("roi", 0)),
                    "roi_anual":    float(b.get("roi_anual", 0)),
                    "sharpe":       float(b.get("sharpe", 0)),
                    "max_drawdown": float(b.get("max_drawdown", 0)),
                    "consistencia": float(b.get("consistencia", 0)),
                    "capital_final":float(b.get("capital_final", 0)),
                    "eliminado":    bool(a.get("eliminado", False)),
                    "feedback":     str(a.get("feedback", ""))[:300],
                })
        except Exception:
            continue

    con.execute("DROP TABLE IF EXISTS generaciones")
    con.execute("""
        CREATE TABLE generaciones (
            generacion INTEGER, fecha_ini TEXT, fecha_fin TEXT,
            agente_id TEXT, nombre TEXT, perfil_riesgo TEXT,
            score DOUBLE, roi DOUBLE, roi_anual DOUBLE,
            sharpe DOUBLE, max_drawdown DOUBLE, consistencia DOUBLE,
            capital_final DOUBLE, eliminado BOOLEAN, feedback TEXT
        )
    """)
    if rows:
        cols = ("generacion","fecha_ini","fecha_fin","agente_id","nombre","perfil_riesgo",
                "score","roi","roi_anual","sharpe","max_drawdown","consistencia",
                "capital_final","eliminado","feedback")
        con.executemany(
            f"INSERT INTO generaciones VALUES ({','.join('?'*len(cols))})",
            [[r[c] for c in cols] for r in rows]
        )
    if verbose:
        print(f"  generaciones:   {len(rows):>6} filas")


# ── Tabla: decisiones ─────────────────────────────────────────────────────────

def _build_decisiones(con, verbose):
    rows = []
    for path in sorted((cfg.DATA_DIR / "decisions").rglob("*.json")):
        fecha = path.stem
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            for agente_id, info in d.items():
                t = info.get("tokens", {})
                inp  = int(t.get("input",  0))
                out  = int(t.get("output", 0))
                # Coste estimado Haiku (precios Mayo 2025: $0.80/MTok in, $4/MTok out)
                coste = coste_api(cfg.BROKER_LLM, inp, out)
                rows.append({
                    "fecha":        fecha,
                    "agente_id":    agente_id,
                    "nombre":       info.get("nombre", ""),
                    "n_trades":     len(info.get("trades", [])),
                    "tickers":      ",".join(t["ticker"] for t in info.get("trades", []) if "ticker" in t),
                    "n_memorias":   len(info.get("memorias", [])),
                    "tokens_input": inp,
                    "tokens_output":out,
                    "coste_usd":    round(coste, 6),
                })
        except Exception:
            continue

    con.execute("DROP TABLE IF EXISTS decisiones")
    con.execute("""
        CREATE TABLE decisiones (
            fecha TEXT, agente_id TEXT, nombre TEXT,
            n_trades INTEGER, tickers TEXT, n_memorias INTEGER,
            tokens_input INTEGER, tokens_output INTEGER, coste_usd DOUBLE
        )
    """)
    if rows:
        cols = ("fecha","agente_id","nombre","n_trades","tickers","n_memorias",
                "tokens_input","tokens_output","coste_usd")
        con.executemany(
            f"INSERT INTO decisiones VALUES ({','.join('?'*len(cols))})",
            [[r[c] for c in cols] for r in rows]
        )
    if verbose:
        print(f"  decisiones:     {len(rows):>6} filas")


# ── Tabla: investigaciones ────────────────────────────────────────────────────

def _build_investigaciones(con, verbose):
    rows = []
    for path in sorted((cfg.DATA_DIR / "research").rglob("*.json")):
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            m = d.get("metricas", {})
            rows.append({
                "ticker":            d.get("ticker", ""),
                "hasta_fecha":       d.get("hasta_fecha", ""),
                "dias":              int(d.get("dias", 0)),
                "precio_actual":     float(m.get("precio_actual", 0)),
                "retorno_periodo":   float(m.get("retorno_periodo", 0)),
                "volatilidad_anual": float(m.get("volatilidad_anual", 0)),
                "max_precio":        float(m.get("max", 0)),
                "min_precio":        float(m.get("min", 0)),
                "drawdown_actual":   float(m.get("drawdown_actual", 0)),
                "ma20":              float(m.get("ma20", 0)),
                "ma50":              float(m.get("ma50", 0)),
                "tendencia":         str(m.get("tendencia", "")),
            })
        except Exception:
            continue

    con.execute("DROP TABLE IF EXISTS investigaciones")
    con.execute("""
        CREATE TABLE investigaciones (
            ticker TEXT, hasta_fecha TEXT, dias INTEGER,
            precio_actual DOUBLE, retorno_periodo DOUBLE, volatilidad_anual DOUBLE,
            max_precio DOUBLE, min_precio DOUBLE, drawdown_actual DOUBLE,
            ma20 DOUBLE, ma50 DOUBLE, tendencia TEXT
        )
    """)
    if rows:
        cols = ("ticker","hasta_fecha","dias","precio_actual","retorno_periodo",
                "volatilidad_anual","max_precio","min_precio","drawdown_actual",
                "ma20","ma50","tendencia")
        con.executemany(
            f"INSERT INTO investigaciones VALUES ({','.join('?'*len(cols))})",
            [[r[c] for c in cols] for r in rows]
        )
    if verbose:
        print(f"  investigaciones:{len(rows):>6} filas")


# ── Resumen ───────────────────────────────────────────────────────────────────

def _print_summary(con, elapsed):
    tablas = ["agentes","trades","portfolio_diario","generaciones","decisiones","investigaciones"]
    total = 0
    print(f"\nWarehouse listo en {elapsed:.1f}s  ({DB_PATH})")
    print("-" * 40)
    for t in tablas:
        try:
            n = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            total += n
        except Exception:
            n = 0
        print(f"  {t:<22} {n:>7} filas")
    print(f"  {'TOTAL':<22} {total:>7} filas")
    print()


# ── Queries de ejemplo ────────────────────────────────────────────────────────

QUERIES_EJEMPLO = {
    "top_agentes": """
        -- Top agentes por score promedio a lo largo de las generaciones
        SELECT nombre, perfil_riesgo,
               COUNT(*) AS checkpoints,
               ROUND(AVG(score), 3) AS score_medio,
               ROUND(AVG(roi)*100, 1) AS roi_medio_pct,
               ROUND(AVG(sharpe), 2) AS sharpe_medio,
               SUM(CASE WHEN eliminado THEN 1 ELSE 0 END) AS veces_eliminado
        FROM generaciones
        GROUP BY nombre, perfil_riesgo
        ORDER BY score_medio DESC
    """,
    "tickers_mas_investigados": """
        -- Tickers que los agentes investigan más
        SELECT ticker,
               COUNT(*) AS n_consultas,
               ROUND(AVG(retorno_periodo)*100, 1) AS retorno_medio_pct,
               COUNT(CASE WHEN tendencia='ALCISTA' THEN 1 END) AS veces_alcista,
               COUNT(CASE WHEN tendencia='BAJISTA' THEN 1 END) AS veces_bajista
        FROM investigaciones
        GROUP BY ticker
        ORDER BY n_consultas DESC
    """,
    "coste_por_agente": """
        -- Coste API estimado por agente
        SELECT nombre, agente_id,
               COUNT(*) AS dias_activos,
               SUM(tokens_input) AS total_tokens_in,
               SUM(tokens_output) AS total_tokens_out,
               ROUND(SUM(coste_usd), 4) AS coste_total_usd
        FROM decisiones
        GROUP BY nombre, agente_id
        ORDER BY coste_total_usd DESC
    """,
    "evolucion_por_gen": """
        -- Evolución del score promedio por generación y liga
        SELECT generacion, perfil_riesgo,
               COUNT(*) AS n_agentes,
               ROUND(AVG(score), 3) AS score_medio,
               ROUND(MAX(score), 3) AS mejor_score,
               ROUND(AVG(roi)*100, 1) AS roi_medio_pct
        FROM generaciones
        GROUP BY generacion, perfil_riesgo
        ORDER BY generacion, perfil_riesgo
    """,
    "tickers_de_ganadores": """
        -- Qué tickers compraron los agentes con score > 0.6
        SELECT t.ticker,
               t.accion,
               COUNT(*) AS n_ops,
               ROUND(AVG(t.pnl_pct), 2) AS pnl_medio_pct
        FROM trades t
        JOIN generaciones g ON t.agente_id = g.agente_id
        WHERE g.score > 0.6
          AND t.accion IN ('COMPRADO', 'VENDIDO_TOTAL')
        GROUP BY t.ticker, t.accion
        ORDER BY n_ops DESC
        LIMIT 20
    """,
}


def query(nombre: str, con: duckdb.DuckDBPyConnection | None = None):
    """Ejecuta una query de ejemplo y muestra el resultado."""
    if con is None:
        con = duckdb.connect(str(DB_PATH), read_only=True)
    sql = QUERIES_EJEMPLO.get(nombre)
    if not sql:
        print(f"Query '{nombre}' no existe. Disponibles: {list(QUERIES_EJEMPLO.keys())}")
        return
    print(f"\n=== {nombre} ===")
    print(con.execute(sql).df().to_string(index=False))


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Warehouse analitico de inversores-ia")
    parser.add_argument("--query", type=str, default=None,
                        help=f"Ejecutar query de ejemplo: {list(QUERIES_EJEMPLO.keys())}")
    parser.add_argument("--sql",   type=str, default=None,
                        help="SQL personalizado")
    args = parser.parse_args()

    print("Construyendo warehouse...")
    con = build(verbose=True)

    if args.query:
        for q in args.query.split(","):
            query(q.strip(), con)
    elif args.sql:
        print(con.execute(args.sql).df().to_string(index=False))
    else:
        print("Queries disponibles:")
        for nombre in QUERIES_EJEMPLO:
            print(f"  --query {nombre}")
        print("\nO escribe SQL directo con --sql 'SELECT ...'")
