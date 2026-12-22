"""
Modo ciego: oculta al modelo qué activos son y en qué fechas estamos.

Un LLM entrenado después de 2025 ya conoce lo que pasó entre 2015 y 2025
(parametric look-ahead bias). El modo ciego quita las pistas directas:

  - Tickers  → alias por clase de activo (SPY → INDICE_C), barajados con una semilla.
  - Fechas   → días desde el inicio de la simulación (2015-08-24 → S0235).
  - Precios  → reescalados a base 100 en el primer día (los retornos no cambian).
  - Noticias, volúmenes absolutos y fechas del calendario macro → fuera del prompt.

El motor (cartera, juez, almacén) sigue trabajando con datos reales; solo cambia
lo que cruza la frontera con la API. Todo pasa por `texto()`, así que se puede
probar que ningún ticker ni fecha real sale en un prompt.

Lo que NO oculta: los retornos y el nivel del VIX. Un -11 % en un día con VIX a 83
sigue siendo reconocible. Por eso existe `experimentos/sonda_reconocimiento.py`,
que mide cuánto reconoce el modelo en vez de suponerlo.
"""
from __future__ import annotations
import random
import re
from datetime import date

CLASES = {
    "INDICE":  ["SPY", "QQQ", "DIA", "IWM"],
    "BONO":    ["TLT", "IEF"],
    "MATERIA": ["GLD", "USO"],
    "DIVISA":  ["EURUSD=X"],
    "SECTOR":  ["XLF", "XLK", "XLE", "XLV"],
}
_FECHA = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


class Ciego:
    def __init__(self, semilla: int, inicio: str, primeros_cierres: dict[str, float]):
        self.semilla = semilla
        self.inicio = date.fromisoformat(inicio)
        self._factor = {t: 100.0 / c for t, c in primeros_cierres.items() if c}

        rng = random.Random(semilla)
        self._alias: dict[str, str] = {}
        for clase, tickers in CLASES.items():
            letras = list("ABCDEFGH"[:len(tickers)])
            rng.shuffle(letras)
            for t, letra in zip(tickers, letras):
                self._alias[t] = f"{clase}_{letra}"
        self._real = {a: t for t, a in self._alias.items()}
        # Los más largos primero; sin letras ni dígitos pegados a los lados
        partes = sorted(map(re.escape, self._alias), key=len, reverse=True)
        self._tickers = re.compile(r"(?<![\w^])(" + "|".join(partes) + r")(?!\w)")

    @classmethod
    def desde_mercado(cls, semilla: int, inicio: str) -> "Ciego":
        from data.market_fetcher import cargar
        cierres = {}
        for t in (t for ts in CLASES.values() for t in ts):
            try:
                df = cargar(t)
                cierres[t] = float(df[df.index >= inicio]["Close"].iloc[0])
            except (FileNotFoundError, IndexError):
                continue
        return cls(semilla, inicio, cierres)

    # ── Real → lo que ve el modelo ────────────────────────────────────────────

    def alias(self, ticker: str) -> str:
        return self._alias.get(ticker, ticker)

    def precio(self, ticker: str, valor: float) -> float:
        return valor * self._factor.get(ticker, 1.0)

    def sesion(self, fecha: str) -> str:
        return f"S{(date.fromisoformat(fecha) - self.inicio).days:04d}"

    def texto(self, s: str) -> str:
        """Sustituye tickers y fechas ISO. Idempotente."""
        s = _FECHA.sub(lambda m: self.sesion(m.group(0)), s)
        return self._tickers.sub(lambda m: self._alias[m.group(1)], s)

    # ── Lo que escribe el modelo → real ───────────────────────────────────────

    def real(self, alias: str) -> str | None:
        """Ticker real de un alias, o None si el modelo pide algo fuera del universo."""
        return self._real.get(alias.strip().upper())

    @property
    def universo(self) -> str:
        return ", ".join(sorted(self._real))
