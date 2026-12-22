"""
Lanzador persistente de la simulacion Darwin.

Reinicia darwin_loop.py automaticamente si se para (cap, crash, timeout).
Se detiene solo cuando la simulacion llega a SIM_END.

Ejecutar UNA VEZ como proceso independiente:
  pythonw.exe run_forever.py   (sin ventana, completamente desacoplado)
  python run_forever.py        (con ventana, para depurar)
"""
import sys, os, json, time, subprocess
from pathlib import Path
from datetime import datetime

ROOT      = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import settings as cfg

LOG_PATH  = cfg.MEMORY_DIR / "run_forever.log"
LOCK_PATH = cfg.MEMORY_DIR / "run_forever.lock"
DB_PATH   = cfg.MEMORY_DIR / "db.json"
SIM_END   = cfg.SIM_END
PYTHON    = sys.executable                      # el mismo intérprete que lanza este script
SCRIPT    = str(ROOT / "evolve" / "darwin_loop.py")
PAUSA_SEG = 10   # pausa entre reinicios

def log(msg: str):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    linea = f"[{ts}] {msg}"
    print(linea, flush=True)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(linea + "\n")

def simulacion_completa() -> bool:
    if not DB_PATH.exists():
        return False
    try:
        d = json.loads(DB_PATH.read_text(encoding="utf-8"))
        # La última sesión (31-dic) es anterior a SIM_END: comparar fechas no terminaba nunca
        return bool(d.get("completa")) or d.get("fecha_actual", "") >= SIM_END
    except Exception:
        return False

def estado_actual() -> str:
    if not DB_PATH.exists():
        return "sin estado"
    try:
        d = json.loads(DB_PATH.read_text(encoding="utf-8"))
        return (f"gen={d.get('generacion',0)} "
                f"fecha={d.get('fecha_actual','')} "
                f"gasto=${d.get('gasto_usd',0):.2f}")
    except Exception:
        return "error leyendo estado"

# ── Lock: evitar instancias duplicadas ───────────────────────────────────────
def _pid_vivo(pid: int) -> bool:
    """True si el proceso sigue vivo (Windows, Linux y macOS)."""
    if os.name == "nt":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x0400, False, pid)
        if handle:
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


my_pid = os.getpid()
if LOCK_PATH.exists():
    try:
        old_pid = int(LOCK_PATH.read_text().strip())
        # Comprobar si ese PID sigue vivo
        if _pid_vivo(old_pid):
            print(f"Ya hay una instancia corriendo (PID {old_pid}). Saliendo.")
            sys.exit(0)
    except Exception:
        pass  # PID muerto o lock corrupto — continuar

LOCK_PATH.write_text(str(my_pid))

import atexit
def _limpiar_lock():
    try:
        LOCK_PATH.unlink(missing_ok=True)
    except Exception:
        pass
atexit.register(_limpiar_lock)

log("=" * 60)
log("run_forever.py iniciado")
log(f"Estado: {estado_actual()}")

run = 0
while not simulacion_completa():
    run += 1
    log(f"--- Run #{run} | {estado_actual()}")

    try:
        proc = subprocess.run(
            [PYTHON, SCRIPT],
            cwd=str(ROOT),
            timeout=None,   # sin timeout — corre hasta que termine
        )
        log(f"darwin_loop.py salio con codigo {proc.returncode}")
    except Exception as e:
        log(f"ERROR lanzando proceso: {e}")

    if simulacion_completa():
        break
    if DB_PATH.exists() and json.loads(DB_PATH.read_text(encoding="utf-8")).get("pausada_por_gasto"):
        log("Tope de gasto alcanzado. Sube MAX_GASTO_USD para continuar.")
        sys.exit(0)

    log(f"Pausa {PAUSA_SEG}s antes de reiniciar...")
    time.sleep(PAUSA_SEG)

log("=" * 60)
log(f"SIMULACION COMPLETA. Estado final: {estado_actual()}")
