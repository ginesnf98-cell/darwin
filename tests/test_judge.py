import numpy as np
import pytest

from agents.dna import crear_generacion_inicial
from agents.portfolio import Portfolio
from evolve import judge


@pytest.fixture
def benchmark(monkeypatch):
    def fijar(roi):
        monkeypatch.setattr(judge, "_calcular_benchmark_spy",
                            lambda a, b: {"roi": roi, "roi_anual": roi * 4, "sharpe": 1.0,
                                          "max_drawdown": 0.05, "disponible": True})
    return fijar


def _agente(perfil):
    return next(a for a in crear_generacion_inicial() if a.perfil_riesgo == perfil)


def _portfolio_en_cash(dias=63):
    p = Portfolio(capital_inicial=1000)
    for i in range(dias):
        p.ejecutar_dia([], {"SPY": 100.0}, f"2020-01-{i:02d}")
    return p


def test_ajuste_coste_oportunidad_signos():
    bull = {"roi": 0.08, "disponible": True}
    bear = {"roi": -0.08, "disponible": True}
    assert judge.ajuste_coste_oportunidad("agresivo", 0.0, bull) < 0     # cash en subida: castigo
    assert judge.ajuste_coste_oportunidad("agresivo", 0.0, bear) > 0     # cash en caída: premio
    assert judge.ajuste_coste_oportunidad("agresivo", 1.0, bull) == 0    # todo invertido: nada
    assert judge.ajuste_coste_oportunidad("agresivo", None, bull) == 0   # sin datos: nada
    assert judge.ajuste_coste_oportunidad("agresivo", 0.0, {"disponible": False}) == 0


def test_ajuste_pesa_mas_en_liga_agresiva():
    bull = {"roi": 0.08, "disponible": True}
    assert (judge.ajuste_coste_oportunidad("agresivo", 0.0, bull)
            < judge.ajuste_coste_oportunidad("conservador", 0.0, bull))


def test_ninis_puntuan_peor_en_mercado_alcista(benchmark):
    agente = _agente("agresivo")
    benchmark(0.08)
    en_alza = judge.puntuar(agente, _portfolio_en_cash(), "2020-01-01", "2020-03-31")
    benchmark(-0.08)
    en_caida = judge.puntuar(agente, _portfolio_en_cash(), "2020-01-01", "2020-03-31")
    assert en_alza["score"] < en_caida["score"]
    assert en_alza["breakdown"]["exposicion_media"] == 0
    assert "cash medio 100%" in en_alza["feedback"]


def test_sharpe_cero_si_siempre_en_cash():
    m = judge._calcular_metricas(np.full(30, 1000.0))
    assert m["sharpe"] == 0.0 and m["max_drawdown"] == 0.0


def test_drawdown_y_eliminacion(benchmark):
    benchmark(0.0)
    agente = _agente("conservador")                                   # límite 20 %
    p = Portfolio(capital_inicial=1000)
    p.ejecutar_dia([{"ticker": "SPY", "accion": "comprar", "pct_capital": 0.95}],
                   {"SPY": 100.0}, "d0")
    for i, precio in enumerate([100, 95, 80, 70, 72, 75, 76, 77, 78, 79, 80]):
        p.ejecutar_dia([], {"SPY": float(precio)}, f"d{i+1}")
    r = judge.puntuar(agente, p, "a", "b")
    assert r["eliminado"] is True
    assert r["breakdown"]["max_drawdown"] > 0.20
