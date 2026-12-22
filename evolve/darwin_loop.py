"""
El loop de Darwin — simulación evolutiva completa.

Flujo:
  Para cada día de trading (2015-2025):
    1. Cada agente recibe datos reales T-1 (mercado + noticias)
    2. Decide trades (puede investigar cualquier activo)
    3. El motor ejecuta los trades a precios reales de cierre
    4. El agente actualiza su memoria

  Cada 63 días (checkpoint trimestral):
    1. Judge puntúa cada agente en su liga
    2. Bottom 25% de cada liga es eliminado
    3. Top 2 de cada liga se cruzan → 1 hijo nuevo por par
    4. Agentes cercanos a eliminación se mutan
    5. Se guarda la generación completa en disco

Estado persistente en memory/db.json — si el proceso se interrumpe,
retoma exactamente donde lo dejó.

Uso:
  python evolve/darwin_loop.py                   # corre todo
  python evolve/darwin_loop.py --dias 5          # solo 5 dias (test)
  python evolve/darwin_loop.py --desde 2018-01-01  # reanudar desde fecha
"""
from __future__ import annotations
import sys, json, time, argparse
from pathlib import Path as _P
sys.path.insert(0, str(_P(__file__).resolve().parents[1]))  # raíz del proyecto


import settings as cfg
from agents.dna import DNA, crear_generacion_inicial
from agents.portfolio import Portfolio
from agents.broker import decidir
from agents.ciego import Ciego
from agents.llm import get_gasto_acumulado
from data.market_fetcher import get_dia, get_dia_para_agente, get_trading_days
from data.news_fetcher import get_noticias_para_agente
from evolve.judge import clasificar_generacion, imprimir_rankings
from evolve.crossover import cruzar, mutar
from evolve import sabiduria

# ── Paths ─────────────────────────────────────────────────────────────────────
MEMORY_DIR  = cfg.MEMORY_DIR
AGENTS_DIR  = MEMORY_DIR / "agents"
ELITE_DIR   = MEMORY_DIR / "elite"
GENS_DIR    = MEMORY_DIR / "generations"
DB_PATH     = MEMORY_DIR / "db.json"

for d in (AGENTS_DIR, ELITE_DIR, GENS_DIR):
    d.mkdir(parents=True, exist_ok=True)

# ── Parámetros de evolución ───────────────────────────────────────────────────
DIAS_POR_GEN      = cfg.DIAS_POR_GEN        # 63 = 1 trimestre de trading
GUARDAR_CADA      = 10                       # guardar estado cada N días
ELIMINACION_PCT   = 0.25                     # eliminar bottom 25% de cada liga
MUTACION_UMBRAL   = 0.45                     # agentes con score < umbral se mutan


# ── Estado persistente ────────────────────────────────────────────────────────

def cargar_estado() -> dict | None:
    if not DB_PATH.exists():
        return None
    with open(DB_PATH, encoding="utf-8") as f:
        return json.load(f)

def guardar_estado(estado: dict, agentes: list[DNA], portfolios: list[Portfolio]):
    estado["ids_activos"] = [a.id for a in agentes]
    with open(DB_PATH, "w", encoding="utf-8") as f:
        json.dump(estado, f, ensure_ascii=False, indent=2)
    for agente, portfolio in zip(agentes, portfolios):
        agente.guardar(str(AGENTS_DIR))
        _guardar_portfolio(portfolio, agente.id)

def _guardar_portfolio(portfolio: Portfolio, agente_id: str):
    path = AGENTS_DIR / f"{agente_id}_portfolio.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(portfolio.to_dict(), f, ensure_ascii=False, indent=2)

def _cargar_portfolio(agente_id: str) -> Portfolio:
    path = AGENTS_DIR / f"{agente_id}_portfolio.json"
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return Portfolio.from_dict(json.load(f))
    return Portfolio()

def cargar_agentes_activos(estado: dict) -> tuple[list[DNA], list[Portfolio]]:
    agentes    = []
    portfolios = []
    for aid in estado.get("ids_activos", []):
        path = AGENTS_DIR / f"{aid}.json"
        if path.exists():
            agente = DNA.cargar(str(path))
            agentes.append(agente)
            portfolios.append(_cargar_portfolio(aid))
    return agentes, portfolios

def _inicializar_estado() -> tuple[dict, list[DNA], list[Portfolio]]:
    agentes    = crear_generacion_inicial()
    portfolios = [Portfolio() for _ in agentes]
    estado = {
        "generacion":          0,
        "fecha_inicio_sim":    cfg.SIM_START,
        "fecha_actual":        cfg.SIM_START,
        "dias_en_gen_actual":  0,
        "fecha_inicio_gen":    cfg.SIM_START,
        "ids_activos":         [a.id for a in agentes],
        "checkpoints":         [],
    }
    guardar_estado(estado, agentes, portfolios)
    print(f"Estado inicial creado: {len(agentes)} agentes, generacion 0")
    return estado, agentes, portfolios


# ── Simulación de un día ──────────────────────────────────────────────────────

def simular_dia(
    agente: DNA,
    portfolio: Portfolio,
    fecha: str,
    verbose: bool = False,
    ciego: Ciego | None = None,
) -> dict:
    """Ejecuta un día completo para un agente."""
    datos_t1   = get_dia_para_agente(fecha)
    noticias   = [] if ciego else get_noticias_para_agente(fecha)
    precios_t  = get_dia(fecha)["activos"]

    # Agente decide (con acceso a memoria + tool de investigación)
    try:
        trades = decidir(agente, datos_t1, noticias, portfolio, fecha, ciego)
    except Exception as e:
        if verbose:
            print(f"    [ERROR broker {agente.nombre}]: {e}")
        trades = []

    # Ejecutar trades a precios reales de cierre
    precios_cierre = {t: d["close"] for t, d in precios_t.items()}
    regimen = (datos_t1.get("regimen") or {}).get("estado")   # visto con datos de T-1
    ejecuciones = portfolio.ejecutar_dia(trades, precios_cierre, fecha,
                                         regimen=regimen, limites=agente)

    if verbose and ejecuciones:
        for e in ejecuciones:
            accion = e.get("accion", "")
            if accion not in ("RECHAZADO", "IGNORADO"):
                print(f"    {agente.nombre:8s}: {accion:15s} {e.get('ticker',''):6s}")

    return {"trades": len(trades), "ejecuciones": ejecuciones}


# ── Checkpoint de evolución ───────────────────────────────────────────────────

def ejecutar_checkpoint(
    agentes:    list[DNA],
    portfolios: list[Portfolio],
    estado:     dict,
    fecha_fin:  str,
    ciego:      Ciego | None = None,
) -> tuple[list[DNA], list[Portfolio]]:
    """
    Evalúa, elimina, cruza y muta. Retorna la nueva generación.
    """
    gen = estado["generacion"]
    fecha_ini = estado["fecha_inicio_gen"]

    print(f"\n{'#'*65}")
    print(f"  CHECKPOINT GEN {gen} | {fecha_ini} -> {fecha_fin}")
    print(f"{'#'*65}")

    clasificacion = clasificar_generacion(agentes, portfolios, fecha_ini, fecha_fin,
                                          dias=estado["dias_en_gen_actual"])
    imprimir_rankings(clasificacion, gen)

    # Guardar generación completa en disco
    _guardar_generacion(clasificacion, gen, fecha_ini, fecha_fin)

    # Libro de sabiduría común: lecciones de los mejores, antes de eliminar a nadie
    libro = sabiduria.actualizar(clasificacion, gen, fecha_fin)
    print(f"  Libro de sabiduría: {len(libro)} lecciones acumuladas")

    # Mover elite a su directorio
    mejores = sorted(clasificacion, key=lambda x: -x["resultado"]["score"])   # viene ordenada por liga
    for item in mejores[:3]:
        item["agente"].guardar(str(ELITE_DIR))

    # Evolución por liga
    nuevos_agentes:    list[DNA]      = []
    nuevos_portfolios: list[Portfolio] = []

    for liga in ("conservador", "moderado", "agresivo"):
        items_liga = [x for x in clasificacion if x["agente"].perfil_riesgo == liga]
        if not items_liga:
            continue

        n_total  = len(items_liga)
        n_elim   = max(1, round(n_total * ELIMINACION_PCT))
        n_elite  = n_total - n_elim

        supervivientes = items_liga[:n_elite]   # top performers
        eliminados     = items_liga[n_elite:]   # bottom

        print(f"\n  Liga {liga}: {n_elite} supervivientes, {n_elim} eliminados")

        # Supervivientes pasan a la siguiente generación con su portfolio
        for item in supervivientes:
            a = item["agente"]
            p = item["portfolio"]
            a.generacion += 1
            a.score_historico.append(item["resultado"]["score"])
            # Mutar si el score es bajo
            if item["resultado"]["score"] < MUTACION_UMBRAL and not item["resultado"]["eliminado"]:
                print(f"    Mutando {a.nombre} (score {item['resultado']['score']:.3f})...")
                a = mutar(a, item["resultado"], intensidad=0.3, ciego=ciego)
            nuevos_agentes.append(a)
            nuevos_portfolios.append(p)

        # Cruzar los dos mejores de la liga para generar 1 hijo nuevo
        if len(supervivientes) >= 2:
            mejor_a = supervivientes[0]
            mejor_b = supervivientes[1]
            print(f"    Cruzando {mejor_a['agente'].nombre} x {mejor_b['agente'].nombre}...")
            hijo = cruzar(
                mejor_a["agente"], mejor_a["resultado"],
                mejor_b["agente"], mejor_b["resultado"],
                portfolio_a=mejor_a["portfolio"],   # historial real de trades y memorias
                portfolio_b=mejor_b["portfolio"],
                ciego=ciego,
            )
            nuevos_agentes.append(hijo)
            nuevos_portfolios.append(Portfolio())
            print(f"    Hijo: {hijo.nombre} nacido")

        # Si había solo 1 superviviente, mutar al mejor de los eliminados (segundo chance)
        if len(supervivientes) == 1 and eliminados:
            segundo_chance = eliminados[0]
            print(f"    Segunda oportunidad para {segundo_chance['agente'].nombre} (mutacion fuerte)...")
            mutado = mutar(segundo_chance["agente"], segundo_chance["resultado"], intensidad=0.6, ciego=ciego)
            nuevos_agentes.append(mutado)
            nuevos_portfolios.append(Portfolio())

    estado["generacion"]         += 1
    estado["fecha_inicio_gen"]    = fecha_fin
    estado["dias_en_gen_actual"]  = 0
    estado["checkpoints"].append({
        "generacion": gen,
        "fecha_ini":  fecha_ini,
        "fecha_fin":  fecha_fin,
        "n_agentes":  len(agentes),
    })

    print(f"\n  Nueva generacion {estado['generacion']}: {len(nuevos_agentes)} agentes\n")
    return nuevos_agentes, nuevos_portfolios


def _guardar_generacion(clasificacion: list[dict], gen: int, fecha_ini: str, fecha_fin: str):
    data = {
        "generacion": gen,
        "fecha_ini":  fecha_ini,
        "fecha_fin":  fecha_fin,
        "agentes": [
            {
                "id":            item["agente"].id,
                "nombre":        item["agente"].nombre,
                "perfil_riesgo": item["agente"].perfil_riesgo,
                "score":         item["resultado"]["score"],
                "feedback":      item["resultado"]["feedback"],
                "breakdown":     item["resultado"]["breakdown"],
                "eliminado":     item["resultado"]["eliminado"],
            }
            for item in clasificacion
        ],
    }
    path = GENS_DIR / f"gen_{gen:03d}_{fecha_fin}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ── Loop principal ────────────────────────────────────────────────────────────

def run(max_dias: int | None = None, desde: str | None = None, verbose: bool = True,
        ciego: bool | None = None, semilla: int | None = None):
    """
    Corre la simulación. Retoma desde donde se dejó si existe estado.
    max_dias: limitar para tests (None = completo)
    desde: fecha de inicio (None = usar estado guardado o SIM_START)
    ciego: modo ciego (None = DARWIN_CIEGO). Al reanudar manda lo que diga el estado.
    """
    estado = cargar_estado()

    if estado is None or desde:
        if desde:
            estado = {
                "generacion": 0, "fecha_inicio_sim": desde,
                "fecha_actual": desde, "dias_en_gen_actual": 0,
                "fecha_inicio_gen": desde, "ids_activos": [], "checkpoints": [],
            }
            agentes    = crear_generacion_inicial()
            portfolios = [Portfolio() for _ in agentes]
            estado["ids_activos"] = [a.id for a in agentes]
        else:
            estado, agentes, portfolios = _inicializar_estado()
    else:
        print(f"Retomando simulacion desde {estado['fecha_actual']} (gen {estado['generacion']})")
        agentes, portfolios = cargar_agentes_activos(estado)
        if not agentes:
            estado, agentes, portfolios = _inicializar_estado()

    if "ciego" not in estado:
        activar = cfg.MODO_CIEGO if ciego is None else ciego
        empezada = estado["generacion"] > 0 or estado.get("dias_en_gen_actual", 0) > 0
        if activar and empezada:
            raise SystemExit("Esta simulación empezó en modo abierto. Usa otra carpeta: DARWIN_MEMORY=...")
        sem = cfg.SEMILLA_CIEGO if semilla is None else semilla
        estado["ciego"] = {"semilla": sem} if activar else None
    antifaz = (Ciego.desde_mercado(estado["ciego"]["semilla"], estado["fecha_inicio_sim"])
               if estado["ciego"] else None)
    print(f"Modo: {'CIEGO (semilla ' + str(estado['ciego']['semilla']) + ')' if antifaz else 'abierto'}")

    dias_totales = get_trading_days(estado["fecha_actual"], cfg.SIM_END)
    # fecha_actual ya se simuló: sin esto, cada reanudación repetía un día
    if estado["generacion"] > 0 or estado.get("dias_en_gen_actual", 0) > 0:
        dias_totales = [d for d in dias_totales if d > estado["fecha_actual"]]
    quedan_dias = bool(max_dias and len(dias_totales) > max_dias)
    if max_dias:
        dias_totales = dias_totales[:max_dias]

    print(f"\nSimulando {len(dias_totales)} dias | {len(agentes)} agentes activos")
    print(f"Desde: {dias_totales[0] if dias_totales else '?'} | Hasta: {dias_totales[-1] if dias_totales else '?'}\n")

    t0 = time.time()
    dias_en_gen = estado.get("dias_en_gen_actual", 0)
    gasto_previo = estado.get("gasto_usd", 0.0)  # gasto acumulado de sesiones anteriores

    for i, fecha in enumerate(dias_totales):
        gasto_total = gasto_previo + get_gasto_acumulado()

        # ── Control de gasto: parar si supera el límite ──────────────────────
        if gasto_total >= cfg.MAX_GASTO_USD:
            estado["pausada_por_gasto"] = True
            guardar_estado(estado, agentes, portfolios)
            print(f"\n[LIMITE DE GASTO] ${gasto_total:.2f} >= ${cfg.MAX_GASTO_USD:.2f}")
            print(f"Simulacion pausada en {fecha}. Reanuda con: python evolve/darwin_loop.py")
            break

        if verbose:
            elapsed = time.time() - t0
            rate = (i + 1) / (elapsed + 0.1)
            eta  = (len(dias_totales) - i - 1) / rate / 60
            print(f"[{i+1:4d}/{len(dias_totales)}] {fecha} | "
                  f"Gen {estado['generacion']} dia {dias_en_gen+1}/{DIAS_POR_GEN} | "
                  f"${gasto_total:.3f}/${cfg.MAX_GASTO_USD:.0f} | "
                  f"ETA {eta:.0f}min")

        # Simular el día para todos los agentes
        for agente, portfolio in zip(agentes, portfolios):
            simular_dia(agente, portfolio, fecha, verbose=verbose, ciego=antifaz)

        dias_en_gen += 1
        estado["fecha_actual"]        = fecha
        estado["dias_en_gen_actual"]  = dias_en_gen
        estado["gasto_usd"]           = round(gasto_previo + get_gasto_acumulado(), 4)

        # Guardar estado periódicamente
        if (i + 1) % GUARDAR_CADA == 0:
            guardar_estado(estado, agentes, portfolios)

        # Checkpoint trimestral
        if dias_en_gen >= DIAS_POR_GEN:
            agentes, portfolios = ejecutar_checkpoint(
                agentes, portfolios, estado, fecha, ciego=antifaz,
            )
            dias_en_gen = 0
            guardar_estado(estado, agentes, portfolios)

    else:
        estado["pausada_por_gasto"] = False
        estado["completa"] = not quedan_dias

    # Guardar estado final
    gasto_total = gasto_previo + get_gasto_acumulado()
    estado["gasto_usd"] = round(gasto_total, 4)
    guardar_estado(estado, agentes, portfolios)

    elapsed = time.time() - t0
    print(f"\nSesion terminada en {elapsed/60:.1f} min")
    print(f"Generacion final: {estado['generacion']}")
    print(f"Gasto total API:  ${gasto_total:.4f} USD")
    return estado, agentes, portfolios


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Darwin Loop — simulacion evolutiva de inversores")
    parser.add_argument("--dias",   type=int,  default=None,  help="Numero de dias a simular (default: todos)")
    parser.add_argument("--desde",  type=str,  default=None,  help="Fecha de inicio (YYYY-MM-DD)")
    parser.add_argument("--quiet",  action="store_true",      help="Menos output")
    parser.add_argument("--ciego",  action="store_true",      help="Oculta tickers, fechas y precios al modelo")
    parser.add_argument("--semilla", type=int, default=None,  help="Semilla de los alias del modo ciego")
    args = parser.parse_args()

    run(max_dias=args.dias, desde=args.desde, verbose=not args.quiet,
        ciego=True if args.ciego else None, semilla=args.semilla)
