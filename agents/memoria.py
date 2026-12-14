"""
Sistema de memoria personal de cada agente.

Cada agente lleva su propio cuaderno de notas que crece día a día.
Cuando investiga un activo, cuando observa un patrón, cuando aprende
de un error — todo queda registrado con fecha.

La memoria se incluye en el prompt de cada día, así el agente recuerda
lo que vio antes y puede construir sobre ese conocimiento.

Tipos de entrada:
  "ticker"  — aprendizaje sobre un activo concreto (AAPL, GLD, SPY...)
  "macro"   — patrón macroeconómico observado (Fed, inflación, ciclos...)
  "sector"  — dinámica de un sector (tech vende masivamente, financiero en presión...)
  "decision"— reflexión sobre una decisión propia (compré X porque Y, resultó Z)
  "patron"  — patrón de mercado que el agente ha detectado
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
import json

MAX_ENTRADAS    = 80   # máximo total de memorias
MAX_EN_PROMPT   = 10   # máximo a incluir en cada prompt (las más relevantes)
MAX_CHARS_NOTA  = 150  # máximo de caracteres por nota (síntesis más agresiva = menos tokens)


@dataclass
class EntradaMemoria:
    fecha:  str           # "2022-06-15"
    tipo:   str           # ticker | macro | sector | decision | patron
    tema:   str           # activo o tema: "AAPL", "inflacion", "tech sector", "mi_compra_SPY"
    nota:   str           # la observación concreta, máx MAX_CHARS_NOTA chars
    relevancia: int = 1   # 1=normal, 2=importante, 3=critico (el agente lo decide)

    def to_dict(self) -> dict:
        return {"fecha": self.fecha, "tipo": self.tipo,
                "tema": self.tema, "nota": self.nota, "relevancia": self.relevancia}

    @classmethod
    def from_dict(cls, d: dict) -> EntradaMemoria:
        return cls(**d)

    def __str__(self) -> str:
        prefijo = {"ticker": "ACTIVO", "macro": "MACRO", "sector": "SECTOR",
                   "decision": "DECISION", "patron": "PATRON"}.get(self.tipo, self.tipo.upper())
        rel_str = " [!!]" if self.relevancia >= 3 else (" [!]" if self.relevancia >= 2 else "")
        return f"[{self.fecha}] [{prefijo}:{self.tema}]{rel_str} {self.nota}"


class Memoria:
    """Cuaderno de notas personal de un agente."""

    def __init__(self):
        self.entradas: list[EntradaMemoria] = []

    def agregar(self, entradas_raw: list[dict], fecha: str):
        """
        Agrega nuevas entradas escritas por el agente.
        entradas_raw: lista de dicts con {tipo, tema, nota, relevancia?}
        """
        for e in entradas_raw[:5]:  # máx 5 entradas por día
            try:
                nota = str(e.get("nota", "")).strip()[:MAX_CHARS_NOTA]
                if not nota:
                    continue
                self.entradas.append(EntradaMemoria(
                    fecha=fecha,
                    tipo=str(e.get("tipo", "patron")),
                    tema=str(e.get("tema", "general")).upper(),
                    nota=nota,
                    relevancia=int(e.get("relevancia", 1)),
                ))
            except Exception:
                continue

        # Podar si supera el máximo (elimina las más antiguas y menos relevantes)
        if len(self.entradas) > MAX_ENTRADAS:
            self.entradas.sort(key=lambda x: (x.relevancia, x.fecha))
            self.entradas = self.entradas[-(MAX_ENTRADAS):]

    def para_prompt(self, tema_actual: str = "") -> str:
        """
        Formatea la memoria para incluir en el prompt del agente.
        Prioriza: entradas recientes + entradas relevantes al tema actual.
        """
        if not self.entradas:
            return "(Sin memorias todavia — este es tu primer dia)"

        # Ordenar: más relevantes primero, luego más recientes
        candidatas = sorted(
            self.entradas,
            key=lambda x: (x.relevancia * 10 + (1 if tema_actual.upper() in x.tema else 0),
                           x.fecha),
            reverse=True,
        )[:MAX_EN_PROMPT]

        # Volver a ordenar por fecha para que sea legible cronológicamente
        candidatas.sort(key=lambda x: x.fecha)

        return "\n".join(str(e) for e in candidatas)

    def resumen_ticker(self, ticker: str) -> str:
        """Devuelve todo lo que el agente sabe sobre un ticker concreto."""
        entradas = [e for e in self.entradas if ticker.upper() in e.tema]
        if not entradas:
            return f"No tienes memorias sobre {ticker}."
        return "\n".join(str(e) for e in sorted(entradas, key=lambda x: x.fecha))

    def to_list(self) -> list[dict]:
        return [e.to_dict() for e in self.entradas]

    @classmethod
    def from_list(cls, data: list[dict]) -> Memoria:
        m = cls()
        m.entradas = [EntradaMemoria.from_dict(d) for d in data]
        return m

    def __len__(self) -> int:
        return len(self.entradas)
