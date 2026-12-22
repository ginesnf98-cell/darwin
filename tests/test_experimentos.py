import random

import numpy as np
import pandas as pd

import settings as cfg
from agents.ciego import Ciego
from experimentos import regla_panico as rp
from experimentos import sonda_reconocimiento as sr


def _series(valores, vix):
    idx = pd.bdate_range("2015-01-02", periods=len(valores))
    return pd.Series(valores, idx, dtype=float), pd.Series(vix, idx, dtype=float)


def test_la_senal_usa_datos_del_dia_anterior():
    spy, vix = _series([100, 100, 85, 85, 100], [15, 15, 40, 15, 15])
    assert rp.senal(spy, vix).tolist() == [False, False, False, True, False]


def test_contraste_detecta_efecto_y_no_lo_inventa():
    rng = np.random.default_rng(0)
    compra = np.zeros(1000, bool)
    compra[200:230] = compra[600:640] = True
    ruido = rng.normal(0, 0.01, 1000)
    assert rp.contraste(ruido + 0.05 * compra, compra, 500, rng) < 0.01
    ps = [rp.contraste(rng.normal(0, 0.01, 1000), compra, 200, rng) for _ in range(60)]
    assert 0.3 < np.mean(ps) < 0.7                      # sin efecto, p-valores uniformes


def test_rachas_cuenta_episodios_no_dias():
    c = np.zeros(300, bool)
    c[10:20] = c[25:30] = c[200:210] = True
    assert rp.rachas(c) == 2


def test_sonda_solo_el_modo_abierto_ensena_nombres_y_niveles(mercado):
    c = Ciego.desde_mercado(1, cfg.SIM_START)
    fecha, rng = "2015-09-01", random.Random(0)
    abierto = sr.ventana(fecha, "abierto", c, rng)
    ciego = sr.ventana(fecha, "ciego", c, rng)
    barajado = sr.ventana(fecha, "barajado", c, rng)
    assert "SPY" in abierto and "SPY" not in ciego
    assert ciego.count("cierre 100.00") == len(sr.ACTIVOS)
    l1, l2 = ciego.splitlines()[0].split()[4:], barajado.splitlines()[0].split()[4:]
    assert l1 != l2 and sorted(l1) == sorted(l2)


def test_sonda_puntua_bien():
    filas = [{"condicion": "ciego", "real": 2020, "dicho": d} for d in (2020, 2018, None, 2020)]
    r = sr.resumir(filas)["ciego"]
    assert (r["n"], r["sin_respuesta"], r["acierto"], r["error_medio_anios"]) == (3, 1, 0.667, 0.67)
    assert sr.leer_anio('Creo que {"anio": 2019, "confianza": 0.4}') == 2019
    lo, hi = sr.wilson(10, 100)
    assert 0.05 < lo < 0.10 < hi < 0.18
