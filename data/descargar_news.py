"""
Pre-descarga noticias GDELT para todo el rango de simulación.

Estrategia: descarga por semanas en paralelo (8 workers).
Tiempo estimado: ~15-20 min para 10 años (vs 72 min secuencial).

Ejecutar UNA VEZ antes de entrenar:
  python data/descargar_news.py

El progreso se guarda en caché. Si se interrumpe, retoma donde dejó.
"""
import sys
from pathlib import Path as _P
sys.path.insert(0, str(_P(__file__).resolve().parents[1]))  # raíz del proyecto

import time
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from data.news_fetcher import get_noticias, _cache_path
import settings as cfg

N_WORKERS   = 6    # GDELT aguanta ~6 paralelas sin bloquear
PAUSA_BASE  = 0.8  # segundos entre llamadas por worker


def _procesar_fecha(fecha_str: str) -> tuple[str, int]:
    """Descarga noticias de un día. Retorna (fecha, num_articulos)."""
    path = _cache_path(fecha_str)
    if path.exists():
        import json
        with open(path, encoding="utf-8") as f:
            arts = json.load(f)
        return fecha_str, len(arts)

    d = datetime.strptime(fecha_str, "%Y-%m-%d")
    if d.weekday() >= 5:  # fin de semana
        import json
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            json.dump([], f)
        return fecha_str, 0

    arts = get_noticias(fecha_str)
    time.sleep(PAUSA_BASE)
    return fecha_str, len(arts)


def generar_fechas(inicio: str, fin: str) -> list[str]:
    """Genera lista de fechas laborables entre inicio y fin."""
    fechas = []
    d = datetime.strptime(inicio, "%Y-%m-%d").date()
    d_fin = datetime.strptime(fin, "%Y-%m-%d").date()
    while d <= d_fin:
        fechas.append(d.strftime("%Y-%m-%d"))
        d += timedelta(days=1)
    return fechas


def main():
    fechas = generar_fechas(cfg.SIM_START, cfg.SIM_END)
    pendientes = [f for f in fechas if not _cache_path(f).exists()]

    total   = len(fechas)
    ya_ok   = total - len(pendientes)
    print(f"Total dias: {total} | Ya en cache: {ya_ok} | Pendientes: {len(pendientes)}")

    if not pendientes:
        print("Cache completo. Nada que descargar.")
        return

    print(f"Descargando con {N_WORKERS} workers paralelos...")
    print("(Puedes interrumpir con Ctrl+C — retomara donde lo dejó)\n")

    t0        = time.time()
    procesados = 0
    errores    = 0

    with ThreadPoolExecutor(max_workers=N_WORKERS) as executor:
        futures = {executor.submit(_procesar_fecha, f): f for f in pendientes}
        for future in as_completed(futures):
            try:
                fecha, n_arts = future.result()
                procesados += 1
                if procesados % 50 == 0:
                    elapsed = time.time() - t0
                    rate = procesados / elapsed
                    restantes = len(pendientes) - procesados
                    eta_min = restantes / rate / 60 if rate > 0 else 0
                    print(f"  [{procesados}/{len(pendientes)}] "
                          f"Ultimo: {fecha} ({n_arts} arts) | "
                          f"ETA: {eta_min:.0f} min")
            except Exception as e:
                errores += 1

    elapsed = time.time() - t0
    print(f"\nDescarga completa en {elapsed/60:.1f} min")
    print(f"Procesados: {procesados} | Errores: {errores}")

    # Verificar cobertura
    cacheados = sum(1 for f in fechas if _cache_path(f).exists())
    print(f"Cache final: {cacheados}/{total} dias ({cacheados/total*100:.1f}%)")


if __name__ == "__main__":
    main()
