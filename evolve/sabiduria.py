"""
Memoria de élite persistente entre generaciones (mejora F del plan).

Después de cada checkpoint se guardan las lecciones más relevantes de los
agentes que mejor lo hicieron en un "libro de sabiduría" común
(memory/elite/wisdom.json). Los hijos que nacen por crossover leen ese libro,
así el conocimiento no se pierde aunque su autor sea eliminado.
"""
from __future__ import annotations
import json
import sys
from pathlib import Path as _P
sys.path.insert(0, str(_P(__file__).resolve().parents[1]))  # raíz del proyecto

import settings as cfg

WISDOM_PATH = cfg.MEMORY_DIR / "elite" / "wisdom.json"
MAX_LECCIONES = 30          # el libro guarda como mucho las 30 más recientes
AGENTES_POR_CHECKPOINT = 3  # se leen los 3 mejores agentes no eliminados
LECCIONES_POR_AGENTE = 3    # y de cada uno sus 3 memorias más relevantes


def cargar(path: _P = WISDOM_PATH) -> list[dict]:
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []


def actualizar(clasificacion: list[dict], generacion: int, fecha_fin: str,
               path: _P = WISDOM_PATH) -> list[dict]:
    """Añade al libro las mejores lecciones de este checkpoint y lo devuelve."""
    libro = cargar(path)
    vistas = {l["nota"] for l in libro}

    candidatos = [x for x in clasificacion if not x["resultado"].get("eliminado")]
    candidatos.sort(key=lambda x: -x["resultado"].get("score", 0.0))

    for item in candidatos[:AGENTES_POR_CHECKPOINT]:
        agente, portfolio = item["agente"], item["portfolio"]
        # más relevantes primero y, a igual relevancia, las más recientes
        entradas = sorted(portfolio.memoria.entradas,
                          key=lambda m: (m.relevancia, m.fecha), reverse=True)
        for m in entradas[:LECCIONES_POR_AGENTE]:
            if m.nota in vistas:
                continue
            vistas.add(m.nota)
            libro.append({
                "generacion": generacion,
                "fecha_checkpoint": fecha_fin,
                "agente": agente.nombre,
                "liga": agente.perfil_riesgo,
                "score": round(item["resultado"].get("score", 0.0), 3),
                "fecha": m.fecha, "tipo": m.tipo, "tema": m.tema,
                "nota": m.nota, "relevancia": m.relevancia,
            })

    libro = libro[-MAX_LECCIONES:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(libro, ensure_ascii=False, indent=2), encoding="utf-8")
    return libro


def resumen(liga: str | None = None, max_n: int = 8, path: _P = WISDOM_PATH) -> str:
    """Texto para el prompt del crossover. Prioriza la liga del hijo."""
    libro = cargar(path)
    if not libro:
        return "  (todavía no hay lecciones acumuladas)"
    propias = [l for l in libro if l["liga"] == liga]
    otras = [l for l in libro if l["liga"] != liga]
    elegidas = (sorted(propias, key=lambda l: -l["relevancia"]) +
                sorted(otras, key=lambda l: -l["relevancia"]))[:max_n]
    return "\n".join(
        f"  - [{l['fecha']}] {l['agente']} ({l['liga']}, score {l['score']}): {l['nota']}"
        for l in elegidas
    )
