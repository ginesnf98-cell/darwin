import json
import re

import settings as cfg
from agents.ciego import CLASES, Ciego

CIERRES = {t: 200.0 for ts in CLASES.values() for t in ts}
PROHIBIDOS = [t for t in cfg.ACTIVOS if t != "^VIX"]


def test_alias_biyectivo_y_reproducible():
    a, b, c = (Ciego(s, "2015-01-01", CIERRES) for s in (7, 7, 8))
    alias = [a.alias(t) for t in CIERRES]
    assert len(set(alias)) == len(alias)
    assert all(a.real(a.alias(t)) == t for t in CIERRES)
    assert alias == [b.alias(t) for t in CIERRES]
    assert alias != [c.alias(t) for t in CIERRES]
    assert a.real("AAPL") is None


def test_texto_enmascara_sin_romper_palabras_y_es_idempotente():
    c = Ciego(7, "2015-01-01", CIERRES)
    t = c.texto("El 2015-08-24 compré SPY y EURUSD=X; el DIARIO y XLFX siguen igual.")
    assert "2015" not in t and "SPY" not in t and "EURUSD" not in t
    assert "S0235" in t and "DIARIO" in t and "XLFX" in t
    assert c.texto(t) == t


def test_reescala_precios_sin_tocar_retornos():
    c = Ciego(7, "2015-01-01", CIERRES)
    assert c.precio("SPY", 200.0) == 100.0
    assert c.precio("SPY", 210.0) / c.precio("SPY", 200.0) == 210 / 200


def test_nada_real_sale_hacia_la_api(bucle, cliente):
    """La garantía del modo ciego, medida sobre todo lo que se envía en 2 generaciones."""
    bucle.run(max_dias=26, verbose=False, ciego=True, semilla=3)
    enviado = json.dumps(cliente.enviados, ensure_ascii=False, default=str)
    assert any("tools" not in m and "padre" in str(m).lower() for m in cliente.enviados)  # hubo cruces
    # Se compara contra listas cortas: un assert sobre todo el texto tarda minutos en fallar
    fugas = [t for t in PROHIBIDOS if re.search(rf"(?<!\w){re.escape(t)}(?!\w)", enviado)]
    fugas += re.findall(r"\b20[12]\d\b", enviado)[:5]              # años
    fugas += re.findall(r"\(\d{2}/\d{2}\)", enviado)[:5]           # fechas del calendario macro
    fugas += [p for p in ("Titular", " vol ") if p in enviado]      # noticias y volúmenes
    assert fugas == []


def test_en_ciego_se_opera_con_tickers_reales(bucle):
    _, _, carteras = bucle.run(max_dias=5, verbose=False, ciego=True)
    assert {t for p in carteras for t in p.posiciones} <= set(PROHIBIDOS)
    assert any(p.posiciones for p in carteras)
