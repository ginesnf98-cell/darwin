import pytest

from agents.portfolio import Portfolio, factor_stop


def test_compra_y_venta_respetan_el_cash():
    p = Portfolio(capital_inicial=1000, coste_bps=0)
    ej = p.ejecutar_dia([{"ticker": "SPY", "accion": "comprar", "pct_capital": 0.5}],
                        {"SPY": 100.0}, "2020-01-02")
    assert ej[0]["accion"] == "COMPRADO"
    assert p.cash == pytest.approx(500.0)
    assert p.posiciones["SPY"]["unidades"] == pytest.approx(5.0)

    ej = p.ejecutar_dia([{"ticker": "SPY", "accion": "vender", "pct_capital": 1.0}],
                        {"SPY": 110.0}, "2020-01-03")
    assert ej[0]["accion"] == "VENDIDO_TOTAL"
    assert "SPY" not in p.posiciones
    assert p.cash == pytest.approx(1050.0)


def test_no_se_puede_gastar_mas_cash_del_que_hay():
    p = Portfolio(capital_inicial=1000, coste_bps=0)
    p.ejecutar_dia([{"ticker": "SPY", "accion": "comprar", "pct_capital": 0.9},
                    {"ticker": "GLD", "accion": "comprar", "pct_capital": 0.9}],
                   {"SPY": 100.0, "GLD": 50.0}, "2020-01-02")
    assert p.cash >= 0


def test_orden_sin_precio_se_rechaza():
    p = Portfolio(capital_inicial=1000, coste_bps=0)
    ej = p.ejecutar_dia([{"ticker": "XYZ", "accion": "comprar", "pct_capital": 0.1}],
                        {"SPY": 100.0}, "2020-01-02")
    assert ej[0]["accion"] == "RECHAZADO"
    assert p.cash == 1000


def _con_posicion(stop=0.10):
    p = Portfolio(capital_inicial=1000, coste_bps=0)
    p.ejecutar_dia([{"ticker": "SPY", "accion": "comprar", "pct_capital": 0.5,
                     "stop_loss_pct": stop}], {"SPY": 100.0}, "2020-01-02")
    return p


def test_stop_loss_salta_en_regimen_neutro():
    p = _con_posicion(stop=0.10)
    ej = p.ejecutar_dia([], {"SPY": 89.0}, "2020-01-03")          # -11 %
    assert any(e["accion"] == "STOP_LOSS" for e in ej)


def test_stop_dinamico_da_holgura_en_bear():
    p = _con_posicion(stop=0.10)                                    # en BEAR → 15 %
    ej = p.ejecutar_dia([], {"SPY": 89.0}, "2020-01-03", regimen="BEAR")
    assert not any(e["accion"] == "STOP_LOSS" for e in ej)
    ej = p.ejecutar_dia([], {"SPY": 84.0}, "2020-01-06", regimen="BEAR")
    assert any(e["accion"] == "STOP_LOSS" for e in ej)


def test_stop_dinamico_aprieta_en_bull():
    p = _con_posicion(stop=0.10)                                    # en BULL → 8 %
    ej = p.ejecutar_dia([], {"SPY": 91.0}, "2020-01-03", regimen="BULL")
    assert any(e["accion"] == "STOP_LOSS" for e in ej)


def test_factor_stop_desconocido_es_neutro():
    assert factor_stop(None) == 1.0
    assert factor_stop("RARO") == 1.0


def test_exposicion_media():
    p = Portfolio(capital_inicial=1000, coste_bps=0)
    assert p.exposicion_media() is None
    p.ejecutar_dia([], {"SPY": 100.0}, "2020-01-02")               # 100 % cash
    p.ejecutar_dia([{"ticker": "SPY", "accion": "comprar", "pct_capital": 0.5}],
                   {"SPY": 100.0}, "2020-01-03")                    # ~50 % invertido
    assert p.exposicion_media() == pytest.approx(0.25, abs=0.01)


def test_serializacion_ida_y_vuelta_y_estados_antiguos():
    p = _con_posicion()
    d = p.to_dict()
    q = Portfolio.from_dict(d)
    assert q.cash == p.cash and q.historial_cash == p.historial_cash
    d.pop("historial_cash")                                         # estado guardado antes de la mejora
    assert Portfolio.from_dict(d).historial_cash == []
