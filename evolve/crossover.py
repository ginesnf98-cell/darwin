"""
Cruce de DNA entre agentes.

El crossover usa el modelo de REFLECTION_LLM (Opus por defecto) porque
generar un buen system_prompt hijo es la decisión más importante del sistema.
Un mal crossover produce una generación entera mediocre.

El hijo hereda:
  - system_prompt: generado por LLM combinando filosofías de ambos padres
  - parámetros cuantitativos: media ponderada por score (el mejor aporta más)
  - perfil_riesgo: mismo que los padres (los cruces son dentro de la misma liga)
  - memoria: vacía (empieza su propia historia)
  - capital: fresco (1000€ — los padres conservan su capital acumulado)
"""
from __future__ import annotations
import sys
from pathlib import Path as _P
sys.path.insert(0, str(_P(__file__).resolve().parents[1]))  # raíz del proyecto

import uuid
import settings as cfg
from evolve import sabiduria
from agents.dna import DNA
from agents.portfolio import Portfolio

from agents.ciego import Ciego
from agents.llm import llamar, texto_de


def cruzar(
    padre_a: DNA, resultado_a: dict,
    padre_b: DNA, resultado_b: dict,
    portfolio_a: "Portfolio | None" = None,
    portfolio_b: "Portfolio | None" = None,
    ciego: Ciego | None = None,
) -> DNA:
    """
    Genera un agente hijo combinando los mejores genes de ambos padres.

    resultado_a / resultado_b: dicts devueltos por judge.puntuar()
    portfolio_a / portfolio_b: opcionales — si se pasan, Opus ve el historial real de trades y memorias
    """
    assert padre_a.perfil_riesgo == padre_b.perfil_riesgo, \
        "Solo se cruzan agentes de la misma liga"

    score_a = resultado_a["score"]
    score_b = resultado_b["score"]
    peso_a  = score_a / (score_a + score_b + 1e-9)

    # Generar el nuevo system_prompt con Opus (ahora con historial real)
    nuevo_prompt = _generar_system_prompt(
        padre_a, resultado_a, padre_b, resultado_b,
        portfolio_a, portfolio_b, ciego,
    )

    # Parámetros cuantitativos: media ponderada por score
    hijo = DNA(
        id=f"{padre_a.nombre[:3].lower()}x{padre_b.nombre[:3].lower()}_g{padre_a.generacion+1}_{uuid.uuid4().hex[:6]}",
        nombre=f"{padre_a.nombre[:4]}{padre_b.nombre[:4]}",
        perfil_riesgo=padre_a.perfil_riesgo,
        estilo=f"{padre_a.estilo}+{padre_b.estilo}",
        sectores_fuertes=list(set(padre_a.sectores_fuertes + padre_b.sectores_fuertes)),
        horizonte=padre_a.horizonte if score_a >= score_b else padre_b.horizonte,

        max_posicion_pct  = _mezclar(padre_a.max_posicion_pct,   padre_b.max_posicion_pct,   peso_a),
        stop_loss_pct     = _mezclar(padre_a.stop_loss_pct,       padre_b.stop_loss_pct,       peso_a),
        cash_minimo_pct   = _mezclar(padre_a.cash_minimo_pct,     padre_b.cash_minimo_pct,     peso_a),
        max_activos_simultaneos = round(_mezclar(
            padre_a.max_activos_simultaneos,
            padre_b.max_activos_simultaneos,
            peso_a,
        )),

        system_prompt=nuevo_prompt,
        generacion=padre_a.generacion + 1,
        padre_a_id=padre_a.id,
        padre_b_id=padre_b.id,
        capital_inicial=cfg.CAPITAL_INICIAL,
        capital_actual=cfg.CAPITAL_INICIAL,
    )

    return hijo


def mutar(agente: DNA, resultado: dict, intensidad: float = 0.3,
          ciego: Ciego | None = None) -> DNA:
    """
    Mutación de un agente: ajusta su system_prompt para corregir debilidades
    manteniendo sus fortalezas. Usada cuando no hay suficientes padres para cruzar
    o cuando el agente estuvo cerca de la eliminación.

    intensidad: 0.0 = cambio mínimo, 1.0 = reescritura profunda
    """
    feedback = resultado.get("feedback", "sin feedback")
    breakdown = resultado.get("breakdown", {})

    nuevo_prompt = _generar_mutacion(agente, feedback, breakdown, intensidad, ciego)

    mutado = DNA(
        id=f"{agente.id}_mut_{uuid.uuid4().hex[:4]}",
        nombre=agente.nombre,
        perfil_riesgo=agente.perfil_riesgo,
        estilo=agente.estilo,
        sectores_fuertes=agente.sectores_fuertes,
        horizonte=agente.horizonte,
        max_posicion_pct=agente.max_posicion_pct,
        stop_loss_pct=agente.stop_loss_pct,
        cash_minimo_pct=agente.cash_minimo_pct,
        max_activos_simultaneos=agente.max_activos_simultaneos,
        system_prompt=nuevo_prompt,
        generacion=agente.generacion + 1,
        padre_a_id=agente.id,
        padre_b_id=None,
        capital_inicial=cfg.CAPITAL_INICIAL,
        capital_actual=cfg.CAPITAL_INICIAL,
    )
    return mutado


# ── Generación de prompts con LLM ─────────────────────────────────────────────

def _resumir_trades(portfolio: "Portfolio | None", max_trades: int = 8) -> str:
    """Extrae un resumen legible de los últimos trades del portfolio."""
    if portfolio is None:
        return "  (sin historial disponible)"
    ejecutados = [t for t in portfolio.historial_trades
                  if t.get("accion") not in ("RECHAZADO", "IGNORADO")]
    trades = ejecutados[-max_trades:]
    if not trades:
        return "  (ningún trade ejecutado en este período — estuvo en cash)"
    lineas = []
    for t in trades:
        fecha  = t.get("fecha", "?")
        accion = t.get("accion", "?").upper()
        ticker = t.get("ticker", "?")
        detalle = ""
        if "pct_capital_usado" in t:
            detalle = f" ({t['pct_capital_usado']:.0f}% cartera)"
        elif "pnl_pct" in t:
            detalle = f" (P&L {t['pnl_pct']:+.1f}%)"
        lineas.append(f"  {fecha}: {accion} {ticker}{detalle}")
    return "\n".join(lineas)


def _resumir_memorias(portfolio: "Portfolio | None", max_memos: int = 5) -> str:
    """Extrae las memorias más relevantes (alta relevancia primero)."""
    if portfolio is None:
        return "  (sin memorias)"
    memos = sorted(
        portfolio.memoria.entradas,
        key=lambda m: (m.relevancia, m.fecha),
        reverse=True,
    )[:max_memos]
    if not memos:
        return "  (ninguna memoria registrada)"
    lineas = []
    for m in memos:
        lineas.append(f"  [{m.fecha}] {m.tema}: {m.nota[:120]}")
    return "\n".join(lineas)


def _generar_system_prompt(
    padre_a: DNA, resultado_a: dict,
    padre_b: DNA, resultado_b: dict,
    portfolio_a: "Portfolio | None" = None,
    portfolio_b: "Portfolio | None" = None,
    ciego: Ciego | None = None,
) -> str:
    feedback_a  = resultado_a.get("feedback", "")
    breakdown_a = resultado_a.get("breakdown", {})
    feedback_b  = resultado_b.get("feedback", "")
    breakdown_b = resultado_b.get("breakdown", {})
    bm          = resultado_a.get("benchmark", {})

    trades_a   = _resumir_trades(portfolio_a)
    trades_b   = _resumir_trades(portfolio_b)
    memorias_a = _resumir_memorias(portfolio_a)
    memorias_b = _resumir_memorias(portfolio_b)

    # El mejor padre aporta más sabiduría al hijo
    mejor_padre = padre_a if resultado_a["score"] >= resultado_b["score"] else padre_b
    memorias_elite = _resumir_memorias(
        portfolio_a if mejor_padre is padre_a else portfolio_b,
        max_memos=8,
    )

    prompt = f"""Eres un arquitecto de estrategias de inversión evolutivo.
Tu tarea es crear la filosofía de un nuevo agente que combine las fortalezas
de dos padres y corrija sus debilidades, basándote en su comportamiento REAL.

PERFIL DE LIGA: {padre_a.perfil_riesgo.upper()}
BENCHMARK SPY buy&hold: {bm.get('roi',0):+.1%} (Sharpe {bm.get('sharpe',0):.2f})

=== PADRE A: {padre_a.nombre} (score {resultado_a['score']:.3f}) ===
Filosofía:
{padre_a.system_prompt}

Performance: {feedback_a}
ROI: {breakdown_a.get('roi',0):+.1%} | Sharpe: {breakdown_a.get('sharpe',0):.2f} | MaxDD: {breakdown_a.get('max_drawdown',0):.1%}
Capital final: ${breakdown_a.get('capital_final', 1000):.0f}

Trades reales ejecutados:
{trades_a}

Lecciones que aprendió (su memoria):
{memorias_a}

=== PADRE B: {padre_b.nombre} (score {resultado_b['score']:.3f}) ===
Filosofía:
{padre_b.system_prompt}

Performance: {feedback_b}
ROI: {breakdown_b.get('roi',0):+.1%} | Sharpe: {breakdown_b.get('sharpe',0):.2f} | MaxDD: {breakdown_b.get('max_drawdown',0):.1%}
Capital final: ${breakdown_b.get('capital_final', 1000):.0f}

Trades reales ejecutados:
{trades_b}

Lecciones que aprendió (su memoria):
{memorias_b}

=== LECCIONES DE ORO (del mejor padre — heredar al hijo) ===
{memorias_elite}

=== LIBRO DE SABIDURÍA (mejores lecciones de todas las generaciones anteriores) ===
{sabiduria.resumen(padre_a.perfil_riesgo)}

=== TU MISIÓN ===
Crea el system_prompt del agente hijo. Debe:
1. Preservar específicamente lo que funcionó (si un padre hizo trades rentables, ¿cuándo? ¿cómo?)
2. Corregir lo que falló (si estuvo en cash meses sin investigar → añadir regla explícita de acción)
3. Incorporar las lecciones de oro del mejor padre como reglas concretas
4. Ser MÁS ESPECÍFICO y ACCIONABLE que los padres — con umbrales numéricos claros
5. Incluir la instrucción de usar investigar_mercado al menos 1 vez cuando esté en cash >5 días
6. Mantener el perfil {padre_a.perfil_riesgo} y el horizonte apropiado

IMPORTANTE: Si algún padre estuvo en cash >30 días sin invertir, eso es un FALLO.
El hijo debe tener reglas explícitas que eviten la parálisis.

Responde SOLO con el nuevo system_prompt del hijo, comenzando con "Eres..."
Entre 300 y 500 palabras. Sé específico y accionable."""

    response = llamar(
        ciego,
        model=cfg.REFLECTION_LLM,
        max_tokens=800,
        messages=[{"role": "user", "content": prompt}],
    )
    return texto_de(response)


def _generar_mutacion(agente: DNA, feedback: str, breakdown: dict, intensidad: float,
                      ciego: Ciego | None = None) -> str:
    nivel = "profundamente" if intensidad > 0.6 else ("moderadamente" if intensidad > 0.3 else "ligeramente")

    prompt = f"""Eres un coach de inversión que ayuda a un inversor a mejorar su estrategia.

INVERSOR: {agente.nombre} (liga: {agente.perfil_riesgo})
Filosofía actual:
{agente.system_prompt}

Performance reciente:
{feedback}
ROI: {breakdown.get('roi',0):+.1%} | Sharpe: {breakdown.get('sharpe',0):.2f} | MaxDD: {breakdown.get('max_drawdown',0):.1%}

INSTRUCCIÓN: Revisa {nivel} la filosofía de inversión.
- Mantén lo que ha funcionado bien (indicado en las fortalezas del feedback)
- Corrige específicamente lo que ha fallado (indicado en los problemas del feedback)
- No cambies el perfil de riesgo ni el estilo base
- Sé más preciso en las reglas de entrada/salida

Responde SOLO con el system_prompt actualizado, comenzando con "Eres..."."""

    response = llamar(
        ciego,
        model=cfg.REFLECTION_LLM,
        max_tokens=700,
        messages=[{"role": "user", "content": prompt}],
    )
    return texto_de(response)


def _mezclar(val_a: float, val_b: float, peso_a: float) -> float:
    return val_a * peso_a + val_b * (1.0 - peso_a)


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    from agents.dna import crear_generacion_inicial

    agentes = crear_generacion_inicial()
    warren  = agentes[0]  # conservador
    ray     = agentes[1]  # conservador

    resultado_warren = {
        "score": 0.72,
        "feedback": "ROI +8.3% anual | Sharpe 1.45 | MaxDD 6.2% | Fortalezas: control drawdown excelente. Problemas: demasiado conservador en rallies, pierde alpha en tecno.",
        "breakdown": {"roi": 0.083, "sharpe": 1.45, "max_drawdown": 0.062},
        "benchmark": {"roi": 0.15, "disponible": True, "sharpe": 0.95},
    }
    resultado_ray = {
        "score": 0.68,
        "feedback": "ROI +6.1% anual | Sharpe 1.22 | MaxDD 8.1% | Fortalezas: diversificacion. Problemas: rebalanceo demasiado mecanico, pierde en tendencias fuertes.",
        "breakdown": {"roi": 0.061, "sharpe": 1.22, "max_drawdown": 0.081},
        "benchmark": {"roi": 0.15, "disponible": True, "sharpe": 0.95},
    }

    print("Generando hijo de Warren x Ray (Opus)...\n")
    hijo = cruzar(warren, resultado_warren, ray, resultado_ray)

    print(f"Hijo: {hijo.nombre} | Gen {hijo.generacion}")
    print(f"max_pos={hijo.max_posicion_pct:.0%} | stop={hijo.stop_loss_pct:.0%}")
    print("\nSystem prompt del hijo:")
    print("-" * 60)
    print(hijo.system_prompt[:500] + "...")
