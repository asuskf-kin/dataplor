---
name: limpiar-dataplor
description: Corre el agente de limpieza y prospección de Dataplor (LangGraph con human-in-the-loop) desde Claude Code. Primero pregunta país (ISO 2), bottler, tradicional/moderno, off/on premise/ambos, el alcance (zona y segmento, p. ej. coyoacan_nocturnos) y el path del Dataplor raw; luego si va a limpiar el Dataplor (distancia = GeoJSON, client bottler o no), bronze, Front, Pipeline Data clean, franquicias, silver, ciclo de Datamatch, prospectos gold, priorización y paquete gold (KO / BOTTLER, Excel, mapas, deck). Úsala cuando pidan "limpia los datos", "corre el pipeline", "limpiar dataplor", "cruzar territorio", "filtrar por clientes", "reanuda la limpieza" o "en qué va la corrida <hilo>".
---

# Limpiar Dataplor (agente con human-in-the-loop)

El flujo vive en `cleaning_agent/` (LangGraph + Pydantic, arquitectura hexagonal). Claude Code es el harness:
corre la CLI, lee la pregunta pendiente y se la hace al usuario. **Claude nunca contesta una pregunta del
agente por su cuenta**: cada `interrupt` es una decisión del usuario.

## Protocolo

0. **Preparar (antes de `start`)**: verifica que exista el repo de priorización en
   `priorizacion.repo_dir` de `config.yaml` (hoy `../../Priorizacion_On_Premise`, junto a `dataplor`).
   Si no existe, clónalo de `priorizacion.repo_url` y prepara su entorno:
   ```bash
   git clone https://github.com/asuskf-kin/Priorizacion_On_Premise.git ../../Priorizacion_On_Premise
   uv sync --project ../../Priorizacion_On_Premise
   ```
   Dile al usuario que lo clonaste. Si el clon falla (sin acceso a GitHub), avísale y sigue: solo se
   necesita en el paso de priorización. Las credenciales de Azure las toma del entorno de esta corrida.

1. **Iniciar** (o reanudar si el usuario da un hilo):
   ```bash
   uv run python -m cleaning_agent start
   uv run python -m cleaning_agent status --thread <hilo>
   ```
   La salida es un único JSON en stdout (los logs van a stderr). Guarda `thread_id`.
   **Estado de cada paso:** el JSON trae `steps` (todo el flujo en orden: done, waiting_for_human, pending,
   retry, failed, skipped, not_run, con inicio/fin) y `current_step`. Muéstrale al usuario una tabla corta
   con ese estado en cada turno. Si `alertas_desarrollador` no está vacío, ponlo arriba de esa tabla.
   También queda en `data/runs/<hilo>/PROGRESS.md` y `progress.json`
   (sobrevive entre sesiones: léelo al retomar un hilo).
   Los pasos largos (descargas) reportan avance en stderr (`fetch_raw: 45% (520 / 1095 MB)`): lánzalos en
   segundo plano y lee ese log si el usuario pregunta cómo va.

2. **Mientras `status == "waiting_for_human"`**, mira `interrupt.kind` y pregunta:

   | `kind` | Cómo preguntar | Respuesta a enviar |
   |---|---|---|
   | `intake` | **Primero, y en este orden**, una pregunta por campo de `interrupt.fields`: país (ISO 2, de `options`), bottler, tradicional o moderno, off premise / on premise / ambos, alcance (zona y segmento en snake_case, p. ej. `coyoacan_nocturnos`: va en todas las rutas del DWH; si es vago o de una palabra el agente lo rechaza), path del Dataplor raw. Usa AskUserQuestion donde hay `options` | `{"country": "mx", "bottler": "Femsa", "channel": "tradicional", "premise": "on_premise", "alcance": "coyoacan_nocturnos", "dataplor_raw": "data/raw/mx/femsa/part-*.parquet"}` |
   | `choose_cleaning` | AskUserQuestion: *"¿Va a limpiar el Dataplor?"* con las 3 opciones de `interrupt.options` (sí por distancia = GeoJSON, sí por client bottler, no) | `{"clean": true, "type": "distancia"}` · `{"clean": true, "type": "client_bottler"}` · `{"clean": false}` |
   | `collect_inputs` | Muestra `interrupt.defaults` (ya vienen del intake) y `interrupt.errors`. **distancia** → pide el GeoJSON del territorio; **client bottler** → el CSV de clientes (+ columnas lat/lon, radio); **no** → solo confirma la salida | Solo los campos que cambian, p.ej. `{"geojson": "data/raw/mx/femsa/territorio.geojson"}`; `{}` acepta los defaults |
   | `confirm_plan` | Resume modo, rutas y `interrupt.modules` (y `notes`). Pregunta también los formatos del reporte ejecutivo (`report_formats`): HTML + Excel (recomendado, primera opción), solo HTML (sin copia del reporte en gold) o los tres (+ PDF); no hay opción "sin reporte". Va en la respuesta como `"report_formats": "html_excel" | "html" | "todos"`. El módulo 7 (Airbnb / departamentos) corre siempre. AskUserQuestion: aprobar / cambiar módulos / cancelar | `{"approved": true, "modules": [1,2,3,4,5,6,7]}` o `{"approved": false, "note": "..."}` |
   | `confirm_layer_upload` | **Acción hacia afuera.** Capa (`layer`), archivos (`files`: dato + `_metadata.json` + `_qa.html`), QA (`qa`: filas leídas, eliminadas por motivo, checks) y destino (`defaults.container` / `defaults.blob_prefix`, p.ej. `prospecting-data` / `bronze/ko/ar/andina/dataplor/20261109/distance`, más la copia junto al raw en `dataplorraw`). Ofrece abrir `qa_html`. **Bronze trae `formato`**: pregunta en qué formato subirlo (CSV o parquet), con `formato.recomendado` como primera opción (CSV salvo archivo muy pesado) y su `motivo`; si eligen parquet, menciona `aviso_front`. Se sube un solo formato. AskUserQuestion: subir / dejar solo en el espejo local | `{"approved": true, "format": "csv"}` (o `"parquet"`, o con `container`/`blob_prefix` cambiados) · `{"approved": false}` (bronze: la corrida se detiene con todo en el espejo local) |
   | `front_dataplor` | El bronze ya se subió. Manda al usuario al Front (`front_url`) con los archivos de `bronze_files` (formato `bronze_format`); **él** continúa el proceso ahí. Espera y pide el path del resultado y el JSON de ese paso (blobs; contenedor por defecto `prospection-datacleaning`). No operes el Front por él | `{"result_file": "andina_ARG_20261110/dataplor_cleaned/dataplor_cleaned_2.csv", "metadata_json": "andina_ARG_20261110/dataplor_cleaned/json_config.json"}` |
   | `update_patterns` | Los patrones del país faltan o tienen > 6 meses. **Tú (Claude Code)** creas/actualizas `file` (CHAIN_REGEX de cadenas y franquicias reconocidas + `PATTERNS_UPDATED`), **muestras el diff** y esperas el OK del usuario | `{"approved": true}` tras su OK · `{"approved": false}` |
   | `franchise_review` | **Tú (Claude Code)** lees `candidates_file` (nombres + registros) y detectas franquicias que quedaron (OXXO, Costco, las más reconocidas del país). Muestra la lista al usuario | `{"flagged": [{"name": "<exacto>", "marca": "OXXO"}]}` o `{"flagged": []}` |
   | `confirm_franchises` | AskUserQuestion: marqué N registros (`by_brand`); ¿eliminarlos? (se marcan siempre; si se eliminan sale `_sin_franquicias.csv`) | `{"remove": true}` · `{"remove": false}` |
   | `confirm_layer_upload` (silver / gold / datamatch / prospectos / priorización / paquete gold) | **Acción hacia afuera.** Muestra `layer`, `files`, `destinations` y `extra_destinations` (archivos que van a subcarpetas: reporte del ciclo, `results_ko/`, `results_bottler/`), `qa` y `report_files`. Si `qa` trae alertas (p.ej. coordenadas de clientes intercambiadas), dilas, y también `alertas_desarrollador` (no va dentro de los archivos). AskUserQuestion: subir / no subir | `{"approved": true, "replace": false}` · `{"approved": false}` · para reemplazar un blob existente solo si la persona lo pide: `"replace": true` |
   | `validate_clients` | **Paso 1 bottler, obligatorio, una vez antes del primer Datamatch** (no se puede saltar; `validate_clients: false` vuelve con error). Confirma con la persona: la base (`defaults.clients_file`), el canal (`options`; `todos` por defecto: quien es cliente de otro canal sigue siendo cliente) y el **GeoJSON del territorio del bottler** (`defaults.territorio_geojson` y `territory_candidates`: el de la corrida o los de `prospection-datacleaning/global_geojson/` con el nombre del bottler). Si no hay candidato, pídelo; no lo inventes. Cada cliente queda con `territorio_bottler` (zona o "Fuera del territorio"; se marca, no se quita). Luego llega `confirm_layer_upload` de bronze con el QA: ofrece abrir el `_qa.html`. Al subir, el CSV validado queda como base por defecto del `front_datamatch` | `{"territorio_geojson": "prospection-datacleaning/global_geojson/Argentina_Andina.geojson"}` · `{"clients_file": "drop_zone/ko/ar/andina/clients_bottler/20261020/Listado clientes Andina.csv", "canal": "todos", "territorio_geojson": "..."}` |
   | `front_datamatch` | **Ciclo de Datamatch.** Dale el link `front_url` y las rutas de Azure (el Front lee Azure, nunca des una ruta local): el Dataplor limpio es `file_to_upload` (el CSV de silver; el Datamatch no acepta parquet) y la base de clientes la de silver (`silver/ko/<pais>/<bottler>/clients/<fecha>/`); **la persona** corre Datamatch en el Front con el JSON del paso. Pide: ruta del resultado (`final_output.csv`; rutas `silver/…` se leen de `prospecting-data`), base de clientes, el JSON del paso (`pasoN.json`) y el **modo** (`modos`): quién está en `.c` (client) y quién en `.o` (options). Pregúntalo siempre con AskUserQuestion, `entity_resolution` primero (por defecto: Dataplor en `.c`, clientes en `.o`; prospectos = `id.c` sin match), luego `iteracion` (clientes en `.c`, Dataplor en `.o`; nota: Dataplor en `.c` ya lo resuelve) y `enriquecimiento` (pendiente hasta que alguien lo necesite: el agente lo detiene). Antes, lee `client.file_path` / `options.file_path` del JSON y dile a la persona qué modo corresponde; no lo elijas por ella. No operes el Front. **Datamatch es obligatorio** (prospección = Dataplor menos los clientes del bottler): no ofrezcas saltarlo ni lo pongas como opción en AskUserQuestion. Solo si la persona pide seguir sin Datamatch, muéstrale `excepcion_sin_datamatch.aviso` y, con su confirmación explícita, manda `excepcion_sin_datamatch.respuesta` (un `{"skip": true}` solo vuelve con el aviso). Desde ahí `alertas_desarrollador` trae "SIN DATAMATCH": muéstralo en cada turno y en cada subida; nunca lo pongas en un entregable al cliente. Tras uno o más pasos, `done_answer` (`{"skip": true}`) solo significa "ya estamos" | `{"modo": "entity_resolution", "datamatch_file": "gold/ko/mx/femsa/<…>/final_output.csv", "clients_file": "silver/ko/mx/femsa/clients/<alcance>/<fecha>/clientes.csv", "client_name": "femsa", "step_json": "C:/…/paso1.json"}` |
   | `datamatch_loop` | Tras subir el paso: muestra `modo`, `last_step` (filas `.c` inicio / con match / restantes, `lado_c`) y `new_c_file` (la base `.c` que queda). En `entity_resolution` lo normal es "ya estamos" (Dataplor sin match son los prospectos); un paso extra solo con otros parámetros. AskUserQuestion: otro paso / ya estamos, seguimos con la prospección | `{"done": false}` (otro paso) · `{"done": true}` (sigue a prospectos gold, priorización y paquete gold) |
   | `prospection_qa_review` | **Tú (Claude Code)**, tras el último paso del Datamatch. Lee `categories_file` (solo nombres de categoría y conteos): cruza cada categoría Dataplor con la más parecida de la base de clientes (High/Medium/Low), marca solo las que claramente no venden bebidas y busca en la web la penetración de Coca-Cola en el país (busca con el nombre del país, nunca con datos de la corrida; cita fuentes https; sin cifra confiable, `penetration_pct: null`). Muéstrale al usuario el resumen | `{"category_mapping": [...], "non_beverage": [...], "benchmark": {"country": "Argentina", "penetration_pct": null, "penetration_text": "", "paragraph": "...", "sources": [...]}}` (respuesta grande: `--answer-file`) |
   | `confirm_false_negatives` | **Decide la persona.** Muestra cuántos prospectos parecen clientes (`by_reason`), el `report` y ofrece abrir los mapas y el Excel locales (`local_files`, traen nombres de clientes: no se suben). AskUserQuestion: sacarlos de los prospectos / dejarlos | `{"remove": true}` · `{"remove": false}` |
   | `ask_priorizacion` | **Acción hacia afuera** (priorización escribe sus CSV en Azure). Muestra `configs` y `defaults`: `base_config` (YAML del país o `mexico_golfo.yaml` como donante), `period` AAAAMM, `input_blob` (los prospectos gold), `output_dir` (`bronze/ko/<pais>/<bottler>/providers/dataplor_on_premise_priority_<bottler>_<pais>/<fecha>`). Si un path no cuadra con el DWH, avísalo antes | `{"run": true}` · `{"run": true, "base_config": "<yaml>"}` · `{"run": false}` |
   | `ask_sales_priority` | **Último paso, opcional; decide la persona** (usuario 2026-12-03). Primero mira `repo` (`ready`, `missing`): si el repo de sales priority no está, díselo y solo se puede responder `{"run": false}`. Si está, AskUserQuestion: correr / no. Para correr pide el path de **cada** archivo de `files` (con sus columnas): ventas (link `<contenedor>/<blob>` o archivo; procesadas, resumidas `unit_cases_month` o crudas por mes con `unit_cases` + `month_445`: el agente saca el promedio por mes y por año = mes × 12), base de clientes y su `client_channel_column`, Datamatch (del Front `id.c`/`id.o`/`total_score` o final; match = score > `datamatch_threshold`, default el del ciclo), Dataplor limpio (silver o con `dataplor_*`), AltScore `.parquet` (archivo o carpeta Spark; por punto, o por cliente: cada punto de Dataplor toma la fila del cliente más cercano, `pos_id` = `dataplor_id`), priorización paso 2 (default; el agente renombra y completa address y match_no_match). No inventes rutas; un archivo o columna que falta vuelve con `errors`. Tarda 10–30 min: lanza `resume` en segundo plano | `{"run": false}` · `{"run": true, "sales_file": "…", "clients_file": "…", "datamatch_file": "…", "dataplor_file": "…", "altscore_file": "…", "priority_file": "…", "client_channel_column": "pos_channel"}` |

   Envía la respuesta (en Windows, si el JSON tiene comillas difíciles, escríbelo a un archivo del scratchpad y
   usa `--answer-file`):
   ```bash
   uv run python -m cleaning_agent resume --thread <hilo> --answer '<json>'
   ```
   Si `interrupt.errors` no está vacío, la respuesta anterior era inválida: muéstrale los errores al usuario y
   vuelve a preguntar. Tras `agent.max_input_attempts` intentos el hilo se cancela.

3. **Fin**: tras el paquete gold (o la priorización) viene `ask_sales_priority`; el último paso es `build_lineage` (linaje en `data/runs/<hilo>/dataplor_pipeline_metadata.json`).
   Muéstrale a la persona el apartado `vtm` (16 campos para la bitácora del equipo) y dile cuáles
   quedaron en `POR COMPLETAR`.
   Otros finales: `kept_local` (la persona no aprobó una subida), `cancelled`, `failed` (muestra `error`; el
   hilo queda guardado y se puede revisar con `status` o rehacer con `redo`).

4. **Presentación**: el deck de resultados para revisar se arma como **Artifact de Slides** sobre el design
   system "Kin Design System - Kin Official" (tablas con encabezado amarillo Kin, ≥ 26 px), con las cifras de
   `deck_figures` del paquete gold. El .pptx que queda en gold lo genera el agente.

Guía completa para el operador: `docs/runbook.md`; reglas: `docs/spec.md`; rutas: `docs/dwh-paths.md`.

## Reglas

- Reglas del 2026-11-23 (detalle en `DECISIONS.md`):
  - **Airbnb** es el módulo 7 de la limpieza (siempre corre) y tiene su hoja "Airbnb" en el Excel del reporte
    ejecutivo; no se presenta como parte del Datamatch (el cierre del Datamatch solo es red de seguridad).
  - **Clientes bottler**: validación obligatoria con el GeoJSON del territorio del bottler.
  - **Paso 0** del reporte: filas del raw, quitadas antes del Front, enviadas, eliminadas en el Front, recibidas.
  - **Metadata**: solo direcciones del DWH (`<contenedor>/<blob>`), nunca rutas locales (`adapters/dwh_paths.py`).
  - **Registro de prospección**: 16 campos fijos en cada sidecar gold y al inicio del linaje (`domain/registry.py`).

- No inventes rutas ni contestes por el usuario. Si no sabe una ruta, ofrece `ls data/raw/<pais>/<bottler>/`.
- Las corridas con el Parquet completo de MX tardan minutos: lanza `resume` en segundo plano si el usuario
  aprobó el plan y avísale cuando termine.
- No abras ni muestres filas de archivos de clientes. Los pasos solo leen las columnas que necesitan
  (coordenadas; para la versión BOTTLER también id, nombre, gerencia y jefatura del cliente más cercano).
  Puedes mostrar conteos y nombres de columnas, nunca valores de clientes.
- Nunca leas ni muestres `.env` ni credenciales de Azure; si falta configurarlas, díselo al usuario.
- Entregables HTML/PDF/imagen siguen la skill `brand-guidelines-kin` (fuentes, tokens y logo embebidos).
- Para regenerar un paso tras un cambio de código: `uv run python -m cleaning_agent redo --thread <hilo> --after <nodo>`
  (solo los mapas: comando `maps`, abajo).
- Cada paso del Datamatch deja además `..._umbral.html` (escenarios, curvas y pares más justos por umbral)
  en el espejo local, **no se sube** (trae nombres de clientes). Ofrécelo junto al `_qa.html` en
  `confirm_layer_upload` (`qa.umbral_html`). Si la persona elige otro umbral:
  `uv run python -m cleaning_agent redo --thread <hilo> --after fetch_datamatch --umbral <valor>`.
- Si un paso falla con "Counts do not add up", el Front corrió con otra base de clientes (p.ej. la de un
  paso anterior). Muéstrale a la persona cuántos clientes sobran y pregúntale: repetir el paso en el Front,
  o filtrar a la base del paso con
  `uv run python -m cleaning_agent redo --thread <hilo> --after fetch_datamatch --datamatch '{"filtrar_a_base": true}'`.
- Si la persona revisa pares y decide que un match no es el mismo lugar, rehaz el paso con
  `redo --thread <hilo> --after fetch_datamatch --datamatch '{"rechazar_matches": ["<id .c>", ...]}'` (solo ids).
- Los prospectos gold quitan además los alojamientos tipo Airbnb / departamento (paso 10 del reporte,
  regex en `docs/spec.md` §4.4).
- El QA de Datamatch tarda ~1-2 min (`uv run --project ../../QA_datamatch`); avisa antes de lanzarlo.
- Para una prueba rápida, `max_batches: 2` en el formulario de geojson/clientes.
- El Dataplor raw se lee por defecto del blob `dataplorraw/...` (solo el raw). GeoJSON y clientes
  pueden ser locales o `<contenedor>/<blob>`; mientras se descarga el raw puedes adelantar insumos
  descargándolos a `data/raw/<pais>/<bottler>/insumos/` (el grafo no los vuelve a bajar si el tamaño coincide).
- DWH: capas drop_zone → bronze → silver → gold con la fecha yyyymmdd; las rutas salen de `config.yaml`
  (tabla en `docs/dwh-paths.md`). Si la persona da una ruta que no cuadra con el DWH (mayúsculas, espacios,
  `_` en vez de `/`, fecha antes de la entidad), avísale y propón la corregida antes de usarla.
- Mapas de QA: la única red es el mapa base gratuito Esri World Light Gray (sin clave, sin librerías ni CDN; nunca un
  proveedor que pida API key, CARTO ya la pide). Colores del lienzo = paleta kin-hexmap (`MAP_PALETTE` en
  `adapters/prospection_map.py`), solo en el mapa; el panel lateral sigue la marca Kin. Hexágonos H3 Auto (7/8/9
  según zoom) o fijos 7/8/9; **KO = solo hexágonos** (sin lat/lon de prospectos ni clientes, sin conteo de
  clientes), Bottler con puntos y clientes; color por score promedio (o n.º de prospectos), puntos por existencia o score,
  leyenda flotante con rangos reales. Sin ciudad o provincia toma la del prospecto más cercano (offline, sin geocodificar); sin coordenadas o score no se dibuja (score 0 sí); los CSV quedan como vienen.
- Si cambia el código del mapa y la persona quiere los mapas nuevos de una corrida ya hecha:
  `uv run python -m cleaning_agent maps --thread <hilo> --gold-dir data/gold/ko/<pais>/<bottler>/prospection/<fecha>`
  (solo reescribe los dos HTML en el espejo local; para verlos, `preview-data` de `.claude/launch.json`). Subirlos
  a Azure es otra decisión: no se re-sube lo ya publicado; propón carpeta con fecha nueva y pide el OK.
- Pasos de limpieza: los 8 vienen activos por defecto (módulos 1–6, 7 filtro de canal, 8 Airbnb = módulo 7, que
  corre siempre). El módulo 0 (solo nocturnos) es opcional y quita el 5. En el reporte ejecutivo: Paso 0 = Dataplor
  raw → Front, 1–6 módulos, 7 canal, 8 Airbnb (hoja "Airbnb"), 9 franquicias a mano, 10 Datamatch, 11 red de
  seguridad Airbnb.
- Si los `_metadata.json` del paquete gold de una corrida vieja no traen `vtm` ni QA (solo `run_id`, `stage`…):
  `uv run python -m cleaning_agent sidecars --thread <hilo> --gold-dir data/gold/ko/<pais>/<bottler>/prospection/<fecha>`
  (añade `--clientes-crudos <contenedor>/<blob>` si la validación de clientes se hizo con `clean-clients`; pregúntale a
  la persona cuál fue la base cruda, no la inventes). Solo reescribe metadata y QA en el espejo local; reemplazarlos en
  Azure es otra subida que se pregunta (`"replace": true`).
- CSV del paquete gold: UTF-8 con BOM, coma, CRLF y ningún campo entre comillas (`flat_text`: el JSON de Dataplor
  se aplana a `clave: valor | …`, comas del texto → ` - `, comillas → `'`, saltos de línea → espacio); así no se
  descuadra en LibreOffice/Excel. Encabezados del formato estandarizado: `dataplor_id` cruza KO y
  BOTTLER (2026-12-03, ya sin `poi_ref`); `ref_ID_cercano`, `ref_Descripción Estado_cercano`… **KO**: sin nombre,
  coordenadas ni columnas de clientes. Mapas: la página estandarizada (tema oscuro, Leaflet desde unpkg, Esri Dark Gray); el KO solo hexágonos.
  En el blob los nombres van en minúsculas; la copia local con los nombres estandarizados queda en
  `data/runs/<hilo>/entrega/`. `region` solo si el GeoJSON del territorio nombra
  sus regiones; si no, no se escribe. Detalle en `docs/spec.md`.
- Presentaciones: como Artifact.
- Base de clientes con latitud/longitud intercambiadas: el paquete gold lo detecta y lo marca; recomienda
  rehacer el Datamatch con el mapeo de columnas corregido.
