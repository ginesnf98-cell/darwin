<p align="center">
  <img src="docs/portada.gif" width="100%" alt="Darwin en pixel art: ocho agentes operan sobre un gráfico de bolsa; cada trimestre el juez elimina a los dos peores y los dos mejores se cruzan y nacen hijos con la mezcla de sus colores">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/agentes-8-ffcd38?style=for-the-badge&labelColor=10102a" alt="8 agentes">
  <img src="https://img.shields.io/badge/backtest-2015%E2%80%932025-3df29b?style=for-the-badge&labelColor=10102a" alt="backtest 2015–2025">
  <img src="https://img.shields.io/badge/ADN-prompt-c77dff?style=for-the-badge&labelColor=10102a" alt="ADN = prompt">
  <img src="https://img.shields.io/badge/dinero-ficticio-ff4f6d?style=for-the-badge&labelColor=10102a" alt="dinero ficticio">
</p>

# Darwin

**Evolución de agentes inversores con LLM.** Ocho agentes con Claude reciben cada día datos reales del mercado y deciden qué comprar o vender. Cada trimestre un juez los puntúa, los peores se eliminan, los mejores se cruzan y de ahí nacen agentes nuevos. Es un backtest de 2015 a 2025 con dinero ficticio y precios reales.

*English summary: an evolutionary simulation where LLM trading agents (Claude) trade daily on real 2015–2025 market data with fake money. Every quarter a judge scores them per risk league, the bottom 25 % are eliminated, the top two are crossed over by a reasoning model, and weak survivors are mutated. Research toy, not investment advice.*

---

## Cómo funciona

```mermaid
flowchart LR
    subgraph DIA["Cada día de trading"]
        D["Datos de T-1<br/>precios · VIX · régimen · noticias"] --> A["Agente (Claude)<br/>su ADN = su prompt"]
        A -- "investigar_mercado<br/>(máx. 2 consultas)" --> D
        A --> T["Órdenes en JSON"]
        T --> P["Cartera<br/>ejecuta al cierre real de T"]
        P --> M["Memoria del agente"]
    end
    subgraph CP["Cada 63 días (un trimestre)"]
        J["Juez<br/>puntúa por liga"] --> E["Elimina el 25 % peor"]
        J --> X["Crossover de los 2 mejores<br/>(modelo de razonamiento)"]
        J --> U["Mutación de los flojos"]
        J --> S["Libro de sabiduría<br/>lecciones de la élite"]
        S --> X
    end
    P --> J
```

- **ADN = prompt.** Cada agente es una filosofía de inversión escrita en lenguaje natural, más parámetros de riesgo (stop-loss, posición máxima, cash mínimo). Generación 0: Warren, Ray, Peter, George, Jim, Cathie, Paul y Mike.
- **Tres ligas que no compiten entre sí.** Conservadora (preservar capital y batir la inflación), moderada (batir a SPY con buy & hold ajustado a riesgo) y agresiva (máximo rendimiento).
- **Disciplina temporal.** El agente decide en T viendo solo datos hasta T-1; la orden se ejecuta al cierre real de T.
- **Crossover semántico, no aleatorio.** El modelo que cruza a dos padres lee sus trades reales, sus memorias y el feedback del juez, y escribe la filosofía del hijo.

## Qué hay en el repositorio

| Carpeta | Qué hace |
|---|---|
| `agents/dna.py` | ADN de los agentes y la generación inicial |
| `agents/broker.py` | El agente: prompt diario, herramienta `investigar_mercado`, control de gasto |
| `agents/portfolio.py` | Cartera con dinero ficticio y precios reales, stop-loss |
| `agents/memoria.py` | Cuaderno de notas de cada agente |
| `evolve/judge.py` | Puntuación por liga contra el benchmark SPY |
| `evolve/crossover.py` | Cruce y mutación de ADN |
| `evolve/sabiduria.py` | Libro de sabiduría común entre generaciones |
| `evolve/darwin_loop.py` | El bucle completo, con estado persistente y reanudable |
| `data/` | Mercado (yfinance) y noticias (GDELT), con caché local |
| `analytics/warehouse.py` | Almacén DuckDB para analizar decisiones, trades y costes |
| `run_forever.py` | Lanzador que reinicia el bucle si se cae |

## Mejoras de esta versión

- **Coste de oportunidad del cash en el juez.** Antes, quedarse en cash con SPY subiendo un 8 % puntuaba igual que hacerlo con SPY cayendo un 8 %. Ahora el juez mide la exposición media al mercado y ajusta: penaliza el cash en subidas y lo premia en caídas, con más peso en la liga agresiva. Ataca el problema de los agentes que nunca invierten.
- **Stop-loss dinámico por régimen.** El stop de cada posición se multiplica por 1,5 en mercado bajista (más holgura para aguantar rebotes) y por 0,8 en alcista (proteger beneficios). El régimen se calcula con datos de T-1.
- **Libro de sabiduría entre generaciones.** En cada checkpoint se guardan las lecciones más relevantes de los tres mejores agentes no eliminados (`memory/elite/wisdom.json`), y cada hijo nace leyéndolas. El conocimiento sobrevive aunque su autor sea eliminado.
- **Portable.** Sin rutas fijas de Windows: configuración por `.env` y lanzador que funciona en Windows, Linux y macOS.
- **Tests sin red ni API** para la cartera, el juez y el libro de sabiduría (`pytest`).
- Arreglo menor: las memorias críticas (relevancia 3) nunca se marcaban como tales en el prompt.

## Resultados hasta ahora (ejecución de mayo de 2026)

En la primera ejecución larga, al llegar a abril de 2016 (unos 16 meses de los 10 años, 5 checkpoints):

- El mejor agente, un descendiente de Warren, llevaba **+5,94 %** con solo 5 operaciones, todas compras de SPY en momentos de pánico (VIX por encima de 23 y caída de más del 10 %). Nadie le dio esa regla: la escribió él en su memoria.
- Varios agentes se quedaron meses en cash sin operar. Eso motivó el aviso de parálisis y el coste de oportunidad del juez.
- Gasto de API: unos 13,6 $ para ~333 días simulados (unos 0,04 $ por día con 8 agentes).

Son cifras de una ejecución incompleta y no demuestran nada sobre rentabilidad futura.

## Limitación importante: el modelo ya conoce el futuro

Los LLM se entrenaron con textos posteriores a 2015–2025. Cuando un agente ve «2015-09-08, VIX 27,8», el modelo puede saber qué pasó después aunque el sistema no le dé datos futuros. **Un buen resultado aquí no prueba que la estrategia funcione**; mide sobre todo cómo razonan y evolucionan los agentes.

Cómo se podría corregir (pendiente):
1. **Modo ciego:** desplazar las fechas y renombrar los tickers en el prompt para que el modelo no reconozca el periodo.
2. **Validación fuera de muestra:** ejecutar solo sobre fechas posteriores al corte de entrenamiento del modelo.
3. **Costes de transacción y deslizamiento**, que hoy no se simulan.

## Puesta en marcha

```bash
git clone https://github.com/ginesnf98-cell/darwin.git
cd darwin
python -m venv .venv && source .venv/bin/activate   # en Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                 # y pon tu ANTHROPIC_API_KEY

python data/market_fetcher.py                        # descarga y cachea el mercado
python evolve/darwin_loop.py --dias 5                # prueba corta
python run_forever.py                                # simulación completa, reanudable
python -m pytest                                     # tests (sin red ni API)
```

El gasto tiene un tope (`MAX_GASTO_USD` en `.env`): el bucle se para al alcanzarlo.

## Aviso

Proyecto de investigación y aprendizaje. Dinero ficticio, sin conexión con ningún broker. No es asesoramiento financiero.

## Autor

Ginés Navarro Falomir · [LinkedIn](https://www.linkedin.com/in/ginés-navarro-falomir-39b912292)
