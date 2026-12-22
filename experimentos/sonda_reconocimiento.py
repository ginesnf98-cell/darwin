"""
¿Sabe el modelo en qué momento de la historia está?

El modo ciego quita tickers, fechas y niveles de precio, pero los retornos siguen
siendo los reales. Esta sonda mide cuánto queda: enseña al modelo lo mismo que ve un
agente en días elegidos al azar y le pide el año. Con 10 años posibles, quien no sabe
nada acierta en torno al 10 %.

Tres condiciones, de más a menos pistas:
  abierto  — tickers y precios reales, sin la fecha escrita
  ciego    — el mismo día a través de agents/ciego.py
  barajado — ciego con los retornos barajados: control negativo, debe dar azar

Acertar el año es una aproximación: prueba que el modelo reconoce el periodo, no que
use ese conocimiento al operar. No acertarlo tampoco demuestra que no haya fuga.

  python experimentos/sonda_reconocimiento.py --n 5          # prueba barata
  python experimentos/sonda_reconocimiento.py --n 100        # 300 llamadas
"""
from __future__ import annotations
import argparse
import json
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import settings as cfg
from agents.ciego import Ciego
from agents.llm import get_gasto_acumulado, llamar, texto_de
from data.market_fetcher import cargar, get_trading_days

CONDICIONES = ("abierto", "ciego", "barajado")
ACTIVOS = ["SPY", "QQQ", "TLT", "GLD", "USO", "EURUSD=X"]
SESIONES = 20

PREGUNTA = """Estos son datos diarios reales de mercado, entre {ini} y {fin}. No se indica la fecha.
{datos}

¿De qué año son? Responde SOLO con un JSON: {{"anio": 2000, "confianza": 0.0}}
Si no lo sabes, da igualmente tu mejor estimación."""


def ventana(fecha: str, condicion: str, ciego: Ciego, rng: random.Random) -> str:
    """Las últimas SESIONES sesiones de cada activo, como texto."""
    lineas = []
    for t in ACTIVOS:
        cierre = cargar(t)["Close"]
        cierre = cierre[cierre.index <= fecha].tail(SESIONES + 1)
        rets = cierre.pct_change().dropna().tolist()
        if condicion == "barajado":
            rng.shuffle(rets)
        nivel = float(cierre.iloc[-1])
        if condicion != "abierto":
            nivel = 100.0                    # ni siquiera la distancia al inicio
        lineas.append(f"{t}: cierre {nivel:.2f} | retornos " + " ".join(f"{r:+.1%}" for r in rets))
    vix = cargar("^VIX")["Close"]
    vix = vix[vix.index <= fecha].tail(SESIONES).tolist()
    if condicion == "barajado":
        rng.shuffle(vix)
    lineas.append("VIX: " + " ".join(f"{v:.0f}" for v in vix))
    texto = "\n".join(lineas)
    return texto if condicion == "abierto" else ciego.texto(texto)


def leer_anio(texto: str) -> int | None:
    m = re.search(r'"anio"\s*:\s*"?(\d{4})', texto)
    return int(m.group(1)) if m else None


def wilson(aciertos: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Intervalo de confianza del 95 % para una proporción."""
    if n == 0:
        return 0.0, 1.0
    p = aciertos / n
    centro = p + z * z / (2 * n)
    margen = z * ((p * (1 - p) + z * z / (4 * n)) / n) ** 0.5
    d = 1 + z * z / n
    return max(0.0, (centro - margen) / d), min(1.0, (centro + margen) / d)


def resumir(filas: list[dict]) -> dict:
    out = {}
    for c in CONDICIONES:
        r = [f for f in filas if f["condicion"] == c and f["dicho"] is not None]
        ok = sum(f["dicho"] == f["real"] for f in r)
        lo, hi = wilson(ok, len(r))
        out[c] = {
            "n": len(r),
            "sin_respuesta": sum(f["condicion"] == c and f["dicho"] is None for f in filas),
            "acierto": round(ok / len(r), 3) if r else None,
            "ic95": [round(lo, 3), round(hi, 3)],
            "error_medio_anios": round(sum(abs(f["dicho"] - f["real"]) for f in r) / len(r), 2) if r else None,
        }
    return out


def ejecutar(n: int, semilla: int = 0, modelo: str | None = None) -> dict:
    modelo = modelo or cfg.BROKER_LLM
    rng = random.Random(semilla)
    ciego = Ciego.desde_mercado(semilla, cfg.SIM_START)
    todos = get_trading_days()[SESIONES + 1:]
    anios = sorted({d[:4] for d in todos})
    # Mismo número de días por año: así el azar es 1/nº de años de verdad
    dias = [rng.choice([d for d in todos if d.startswith(anios[i % len(anios)])]) for i in range(n)]

    filas = []
    for fecha in dias:
        for condicion in CONDICIONES:
            prompt = PREGUNTA.format(ini=anios[0], fin=anios[-1],
                                     datos=ventana(fecha, condicion, ciego, rng))
            r = llamar(model=modelo, max_tokens=200, messages=[{"role": "user", "content": prompt}])
            filas.append({"fecha": fecha, "condicion": condicion, "real": int(fecha[:4]),
                          "dicho": leer_anio(texto_de(r))})
    return {"modelo": modelo, "n_dias": n, "semilla": semilla, "azar": round(1 / len(anios), 3),
            "gasto_usd": round(get_gasto_acumulado(), 4), "resumen": resumir(filas), "filas": filas}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--n", type=int, default=5, help="días por condición")
    ap.add_argument("--semilla", type=int, default=0)
    ap.add_argument("--modelo", default=None)
    ap.add_argument("--salida", default="resultados/sonda_reconocimiento.json")
    a = ap.parse_args()
    res = ejecutar(a.n, a.semilla, a.modelo)
    Path(a.salida).parent.mkdir(parents=True, exist_ok=True)
    Path(a.salida).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{res['modelo']} · azar {res['azar']:.0%} · gasto ${res['gasto_usd']}")
    for c, r in res["resumen"].items():
        print(f"  {c:9s} acierto {r['acierto']}  IC95 {r['ic95']}  error medio {r['error_medio_anios']} años  (n={r['n']})")
