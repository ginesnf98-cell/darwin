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

[![CI](https://github.com/ginesnf98-cell/darwin/actions/workflows/ci.yml/badge.svg)](https://github.com/ginesnf98-cell/darwin/actions/workflows/ci.yml)

**Evolución de agentes inversores con LLM.** Ocho agentes con Claude reciben cada día datos reales del mercado y deciden qué comprar o vender. Cada trimestre un juez los puntúa, los peores se eliminan, los mejores se cruzan y de ahí nacen agentes nuevos. Es un backtest de 2015 a 2025 con dinero ficticio y precios reales.

*English summary: an evolutionary simulation where LLM trading agents (Claude) trade daily on real 2015–2025 market data with fake money. Every quarter a rule-based fitness function scores them per risk league, the worst are eliminated, the top two are crossed over by a reasoning model, and weak survivors are mutated. Includes a blind mode against parametric look-ahead bias, a leakage probe, and a test of the best agent's own rule on 15 years of data it was not found on (no detectable edge). Research toy, not investment advice.*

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
        J["Juez (fórmula, sin LLM)<br/>puntúa por liga"] --> E["Elimina al peor<br/>de cada liga"]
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
- **Selección por truncamiento.** Se elimina el 25 % peor de cada liga, con un mínimo de uno. Con ligas de 3, 3 y 2 agentes eso es siempre uno por liga. En la liga agresiva solo queda un superviviente, así que no hay cruce: el eliminado vuelve con una mutación fuerte.
- **Genes de riesgo que se cumplen.** Posición máxima, cash mínimo y número de activos no son solo texto en el prompt: el motor recorta o rechaza la orden que los incumple.
- **Crossover semántico, no aleatorio.** El modelo que cruza a dos padres lee sus trades reales, sus memorias y el feedback del juez, y escribe la filosofía del hijo.

## Qué hay en el repositorio

| Carpeta | Qué hace |
|---|---|
| `agents/dna.py` | ADN de los agentes y la generación inicial |
| `agents/broker.py` | El agente: prompt diario, herramienta `investigar_mercado`, control de gasto |
| `agents/llm.py` | Única salida hacia la API: cuenta el gasto y aplica el modo ciego |
| `agents/ciego.py` | Modo ciego: alias, fechas relativas y precios reescalados |
| `agents/portfolio.py` | Cartera con dinero ficticio y precios reales, stop-loss, costes y límites de riesgo |
| `agents/memoria.py` | Cuaderno de notas de cada agente |
| `evolve/judge.py` | Puntuación por liga contra el benchmark SPY |
| `evolve/crossover.py` | Cruce y mutación de ADN |
| `evolve/sabiduria.py` | Libro de sabiduría común entre generaciones |
| `evolve/darwin_loop.py` | El bucle completo, con estado persistente y reanudable |
| `data/` | Mercado (yfinance) y noticias (GDELT), con caché local |
| `analytics/warehouse.py` | Almacén DuckDB para analizar decisiones, trades y costes |
| `experimentos/` | Sonda de reconocimiento y prueba de la regla de pánico |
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

- El mejor agente, un descendiente de Warren, llevaba **+5,94 %** con solo 5 operaciones, todas compras de SPY en momentos de pánico. El prompt de Warren ya decía que comprara cuando el precio cae «por pánico de mercado»; lo que nadie le dio son los números. Los escribió él en su memoria: VIX por encima de 23 y caída de más del 10 %.
- Varios agentes se quedaron meses en cash sin operar. Eso motivó el aviso de parálisis y el coste de oportunidad del juez.
- El contador marcó 13,6 $ para ~333 días simulados, pero usaba precios antiguos de Haiku y no sumaba los cruces. Con el precio vigente son unos 17 $ (~0,05 $ por día con 8 agentes), más los cruces.

Son cifras de una ejecución incompleta y no demuestran nada sobre rentabilidad futura.

## ¿Vale algo la regla que encontró?

La regla del mejor agente se puede probar sin LLM, como señal sobre el S&P 500 (`experimentos/regla_panico.py`). El periodo 2000-2014 no influyó en ella e incluye dos grandes crisis:

| Retorno medio a 126 sesiones | Regla | Cualquier día | p | Episodios de pánico |
|---|---|---|---|---|
| Donde nació (2015 a marzo de 2016) | +12,9 % | +0,9 % | 0,005 | 2 |
| **Antes (2000-2014)** | **+4,1 %** | **+2,1 %** | **0,46** | **11** |

**Sin ventaja detectable fuera de donde nació.** La media es algo mayor, pero no se distingue del azar, y la peor entrada perdió un 45 % en esos seis meses. El p-valor sale de desplazar la serie de señales al azar conservando sus rachas: los 902 días de señal son solo 11 episodios. El p = 0,005 de la primera fila se apoya en dos episodios y en el mismo periodo que generó la regla, así que no es evidencia de nada. [Tabla completa](resultados/regla_panico_1999-2018.json) (datos hasta 2018).

## El modelo ya conoce el futuro

Los LLM se entrenaron con textos posteriores a 2015-2025. Cuando un agente ve «2015-09-08, VIX 27,8», el modelo puede saber qué pasó después aunque el sistema no le dé datos futuros (*parametric look-ahead bias*). **Un buen resultado aquí no prueba que la estrategia funcione**; mide sobre todo cómo razonan y evolucionan los agentes.

**Modo ciego** (`--ciego`). El modelo ve alias (`INDICE_C`), días relativos (`S0235`) y precios que empiezan en 100, sin noticias ni volúmenes. El motor sigue operando con los datos reales. Un test recorre dos generaciones completas y comprueba que ningún ticker, año, titular ni volumen llega a la API.

**Lo que no oculta:** los retornos y el nivel del VIX. Marzo de 2020 se reconoce por su forma. `experimentos/sonda_reconocimiento.py` mide cuánto: pregunta al modelo de qué año son los datos en tres condiciones (abierto, ciego y barajado como control).

**Pendiente:**
1. Ejecutar la sonda y comparar una simulación ciega con una abierta. Todavía no hay resultados.
2. Simular fechas posteriores al corte de entrenamiento del modelo.
3. Varias semillas por condición: una sola ejecución no separa evolución de suerte.
4. Los precios ajustados por dividendos incorporan ajustes posteriores a cada fecha. No cambia los retornos, pero sí los niveles que se ven en modo abierto.

## Fallos corregidos en diciembre de 2026

Al preparar el modo ciego revisé el código entero. Cada fallo tiene ahora un test:

| Fallo | Efecto |
|---|---|
| El cruce leía las memorias como diccionarios | La simulación se caía en el primer cruce entre padres con memoria |
| Si un agente pedía una tercera consulta, su día acababa sin respuesta | Días sin operar que parecían decisiones de quedarse en cash |
| El juez usaba toda la vida del agente contra el SPY de un solo trimestre | Los supervivientes no se medían con la misma vara que los nuevos |
| Con un hueco en los datos se tomaba la fecha más cercana, aunque fuera futura | Posible filtración de un día |
| El tope de gasto no incluía cruces ni mutaciones | Gasto real por encima del mostrado |
| Al reanudar se repetía el último día, y el lanzador nunca daba por terminada la simulación | Días duplicados y reinicios sin fin |

## Puesta en marcha

```bash
git clone https://github.com/ginesnf98-cell/darwin.git
cd darwin
python -m venv .venv && source .venv/bin/activate   # en Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                 # y pon tu ANTHROPIC_API_KEY

python data/market_fetcher.py                        # descarga y cachea el mercado
python evolve/darwin_loop.py --dias 5                # prueba corta
python evolve/darwin_loop.py --dias 5 --ciego        # lo mismo en modo ciego
python run_forever.py                                # simulación completa, reanudable
python experimentos/regla_panico.py                  # prueba de la regla (sin API)
python experimentos/sonda_reconocimiento.py --n 5    # sonda de reconocimiento (con API)
python -m pytest                                     # tests (sin red ni API)
```

Con Docker, el estado queda en un volumen:

```bash
docker build -t darwin .
docker run --env-file .env -v darwin-estado:/estado darwin
```

Cada experimento necesita su propia carpeta de estado (`DARWIN_MEMORY=memory-ciego`).

El gasto tiene un tope (`MAX_GASTO_USD` en `.env`): el bucle se para al alcanzarlo.

## Aviso

Proyecto de investigación y aprendizaje. Dinero ficticio, sin conexión con ningún broker. No es asesoramiento financiero.

## Autor

Ginés Navarro Falomir · [LinkedIn](https://www.linkedin.com/in/ginés-navarro-falomir-39b912292)
