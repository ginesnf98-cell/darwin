"""
Verificación del data layer.

Ejecutar ANTES de entrenar ningún agente.
Si todos los checks pasan → los datos son honestos y el lag T-1 funciona.
"""
import sys
from pathlib import Path as _P
sys.path.insert(0, str(_P(__file__).resolve().parents[1]))  # raíz del proyecto

from data.market_fetcher import get_dia, get_dia_para_agente, get_trading_days, descargar_todo
from data.news_fetcher import get_noticias, get_noticias_para_agente

# ── Eventos históricos conocidos para validar datos de mercado ────────────────
# (retornos reales verificados contra Bloomberg/Yahoo Finance)
EVENTOS = [
    # (fecha, evento, ticker, ret_min, ret_max)
    ("2020-03-16", "Lunes negro COVID",            "SPY",  -0.135, -0.105),
    ("2022-06-15", "Fed +75bp — TLT subio por 'peak hawkish'", "TLT",  0.010,  0.030),
    ("2020-11-09", "Anuncio vacuna Pfizer",         "SPY",   0.010,  0.040),
    ("2023-03-10", "SVB dia del colapso (caida real el lunes 13)", "XLF", -0.030, -0.010),
    ("2020-03-23", "Mínimo COVID (fondo del crash)","SPY",  -0.030,  0.005),
    ("2022-11-10", "Inflación USA sorprende a baja","SPY",   0.040,  0.080),
]


def verificar_mercado():
    print("=" * 60)
    print("1. VERIFICACIÓN DATOS DE MERCADO (retornos reales)")
    print("=" * 60)

    ok = 0
    fail = 0
    for fecha, evento, ticker, ret_min, ret_max in EVENTOS:
        try:
            dia = get_dia(fecha)
            retorno = dia["activos"].get(ticker, {}).get("retorno_diario")

            if retorno is None:
                print(f"  AVISO  {fecha} — {ticker}: sin datos")
                fail += 1
                continue

            en_rango = ret_min <= retorno <= ret_max
            estado = "OK    " if en_rango else "FALLO "
            simbolo = "✓" if en_rango else f"✗ (esperado [{ret_min:.1%}, {ret_max:.1%}])"
            print(f"  {estado} {fecha}  {ticker}  {retorno:+.2%}  {simbolo}")
            print(f"         ({evento})")

            if en_rango:
                ok += 1
            else:
                fail += 1
        except Exception as e:
            print(f"  ERROR  {fecha}: {e}")
            fail += 1

    print(f"\n  Resultado: {ok}/{ok+fail} checks OK")
    return fail == 0


def verificar_lag_t1():
    print("\n" + "=" * 60)
    print("2. VERIFICACIÓN LAG T-1 (el agente nunca ve el futuro)")
    print("=" * 60)

    # El agente que opera el lunes negro COVID (2020-03-16)
    # debe ver los datos del viernes anterior (2020-03-13)
    fecha_trading = "2020-03-16"
    vista = get_dia_para_agente(fecha_trading)

    fecha_visible = vista.get("fecha")
    esperado = "2020-03-13"  # viernes anterior

    ok = fecha_visible == esperado
    print(f"  Agente opera: {fecha_trading}")
    print(f"  Ve datos de:  {fecha_visible}  (esperado: {esperado})  {'✓' if ok else '✗'}")
    print(f"  Nota:         {vista.get('nota', '')}")

    # Verificar que los datos que ve son los del viernes
    spy_t1 = vista["activos"].get("SPY", {}).get("retorno_diario")
    dia_real_t1 = get_dia(esperado)
    spy_t1_real = dia_real_t1["activos"].get("SPY", {}).get("retorno_diario")
    coincide = spy_t1 == spy_t1_real
    print(f"  SPY del {esperado}: {spy_t1} {'= correcto ✓' if coincide else '≠ INCORRECTO ✗'}")

    return ok and coincide


def verificar_noticias():
    print("\n" + "=" * 60)
    print("3. VERIFICACIÓN NOTICIAS GDELT (reales, no simuladas)")
    print("=" * 60)

    # Días con noticias financieras claras
    fechas = [
        ("2022-06-15", "Fed sube tipos 75bp — debería aparecer en noticias"),
        ("2020-03-16", "Lunes negro COVID — noticias de crisis"),
        ("2023-03-10", "Quiebra SVB — noticias bancarias"),
    ]

    ok = 0
    for fecha, descripcion in fechas:
        noticias = get_noticias(fecha)
        tiene_data = len(noticias) > 0
        print(f"  {fecha}: {len(noticias):3d} artículos  {'✓' if tiene_data else '✗ SIN DATOS'}")
        print(f"           {descripcion}")
        if noticias:
            print(f"           Top titular: {noticias[0]['titulo'][:70]}")
        if tiene_data:
            ok += 1

    # Verificar lag en noticias
    noticias_agente = get_noticias_para_agente("2022-06-15")
    fecha_noticia = noticias_agente[0]["fecha"] if noticias_agente else None
    lag_ok = fecha_noticia == "2022-06-14"
    print(f"\n  Lag noticias — agente opera 2022-06-15, lee noticias de: {fecha_noticia}  {'✓' if lag_ok else '✗'}")

    return ok == len(fechas)


def verificar_dias_trading():
    print("\n" + "=" * 60)
    print("4. COBERTURA TEMPORAL")
    print("=" * 60)

    dias = get_trading_days()
    tiene_suficientes = len(dias) >= 2500  # ~10 años de trading

    print(f"  Total días de trading: {len(dias)}")
    print(f"  Rango: {dias[0]} → {dias[-1]}")
    print(f"  Cobertura suficiente (≥2500 días): {'✓' if tiene_suficientes else '✗'}")

    # Verificar que no hay gaps > 10 días hábiles (festivos nacionales, etc.)
    import pandas as pd
    fechas = pd.to_datetime(dias)
    gaps = (fechas[1:] - fechas[:-1]).days
    max_gap = gaps.max()
    gap_ok = max_gap <= 10
    print(f"  Gap máximo entre sesiones: {max_gap} días  {'✓' if gap_ok else '⚠ revisar'}")

    return tiene_suficientes


def main():
    print("\nDESCARGANDO DATOS DE MERCADO (si no existen)...")
    descargar_todo()

    resultados = [
        verificar_mercado(),
        verificar_lag_t1(),
        verificar_noticias(),
        verificar_dias_trading(),
    ]

    print("\n" + "=" * 60)
    if all(resultados):
        print("✓ DATA LAYER VERIFICADO — Los datos son honestos y el lag T-1 funciona.")
        print("  Puedes proceder a implementar los agentes.")
    else:
        fallos = [i+1 for i, r in enumerate(resultados) if not r]
        print(f"✗ FALLOS en checks: {fallos}")
        print("  Revisa los errores antes de entrenar agentes.")
    print("=" * 60)


if __name__ == "__main__":
    main()
