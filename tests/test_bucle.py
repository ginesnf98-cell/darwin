import json

import pandas as pd
import pytest

import settings as cfg
from agents import llm
from agents.dna import crear_generacion_inicial
from agents.portfolio import Portfolio
from data import market_fetcher as mf
from evolve import crossover, judge


def test_generacion_completa_con_cruces_y_memorias(bucle):
    """Antes fallaba: el cruce leía las memorias como dict y son EntradaMemoria."""
    estado, agentes, _ = bucle.run(max_dias=26, verbose=False)
    assert estado["generacion"] == 2 and len(agentes) == 8
    assert any(a.padre_b_id for a in agentes)


def test_reanudar_no_repite_dias(bucle):
    seguido, _, _ = bucle.run(max_dias=9, verbose=False)
    bucle.DB_PATH.unlink()
    bucle.run(max_dias=4, verbose=False)
    partido, _, carteras = bucle.run(max_dias=5, verbose=False)
    assert carteras[0].dias_simulados == 9
    assert partido["fecha_actual"] == seguido["fecha_actual"]      # si repite un día, va uno por detrás


def test_no_se_cambia_a_ciego_a_mitad(bucle):
    bucle.run(max_dias=3, verbose=False)
    estado = json.loads(bucle.DB_PATH.read_text())
    del estado["ciego"]                                 # estado de una versión anterior
    bucle.DB_PATH.write_text(json.dumps(estado))
    with pytest.raises(SystemExit):
        bucle.run(max_dias=3, verbose=False, ciego=True)


def test_el_tope_de_gasto_para_y_cuenta_los_cruces(bucle, cliente, monkeypatch):
    bucle.run(max_dias=13, verbose=False)
    brokers = sum("filosofía" not in str(e["messages"][0]["content"]).lower()
                  for e in cliente.enviados)
    assert len(cliente.enviados) > brokers
    assert llm.get_gasto_acumulado() > brokers * llm.coste(cfg.BROKER_LLM, 1000, 100)

    monkeypatch.setattr(cfg, "MAX_GASTO_USD", 0.0)
    estado, _, _ = bucle.run(max_dias=5, verbose=False)
    assert estado["pausada_por_gasto"] is True


def test_termina_marcada_como_completa(bucle, mercado, monkeypatch):
    monkeypatch.setattr(cfg, "SIM_END", str(mercado[6].date()))
    estado, _, _ = bucle.run(verbose=False)
    assert estado["completa"] is True


def test_agotadas_las_consultas_el_agente_tiene_que_decidir(bucle, cliente):
    _, _, carteras = bucle.run(max_dias=1, verbose=False)
    assert all(p.posiciones for p in carteras)          # antes: última petición sin respuesta → 0 trades
    assert cliente.enviados[2]["tool_choice"] == {"type": "none"}


def test_coste_de_modelo_desconocido_es_el_mas_caro():
    assert llm.coste("modelo-raro", 1_000_000, 0) == 5.0
    assert llm.coste("claude-haiku-4-5-20251001", 1_000_000, 1_000_000) == 6.0


def test_un_hueco_en_los_datos_nunca_se_rellena_con_el_futuro(mercado):
    path = cfg.DATA_DIR / "GLD.csv"
    original = path.read_text()
    try:
        df = pd.read_csv(path, index_col=0)
        viernes, lunes = "2015-03-06", "2015-03-09"
        jueves = df.loc[[i for i in df.index if i.startswith("2015-03-05")][0], "Close"]
        df.drop([i for i in df.index if i.startswith(viernes)]).to_csv(path)
        visto = mf.get_dia_para_agente(lunes)["activos"]["GLD"]["close"]
        assert visto == pytest.approx(round(jueves, 2))
        # caso trampa: el siguiente dato está más cerca que el anterior
        df.drop([i for i in df.index if i[:10] in ("2015-03-10", "2015-03-11")]).to_csv(path)
        lunes_c = df.loc[[i for i in df.index if i.startswith(lunes)][0], "Close"]
        assert mf.get_dia("2015-03-11")["activos"]["GLD"]["close"] == pytest.approx(round(lunes_c, 2))
    finally:
        path.write_text(original)


def test_el_juez_solo_mira_la_generacion_actual(monkeypatch):
    monkeypatch.setattr(judge, "_calcular_benchmark_spy", lambda a, b: {"roi": 0.0, "disponible": True})
    p = Portfolio(capital_inicial=1000)
    p.historial_valores = [1000.0 * 1.01 ** i for i in range(63)] + [1870.0] * 63     # subió y se paró
    p.historial_cash = [0.0] * 126
    agente = crear_generacion_inicial()[0]
    assert judge.puntuar(agente, p, "a", "b")["breakdown"]["roi"] > 0.8
    assert abs(judge.puntuar(agente, p, "a", "b", dias=63)["breakdown"]["roi"]) < 0.02


def test_los_genes_de_riesgo_se_cumplen():
    dna = crear_generacion_inicial()[0]                 # máx. 20 % por posición, cash ≥ 10 %
    p = Portfolio(capital_inicial=1000, coste_bps=0)
    orden = {"ticker": "SPY", "accion": "comprar", "pct_capital": 0.2}
    for i in range(3):                                  # insistir no salta el límite
        p.ejecutar_dia([orden], {"SPY": 100.0}, f"d{i}", limites=dna)
    assert p.posiciones["SPY"]["unidades"] * 100 <= 200.01
    for i in range(8):
        p.ejecutar_dia([{**orden, "ticker": f"T{i}"}], {"SPY": 100.0, **{f"T{j}": 10.0 for j in range(8)}},
                       f"e{i}", limites=dna)
    assert p.cash >= 99.9 and len(p.posiciones) <= dna.max_activos_simultaneos


def test_coste_por_operacion():
    p = Portfolio(capital_inicial=1000, coste_bps=10)
    p.ejecutar_dia([{"ticker": "SPY", "accion": "comprar", "pct_capital": 0.5}], {"SPY": 100.0}, "a")
    p.ejecutar_dia([{"ticker": "SPY", "accion": "vender", "pct_capital": 1.0}], {"SPY": 100.0}, "b")
    assert p.cash == pytest.approx(1000 - 500 * 0.002, abs=0.01)


def test_resumen_de_trades_para_el_cruce():
    p = Portfolio(capital_inicial=1000)
    p.ejecutar_dia([{"ticker": "SPY", "accion": "comprar", "pct_capital": 0.5},
                    {"ticker": "NOHAY", "accion": "comprar", "pct_capital": 0.5}], {"SPY": 100.0}, "a")
    texto = crossover._resumir_trades(p)
    assert "50% cartera" in texto and "NOHAY" not in texto
