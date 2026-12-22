"""
¿La regla que escribió el mejor agente vale algo fuera del periodo donde la encontró?

El agente anotó en su memoria: comprar SPY solo en pánicos (VIX > 23 y caída > 10 %).
Aquí se prueba como señal, sin LLM ni coste de API:

  1. Señal con datos de T-1: VIX > 23 y SPY más de un 10 % por debajo de su máximo de 252 sesiones.
  2. Retorno de SPY a 21, 63, 126 y 252 sesiones, comprando al cierre de T.
  3. Comparación con comprar cualquier día.
  4. Contraste por desplazamiento circular: se gira la serie de señales al azar, lo que
     conserva sus rachas. Barajar días sueltos daría significación falsa, porque los
     pánicos vienen agrupados.

Los tramos separan el periodo donde nació la regla (enero de 2015 a marzo de 2016) de
lo que hay antes y después. El tramo anterior es el más limpio: 15 años con dos grandes
crisis que no influyeron en la regla.

  python experimentos/regla_panico.py                  # S&P 500 y VIX de Yahoo, 1999–hoy
  python experimentos/regla_panico.py --fuente arch    # sin Yahoo: 1999–2018 (pip install arch)
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pandas as pd

INICIO = "1999-01-01"
TRAMOS = {
    "antes (2000-2014)":           ("2000-01-01", "2015-01-01"),
    "donde nació (2015-mar 2016)": ("2015-01-01", "2016-04-01"),
    "después (abr 2016-)":         ("2016-04-01", "2100-01-01"),
}
VIX_CSV = "https://raw.githubusercontent.com/datasets/finance-vix/main/data/vix-daily.csv"
HORIZONTES = (21, 63, 126, 252)


def senal(spy: pd.Series, vix: pd.Series, umbral_vix: float = 23.0, caida: float = 0.10) -> pd.Series:
    """True los días T en que la regla compra, decidida con datos de T-1."""
    vix = vix.reindex(spy.index).ffill()
    drawdown = 1 - spy / spy.rolling(252, min_periods=1).max()
    return ((vix > umbral_vix) & (drawdown > caida)).shift(1, fill_value=False)


def contraste(retornos: np.ndarray, compra: np.ndarray, n: int, rng) -> float:
    """p-valor de una cola: P(giro al azar ≥ observado)."""
    observado = retornos[compra].mean()
    giros = rng.integers(1, len(compra), size=n)
    medias = np.array([retornos[np.roll(compra, g)].mean() for g in giros])
    return float((1 + (medias >= observado).sum()) / (n + 1))


def rachas(compra: np.ndarray, separacion: int = 21) -> int:
    """Episodios de pánico distintos: señales separadas más de `separacion` sesiones."""
    dias = np.flatnonzero(compra)
    return int(1 + (np.diff(dias) > separacion).sum()) if len(dias) else 0


def cargar_series(fuente: str) -> tuple[pd.Series, pd.Series]:
    """S&P 500 (índice, sin dividendos) y VIX, a cierre diario."""
    if fuente == "arch":
        import arch.data.sp500
        sp = arch.data.sp500.load()["Adj Close"].dropna()
        v = pd.read_csv(VIX_CSV, index_col="DATE", parse_dates=True)["CLOSE"]
        return sp, v
    import yfinance as yf
    series = []
    for t in ("^GSPC", "^VIX"):
        c = yf.Ticker(t).history(start=INICIO, auto_adjust=False)["Close"].dropna()
        if c.empty:
            raise SystemExit(f"Yahoo no devolvió datos de {t}. Prueba con --fuente arch.")
        c.index = pd.to_datetime(c.index.date)
        series.append(c)
    return series[0], series[1]


def evaluar(spy: pd.Series, vix: pd.Series, n: int = 5000, semilla: int = 0) -> dict:
    s = senal(spy, vix)
    out = {}
    for nombre, (desde, hasta) in TRAMOS.items():
        tramo = (spy.index >= desde) & (spy.index < hasta)
        rng = np.random.default_rng(semilla)
        filas = {}
        for h in HORIZONTES:
            futuro = spy.shift(-h) / spy - 1
            ok = tramo & futuro.notna().to_numpy()
            r, c = futuro.to_numpy()[ok], s.to_numpy()[ok]
            if not len(r):
                continue
            f = {"dias_senal": int(c.sum()), "episodios": rachas(c),
                 "media_cualquier_dia": round(float(r.mean()), 4)}
            if c.sum():
                f |= {"media_regla": round(float(r[c].mean()), 4),
                      "peor_regla": round(float(r[c].min()), 4),
                      "p_valor": round(contraste(r, c, n, rng), 4)}
            filas[h] = f
        out[nombre] = filas
    return out


def tabla(res: dict) -> str:
    """Resultado en Markdown."""
    lineas = [f"S&P 500, {res['desde']} a {res['hasta']} ({res['fuente']})", "",
              "| Tramo | Horizonte | Regla | Cualquier día | Peor caso | p | Días (episodios) |",
              "|---|---|---|---|---|---|---|"]
    for tramo, filas in res["resultado"].items():
        for h, f in filas.items():
            regla = (f"{f['media_regla']:+.1%} | {f['media_cualquier_dia']:+.1%} | {f['peor_regla']:+.1%} | {f['p_valor']:.3f}"
                     if "p_valor" in f else f"sin señal | {f['media_cualquier_dia']:+.1%} | | ")
            lineas.append(f"| {tramo} | {h} sesiones | {regla} | {f['dias_senal']} ({f['episodios']}) |")
    return "\n".join(lineas)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--fuente", choices=("yahoo", "arch"), default="yahoo")
    ap.add_argument("--salida", default="resultados/regla_panico.json")
    a = ap.parse_args()
    spy, vix = cargar_series(a.fuente)
    res = {"fuente": a.fuente, "desde": str(spy.index[0].date()), "hasta": str(spy.index[-1].date()),
           "resultado": evaluar(spy, vix)}
    Path(a.salida).parent.mkdir(parents=True, exist_ok=True)
    Path(a.salida).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(tabla(res))
