"""
Motor de datos de mercado.

DISCIPLINA TEMPORAL (no negociable):
  El agente decide en fecha T pero solo puede ver datos hasta T-1.
  get_dia_para_agente(fecha_T) devuelve los datos de T-1.
  get_dia(fecha) devuelve los datos de esa fecha exacta (para el motor de liquidación).
"""
import sys
from functools import lru_cache
from pathlib import Path as _P
sys.path.insert(0, str(_P(__file__).resolve().parents[1]))  # raíz del proyecto

import requests as _requests
# Session propia con User-Agent de navegador.
# Se pasa a yf.Ticker para evitar que yfinance 1.4+ use curl_cffi directamente.
_SESSION = _requests.Session()
_SESSION.headers.update({
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
})

import yfinance as yf
import pandas as pd
from datetime import date, timedelta
import settings as cfg

DATA_DIR = cfg.DATA_DIR
DATA_DIR.mkdir(parents=True, exist_ok=True)


# ── Descarga y caché ──────────────────────────────────────────────────────────

def descargar_todo(inicio: str = cfg.SIM_START, fin: str = cfg.SIM_END):
    """Descarga todos los activos a CSV. Idempotente: solo actualiza lo que falta."""
    print(f"Descargando mercado {inicio} -> {fin} ...")
    for ticker in cfg.ACTIVOS:
        _descargar_ticker(ticker, inicio, fin)
    print("Descarga completa.")


def _safe_name(ticker: str) -> str:
    return ticker.replace("^", "").replace("=", "")


def _descargar_ticker(ticker: str, inicio: str, fin: str):
    path = DATA_DIR / f"{_safe_name(ticker)}.csv"

    inicio_real = inicio
    if path.exists():
        df_ex = cargar(ticker)
        if not df_ex.empty:
            ultimo = df_ex.index[-1].strftime("%Y-%m-%d")
            if ultimo >= fin:
                print(f"  {ticker:12s}: ya completo ({len(df_ex)} días)")
                return
            inicio_real = (pd.to_datetime(ultimo) + timedelta(days=1)).strftime("%Y-%m-%d")

    print(f"  {ticker:12s}: descargando desde {inicio_real}...", end=" ", flush=True)
    try:
        # Usamos Ticker + session propia para evitar curl_cffi
        t = yf.Ticker(ticker, session=_SESSION)
        df = t.history(start=inicio_real, end=fin, auto_adjust=True)
        if df.empty:
            print("sin datos")
            return

        # yfinance a veces devuelve MultiIndex columns
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [col[0] for col in df.columns]

        # Normalizar nombres de columna
        df.columns = [c.capitalize() for c in df.columns]

        if path.exists() and inicio_real != inicio:
            df_ex = cargar(ticker)
            # Normalizar índice del nuevo df antes de concat
            df.index = pd.to_datetime(df.index, utc=True).tz_convert(None).normalize()
            df = pd.concat([df_ex, df])
            df = df[~df.index.duplicated(keep="last")]
            df.sort_index(inplace=True)

        df.to_csv(path)
        print(f"{len(df)} días")
    except Exception as e:
        print(f"ERROR: {e}")


# ── Carga de datos ────────────────────────────────────────────────────────────

def cargar(ticker: str) -> pd.DataFrame:
    """Carga CSV de un ticker. Lanza FileNotFoundError si no existe."""
    path = DATA_DIR / f"{_safe_name(ticker)}.csv"
    if not path.exists():
        raise FileNotFoundError(
            f"No hay datos para {ticker}. Ejecuta descargar_todo() primero."
        )
    return _leer_csv(path, path.stat().st_mtime_ns)


@lru_cache(maxsize=256)
def _leer_csv(path: _P, _mtime: int) -> pd.DataFrame:
    """Un CSV se lee una vez mientras no cambie en disco (se consultaba ~30 veces por agente y día)."""
    df = pd.read_csv(path, index_col=0)
    # Normalizar índice: convertir a UTC y quitar timezone para comparaciones simples
    df.index = pd.to_datetime(df.index, utc=True).tz_convert(None).normalize()
    df.columns = [c.capitalize() for c in df.columns]
    return df


# ── Consultas diarias ─────────────────────────────────────────────────────────

def get_dia(fecha: str | date) -> dict:
    """
    Retorna el estado del mercado en una fecha exacta (cierre de ese día).
    Uso interno del motor de liquidación.
    """
    return _estado_mercado(_normalizar_fecha(fecha))


def get_dia_para_agente(fecha_trading: str | date) -> dict:
    """
    Retorna lo que un agente PUEDE VER al tomar decisiones para fecha_trading.
    Es decir: cierre de (fecha_trading - 1 día hábil).
    """
    fecha_t = _normalizar_fecha(fecha_trading)
    fecha_t1 = _dia_anterior_habil(fecha_t)
    datos = _estado_mercado(fecha_t1)
    datos["fecha_trading"] = str(fecha_t)
    datos["nota"] = f"Datos de {fecha_t1} (T-1). El agente opera el {fecha_t}."
    return datos


def get_retorno_realizado(ticker: str, fecha_trading: str | date) -> float | None:
    """
    Retorno real que se obtuvo en fecha_trading (para medir performance del agente).
    = (Close_T - Close_{T-1}) / Close_{T-1}
    """
    fecha_t = _normalizar_fecha(fecha_trading)
    try:
        df = cargar(ticker)
        idx = df.index.get_indexer([fecha_t], method="nearest")[0]
        if idx < 1:
            return None
        close_t  = float(df.iloc[idx]["Close"])
        close_t1 = float(df.iloc[idx - 1]["Close"])
        return (close_t - close_t1) / close_t1
    except Exception:
        return None


def get_trading_days(inicio: str = cfg.SIM_START, fin: str = cfg.SIM_END) -> list[str]:
    """Lista de días de trading (cuando SPY tiene datos) entre dos fechas."""
    df = cargar("SPY")
    mask = (df.index >= pd.to_datetime(inicio)) & (df.index <= pd.to_datetime(fin))
    return [d.strftime("%Y-%m-%d") for d in df.loc[mask].index]


def get_rango_historico(ticker: str, hasta_fecha: str, dias: int = 252) -> pd.DataFrame:
    """
    Devuelve los últimos N días de datos de un ticker HASTA hasta_fecha (inclusive).
    Usado por la herramienta de investigación del agente.

    Descarga on-demand si el ticker no está en caché — el agente puede investigar
    cualquier ticker (AAPL, MSFT, TSLA, BTC-USD...), no solo los 14 predefinidos.
    El lag T-1 se garantiza: hasta_fecha siempre es T-1 desde perspectiva del agente.
    """
    path = DATA_DIR / f"{_safe_name(ticker)}.csv"
    if not path.exists():
        # Descarga desde SIM_START hasta hasta_fecha (no más allá del T-1)
        _descargar_ticker(ticker, cfg.SIM_START, _dia_siguiente(hasta_fecha))

    try:
        df = cargar(ticker)
    except FileNotFoundError:
        return pd.DataFrame()

    hasta = pd.to_datetime(hasta_fecha)
    # Un ticker bajado a demanda se quedaba congelado en la fecha de la primera consulta
    if not df.empty and (hasta - df.index[-1]).days > 5:
        _descargar_ticker(ticker, cfg.SIM_START, _dia_siguiente(hasta_fecha))
        df = cargar(ticker)
    df_filtrado = df[df.index <= hasta].tail(dias).copy()
    df_filtrado["retorno"] = df_filtrado["Close"].pct_change()
    return df_filtrado


# ── Funciones internas ────────────────────────────────────────────────────────

def _dia_siguiente(fecha: str) -> str:
    """yfinance excluye el día final, así que se pide uno más para incluir `fecha`."""
    return (pd.to_datetime(fecha) + timedelta(days=1)).strftime("%Y-%m-%d")


def _normalizar_fecha(fecha: str | date) -> date:
    if isinstance(fecha, str):
        return pd.to_datetime(fecha).date()
    if isinstance(fecha, pd.Timestamp):
        return fecha.date()
    return fecha


def _dia_anterior_habil(fecha: date) -> date:
    """Retrocede hasta encontrar un día con datos de SPY (día hábil real)."""
    df = cargar("SPY")
    fechas_habil = set(d.date() for d in df.index)
    candidato = fecha - timedelta(days=1)
    for _ in range(10):
        if candidato in fechas_habil:
            return candidato
        candidato -= timedelta(days=1)
    return fecha - timedelta(days=1)


def _estado_mercado(fecha: date) -> dict:
    resultado: dict = {"fecha": str(fecha), "activos": {}}

    for ticker in cfg.ACTIVOS:
        if ticker == "^VIX":
            continue
        try:
            df = cargar(ticker)
            # "pad", nunca "nearest": si falta la fecha, el más cercano puede ser el futuro
            idx = df.index.get_indexer([pd.Timestamp(fecha)], method="pad")[0]
            if idx < 0:
                continue
            fila = df.iloc[idx]
            retorno = float(
                (fila["Close"] - df.iloc[idx - 1]["Close"]) / df.iloc[idx - 1]["Close"]
            ) if idx > 0 else 0.0
            resultado["activos"][ticker] = {
                "open":           round(float(fila["Open"]),  2),
                "close":          round(float(fila["Close"]), 2),
                "retorno_diario": round(retorno,              4),
                "volumen":        int(fila.get("Volume", 0)),
            }
        except Exception:
            pass

    # VIX
    try:
        vix_df = cargar("^VIX")
        idx = vix_df.index.get_indexer([pd.Timestamp(fecha)], method="pad")[0]
        resultado["vix"] = round(float(vix_df.iloc[idx]["Close"]), 1) if idx >= 0 else None
    except Exception:
        resultado["vix"] = None

    # Resumen legible
    spy = resultado["activos"].get("SPY", {})
    qqq = resultado["activos"].get("QQQ", {})
    vix = resultado.get("vix") or 0
    spy_r = spy.get("retorno_diario", 0)
    qqq_r = qqq.get("retorno_diario", 0)
    resultado["resumen"] = (
        f"SPY {'^' if spy_r >= 0 else 'v'}{spy_r:+.1%}  "
        f"QQQ {'^' if qqq_r >= 0 else 'v'}{qqq_r:+.1%}  "
        f"VIX {vix:.0f}"
    )

    # Régimen de mercado: SPY vs MA50 y MA200 (gratis, datos ya cargados)
    spy_hist_cache = None   # reutilizamos para sector momentum abajo
    try:
        spy_df = cargar("SPY")
        spy_hist_cache = spy_df[spy_df.index <= pd.Timestamp(fecha)]["Close"]
        spy_hist = spy_hist_cache
        if len(spy_hist) >= 50:
            ma50  = float(spy_hist.tail(50).mean())
            ma200 = float(spy_hist.tail(200).mean()) if len(spy_hist) >= 200 else ma50
            current = float(spy_hist.iloc[-1])
            vs_ma50  = (current - ma50)  / ma50 * 100
            vs_ma200 = (current - ma200) / ma200 * 100
            if current > ma50 and current > ma200:
                regimen = "BULL"
            elif current < ma50 and current < ma200:
                regimen = "BEAR"
            else:
                regimen = "TRANSICION"
            resultado["regimen"] = {
                "estado":    regimen,
                "vs_ma50":   round(vs_ma50,  1),
                "vs_ma200":  round(vs_ma200, 1),
                "ma50":      round(ma50,  2),
                "ma200":     round(ma200, 2),
            }
    except Exception:
        resultado["regimen"] = None

    # Momentum sectorial: retorno relativo de cada sector ETF vs SPY en los últimos 5 días.
    # Identifica qué sectores lideran y cuáles rezagan — señal gratuita (datos ya en disco).
    try:
        SECTORES = {
            "XLK": "tech",
            "XLF": "fin",
            "XLE": "ener",
            "XLV": "salud",
        }
        spy_hist_5d = spy_hist_cache.tail(6) if spy_hist_cache is not None else None
        if spy_hist_5d is not None and len(spy_hist_5d) >= 2:
            spy_ret_5d = (float(spy_hist_5d.iloc[-1]) - float(spy_hist_5d.iloc[0])) / float(spy_hist_5d.iloc[0])
            sector_mom: dict = {}
            for etf, label in SECTORES.items():
                try:
                    etf_df   = cargar(etf)
                    etf_hist = etf_df[etf_df.index <= pd.Timestamp(fecha)]["Close"]
                    if len(etf_hist) >= 6:
                        etf_5d  = etf_hist.tail(6)
                        etf_ret = (float(etf_5d.iloc[-1]) - float(etf_5d.iloc[0])) / float(etf_5d.iloc[0])
                        rel_pct = round((etf_ret - spy_ret_5d) * 100, 2)
                        sector_mom[etf] = {"rel_vs_spy": rel_pct, "label": label}
                except Exception:
                    pass
            resultado["sector_momentum"] = sector_mom if sector_mom else None
        else:
            resultado["sector_momentum"] = None
    except Exception:
        resultado["sector_momentum"] = None

    return resultado


# ── Entry point de verificación ───────────────────────────────────────────────

if __name__ == "__main__":

    print("=== Descargando datos ===")
    descargar_todo()

    print("\n=== Verificacion 2020-03-16 (lunes negro COVID) ===")
    dia = get_dia("2020-03-16")
    spy_ret = dia["activos"].get("SPY", {}).get("retorno_diario", "N/A")
    print(f"SPY retorno: {spy_ret} (esperado ~-12%)")
    print(dia["resumen"])

    print("\n=== Lo que ve el agente operando el 2020-03-16 (datos de T-1) ===")
    vista_agente = get_dia_para_agente("2020-03-16")
    print(f"Fecha visible: {vista_agente['fecha']} (debería ser 2020-03-13)")
    print(vista_agente["nota"])

    print("\n=== Días de trading 2015-2025 ===")
    dias = get_trading_days()
    print(f"Total: {len(dias)} días | Primero: {dias[0]} | Último: {dias[-1]}")
