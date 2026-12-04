---
name: correr-prospeccion
description: Corre la prospección de potencial de ventas (repo de scoring growth potential, su main.py) para un país. Pregunta el país, corre el config.py del repo para crear las carpetas, le pide al usuario pegar ahí los archivos (ventas, clientes, datamatch, Dataplor, AltScore) según config.py y el README, los prepara al formato del repo, actualiza config.py y corre main.py. Úsala cuando pidan "corre prospección", "run prospection", "corre el scoring", "potencial de ventas" o "growth potential". No es /limpiar-dataplor (limpieza de Dataplor y paquete gold).
---

# Correr prospección (repo de scoring, `main.py`)

Flujo pedido por el usuario (2026-12-03): preguntar el país → correr `config.py` para crear las carpetas →
pedir que pegue los archivos en esas carpetas según `config.py` / `README.md` → actualizar `config.py` →
correr `main.py`. El repo es `sales_priority.repo_dir` de `config.yaml` (hoy
`../../enterprise-ko-prospect_scoring-growth_potential_scoring`); abajo, `<repo>`.

Las ventas y la base de clientes son datos comerciales y personales: lee solo encabezados y valores de
canal, nunca imprimas filas. Todo `input_data/` y `output_data/` está en el `.gitignore` del repo (solo los
`.gitkeep` van a git). No hagas commit en el repo sin que el usuario lo pida.

## Protocolo

0. **¿Está el repo?** Antes de cualquier pregunta (usuario 2026-12-03), revisa que `<repo>` exista con
   `code_base/config.py` y `code_base/main.py`:
   ```bash
   ls ../../enterprise-ko-prospect_scoring-growth_potential_scoring/code_base/config.py \
      ../../enterprise-ko-prospect_scoring-growth_potential_scoring/code_base/main.py
   ```
   Si falta, díselo al usuario y clónalo de `sales_priority.repo_url` de `config.yaml`, junto a `dataplor`:
   ```bash
   git clone https://github.com/jcp-95/enterprise-ko-prospect_scoring-growth_potential_scoring.git \
     ../../enterprise-ko-prospect_scoring-growth_potential_scoring
   ```
   Si el clon falla (sin acceso a GitHub), para aquí: dile que pida acceso al repo o que lo copie en esa
   ruta, y no sigas con la prospección. Sus dependencias (pandas, scikit-learn, h3, matplotlib, pyarrow)
   ya están en el entorno de `data_cleaning`. `scoring-inputs` también se detiene si el repo no está.
1. **País**: AskUserQuestion con el país. En `config.py`, `PAIS` es el nombre en minúsculas y sin
   tildes (`'argentina'`, `'mexico'`, `'honduras'`); es el nombre de las carpetas.
2. **Carpetas**: cambia la línea `PAIS = '…'` de `<repo>/code_base/config.py` y córrelo; sus
   `create_dir` crean `input_data/internal/<pais>`, `input_data/external/<pais>`,
   `output_data/intermediate/<pais>` y `output_data/<pais>/{reports,predictions}`:
   ```bash
   uv run python <repo>/code_base/config.py
   ```
3. **Pedir los archivos**: dile al usuario qué pegar y dónde (rutas absolutas), y espera a que diga que
   ya están. No inventes nombres; toma los que haya en las carpetas.

   | Carpeta | Archivo (variable de `config.py`) | Qué trae |
   |---|---|---|
   | `input_data/internal/<pais>` | ventas (`SALES_FILE`) | procesadas (`pos_id`, `avg_per_month`/`avg_per_year`), resumidas (`unit_cases_month`) o crudas por mes (`unit_cases` + `month_445`) |
   | `input_data/internal/<pais>` | base de clientes (`CLIENT_BASE`) | `pos_id`, columna de canal (`CLIENT_CHANNEL_COL`), `pos_latitude`/`pos_longitude` |
   | `input_data/internal/<pais>` | datamatch (`MATCH_FILE`) | final (`dataplor_id`, `pos_id`, `match_no_match`) o del Front (`id.c`, `id.o`, `total_score`) |
   | `input_data/internal/<pais>` | Dataplor limpio (`DATAPLOR_FILE`) | silver del agente o con columnas `dataplor_*` |
   | `input_data/external/<pais>` | AltScore enriched (`ALTSCORE_FILE`) | `.parquet` (archivo o carpeta Spark), por punto o por cliente |

   `GSDI_FILE`, Kontur y movilidad solo se usan con `USE_ALTSCORE_DATAPLOR = False`; no los pidas.
4. **Canal**: lee los valores distintos de la columna de canal de la base de clientes (solo esa
   columna) y compáralos con `POS_CHANNEL_MAP` de `config.py`. Los que no estén quedan `"other"` en el
   modelo: muéstralos y pregunta a qué canal va cada uno (`on_premise`, `traditional_trade`,
   `modern_trade`, `other`) antes de seguir; agrega lo que diga a `POS_CHANNEL_MAP` y fija
   `CLIENT_CHANNEL_COL`.
5. **Preparar** (desde `data_cleaning/`): así como llegan, `main.py` falla o puntúa casi nada (AltScore por
   cliente y con lat/lng, datamatch final con solo los match). El comando escribe `*_prepared.*` al lado,
   sin tocar lo pegado, e imprime solo conteos:
   ```bash
   PYTHONIOENCODING=utf-8 uv run python -m cleaning_agent scoring-inputs --pais <pais> \
     --ventas <archivo> --clientes <archivo> --datamatch <archivo> --dataplor <archivo> \
     --altscore <archivo> --canal-col <CLIENT_CHANNEL_COL> [--umbral 0.5]
   ```
   `--umbral` solo aplica a un datamatch del Front (match = score > umbral; default el del ciclo). Si
   sale con error de formato, díselo al usuario con el mensaje y pide el archivo corregido.
6. **Actualizar `config.py`**: pon en `SALES_FILE`, `CLIENT_BASE`, `MATCH_FILE`, `DATAPLOR_FILE` y
   `ALTSCORE_FILE` los valores de `config_py` de la salida (deja los comentarios de cada línea).
   Muéstrale al usuario: clientes con ventas y con ventas negativas excluidas, match / no_match,
   prospectos con AltScore y la distancia al punto de AltScore (p50, p90, max).
7. **Correr `main.py`** en segundo plano (tarda varios minutos; usa el entorno de `data_cleaning`):
   ```bash
   PYTHONIOENCODING=utf-8 uv run python <repo>/code_base/main.py
   ```
   Corre 1 → 7, cada script en su propio proceso: el paso 1 reescribe `GRADE_TARGET_DIST` en
   `config.py` con la distribución de grados del entrenamiento y 4 y 5 ya la leen. Si un paso falla,
   main.py se detiene e imprime el error: muéstralo y no lo arregles editando el repo sin preguntar.
8. **Reportar**: `GRADE_TARGET_DIST` nuevo, R² y Spearman de `output_data/intermediate/<pais>/04_cv_results.csv`,
   prospectos puntuados y grados de `output_data/<pais>/predictions/potential_sales_final.csv`
   (conteos, no filas), y las rutas de `reports/`. `8_merge_priority.py` no está en main.py: córrelo
   solo si el usuario pide cruzar con la priorización.
