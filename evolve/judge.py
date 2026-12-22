"""
Juez de los agentes inversores — 3 ligas separadas.

Cada liga tiene objetivos distintos y se puntúa de forma diferente.
Los agentes NO compiten entre ligas: un conservador con Sharpe 1.8 y ROI 7%
es excelente en su liga aunque un agresivo gane 40% en la misma época.

Ligas:
  conservador → preservar capital + batir inflación + Sharpe alto
  moderado    → batir a SPY buy&hold ajustado a riesgo
  agresivo    → máximo ROI, el riesgo es parte del juego

El juez también calcula el benchmark (SPY buy&hold) para el mismo período,
así el score es honesto: no puede "parecer bueno" en un bull market brutal.
"""
from __future__ import annotations
import sys
from pathlib import Path as _P
sys.path.insert(0, str(_P(__file__).resolve().parents[1]))  # raíz del proyecto

import numpy as np
from agents.dna import DNA
from agents.portfolio import Portfolio
from data.market_fetcher import cargar


# ── Constantes ────────────────────────────────────────────────────────────────

TRADING_DAYS_YEAR = 252
INFLACION_ANUAL   = 0.035   # 3.5% objetivo conservador mínimo
RISK_FREE_DAILY   = 0.02 / TRADING_DAYS_YEAR  # ~2% anual

# Filtros de eliminación automática (independientes del score)
ELIMINACION = {
    "conservador": {"max_drawdown": 0.20},   # pierde >20% en algún momento → fuera
    "moderado":    {"max_drawdown": 0.40},   # pierde >40% en algún momento → fuera
    "agresivo":    {"max_drawdown": 0.70},   # pierde >70% (capital < 300€ de los 1000) → fuera
}


# ── API pública ───────────────────────────────────────────────────────────────

def puntuar(dna: DNA, portfolio: Portfolio,
            fecha_inicio: str, fecha_fin: str, dias: int | None = None) -> dict:
    """
    Puntúa un agente en su liga.

    dias: sesiones de la generación. Un superviviente arrastra el historial de toda su
    vida; sin recortarlo se comparaba su retorno de varios trimestres con el SPY de uno.

    Retorna:
    {
      "score":      float,       # 0.0 a 1.0
      "feedback":   str,         # frase accionable para el crossover
      "breakdown":  dict,        # métricas individuales
      "eliminado":  bool,        # si superó el filtro de drawdown
      "benchmark":  dict,        # SPY buy&hold en el mismo periodo
    }
    """
    historial = portfolio.historial_valores
    if dias:
        historial = historial[-(dias + 1):]      # +1: el cierre anterior es la base
    if len(historial) < 10:
        return _resultado_vacio("historial insuficiente")

    valores = np.array(historial, dtype=float)
    metricas = _calcular_metricas(valores)
    benchmark = _calcular_benchmark_spy(fecha_inicio, fecha_fin)

    limite_dd = ELIMINACION[dna.perfil_riesgo]["max_drawdown"]
    eliminado = metricas["max_drawdown"] > limite_dd

    raw_score = _calcular_score(dna.perfil_riesgo, metricas, benchmark)

    # Coste de oportunidad del cash (mejora B del plan): estar en cash mientras
    # SPY sube penaliza; estar en cash mientras SPY cae premia.
    exposicion = portfolio.exposicion_media(ultimos=dias)
    ajuste_cash = ajuste_coste_oportunidad(dna.perfil_riesgo, exposicion, benchmark)
    raw_score = float(np.clip(raw_score + ajuste_cash, 0.0, 1.0))

    # Bonus por aprendizaje: premia agentes que mejoran generación a generación.
    # Un agente que pasa de 0.40→0.55 recibe +0.075 sobre su score crudo.
    # Máx 15 puntos (0.15) para evitar que un salto enorme de score 0 → 0.8 domine.
    bonus_aprendizaje = 0.0
    if dna.score_historico:
        score_anterior = dna.score_historico[-1]
        mejora = raw_score - score_anterior
        bonus_aprendizaje = float(np.clip(mejora * 0.5, 0.0, 0.15))

    score = float(np.clip(raw_score + bonus_aprendizaje, 0.0, 1.0))
    feedback = _generar_feedback(dna.perfil_riesgo, metricas, benchmark, eliminado)
    if abs(ajuste_cash) > 0.005:
        feedback += (f" [cash medio {1 - exposicion:.0%} con SPY {benchmark['roi']:+.1%}"
                     f" → ajuste {ajuste_cash:+.3f}]")
    if bonus_aprendizaje > 0.005:
        mejora_gen = raw_score - dna.score_historico[-1]
        feedback += f" [mejora generacional {mejora_gen:+.3f} → bonus +{bonus_aprendizaje:.3f}]"

    return {
        "score":     round(score, 4),
        "feedback":  feedback,
        "eliminado": eliminado,
        "breakdown": {
            "roi":              round(metricas["roi"],          4),
            "roi_anual":        round(metricas["roi_anual"],    4),
            "sharpe":           round(metricas["sharpe"],       3),
            "max_drawdown":     round(metricas["max_drawdown"], 4),
            "consistencia":     round(metricas["consistencia"], 3),
            "capital_final":    round(float(valores[-1]),       2),
            "score_raw":        round(raw_score,                4),
            "exposicion_media": round(exposicion, 3) if exposicion is not None else None,
            "ajuste_cash":      round(ajuste_cash,              4),
            "bonus_aprendizaje":round(bonus_aprendizaje,        4),
        },
        "benchmark": benchmark,
    }


# ── Métricas base ─────────────────────────────────────────────────────────────

def _calcular_metricas(valores: np.ndarray) -> dict:
    n_dias = len(valores)

    retornos = np.diff(valores) / valores[:-1]
    retornos = retornos[np.isfinite(retornos)]

    roi = (valores[-1] - valores[0]) / valores[0]
    roi_anual = (1 + roi) ** (TRADING_DAYS_YEAR / max(n_dias, 1)) - 1

    media   = retornos.mean()
    std_raw = retornos.std()
    # Evitar Sharpe absurdo cuando el agente estuvo 100% en cash (std ~ 0)
    if std_raw < 1e-7:
        sharpe = 0.0
    else:
        sharpe = (media - RISK_FREE_DAILY) / (std_raw + 1e-10) * np.sqrt(TRADING_DAYS_YEAR)

    peak      = np.maximum.accumulate(valores)
    drawdowns = (peak - valores) / (peak + 1e-10)
    max_dd    = float(drawdowns.max())

    consistencia = float((retornos > 0).mean())

    return {
        "roi":          float(roi),
        "roi_anual":    float(roi_anual),
        "sharpe":       float(sharpe),
        "max_drawdown": max_dd,
        "consistencia": consistencia,
        "n_dias":       n_dias,
    }


def _calcular_benchmark_spy(fecha_inicio: str, fecha_fin: str) -> dict:
    """SPY buy & hold en el mismo período."""
    try:
        df = cargar("SPY")
        rango = df[(df.index >= fecha_inicio) & (df.index <= fecha_fin)]
        if len(rango) < 2:
            return {"roi": 0.0, "roi_anual": 0.0, "disponible": False}
        v0, v1 = float(rango["Close"].iloc[0]), float(rango["Close"].iloc[-1])
        roi      = (v1 - v0) / v0
        n_dias   = len(rango)
        roi_anual = (1 + roi) ** (TRADING_DAYS_YEAR / max(n_dias, 1)) - 1

        retornos = rango["Close"].pct_change().dropna().values
        std      = retornos.std() + 1e-10
        sharpe   = (retornos.mean() - RISK_FREE_DAILY) / std * np.sqrt(TRADING_DAYS_YEAR)

        peak   = np.maximum.accumulate(rango["Close"].values)
        max_dd = float(((peak - rango["Close"].values) / (peak + 1e-10)).max())

        return {
            "roi":          round(float(roi),       4),
            "roi_anual":    round(float(roi_anual), 4),
            "sharpe":       round(float(sharpe),    3),
            "max_drawdown": round(max_dd,            4),
            "disponible":   True,
        }
    except Exception:
        return {"roi": 0.0, "roi_anual": 0.0, "disponible": False}


# ── Scoring por liga ──────────────────────────────────────────────────────────

def _calcular_score(perfil: str, m: dict, bm: dict) -> float:
    roi        = np.clip(m["roi"],          -1.0, 5.0)
    sharpe     = np.clip(m["sharpe"],       -3.0, 4.0)
    max_dd     = np.clip(m["max_drawdown"],  0.0, 1.0)
    consist    = np.clip(m["consistencia"],  0.0, 1.0)
    roi_anual  = m["roi_anual"]

    if perfil == "conservador":
        # Objetivo: preservar capital y batir inflación (3.5% anual)
        inflacion_bonus = np.clip((roi_anual - INFLACION_ANUAL) / 0.10, -1.0, 1.0)
        raw = (
            0.15 * _norm_roi(roi)
          + 0.45 * _norm_sharpe(sharpe)
          - 0.30 * max_dd
          + 0.10 * consist
          + 0.10 * inflacion_bonus * 0.5
        )

    elif perfil == "moderado":
        # Objetivo: batir a SPY buy&hold
        bm_roi = bm.get("roi", 0.0)
        alpha  = np.clip((roi - bm_roi) / max(abs(bm_roi) + 0.01, 0.01), -2.0, 2.0)
        raw = (
            0.35 * _norm_roi(roi)
          + 0.30 * _norm_sharpe(sharpe)
          - 0.20 * max_dd
          + 0.10 * consist
          + 0.15 * np.clip(alpha * 0.3, -0.3, 0.3)
        )

    else:  # agresivo
        # Objetivo: máximo ROI, el riesgo es el juego
        raw = (
            0.65 * _norm_roi(roi)
          + 0.15 * _norm_sharpe(sharpe)
          - 0.10 * max_dd
          + 0.10 * consist
        )

    return float(np.clip((raw + 1.0) / 2.0, 0.0, 1.0))


PESO_COSTE_OPORTUNIDAD = {"conservador": 0.15, "moderado": 0.25, "agresivo": 0.35}


def ajuste_coste_oportunidad(perfil: str, exposicion: float | None, bm: dict) -> float:
    """Ajuste del score por el dinero que se quedó en cash.

    cash 100% con SPY +8% en el trimestre → penalización; con SPY -8% → premio.
    El peso crece con la agresividad de la liga (a un agresivo se le exige estar invertido).
    """
    if exposicion is None or not bm.get("disponible"):
        return 0.0
    cash = 1.0 - float(np.clip(exposicion, 0.0, 1.0))
    peso = PESO_COSTE_OPORTUNIDAD.get(perfil, 0.25)
    return float(-peso * cash * np.tanh(bm["roi"] * 5.0))


def _norm_roi(roi: float) -> float:
    """Normaliza ROI a [-1, 1]. 100% retorno → ~0.76."""
    return float(np.tanh(roi * 1.5))


def _norm_sharpe(sharpe: float) -> float:
    """Normaliza Sharpe a [-1, 1]. Sharpe 2 → ~0.96."""
    return float(np.tanh(sharpe / 2.0))


# ── Feedback accionable ───────────────────────────────────────────────────────

def _generar_feedback(perfil: str, m: dict, bm: dict, eliminado: bool) -> str:
    partes = []

    roi_a = m["roi_anual"]
    partes.append(f"ROI {m['roi']:+.1%} ({roi_a:+.1%} anual)")
    partes.append(f"Sharpe {m['sharpe']:.2f}")
    partes.append(f"MaxDD {m['max_drawdown']:.1%}")
    partes.append(f"Dias+ {m['consistencia']:.0%}")

    if bm.get("disponible"):
        alpha = m["roi"] - bm["roi"]
        partes.append(f"vs SPY {alpha:+.1%}")

    resumen = " | ".join(partes)

    problemas = []
    if eliminado:
        problemas.append(f"ELIMINADO: drawdown {m['max_drawdown']:.1%} supera limite de liga")
    if m["sharpe"] < 0.3:
        problemas.append("volatilidad excesiva para los retornos obtenidos")
    if m["roi_anual"] < INFLACION_ANUAL and perfil == "conservador":
        problemas.append(f"no bate inflacion objetivo ({INFLACION_ANUAL:.1%})")
    if bm.get("disponible") and m["roi"] < bm["roi"] * 0.7 and perfil == "moderado":
        problemas.append(f"muy por debajo de SPY buy&hold ({bm['roi']:+.1%})")
    if m["consistencia"] < 0.40:
        problemas.append("demasiados dias en rojo")

    fortalezas = []
    if m["sharpe"] > 1.5:
        fortalezas.append("excelente ratio riesgo/retorno")
    if m["max_drawdown"] < 0.08 and perfil != "agresivo":
        fortalezas.append("control de drawdown sobresaliente")
    if bm.get("disponible") and m["roi"] > bm["roi"] * 1.3 and perfil in ("moderado","agresivo"):
        fortalezas.append(f"supera SPY claramente (+{m['roi']-bm['roi']:.1%})")
    if m["roi_anual"] > 0.20:
        fortalezas.append(f"retorno anual {m['roi_anual']:.1%} excepcional")

    if fortalezas:
        resumen += ". Fortalezas: " + ", ".join(fortalezas)
    if problemas:
        resumen += ". Problemas: " + ", ".join(problemas)

    return resumen


def _resultado_vacio(motivo: str) -> dict:
    return {
        "score":     0.0,
        "feedback":  f"Sin puntuacion: {motivo}",
        "eliminado": False,
        "breakdown": {},
        "benchmark": {"disponible": False},
    }


# ── Clasificación de generación ───────────────────────────────────────────────

def clasificar_generacion(
    agentes: list[DNA],
    portfolios: list[Portfolio],
    fecha_inicio: str,
    fecha_fin: str,
    dias: int | None = None,
) -> list[dict]:
    """
    Puntúa todos los agentes y devuelve resultados ordenados por liga y score.
    """
    resultados = []
    for agente, portfolio in zip(agentes, portfolios):
        resultado = puntuar(agente, portfolio, fecha_inicio, fecha_fin, dias)
        resultados.append({
            "agente":    agente,
            "portfolio": portfolio,
            "resultado": resultado,
        })

    # Ordenar por liga y luego por score descendente
    orden_liga = {"conservador": 0, "moderado": 1, "agresivo": 2}
    resultados.sort(key=lambda x: (
        orden_liga.get(x["agente"].perfil_riesgo, 9),
        -x["resultado"]["score"],
    ))

    return resultados


def imprimir_rankings(clasificacion: list[dict], generacion: int):
    """Imprime el ranking de la generación de forma legible."""
    print(f"\n{'='*65}")
    print(f"GENERACION {generacion} — RANKINGS")
    print(f"{'='*65}")

    liga_actual = None
    for item in clasificacion:
        agente = item["agente"]
        res    = item["resultado"]

        if agente.perfil_riesgo != liga_actual:
            liga_actual = agente.perfil_riesgo
            print(f"\n  LIGA {liga_actual.upper()}")
            print(f"  {'Agente':10s} {'Score':>7s} {'ROI':>8s} {'Sharpe':>7s} {'MaxDD':>7s}")
            print(f"  {'-'*45}")

        estado = "X" if res["eliminado"] else " "
        b = res["breakdown"]
        print(
            f"  [{estado}]{agente.nombre:9s} "
            f"{res['score']:>7.3f} "
            f"{b.get('roi',0):>+8.1%} "
            f"{b.get('sharpe',0):>7.2f} "
            f"{b.get('max_drawdown',0):>7.1%}"
        )

    bm = clasificacion[0]["resultado"]["benchmark"] if clasificacion else {}
    if bm.get("disponible"):
        print(f"\n  SPY buy&hold: ROI {bm['roi']:+.1%} | Sharpe {bm.get('sharpe',0):.2f} | MaxDD {bm.get('max_drawdown',0):.1%}")
    print(f"{'='*65}\n")


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("=== TEST JUEZ — simulando 252 dias de datos reales ===\n")

    from agents.dna import crear_generacion_inicial
    from agents.portfolio import Portfolio
    from data.market_fetcher import get_dia, get_trading_days

    agentes    = crear_generacion_inicial()
    portfolios = [Portfolio() for _ in agentes]
    dias       = get_trading_days("2020-01-02", "2021-01-04")[:252]

    # Simular: warren compra SPY el primer dia, el resto queda en cash
    warren    = agentes[0]
    p_warren  = portfolios[0]
    primer_dia = dias[0]
    precios_d1 = get_dia(primer_dia)["activos"]
    p_warren.ejecutar_dia(
        [{"ticker": "SPY", "accion": "comprar", "pct_capital": 0.80,
          "stop_loss_pct": 0.15, "razon": "test"}],
        precios_d1, primer_dia,
    )

    # Avanzar el historial de precios para todos los portfolios
    for fecha in dias[1:]:
        precios = get_dia(fecha)["activos"]
        for agente, portfolio in zip(agentes, portfolios):
            portfolio.ejecutar_dia([], precios, fecha)

    # Puntuar
    clasificacion = clasificar_generacion(agentes, portfolios, dias[0], dias[-1])
    imprimir_rankings(clasificacion, generacion=0)
