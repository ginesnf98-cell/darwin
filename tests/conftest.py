"""Los tests no tocan red, API ni las carpetas reales: mercado sintético y cliente falso."""
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

_TMP = Path(tempfile.mkdtemp(prefix="darwin-tests-"))
os.environ["DARWIN_DATA"] = str(_TMP / "cache")
os.environ["DARWIN_MEMORY"] = str(_TMP / "memory")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402

import settings as cfg  # noqa: E402
from data.market_fetcher import _safe_name  # noqa: E402


@pytest.fixture(scope="session")
def mercado():
    """Un año y medio de precios sintéticos para los activos del proyecto."""
    fechas = pd.bdate_range("2015-01-02", periods=400)
    for i, ticker in enumerate(cfg.ACTIVOS):
        rng = np.random.default_rng(i)
        if ticker == "^VIX":
            close = np.clip(18 + np.cumsum(rng.normal(0, 0.8, len(fechas))), 10, 60)
        else:
            close = (57 + 31 * i) * np.exp(np.cumsum(rng.normal(0.0003, 0.01, len(fechas))))
        pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close,
                      "Volume": 1_000_000 + i}, index=fechas).to_csv(
            cfg.DATA_DIR / f"{_safe_name(ticker)}.csv")
    return fechas


class ClienteFalso:
    """Sustituye a anthropic.Anthropic: guarda lo que se envía y responde sin red.

    El agente investiga, vuelve a investigar mientras le dejen y luego compra.
    """

    def __init__(self):
        self.enviados = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.enviados.append({k: kw.get(k) for k in ("system", "messages", "tool_choice")})
        uso = SimpleNamespace(input_tokens=1000, output_tokens=100)
        prompt = str(kw["messages"][0]["content"])
        ticker = next((p.rstrip(":") for p in prompt.split() if p.startswith("INDICE_")), "SPY")

        if "tools" not in kw:                                   # cruce o mutación
            texto = f"Eres un hijo. Compra {ticker} en caídas."
        elif kw["tool_choice"]["type"] != "none":               # siempre quiere investigar más
            pedido = SimpleNamespace(type="tool_use", id=f"t{len(self.enviados)}",
                                     input={"ticker": ticker, "dias": 60})
            return SimpleNamespace(content=[pedido], stop_reason="tool_use", usage=uso)
        else:
            texto = json.dumps({
                "trades": [{"ticker": ticker, "accion": "comprar", "pct_capital": 0.1,
                            "stop_loss_pct": 0.1, "razon": "prueba"}],
                "memoria": [{"tipo": "patron", "tema": ticker, "relevancia": 3,
                             "nota": f"{ticker} aguanta la sesión {len(self.enviados)}"}]})
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=texto)],
                               stop_reason="end_turn", usage=uso)


@pytest.fixture
def cliente(monkeypatch):
    from agents import llm
    falso = ClienteFalso()
    monkeypatch.setattr(llm, "client", falso)
    llm.reset_gasto_acumulado()
    return falso


@pytest.fixture
def bucle(mercado, cliente, monkeypatch):
    """darwin_loop con estado limpio, sin noticias y generaciones cortas."""
    import shutil
    from evolve import darwin_loop as dl
    for d in (dl.AGENTS_DIR, dl.ELITE_DIR, dl.GENS_DIR):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
    dl.DB_PATH.unlink(missing_ok=True)
    monkeypatch.setattr(dl, "DIAS_POR_GEN", 12)
    monkeypatch.setattr(dl, "get_noticias_para_agente", lambda f: [
        {"sentimiento": 0.1, "titulo": "Titular del 2015-03-03", "fuente": "x.com"}])
    return dl
