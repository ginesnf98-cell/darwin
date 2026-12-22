"""
Única puerta de salida hacia la API: enmascara (modo ciego) y cuenta el gasto.

Que sea única importa por dos motivos: el tope de gasto incluye también las
llamadas de cruce y mutación, y el modo ciego se puede probar en un solo sitio.
"""
from __future__ import annotations
import anthropic
import settings as cfg
from agents.ciego import Ciego

client = anthropic.Anthropic(api_key=cfg.ANTHROPIC_API_KEY or "sin-clave")

_gasto_acumulado_usd: float = 0.0


def get_gasto_acumulado() -> float:
    return _gasto_acumulado_usd


def reset_gasto_acumulado():
    global _gasto_acumulado_usd
    _gasto_acumulado_usd = 0.0


def coste(model: str, tokens_in: int, tokens_out: int) -> float:
    """Coste en USD. Un modelo sin precio conocido se cobra al más caro de la tabla."""
    for prefijo, (ci, co) in cfg.PRECIOS_USD_MTOK.items():
        if model.startswith(prefijo):
            break
    else:
        ci, co = max(cfg.PRECIOS_USD_MTOK.values(), key=lambda p: p[1])
    return (tokens_in * ci + tokens_out * co) / 1e6


def _enmascarar(contenido, ciego: Ciego):
    if isinstance(contenido, str):
        return ciego.texto(contenido)
    if isinstance(contenido, list):
        return [{**b, "content": ciego.texto(b["content"])}
                if isinstance(b, dict) and isinstance(b.get("content"), str) else b
                for b in contenido]
    return contenido


def llamar(ciego: Ciego | None = None, **kw):
    """client.messages.create con enmascarado y control de gasto."""
    global _gasto_acumulado_usd
    if ciego is not None:
        if "system" in kw:
            kw["system"] = ciego.texto(kw["system"])
        kw["messages"] = [{**m, "content": _enmascarar(m["content"], ciego)}
                          for m in kw["messages"]]
    r = client.messages.create(**kw)
    _gasto_acumulado_usd += coste(kw["model"], r.usage.input_tokens, r.usage.output_tokens)
    return r


def texto_de(respuesta) -> str:
    return "".join(b.text for b in respuesta.content if hasattr(b, "text")).strip()
