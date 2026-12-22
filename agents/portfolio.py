"""
Motor de cartera con capital falso ejecutado a precios REALES de mercado.

Regla de oro: cada compra/venta se ejecuta al precio de cierre real del día
(obtenido de yfinance), menos un coste fijo por operación (COSTE_BPS).

Posición = unidades exactas (no valor en $), para que splits y dividendos
no distorsionen el historial.
"""
from __future__ import annotations
import sys
from pathlib import Path as _P
sys.path.insert(0, str(_P(__file__).resolve().parents[1]))  # raíz del proyecto

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional
import settings as cfg
from agents.memoria import Memoria

if TYPE_CHECKING:
    from agents.dna import DNA


# Multiplicador del stop-loss según el régimen de mercado (mejora G del plan)
FACTOR_STOP = {"BULL": 0.8, "BEAR": 1.5, "TRANSICION": 1.0}


def factor_stop(regimen: Optional[str]) -> float:
    return FACTOR_STOP.get(regimen or "", 1.0)


@dataclass
class Portfolio:
    capital_inicial: float = cfg.CAPITAL_INICIAL
    cash: float = field(init=False)

    # {ticker: {unidades, precio_entrada, fecha_entrada}}
    posiciones: dict = field(default_factory=dict)

    # Histórico de valor total del portfolio (un float por día simulado)
    historial_valores: list[float] = field(default_factory=list)

    # Log de todas las operaciones ejecutadas
    historial_trades: list[dict] = field(default_factory=list)

    # Cash al cierre de cada día (para medir la exposición media al mercado)
    historial_cash: list[float] = field(default_factory=list)

    # Comisión + deslizamiento por operación, en puntos básicos
    coste_bps: float = cfg.COSTE_BPS

    # Contador de días simulados
    dias_simulados: int = 0

    # Memoria personal del agente — crece día a día
    memoria: Memoria = field(default_factory=Memoria)

    def __post_init__(self):
        self.cash = self.capital_inicial

    # ── Consultas ──────────────────────────────────────────────────────────────

    def valor_total(self, precios: dict[str, float]) -> float:
        """Valor total del portfolio a precios actuales."""
        total = self.cash
        for ticker, pos in self.posiciones.items():
            precio = precios.get(ticker)
            if precio:
                total += pos["unidades"] * precio
        return total

    def estado(self, precios: Optional[dict[str, float]] = None) -> dict:
        """
        Estado legible para incluir en el prompt del agente.
        precios: dict {ticker: close_price} del día actual (T-1 desde perspectiva del agente).
        """
        total = self.valor_total(precios) if precios else self.cash
        retorno_total = (total - self.capital_inicial) / self.capital_inicial

        posiciones_resumen = {}
        for ticker, pos in self.posiciones.items():
            precio_actual = (precios or {}).get(ticker)
            if precio_actual:
                valor_pos = pos["unidades"] * precio_actual
                pnl_pct = (precio_actual - pos["precio_entrada"]) / pos["precio_entrada"]
                posiciones_resumen[ticker] = {
                    "unidades":       round(pos["unidades"], 4),
                    "precio_entrada": round(pos["precio_entrada"], 2),
                    "precio_actual":  round(precio_actual, 2),
                    "valor":          round(valor_pos, 2),
                    "pct_portfolio":  round(valor_pos / total * 100, 1) if total > 0 else 0,
                    "pnl_pct":        round(pnl_pct * 100, 2),
                    "dias_en_cartera": pos.get("dias_en_cartera", 0),
                }
            else:
                posiciones_resumen[ticker] = {
                    "unidades":       round(pos["unidades"], 4),
                    "precio_entrada": round(pos["precio_entrada"], 2),
                    "precio_actual":  "sin_dato",
                    "pnl_pct":        "sin_dato",
                }

        return {
            "capital_total":    round(total, 2),
            "cash":             round(self.cash, 2),
            "cash_pct":         round(self.cash / total * 100, 1) if total > 0 else 100.0,
            "posiciones":       posiciones_resumen,
            "retorno_total_pct": round(retorno_total * 100, 2),
            "dias_simulados":   self.dias_simulados,
        }

    # ── Ejecución ──────────────────────────────────────────────────────────────

    def ejecutar_dia(self, trades: list[dict], precios_cierre: dict[str, float], fecha: str,
                     regimen: Optional[str] = None, limites: "Optional[DNA]" = None) -> list[dict]:
        """
        Ejecuta los trades del agente al cierre del día.
        trades: [{"ticker", "accion", "pct_capital", "razon"}]
        precios_cierre: precios reales de cierre de cada activo ese día.
        regimen: "BULL" | "BEAR" | "TRANSICION" visto con datos de T-1 (ajusta los stops).
        limites: DNA del agente. Si se pasa, el motor hace cumplir sus genes de riesgo
                 (posición máxima acumulada, cash mínimo y nº de activos).
        Retorna: lista de ejecuciones con detalles.
        """
        total_antes = self.valor_total(precios_cierre)
        ejecuciones = []

        # 1. Primero verifica stop-losses automáticos (DNA los define, el régimen los ajusta)
        stops = self._verificar_stops(precios_cierre, fecha, regimen)
        ejecuciones.extend(stops)

        # 2. Procesa las órdenes del agente
        for trade in trades:
            ticker  = trade.get("ticker", "").upper()
            accion  = trade.get("accion", "").lower()
            pct_cap = float(trade.get("pct_capital", 0))
            razon   = trade.get("razon", "")
            stop_loss_pct = trade.get("stop_loss_pct", 0.0)

            if not ticker or accion == "mantener":
                continue

            precio = precios_cierre.get(ticker)
            if not precio:
                ejecuciones.append({
                    "fecha": fecha, "ticker": ticker, "accion": "RECHAZADO",
                    "motivo": f"sin precio para {ticker}", "razon_agente": razon,
                })
                continue

            if accion == "comprar" and limites is not None:
                pct_cap, motivo = self._ajustar_a_limites(ticker, pct_cap, precio, total_antes, limites)
                if motivo:
                    ejecuciones.append({
                        "fecha": fecha, "ticker": ticker, "accion": "RECHAZADO",
                        "motivo": motivo, "razon_agente": razon,
                    })
                    continue

            if accion == "comprar":
                result = self._comprar(ticker, pct_cap, precio, total_antes, fecha, razon, stop_loss_pct)
            elif accion == "vender":
                result = self._vender(ticker, pct_cap, precio, total_antes, fecha, razon)
            else:
                result = {"fecha": fecha, "ticker": ticker, "accion": "IGNORADO", "motivo": f"accion desconocida: {accion}"}

            ejecuciones.append(result)

        # 3. Actualizar días en cartera
        for pos in self.posiciones.values():
            pos["dias_en_cartera"] = pos.get("dias_en_cartera", 0) + 1

        # 4. Registrar valor del día en historial
        valor_hoy = self.valor_total(precios_cierre)
        self.historial_valores.append(valor_hoy)
        self.historial_cash.append(self.cash)
        self.dias_simulados += 1
        self.historial_trades.extend(ejecuciones)

        return ejecuciones

    def _ajustar_a_limites(self, ticker: str, pct_cap: float, precio: float,
                           total: float, dna: "DNA") -> tuple[float, str]:
        """Recorta la compra a lo que permiten los genes de riesgo del agente."""
        if ticker not in self.posiciones and len(self.posiciones) >= dna.max_activos_simultaneos:
            return 0.0, "limite de posiciones simultaneas"
        actual = self.posiciones.get(ticker, {}).get("unidades", 0.0) * precio / total
        hueco_posicion = dna.max_posicion_pct - actual
        hueco_cash = self.cash / total - dna.cash_minimo_pct
        permitido = min(pct_cap, hueco_posicion, hueco_cash)
        if permitido < 0.005:
            return 0.0, "limite de riesgo del ADN (posicion maxima o cash minimo)"
        return permitido, ""

    def _comprar(self, ticker: str, pct_cap: float, precio: float,
                 total_portfolio: float, fecha: str, razon: str, stop_loss_pct: float) -> dict:
        """Compra ticker con pct_cap% del portfolio total."""
        pct_cap = max(0.0, min(pct_cap, 0.95))  # clamp a [0, 95%]
        importe = total_portfolio * pct_cap

        # No gastar más cash del disponible
        importe = min(importe, self.cash * 0.99)

        if importe < 1.0:
            return {"fecha": fecha, "ticker": ticker, "accion": "RECHAZADO",
                    "motivo": "cash insuficiente", "razon_agente": razon}

        # El coste de operar sale del importe: con 5 pb, de 100 $ se invierten 99,95 $
        unidades = importe * (1 - self.coste_bps / 1e4) / precio

        if ticker in self.posiciones:
            # Promediar con la posición existente
            pos = self.posiciones[ticker]
            total_uni = pos["unidades"] + unidades
            precio_prom = (pos["unidades"] * pos["precio_entrada"] + unidades * precio) / total_uni
            pos["unidades"] = total_uni
            pos["precio_entrada"] = precio_prom
            pos["stop_loss_pct"] = stop_loss_pct or pos.get("stop_loss_pct", 0)
        else:
            self.posiciones[ticker] = {
                "unidades":       unidades,
                "precio_entrada": precio,
                "fecha_entrada":  fecha,
                "dias_en_cartera": 0,
                "stop_loss_pct":  stop_loss_pct,
            }

        self.cash -= importe

        return {
            "fecha":     fecha,
            "ticker":    ticker,
            "accion":    "COMPRADO",
            "unidades":  round(unidades, 4),
            "precio":    round(precio, 2),
            "importe":   round(importe, 2),
            "pct_capital_usado": round(pct_cap * 100, 1),
            "razon_agente": razon,
        }

    def _vender(self, ticker: str, pct_cap: float, precio: float,
                total_portfolio: float, fecha: str, razon: str) -> dict:
        """Vende pct_cap% del portfolio total en valor de este ticker."""
        if ticker not in self.posiciones:
            return {"fecha": fecha, "ticker": ticker, "accion": "RECHAZADO",
                    "motivo": "no hay posicion abierta", "razon_agente": razon}

        pos = self.posiciones[ticker]
        importe_a_vender = total_portfolio * pct_cap
        unidades_a_vender = importe_a_vender / precio
        unidades_a_vender = min(unidades_a_vender, pos["unidades"])

        ingreso = unidades_a_vender * precio * (1 - self.coste_bps / 1e4)
        self.cash += ingreso

        pnl_pct = (precio - pos["precio_entrada"]) / pos["precio_entrada"]

        if unidades_a_vender >= pos["unidades"] * 0.99:
            del self.posiciones[ticker]
            accion_real = "VENDIDO_TOTAL"
        else:
            pos["unidades"] -= unidades_a_vender
            accion_real = "VENDIDO_PARCIAL"

        return {
            "fecha":            fecha,
            "ticker":           ticker,
            "accion":           accion_real,
            "unidades":         round(unidades_a_vender, 4),
            "precio":           round(precio, 2),
            "ingreso":          round(ingreso, 2),
            "pnl_pct":          round(pnl_pct * 100, 2),
            "razon_agente":     razon,
        }

    def _verificar_stops(self, precios: dict[str, float], fecha: str,
                         regimen: Optional[str] = None) -> list[dict]:
        """Cierra posiciones que hayan caído por debajo de su stop-loss.

        Stop dinámico por régimen: en BEAR se da más holgura (los rebotes son
        violentos) y en BULL se aprieta para proteger beneficios.
        """
        stops_ejecutados = []
        tickers_a_cerrar = []
        factor = factor_stop(regimen)

        for ticker, pos in self.posiciones.items():
            stop_pct = pos.get("stop_loss_pct", 0.0) * factor
            if stop_pct <= 0:
                continue
            precio_actual = precios.get(ticker)
            if not precio_actual:
                continue
            caida = (precio_actual - pos["precio_entrada"]) / pos["precio_entrada"]
            if caida <= -abs(stop_pct):
                tickers_a_cerrar.append((ticker, precio_actual, caida))

        for ticker, precio, caida in tickers_a_cerrar:
            result = self._vender(ticker, 1.0, precio,
                                  self.valor_total(precios), fecha,
                                  f"STOP-LOSS activado: caida {caida:.1%}")
            result["accion"] = "STOP_LOSS"
            stops_ejecutados.append(result)

        return stops_ejecutados

    def exposicion_media(self, ultimos: Optional[int] = None) -> Optional[float]:
        """Fracción media del capital invertida (0 = siempre en cash, 1 = siempre invertido)."""
        n = min(len(self.historial_cash), len(self.historial_valores))
        if ultimos:
            n = min(n, ultimos)
        if n == 0:
            return None
        pares = zip(self.historial_cash[-n:], self.historial_valores[-n:])
        return sum(1 - c / v for c, v in pares if v > 0) / n

    # ── Serialización ──────────────────────────────────────────────────────────

    def to_dict(self) -> dict:
        return {
            "capital_inicial":   self.capital_inicial,
            "cash":              self.cash,
            "posiciones":        self.posiciones,
            "historial_valores": self.historial_valores,
            "historial_trades":  self.historial_trades,
            "historial_cash":    self.historial_cash,
            "dias_simulados":    self.dias_simulados,
            "memoria":           self.memoria.to_list(),
        }

    @classmethod
    def from_dict(cls, d: dict) -> Portfolio:
        p = cls(capital_inicial=d["capital_inicial"])
        p.cash              = d["cash"]
        p.posiciones        = d["posiciones"]
        p.historial_valores = d["historial_valores"]
        p.historial_trades  = d["historial_trades"]
        p.historial_cash    = d.get("historial_cash", [])   # estados antiguos no lo tienen
        p.dias_simulados    = d["dias_simulados"]
        p.memoria           = Memoria.from_list(d.get("memoria", []))
        return p


# ── Test ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("=== TEST PORTFOLIO ===")

    # Precios reales del 2020-03-13 (lo que ve el agente antes del lunes negro)
    from data.market_fetcher import get_dia
    dia_t1 = get_dia("2020-03-13")
    precios_t1 = {t: d["close"] for t, d in dia_t1["activos"].items()}

    # Precios reales del 2020-03-16 (el dia negro — ejecucion real)
    dia_t  = get_dia("2020-03-16")
    precios_t = {t: d["close"] for t, d in dia_t["activos"].items()}

    p = Portfolio()
    print(f"Capital inicial: ${p.capital_inicial:,.0f}")

    # Simulamos que el agente decide comprar SPY y GLD
    trades = [
        {"ticker": "SPY", "accion": "comprar", "pct_capital": 0.40,
         "razon": "mercado en soporte, compra defensiva", "stop_loss_pct": 0.15},
        {"ticker": "GLD", "accion": "comprar", "pct_capital": 0.20,
         "razon": "oro como cobertura de incertidumbre"},
    ]

    # Ejecutar el dia negro (precios reales)
    ejecuciones = p.ejecutar_dia(trades, precios_t, "2020-03-16")
    for e in ejecuciones:
        print(f"  {e['accion']:15s} {e.get('ticker',''):6s} ${e.get('importe', e.get('ingreso', 0)):,.0f}")

    estado = p.estado(precios_t)
    print(f"\nValor portfolio: ${estado['capital_total']:,.2f}")
    print(f"Retorno:         {estado['retorno_total_pct']:+.2f}%")
    print(f"Cash:            ${estado['cash']:,.0f} ({estado['cash_pct']:.1f}%)")
    print("Posiciones:")
    for ticker, pos in estado["posiciones"].items():
        print(f"  {ticker}: {pos['pnl_pct']:+.2f}% P&L | {pos['pct_portfolio']:.1f}% del portfolio")
