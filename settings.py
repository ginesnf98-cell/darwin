"""
Configuración centralizada de Darwin.
Lee la API key y los modelos de un fichero .env en la raíz del proyecto
(copia .env.example a .env y rellénalo).
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# Opcional: en Windows con antivirus o proxy corporativo, usa los certificados del sistema.
try:
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass

load_dotenv(Path(__file__).parent / ".env", override=True)

# ── LLM ──────────────────────────────────────────────────────────────────────
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
# Decisiones diarias de trading: Haiku (barato, rápido, suficiente para JSON estructurado)
BROKER_LLM        = os.getenv("BROKER_LLM",     "claude-haiku-4-5-20251001")
# Crossover/mutación de DNA (solo en los checkpoints trimestrales)
REFLECTION_LLM    = os.getenv("REFLECTION_LLM", "claude-opus-4-7")
# Alias para compatibilidad
DEFAULT_LLM       = os.getenv("DEFAULT_LLM",    BROKER_LLM)

# ── Paths ─────────────────────────────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).parent
DATA_DIR     = Path(os.getenv("DARWIN_DATA", PROJECT_ROOT / "data" / "cache"))
NEWS_CACHE   = DATA_DIR / "news"
MEMORY_DIR   = Path(os.getenv("DARWIN_MEMORY", PROJECT_ROOT / "memory"))   # una carpeta por experimento

for _d in (DATA_DIR, NEWS_CACHE, MEMORY_DIR,
           MEMORY_DIR / "agents", MEMORY_DIR / "elite", MEMORY_DIR / "generations"):
    _d.mkdir(parents=True, exist_ok=True)

# ── Simulación ────────────────────────────────────────────────────────────────
# GDELT DOC 2.0 es fiable desde 2017; yfinance tiene mercado desde 2005
SIM_START = "2015-01-01"
SIM_END   = "2025-01-01"

# ── Activos ───────────────────────────────────────────────────────────────────
ACTIVOS = [
    # Índices USA
    "SPY", "QQQ", "DIA", "IWM",
    # Bonos
    "TLT", "IEF",
    # Materias primas
    "GLD", "USO",
    # Volatilidad
    "^VIX",
    # Forex
    "EURUSD=X",
    # Sectores (para agentes especializados)
    "XLF",  # financiero
    "XLK",  # tecnología
    "XLE",  # energía
    "XLV",  # salud
]

# ── Parámetros de evolución ───────────────────────────────────────────────────
CAPITAL_INICIAL    = 1_000.0     # dinero falso por agente (euros)
N_AGENTES          = 8           # 3 conservadores, 3 moderados, 2 agresivos
DIAS_POR_GEN       = 63          # 1 trimestre por generación (~40 generaciones en 10 años)
N_GENERACIONES     = 40          # 40 generaciones = 10 años de historia

# ── Validez del experimento ───────────────────────────────────────────────────
# Coste por operación (comisión + deslizamiento) en puntos básicos sobre el importe.
COSTE_BPS          = float(os.getenv("COSTE_BPS", "5"))
# Modo ciego: el modelo no ve tickers, fechas ni niveles de precio reales.
MODO_CIEGO         = os.getenv("DARWIN_CIEGO", "0") == "1"
SEMILLA_CIEGO      = int(os.getenv("DARWIN_SEMILLA", "7"))

# ── Precios de la API (USD por millón de tokens: entrada, salida) ─────────────
# https://platform.claude.com/docs/en/about-claude/pricing (consultado 2026-12-22)
PRECIOS_USD_MTOK = {
    "claude-haiku-4-5": (1.00, 5.00),
    "claude-haiku-5-5": (0.10, 0.50),     # prompts de hasta 100.000 tokens
    "claude-opus-4-7":  (5.00, 25.00),
    "claude-opus-5-6":  (4.00, 20.00),
}

# ── Límite de gasto API ───────────────────────────────────────────────────────
# El loop se detiene si supera este umbral (incluye cruces y mutaciones).
MAX_GASTO_USD      = float(os.getenv("MAX_GASTO_USD", "200.0"))

if __name__ == "__main__":
    print(f"API key:       {'OK' if ANTHROPIC_API_KEY else 'FALTA'}")
    print(f"Broker LLM:    {BROKER_LLM}")
    print(f"Reflexión:     {REFLECTION_LLM}")
    print(f"Project root:  {PROJECT_ROOT}")
    print(f"Data dir:      {DATA_DIR}")
    print(f"Sim range:     {SIM_START} -> {SIM_END}")
    print(f"Activos:       {len(ACTIVOS)} tickers")
