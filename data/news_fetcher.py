"""
Motor de noticias reales vía GDELT DOC 2.0 API.

DISCIPLINA TEMPORAL:
  get_noticias_para_agente(fecha_trading) devuelve noticias del día T-1.
  El agente lee el periódico de ayer, no el de hoy.

CACHÉ:
  data/cache/news/YYYY/MM/YYYY-MM-DD.json
  Primera llamada: descarga de GDELT. Siguientes: lectura local.
"""
import sys
from pathlib import Path as _P
sys.path.insert(0, str(_P(__file__).resolve().parents[1]))  # raíz del proyecto

import json
import time
from pathlib import Path
from datetime import datetime, date, timedelta
import settings as cfg

NEWS_CACHE = cfg.NEWS_CACHE
NEWS_CACHE.mkdir(parents=True, exist_ok=True)

# Temas financieros GDELT por orden de relevancia para mercados
TEMAS = [
    "ECON_MARKETS",
    "ECON_INTEREST",
    "ECON_INFLATION",
    "ECON_TRADE",
    "ECON_CURRENCY",
    "ECON_OILPRICE",
    "ECON_JOBMARKET",
    "ECON_BANKRUPTCY",
]

# Dominios financieros de alta calidad (GDELT filtra por dominio)
DOMINIOS_PREMIUM = [
    "reuters.com", "bloomberg.com", "ft.com",
    "wsj.com", "cnbc.com", "marketwatch.com",
    "economist.com", "barrons.com",
]


# ── API pública ───────────────────────────────────────────────────────────────

def get_noticias_para_agente(fecha_trading: str) -> list[dict]:
    """
    Lo que el agente puede leer al tomar decisiones para fecha_trading.
    Devuelve noticias del día T-1.
    """
    fecha_t1 = _dia_anterior(fecha_trading)
    noticias = get_noticias(fecha_t1)
    for n in noticias:
        n["_para_trading"] = fecha_trading
    return noticias


def get_noticias(fecha: str, forzar: bool = False) -> list[dict]:
    """
    Noticias de una fecha concreta.
    Lee caché local o descarga de GDELT si no existe.

    Cada noticia: {titulo, url, fuente, temas, sentimiento, fecha}
    """
    path = _cache_path(fecha)

    if path.exists() and not forzar:
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    articulos = _fetch_gdelt(fecha)

    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(articulos, f, ensure_ascii=False, indent=2)

    return articulos


def descargar_rango(inicio: str = cfg.SIM_START, fin: str = cfg.SIM_END,
                    pausa: float = 1.2, verbose: bool = True):
    """
    Pre-popula la caché para un rango de fechas.
    Ejecutar UNA VEZ para no depender de la red durante los entrenamientos.
    ~3650 días × ~1.2s = ~72 minutos en total.
    """
    d = datetime.strptime(inicio, "%Y-%m-%d").date()
    d_fin = datetime.strptime(fin, "%Y-%m-%d").date()
    total = (d_fin - d).days
    ok = 0

    while d <= d_fin:
        fecha_str = d.strftime("%Y-%m-%d")
        path = _cache_path(fecha_str)

        if not path.exists():
            if d.weekday() < 5:  # lun-vie
                if verbose:
                    print(f"  [{ok}/{total}] {fecha_str}...", end=" ", flush=True)
                arts = get_noticias(fecha_str)
                if verbose:
                    print(f"{len(arts)} artículos")
                time.sleep(pausa)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, "w") as f:
                    json.dump([], f)

        d += timedelta(days=1)
        ok += 1

    print(f"\nDescarga completa: {ok} días procesados.")


# ── GDELT fetch ───────────────────────────────────────────────────────────────

def _fetch_gdelt(fecha: str) -> list[dict]:
    try:
        from gdeltdoc import GdeltDoc, Filters
        gd = GdeltDoc()
    except ImportError:
        print("  gdeltdoc no instalado. Ejecuta: pip install gdeltdoc")
        return []

    siguiente = (datetime.strptime(fecha, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    resultados: list[dict] = []
    vistos: set[str] = set()

    for tema in TEMAS[:5]:  # 5 temas max para evitar rate limit
        try:
            f = Filters(
                start_date=fecha,
                end_date=siguiente,
                theme=tema,
                num_records=60,
            )
            arts = gd.article_search(f)

            if arts is None or (hasattr(arts, "empty") and arts.empty):
                time.sleep(0.3)
                continue

            for _, row in arts.iterrows():
                url = str(row.get("url", ""))
                titulo = str(row.get("title", "")).strip()
                if not titulo or url in vistos:
                    continue
                vistos.add(url)
                resultados.append({
                    "titulo":      titulo,
                    "url":         url,
                    "fuente":      str(row.get("domain", "")),
                    "temas":       [tema],
                    "sentimiento": _extraer_sentimiento(row),
                    "fecha":       fecha,
                })

            time.sleep(0.5)

        except Exception as e:
            # No rompemos el loop por un tema fallido
            time.sleep(0.5)
            continue

    # Ordenar: fuentes premium primero, luego por sentimiento extremo
    resultados.sort(key=lambda x: (
        0 if any(d in x["fuente"] for d in DOMINIOS_PREMIUM) else 1,
        abs(x["sentimiento"]),
    ), reverse=False)

    return resultados[:80]


def _extraer_sentimiento(row) -> float:
    """Extrae el tono/sentimiento de una fila de GDELT. Normaliza a [-1, 1]."""
    try:
        tone = float(row.get("tone", 0))
        # GDELT tone: típicamente entre -10 y +10
        return round(max(-1.0, min(1.0, tone / 10.0)), 3)
    except (TypeError, ValueError):
        return 0.0


# ── Utilidades ────────────────────────────────────────────────────────────────

def _cache_path(fecha: str) -> Path:
    d = datetime.strptime(fecha, "%Y-%m-%d")
    return NEWS_CACHE / str(d.year) / f"{d.month:02d}" / f"{fecha}.json"


def _dia_anterior(fecha: str) -> str:
    d = datetime.strptime(fecha, "%Y-%m-%d").date()
    # Retrocede hasta día laborable (lun-vie)
    anterior = d - timedelta(days=1)
    while anterior.weekday() >= 5:
        anterior -= timedelta(days=1)
    return anterior.strftime("%Y-%m-%d")


def resumen_noticias(noticias: list[dict], max_chars: int = 1500) -> str:
    """
    Formatea las noticias para incluir en el prompt del agente.
    Respeta un límite de caracteres para no inflar el contexto.
    """
    if not noticias:
        return "Sin noticias disponibles para esta fecha."

    lineas = []
    chars = 0
    for n in noticias:
        linea = f"[{n['sentimiento']:+.2f}] {n['titulo']} ({n['fuente']})"
        if chars + len(linea) > max_chars:
            break
        lineas.append(linea)
        chars += len(linea)

    return "\n".join(lineas)


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    # Test con un día muy informativo: subida de tipos 75bp de la Fed
    fecha_test = "2022-06-15"
    print(f"=== Noticias del {fecha_test} (Fed +75bp) ===")
    noticias = get_noticias(fecha_test)
    print(f"Total artículos: {len(noticias)}")
    for n in noticias[:8]:
        print(f"  [{n['sentimiento']:+.2f}] {n['titulo'][:85]}")
        print(f"           ({n['fuente']}) temas: {n['temas']}")

    print(f"\n=== Lo que ve un agente operando el {fecha_test} ===")
    noticias_agente = get_noticias_para_agente(fecha_test)
    fecha_visible = noticias_agente[0]["fecha"] if noticias_agente else "N/A"
    print(f"Fecha de las noticias: {fecha_visible} (debería ser 2022-06-14)")
