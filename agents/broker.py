"""
El agente broker: percibe el mercado real, puede investigar, decide trades.

FLUJO POR DÍA:
  1. Recibe datos de mercado T-1 (precios reales de yfinance)
  2. Recibe noticias T-1 (artículos reales de GDELT)
  3. Puede llamar a la herramienta `investigar_mercado` (datos reales hasta T-1)
  4. Emite lista de trades en JSON
  5. El motor de portfolio ejecuta a precios reales de cierre de T

Herramienta de investigación:
  El agente puede pedir hasta MAX_INVESTIGACIONES consultas por día.
  Cada consulta devuelve datos históricos REALES de yfinance hasta T-1.
  Sin acceso a datos futuros. Sin invenciones.
"""
from __future__ import annotations
import sys
from pathlib import Path as _P
sys.path.insert(0, str(_P(__file__).resolve().parents[1]))  # raíz del proyecto

import json
import re
from datetime import datetime
import settings as cfg
from agents.dna import DNA
from agents.portfolio import Portfolio
from data.market_fetcher import get_rango_historico
from data.news_fetcher import resumen_noticias
from agents.ciego import Ciego
from agents.llm import llamar, texto_de, get_gasto_acumulado, reset_gasto_acumulado  # noqa: F401

# ── Almacén de datos ──────────────────────────────────────────────────────────
RESEARCH_DIR  = cfg.DATA_DIR / "research"
DECISIONS_DIR = cfg.DATA_DIR / "decisions"

def _research_cache_path(ticker: str, hasta_fecha: str, dias: int):
    yyyy, mm = hasta_fecha[:4], hasta_fecha[5:7]
    d = RESEARCH_DIR / yyyy / mm
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{ticker}_{hasta_fecha}_{dias}d.json"

def _decisions_path(fecha: str):
    yyyy, mm = fecha[:4], fecha[5:7]
    d = DECISIONS_DIR / yyyy / mm
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{fecha}.json"

def _log_decision(agente_id: str, agente_nombre: str, fecha: str,
                  trades: list, memorias: list, tokens_input: int, tokens_output: int):
    path = _decisions_path(fecha)
    registro = {}
    if path.exists():
        try:
            registro = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            registro = {}
    registro[agente_id] = {
        "nombre": agente_nombre,
        "trades": trades,
        "memorias": memorias,
        "tokens": {"input": tokens_input, "output": tokens_output},
        "ts": datetime.now().isoformat(),
    }
    path.write_text(json.dumps(registro, ensure_ascii=False, indent=2), encoding="utf-8")

MAX_INVESTIGACIONES = 2   # máx llamadas a la herramienta por día (2 = comparar activos antes de decidir)
MAX_TOKENS_RESPUESTA = 512


# ── Definición de la herramienta de investigación ─────────────────────────────

TOOLS = [
    {
        "name": "investigar_mercado",
        "description": (
            "Consulta datos históricos REALES de CUALQUIER activo financiero. "
            "Solo puedes ver datos ANTERIORES a la fecha de hoy en la simulación — "
            "el sistema garantiza que no hay filtración de datos futuros. "
            "Puedes consultar ETFs (SPY, QQQ, GLD, TLT...), acciones individuales "
            "(AAPL, MSFT, TSLA, NVDA, AMZN, META, JPM...), criptos (BTC-USD, ETH-USD), "
            "forex (EURUSD=X), volatilidad (^VIX) o cualquier otro símbolo de Yahoo Finance. "
            "Úsalo cuando quieras investigar un activo específico antes de decidir: "
            "tendencia, volatilidad, drawdown, comportamiento en periodos similares."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "ticker": {
                    "type": "string",
                    "description": (
                        "Símbolo Yahoo Finance del activo a investigar. "
                        "Ejemplos: SPY, AAPL, MSFT, TSLA, BTC-USD, GLD, ^VIX, EURUSD=X"
                    ),
                },
                "dias": {
                    "type": "integer",
                    "description": "Cuántos días de historia consultar (10-365). Por defecto 90.",
                    "default": 90,
                },
            },
            "required": ["ticker"],
        },
    }
]


# ── API pública ───────────────────────────────────────────────────────────────

def decidir(
    dna: DNA,
    datos_dia: dict,
    noticias: list[dict],
    portfolio: Portfolio,
    fecha_trading: str,
    ciego: Ciego | None = None,
) -> list[dict]:
    """
    Decide trades y actualiza la memoria del agente.

    El agente LLM percibe el mercado y decide qué hacer.

    Retorna lista de trades:
    [{"ticker": str, "accion": "comprar|vender|mantener",
      "pct_capital": float, "razon": str, "stop_loss_pct": float}]
    """
    fecha_t1 = datos_dia.get("fecha", "desconocida")
    precios_t1 = {t: d["close"] for t, d in datos_dia.get("activos", {}).items()}

    prompt_usuario = _construir_prompt(
        dna=dna,
        fecha_trading=fecha_trading,
        fecha_t1=fecha_t1,
        datos_dia=datos_dia,
        noticias=noticias,
        portfolio=portfolio,
        precios_t1=precios_t1,
        ciego=ciego,
    )

    messages = [{"role": "user", "content": prompt_usuario}]
    investigaciones_usadas = 0
    tokens_in = tokens_out = 0

    # Loop de tool use: el agente puede investigar antes de decidir.
    # Agotadas las consultas se le prohíbe la herramienta (tool_choice none) para que
    # tenga que responder: si no, su último turno era otra petición y el día se perdía.
    while True:
        agotado = investigaciones_usadas >= MAX_INVESTIGACIONES
        response = llamar(
            ciego,
            model=cfg.BROKER_LLM,
            max_tokens=MAX_TOKENS_RESPUESTA,
            system=dna.system_prompt,
            tools=TOOLS,
            tool_choice={"type": "none"} if agotado else {"type": "auto"},
            messages=messages,
        )
        tokens_in  += response.usage.input_tokens
        tokens_out += response.usage.output_tokens

        if response.stop_reason != "tool_use" or agotado:
            break

        messages.append({"role": "assistant", "content": response.content})
        tool_results = []
        for bloque in response.content:
            if bloque.type != "tool_use":
                continue
            if investigaciones_usadas >= MAX_INVESTIGACIONES:     # varias peticiones en un turno
                contenido = "Límite de consultas de hoy alcanzado."
            else:
                contenido = _investigar(bloque.input, fecha_t1, ciego)
                investigaciones_usadas += 1
            tool_results.append({
                "type":        "tool_result",
                "tool_use_id": bloque.id,
                "content":     contenido,
            })
        messages.append({"role": "user", "content": tool_results})

    trades, nuevas_memorias = _extraer_respuesta(response, dna)
    if ciego is not None:
        # Alias → ticker real. Lo que no esté en el universo se descarta.
        trades = [{**t, "ticker": ciego.real(t["ticker"])}
                  for t in trades if ciego.real(t["ticker"])]

    # Guardar lo que el agente aprendió hoy en su memoria personal
    if nuevas_memorias:
        portfolio.memoria.agregar(nuevas_memorias, fecha_trading)

    # Loguear decisión en el almacén (gratis — solo disco)
    try:
        _log_decision(
            agente_id=dna.id,
            agente_nombre=dna.nombre,
            fecha=fecha_trading,
            trades=trades,
            memorias=nuevas_memorias,
            tokens_input=tokens_in,
            tokens_output=tokens_out,
        )
    except Exception:
        pass

    return trades


# ── Construcción del prompt ───────────────────────────────────────────────────

def _primer_dia_semana(año: int, mes: int, weekday: int) -> "datetime":
    """Primer día de la semana (0=lun..6=dom) en el mes dado."""
    from datetime import timedelta
    d = datetime(año, mes, 1)
    dias = (weekday - d.weekday()) % 7
    return d + timedelta(days=dias)


def _calendario_macro(fecha_str: str, relativo: bool = False) -> str:
    """
    Eventos macro programados en los próximos 30 días.
    Basado en patrones históricos fijos — sin API externa, sin coste.

    Incluye:
    - NFP (Non-Farm Payroll): primer viernes de cada mes
    - OPEX (vencimiento opciones): tercer viernes de cada mes
    - Temporada de resultados: semanas 2-6 de Ene/Abr/Jul/Oct
    - FOMC (reunión Fed): meses y semanas aproximadas históricas
    """
    from datetime import timedelta

    def dia(d: datetime) -> str:
        """Fecha del evento, o solo cuánto falta (modo ciego)."""
        return f"en {(d - hoy).days} dias" if relativo else d.strftime("%d/%m")

    # Meses FOMC → semana aproximada del mes en que cae el miércoles de decisión
    FOMC_MES_SEMANA = {1: 4, 3: 2, 5: 1, 6: 3, 7: 4, 9: 2, 11: 1, 12: 2}

    try:
        hoy    = datetime.strptime(fecha_str, "%Y-%m-%d")
        limite = hoy + timedelta(days=30)
        eventos: list[str] = []

        for delta_mes in range(3):                       # revisar 3 meses para cubrir 30 días
            mes = hoy.month + delta_mes
            año = hoy.year
            while mes > 12:
                mes -= 12
                año += 1

            # NFP: primer viernes del mes
            nfp = _primer_dia_semana(año, mes, weekday=4)
            if hoy < nfp <= limite:
                eventos.append(
                    f"NFP ({dia(nfp)}): datos empleo EEUU — muy sensible para SPY/TLT"
                )

            # OPEX: tercer viernes del mes
            opex = _primer_dia_semana(año, mes, weekday=4) + timedelta(weeks=2)
            if hoy < opex <= limite:
                eventos.append(
                    f"OPEX ({dia(opex)}): vencimiento opciones — pico de volatilidad intraday"
                )

            # Temporada de resultados: semanas 2-6 de Ene/Abr/Jul/Oct
            if mes in (1, 4, 7, 10):
                earn_start = _primer_dia_semana(año, mes, weekday=1) + timedelta(weeks=1)  # 2ª semana lunes
                earn_end   = earn_start + timedelta(weeks=5)
                if hoy < earn_start <= limite:
                    eventos.append(
                        f"EARNINGS inicio ({dia(earn_start)}): season de resultados — alta dispersion sectorial"
                    )
                elif earn_start <= hoy < earn_end and hoy < limite:
                    eventos.append(
                        f"EARNINGS en curso (hasta {dia(earn_end)}): resultados diarios mueven sectores"
                    )

            # FOMC: aproximación histórica por mes y semana
            if mes in FOMC_MES_SEMANA:
                semana   = FOMC_MES_SEMANA[mes]
                primer_m = _primer_dia_semana(año, mes, weekday=2)  # miércoles = día de decisión Fed
                fomc     = primer_m + timedelta(weeks=semana - 1)
                if fomc.month == mes and hoy < fomc <= limite:
                    dias_rest = (fomc - hoy).days
                    eventos.append(
                        f"FOMC ({dia(fomc)}, ~{dias_rest}d): decision tipos Fed — impacto TLT/USD/mercado"
                    )

        if not eventos:
            return "  (sin eventos macro programados en los proximos 30 dias)"
        # Ordenar por fecha aproximada (ya están en orden de mes)
        return "\n".join(f"  • {e}" for e in eventos)

    except Exception:
        return "  (calendario no disponible)"


def _aviso_cash(estado: dict) -> str:
    """Aviso urgente si el agente lleva demasiados días sin invertir nada."""
    dias = estado.get("dias_simulados", 0)
    cash_pct = estado.get("cash_pct", 100)
    n_pos = len(estado.get("posiciones", {}))
    if n_pos == 0 and dias > 10 and cash_pct > 95:
        return (
            f"\n⚠️  ATENCION: llevas {dias} dias con {cash_pct:.0f}% en cash y ninguna inversion.\n"
            "Tu mision es GENERAR RETORNOS, no preservar cash indefinidamente.\n"
            "Investiga al menos 1 activo con la herramienta AHORA y toma una decision fundamentada.\n"
            "No investigar hoy = no tienes base para decidir = estas fallando en tu trabajo.\n"
        )
    return ""


def _construir_prompt(
    dna: DNA,
    fecha_trading: str,
    fecha_t1: str,
    datos_dia: dict,
    noticias: list[dict],
    portfolio: Portfolio,
    precios_t1: dict,
    ciego: Ciego | None = None,
) -> str:
    estado = portfolio.estado(precios_t1)

    def px(ticker: str, valor):
        """Precio tal como lo ve el agente (reescalado en modo ciego)."""
        if ciego is None or not isinstance(valor, (int, float)):
            return valor
        return round(ciego.precio(ticker, valor), 2)

    activos_str = ""
    for ticker, d in datos_dia.get("activos", {}).items():
        activos_str += (
            f"  {ticker:10s}: cierre {px(ticker, d['close']):>8.2f}  "
            f"retorno {d['retorno_diario']:+.1%}"
        )
        # El volumen absoluto identifica el activo y la época
        activos_str += "\n" if ciego else f"  vol {d['volumen']:>12,}\n"

    posiciones_str = ""
    if estado["posiciones"]:
        for ticker, pos in estado["posiciones"].items():
            posiciones_str += (
                f"  {ticker}: entrada {px(ticker, pos['precio_entrada'])} "
                f"| ahora {px(ticker, pos['precio_actual'])} "
                + (f"| P&L {pos['pnl_pct']:+.1f}% | {pos['pct_portfolio']:.1f}% cartera\n"
                   if isinstance(pos['pnl_pct'], (int, float)) else "| sin precio ayer\n")
            )
    else:
        posiciones_str = "  (sin posiciones abiertas — todo en cash)\n"

    if ciego:
        noticias_str = "(sin noticias en este experimento)"     # los titulares delatan la fecha
    else:
        noticias_str = resumen_noticias(noticias, max_chars=600)

    memoria_str = portfolio.memoria.para_prompt()

    regimen = datos_dia.get("regimen") or {}
    regimen_str = ""
    if regimen:
        regimen_str = (
            f"REGIMEN SPY: {regimen.get('estado','?')} | "
            f"vs MA50: {regimen.get('vs_ma50',0):+.1f}% | "
            f"vs MA200: {regimen.get('vs_ma200',0):+.1f}%"
        )

    # Sector momentum vs SPY (últimos 5 días)
    sector_mom_data = datos_dia.get("sector_momentum") or {}
    sector_str = ""
    if sector_mom_data:
        ordenados = sorted(sector_mom_data.items(), key=lambda x: x[1]["rel_vs_spy"], reverse=True)
        vals = [v["rel_vs_spy"] for v in sector_mom_data.values()]
        max_v = max(vals)
        min_v = min(vals)
        lineas = []
        for etf, info in ordenados:
            rel = info["rel_vs_spy"]
            tag = " <- LIDER" if rel == max_v else (" <- REZAGADO" if rel == min_v else "")
            lineas.append(f"  {etf} ({info['label']}): {rel:+.1f}% vs SPY{tag}")
        sector_str = "MOMENTUM SECTORIAL (5 dias vs SPY):\n" + "\n".join(lineas)

    # Calendario macro próximos 30 días
    macro_str = _calendario_macro(fecha_trading, relativo=ciego is not None)

    if ciego:
        universo_str = (
            "Los activos llevan nombres en clave y sus precios empiezan en 100.\n"
            f"Solo existen estos: {ciego.universo}. Cualquier otro simbolo no tiene datos."
        )
    else:
        universo_str = (
            f"Puedes investigar CUALQUIER activo con datos reales hasta {fecha_t1}:\n"
            "  ETFs:     SPY, QQQ, TLT, IEF, GLD, USO, XLF, XLK, XLE, XLV, IWM\n"
            "  Acciones: AAPL, MSFT, GOOGL, AMZN, META, NVDA, TSLA, JPM, WMT, JNJ, BRK-B\n"
            "  Otros:    BTC-USD, ^VIX, EURUSD=X, y cualquier simbolo de Yahoo Finance"
        )

    return f"""FECHA DE HOY EN LA SIMULACION: {fecha_trading}
(Los datos que ves son del dia anterior: {fecha_t1})

=== MERCADO AYER ({fecha_t1}) ===
{activos_str.strip()}
VIX: {datos_dia.get('vix', 'N/A')}
{regimen_str}
{sector_str}
Resumen: {datos_dia.get('resumen', '')}

=== EVENTOS MACRO PROXIMOS 30 DIAS ===
{macro_str}

=== NOTICIAS DE AYER ({fecha_t1}) ===
{noticias_str}

=== TU MEMORIA (lo que has aprendido en dias anteriores) ===
{memoria_str}

=== TU CARTERA ACTUAL ===
Capital total:  {estado['capital_total']:>10.2f}
Cash:           {estado['cash']:>10.2f}  ({estado['cash_pct']:.1f}% de la cartera)
Retorno total:  {estado['retorno_total_pct']:+.2f}%
Dias simulados: {estado['dias_simulados']}

Posiciones abiertas:
{posiciones_str.strip()}

=== TU DECISION PARA HOY ===
Tienes {MAX_INVESTIGACIONES} consultas disponibles con 'investigar_mercado'.
USA LA HERRAMIENTA antes de decidir — es tu unica fuente de datos detallados sobre activos.
{universo_str}
{_aviso_cash(estado)}
Responde EXCLUSIVAMENTE con un JSON valido con esta estructura exacta:
{{
  "trades": [
    {{
      "ticker": "SPY",
      "accion": "comprar",
      "pct_capital": 0.20,
      "stop_loss_pct": 0.10,
      "razon": "explicacion breve"
    }}
  ],
  "memoria": [
    {{
      "tipo": "ticker",
      "tema": "SPY",
      "nota": "lo que aprendiste hoy sobre SPY que vale la pena recordar",
      "relevancia": 1
    }}
  ]
}}

Reglas trades:
- "accion": "comprar" | "vender" | "mantener"
- "pct_capital": fraccion del portfolio (0.05 a {dna.max_posicion_pct:.2f} max por posicion)
- "stop_loss_pct": 0.0 = sin stop automatico
- Si no ves oportunidad: trades=[] (mantener todo)
- Cash minimo tras operar: {dna.cash_minimo_pct:.0%} del portfolio
- Max {dna.max_activos_simultaneos} posiciones simultaneas

Reglas memoria (max 3 entradas hoy):
- "tipo": "ticker" | "macro" | "sector" | "decision" | "patron"
- "tema": el activo o tema (AAPL, Fed, tech, etc.)
- "nota": observacion concreta y util, max 200 chars
- "relevancia": 1=normal, 2=importante, 3=critico
- Solo anota lo que crees que te sera util en dias futuros
- Si no aprendiste nada nuevo, memoria=[]"""


# ── Ejecución de la herramienta ───────────────────────────────────────────────

def _calcular_rsi(series, n: int = 14) -> float:
    """RSI clásico Wilder. Retorna valor 0-100."""
    delta = series.diff().dropna()
    gain  = delta.where(delta > 0, 0.0)
    loss  = -delta.where(delta < 0, 0.0)
    avg_gain = gain.ewm(alpha=1 / n, min_periods=n).mean().iloc[-1]
    avg_loss = loss.ewm(alpha=1 / n, min_periods=n).mean().iloc[-1]
    if avg_loss < 1e-10:
        return 100.0
    rs = avg_gain / avg_loss
    return float(100 - 100 / (1 + rs))


def _investigar(entrada: dict, hasta_fecha: str, ciego: Ciego | None) -> str:
    """Atiende una petición de la herramienta. Un argumento raro no tumba el día."""
    pedido = str(entrada.get("ticker", "SPY")).strip().upper()
    try:
        dias = max(10, min(int(entrada.get("dias", 90)), 365))
    except (TypeError, ValueError):
        dias = 90
    ticker = pedido if ciego is None else ciego.real(pedido)
    if ticker is None:
        return f"{pedido} no existe en este mercado. Disponibles: {ciego.universo}."
    return _ejecutar_investigacion(ticker, hasta_fecha, dias, ciego)


def _ejecutar_investigacion(ticker: str, hasta_fecha: str, dias: int,
                            ciego: Ciego | None = None) -> str:
    """
    Resumen textual de los datos históricos REALES de un ticker.
    La caché (data/cache/research/) guarda métricas reales; el texto se genera
    al vuelo, así el modo ciego y el abierto comparten caché.
    """
    cache_path = _research_cache_path(ticker.replace("^", "").replace("=", ""), hasta_fecha, dias)
    m = None
    if cache_path.exists():
        try:
            m = json.loads(cache_path.read_text(encoding="utf-8"))["metricas"]
            m["rsi"]                       # las cachés antiguas no lo guardaban
        except (json.JSONDecodeError, KeyError):
            m = None
    if m is None:
        try:
            df = get_rango_historico(ticker, hasta_fecha, dias)
            if len(df) < 2:
                return f"Sin datos para {ticker} hasta {hasta_fecha}."
            m = _metricas_investigacion(df)
        except Exception as e:
            return f"Error al consultar {ticker}: {e}"
        cache_path.write_text(json.dumps({
            "ticker": ticker, "hasta_fecha": hasta_fecha, "dias": dias,
            "metricas": m, "ts": datetime.now().isoformat(),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    return _formatear_investigacion(ticker, hasta_fecha, dias, m, ciego)


def _metricas_investigacion(df) -> dict:
    close    = df["Close"]
    retornos = df["retorno"].dropna()
    actual   = close.iloc[-1]
    ma20 = close.tail(20).mean()
    ma50 = close.tail(50).mean()
    tendencia = ("ALCISTA" if actual > ma20 > ma50 else
                 "BAJISTA" if actual < ma20 < ma50 else "LATERAL")
    return {
        "precio_actual":     round(float(actual), 4),
        "retorno_periodo":   round(float(actual / close.iloc[0] - 1), 4),
        "volatilidad_anual": round(float(retornos.std() * 252 ** 0.5), 4),
        "max":               round(float(close.max()), 4),
        "min":               round(float(close.min()), 4),
        "drawdown_actual":   round(float(actual / close.max() - 1), 4),
        "ma20":              round(float(ma20), 4),
        "ma50":              round(float(ma50), 4),
        "tendencia":         tendencia,
        "rsi":               round(_calcular_rsi(close), 1),
        "ultimos_retornos":  [round(float(r), 4) for r in retornos.tail(5)],
    }


def _formatear_investigacion(ticker: str, hasta_fecha: str, dias: int, m: dict,
                             ciego: Ciego | None) -> str:
    def px(v: float) -> float:
        return ciego.precio(ticker, v) if ciego else v

    rsi = m["rsi"]
    etiqueta = "SOBRECOMPRADO>70" if rsi > 70 else "SOBREVENDIDO<30" if rsi < 30 else "NEUTRAL"
    ultimos = "  ".join(f"{r:+.1%}" for r in m["ultimos_retornos"])
    return (
        f"=== {ticker} | Datos hasta {hasta_fecha} | Periodo: {dias} dias ===\n"
        f"Precio actual: {px(m['precio_actual']):.2f}\n"
        f"Retorno del periodo: {m['retorno_periodo']:+.1%}\n"
        f"Volatilidad anual: {m['volatilidad_anual']:.1%}\n"
        f"Rango [{px(m['min']):.2f} - {px(m['max']):.2f}]\n"
        f"Drawdown desde maximo: {m['drawdown_actual']:.1%}\n"
        f"Tendencia (vs MA20/MA50): {m['tendencia']}\n"
        f"MA20: {px(m['ma20']):.2f}  MA50: {px(m['ma50']):.2f}\n"
        f"RSI(14): {rsi:.1f}  [{etiqueta}]\n"
        f"Ultimos 5 dias: {ultimos}\n"
    )


# ── Extracción de trades ──────────────────────────────────────────────────────

def _extraer_respuesta(response, dna: DNA) -> tuple[list[dict], list[dict]]:
    """
    Extrae trades y entradas de memoria de la respuesta del agente.
    Retorna (trades, memorias_nuevas).
    Maneja texto malformado con múltiples intentos de parsing.
    """
    texto = texto_de(response)

    # Intento 1: JSON con el formato completo {trades, memoria}
    try:
        parsed = json.loads(texto)
        if isinstance(parsed, dict):
            trades   = _validar_trades(parsed.get("trades", []),  dna)
            memorias = parsed.get("memoria", [])
            return trades, memorias
    except json.JSONDecodeError:
        pass

    # Intento 2: buscar el objeto JSON embebido en texto
    match = re.search(r"\{.*\}", texto, re.DOTALL)
    if match:
        try:
            parsed = json.loads(match.group())
            if isinstance(parsed, dict):
                trades   = _validar_trades(parsed.get("trades", []), dna)
                memorias = parsed.get("memoria", [])
                return trades, memorias
        except json.JSONDecodeError:
            pass

    # Intento 3: formato antiguo — solo lista de trades (sin memoria)
    try:
        parsed = json.loads(texto)
        if isinstance(parsed, list):
            return _validar_trades(parsed, dna), []
    except json.JSONDecodeError:
        pass

    match = re.search(r"\[.*?\]", texto, re.DOTALL)
    if match:
        try:
            trades = json.loads(match.group())
            if isinstance(trades, list):
                return _validar_trades(trades, dna), []
        except json.JSONDecodeError:
            pass

    # Sin parsear: no operar, sin memoria
    return [], []


def _validar_trades(trades: list, dna: DNA) -> list[dict]:
    """Filtra y normaliza la lista de trades según los límites del DNA."""
    validos = []
    for t in trades:
        if not isinstance(t, dict):
            continue
        ticker  = str(t.get("ticker", "")).upper()
        accion  = str(t.get("accion", "")).lower()
        razon   = str(t.get("razon", ""))
        try:
            pct_cap = float(t.get("pct_capital") or 0)
            stop    = float(t.get("stop_loss_pct", dna.stop_loss_pct))
        except (TypeError, ValueError):
            continue

        if not ticker or accion not in ("comprar", "vender", "mantener"):
            continue

        # Respetar límite máximo de posición del DNA
        pct_cap = min(pct_cap, dna.max_posicion_pct)

        validos.append({
            "ticker":         ticker,
            "accion":         accion,
            "pct_capital":    pct_cap,
            "stop_loss_pct":  stop,
            "razon":          razon,
        })

    return validos


# ── Test ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("=== TEST BROKER — Un dia real de simulacion ===\n")

    from agents.dna import crear_generacion_inicial
    from data.market_fetcher import get_dia_para_agente
    from data.news_fetcher import get_noticias_para_agente

    # Usamos a Warren (conservador value) en un dia historico importante
    fecha_trading = "2022-06-15"  # dia que la Fed subio 75bp
    warren = crear_generacion_inicial()[0]

    print(f"Agente: {warren.nombre} [{warren.perfil_riesgo}]")
    print(f"Fecha de trading: {fecha_trading}")

    # Datos reales del dia anterior (T-1)
    datos_dia = get_dia_para_agente(fecha_trading)
    noticias  = get_noticias_para_agente(fecha_trading)

    print(f"Mercado T-1: {datos_dia['resumen']}")
    print(f"Noticias T-1: {len(noticias)} articulos")

    portfolio = Portfolio()

    print("\nLlamando al LLM (puede usar herramienta de investigacion)...\n")
    trades = decidir(warren, datos_dia, noticias, portfolio, fecha_trading)

    if trades:
        print(f"Trades decididos ({len(trades)}):")
        for t in trades:
            print(f"  {t['accion'].upper():8s} {t['ticker']:10s} "
                  f"{t['pct_capital']:.0%} del portfolio | {t['razon'][:60]}")
    else:
        print("Decision: mantener todo en cash (sin operaciones)")
