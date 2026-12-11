# Decisions

## 2026-12-11: categorías excluidas, generales para todo país y bottler

- Qué: la lista de 40 categorías de `category_exclusions` (bares, vida nocturna, alojamiento, gimnasios,
  escuelas, universidades…) pasa de `ar.andina` a `general`: el pre-filtro y el paquete gold la aplican en
  toda corrida. `por_bottler.<pais>.<bottler>` suma categorías solo cuando una persona lo pide explícitamente
  para un bottler (hoy vacío). La razón del QA pasa a "Categoría excluida de la prospección".
- Por qué: usuario, "they should be general, not just for arg, unless the user explicitely tells you
  otherwise". Sacar categorías es trabajo de la prospección: el repo de scoring puntúa la lista que recibe
  y solo las vuelve a quitar en la excepción de Andina AR (`exclude_categories` en su `COUNTRY_SETTINGS`).
- Se suman 34 categorías de lugares que no compran por sí mismos (usuario: "all types of theathres,
  stadiums, airports (the airport location directly, not stores inside an airport), amusement"; "Remove
  those who will not sell anything like big theaters"): aeropuertos, cines, teatros y salas grandes,
  compañías y productoras, estadios, arenas, pistas, parques de diversiones. Quedan `dinner_theater` ("that
  is ok to keep it") y los lugares chicos que venden (centros de entretención infantil, juegos, circo,
  ferias, teatros chicos). Las cadenas tipo McDonald's ya salen en corridas tradicional por
  `exclude_modern_trade` (`chain_name`/`chain_id`); no son una categoría.
- Revisión de las 815 categorías del gold cl/embonor (usuario: "keep pharmacy and cake_shop. The others
  must be excluded"): se suman 451 categorías de lugares que no compran productos KO (productores, viñas,
  agua envasada y mayoristas de bebidas, proveedores, campos, atracciones, museos, zoológicos, gimnasios,
  spas, canchas, alojamiento faltante, vida nocturna y juego, mayoristas, comercio no alimentario y
  servicios). Quedan farmacias, cake_shop, botillerías, clubes, catering y delivery. Lista general: 525.
- Corridas ya entregadas no cambian solas: el gold de cl/embonor (20261204) se armó sin la lista y tiene
  5.539 de sus 45.003 prospectos en estas categorías; reconstruirlo y reemplazarlo en Azure requiere el OK.

## 2026-12-09: ar/andina, categorías excluidas de la prospección

- Qué: nueva lista por país y bottler en `config.yaml` (`category_exclusions`), que el pre-filtro quita
  antes de bronze (modos distancia y client bottler) y cuenta como `excluded_category` en el QA. Andina AR
  lleva 40 categorías (bares, vida nocturna, alojamiento, gimnasios, escuelas, universidades…). La lista
  llegó con espacios, que pasan a `_`, y con cuatro typos corregidos contra el Dataplor AR: `espreso_bar` →
  `espresso_bar`, `live music var` → `live_music_bar`, `sankc var` → `snack_bar`, `welleness hostel` →
  `wellness_hotel` (no existe `wellness_hostel`).
- Por qué: feedback de Andina AR, "remover puntos que conversamos (categorias)"; la persona pidió
  agregarlas a las categorías a filtrar del Dataplor "para que no aparezcan en la prospección". No van en
  `beverage_categories.py` porque sí venden bebidas: es una decisión del embotellador, no una regla global.
- El paquete gold también las quita (`GoldPackageRequest.excluded_categories`, `without_excluded_categories`)
  antes de escribir KO, BOTTLER, completa, Excel, mapas y deck. Así el gold de ar/andina ya entregado
  (20261123, bronze anterior a la regla) se reconstruye sin esos puntos; el QA del paquete los cuenta como
  eliminados por "Categoría excluida a pedido del embotellador" y el universo Dataplor del deck los descuenta.
  La persona eligió "Filter existing gold" en vez de correr Andina AR de nuevo.

## 2026-12-04: Datamatch del Front sobre silver, nombre comercial, pesos 0.6/0.4 y umbral 0.7

- Qué: el runbook y la skill describen cómo armar el Datamatch en el Front para que cualquier persona lo
  repita: Dataplor de silver en el bloque `client` (`.c`), base de clientes en `options` (`.o`), nombre
  comercial del cliente, pesos 0.6/0.4/0/0 y `umbral: 0.7` en la respuesta del paso. Los prospectos siguen
  saliendo de silver menos los puntos con match (`id.o` y score > umbral). Si se salta la limpieza del
  Front, el paso del Front se responde con el bronze.
- Por qué: la persona: "debí usar ese [silver] para el front y usa el umbral de 0.7 también para
  filtrar. Actualiza tus docs para que el proceso se repita en cualquier pc". El config sigue en 0.5 para
  otras ponderaciones.

## 2026-12-04: En el Datamatch del Front, .c = Dataplor y .o = clientes del bottler

- Qué: el agente lee el resultado del Front con `.c` = posibles prospectos (Dataplor, bloque `client` del
  JSON) y `.o` = clientes del bottler (bloque `options`). Antes asumía lo contrario. La orientación vive en
  `domain/front_datamatch.py` (paso del ciclo, página de umbral, QA de prospección, sales priority) y en
  `config.yaml` (`datamatch.step_columns`). Los ids numéricos que el Front escribe como `1234567.0` se
  comparan sin el `.0`.
- Por qué: la persona lo corrigió: "Las columnas que terminen en .c son los posibles prospectos, mientras
  que los que terminan en .o son los datos de los clientes que ya tiene la embotelladora". Con la
  orientación al revés, el paso 1 de cl/embonor no cruzaba ningún cliente.

## 2026-12-04: cl/embonor, Datamatch con nombre Fantasía, pesos 0.6/0.4 y umbral 0.7

- Qué: en la corrida `dataplor-20261202-144051-d733` el Datamatch usa el nombre comercial del cliente
  (Fantasía, o Nombre si está vacío), pesos posición 0.6 / nombre 0.4 / dirección 0 / fonética 0, y el paso
  de limpieza del ciclo se responde con `umbral: 0.7` (no el 0.5 de `datamatch.step_cleanup_threshold`,
  que queda igual para los demás bottlers).
- Por qué: con 0.6/0.4 un par sin parecido de nombre llega a 0.6 solo por cercanía. Sobre bronze, > 0.5
  marcaba 22.581 clientes con ~32% de evidencia de nombre; > 0.7 marca 7.628 con ~90% y captura ~94% de los
  pares con nombre parecido. La persona eligió "Umbral 0.7".

## 2026-12-03: Bronze genera el Excel custom_bcat (KEEP / DISCARD)

- Qué: junto al parquet de bronze sale `<nombre>_custom_bcat.xlsx` con el formato del archivo que el equipo
  arma a mano (custom_bcat Femsa Venezuela): KEEP (Included) y DISCARD (Excluded) lado a lado, por
  business_category con conteo, más una hoja de canal moderno. Se sube con el bronze.
- Por qué: la persona pidió "en la etapa de bronze genera ese excel"; la guía de prospección pide ese
  Keep/Discard para el archivo de categorías del Front.

## 2026-12-03: Corrida tradicional quita canal moderno antes de bronze

- Qué: si la corrida es tradicional, el pre-filtro quita los puntos con cadena (`chain_name`/`chain_id`) y
  los formatos modernos (supermercado, hipermercado, mall, tienda por departamento, outlet, mayorista,
  club de precios), después del paso de categorías. Farmacias, bencineras y tiendas de conveniencia salen
  solo si son de cadena. El formulario lo propone encendido (`exclude_modern_trade`) y se puede apagar.
- Por qué: en cl/embonor el bronze tradicional llevaba 3.459 supermercados, 2.809 malls y 2.343 puntos de
  cadena; la persona pidió "agrega un paso de filtrar canal moderno", como pide la guía de prospección
  (paso 1, punto 4: supermercados y cadenas no son tradicional).

## 2026-12-03: Categorías que no venden bebidas salen antes de bronze

- Qué: el pre-filtro (distancia y client bottler) quita los puntos cuya categoría no puede vender
  bebidas (`domain/beverage_categories.py`), después del estado y antes del radio/territorio. El QA de
  bronze los cuenta como motivo propio y los lista por `business_category`.
- Por qué: en cl/embonor (hilo `dataplor-20261202-144051-d733`) el bronze llevaba al Front paraderos,
  iglesias, condominios, doctores y talleres; la persona pidió quitarlos "como un paso antes de subir a
  bronze". Grupos enteros (`main_category`) cubren la cola larga (> 4.000 categorías en Chile); en grupos
  mixtos solo sale lo listado, para que un punto dudoso llegue al Front en vez de perderse.

## 2026-12-03: Sales priority como último paso opcional

- Qué: al terminar todo (paquete gold subido, o la corrida que acaba tras la priorización) el agente pregunta
  si corre sales priority (growth potential scoring: grado Iron–Gold y cajas físicas por mes estimadas por
  prospecto, entrenado con las ventas de los clientes con match). `{"run": false}` va al linaje.
- Repo externo, corrido tal cual: "This is another repo run process". No hay acceso git todavía; es la carpeta
  `enterprise-ko-prospect_scoring-growth_potential_scoring-dev_amadeo` que mandó su autor (`sales_priority.repo_dir`).
  No tiene CLI y sus rutas (Venezuela) están en `code_base/config.py`: un proceso hijo carga ese config, cambia
  sus rutas por las de la corrida y corre los scripts 1–6 y 8. El repo no se edita ni se escribe. Usa el entorno
  de este proyecto (el repo no fija dependencias y todas las que usa ya están aquí).
- "the agent first checks for this other repo to exist, then asks for the paths of each file that is required
  for this sales priority. No run if any of these files are missing": sin repo solo se puede saltar; un archivo
  que no existe, o sin una columna que el repo lee, se vuelve a preguntar. AltScore es obligatorio.
- Salidas en `gold/ko/<pais>/<bottler>/prospecting-data/<fecha>/sales_priority/` (respuesta del usuario): CSV
  entregable (reglas CSV del agente) + reportes del modelo, con sidecars. Los intermedios (traen ventas de
  clientes) quedan en `data/runs/<hilo>/sales_priority/`.
- Ventas (usuario, 2026-12-03): "First ask the user the data, like the sales, they should send you a link or a
  file. If the sales are processed good, otherwise create a script to have the average of unit cases per month and
  per year and rename everything properly". Se aceptan procesadas, resumidas (`unit_cases_month`) o crudas por mes;
  por año = por mes × 12, no total / años calendario (el resumido de Andina daba ×8 porque 24 meses tocan 3 años).
  "just remove the negative of sales at the end": al final se quitan los clientes con promedio negativo
  (devoluciones mayores a compras; Andina: 152 de 68,288); los en cero se quedan. `log1p` de un valor < -1 es NaN
  y detiene el regresor del repo. Se reporta cuántos quedaron fuera.
- "make that step to prepare the other inputs as well": el Datamatch del Front (`id.c`, `id.o`, `total_score`)
  pasa a `dataplor_id`, `pos_id`, `match_no_match` con la misma regla del ciclo (score > umbral de limpieza, 0.5);
  el universo es el Dataplor silver (lo demás es no_match). El silver se renombra a `dataplor_*` y la priorización
  recibe `dataplor_*`, `dataplor_address` y `match_no_match`. Andina AR con 0.5: 19,878 match, 36,109 no_match;
  8,787 de los 40,595 prospectos de la priorización salen como match (el paso 8 los deja fuera): queda como alerta.
- AltScore (user, 2026-12-03): "we should have pos_id in each altscore data, but that id should be the
  dataplor_id" y "it should look to the closest point and use that data". El enriched de Andina AR (carpeta
  Spark de ko-db) viene por `pos_id` de cliente y sin coordenadas: se ubica con las coordenadas de la base de
  clientes y cada punto de Dataplor toma la fila del cliente más cercano (KD-tree, distancia de gran círculo),
  con `pos_id` = `dataplor_id`. Primero se probó por hexágono H3 res 9 (los valores son iguales dentro de la
  celda), pero solo cubría 9,933 de 31,808 prospectos no_match; el más cercano los cubre a todos y la distancia
  queda en la metadata para revisar.
- `7_build_map.py` no corre: su mapa usa teselas de CARTO por CDN y los mapas no llaman APIs.
- Pendiente de la persona: mapa de canales de Andina (`pos_channel`: TRADICIONAL, COMER & BEBER…) a
  on_premise / traditional_trade / modern_trade; sin él el repo usa su `POS_CHANNEL_MAP` (Venezuela) y los
  canales que no conoce quedan "other".
- Repo (user, 2026-12-03: "I copied the repo to this one ... let's use that one for now"): `sales_priority.repo_dir`
  apunta a `enterprise-ko-prospect_scoring-growth_potential_scoring` (copia con git de `enterprise-ko-prospect_scoring-growth_potential_scoring-dev_amadeo`). Ahí `input_data/` y `output_data/` quedan en
  `.gitignore` salvo sus `.gitkeep` (ventas y ubicaciones de clientes nunca van al repo).
- Prospección con `main.py` (user, 2026-12-03: "when a user tells you to run prospection, you must ask them the
  country, then run the config.py to create the folders and ask the user to paste the files in the proper folders"):
  skill `/correr-prospeccion`. Pregunta el país (`PAIS` de `config.py`), corre `config.py` (crea las carpetas), pide
  pegar los archivos, los prepara con `scoring-inputs`, cambia las rutas de `config.py` y corre `main.py` (1 → 7).
  Esta vez el agente sí edita `config.py` (país, archivos, canal), porque así lo pidió el usuario. Se prepara porque
  tal como llegan `main.py` falla o casi no puntúa (AltScore por cliente con lat/lng, datamatch final con solo los
  match); lo pegado no se toca, se escribe `*_prepared.*` al lado. Con `main.py` el paso 1 no se corre dos veces: cada
  script es su propio proceso, así que 4 y 5 ya leen el `GRADE_TARGET_DIST` que escribe 1. La priorización es
  opcional en la preparación (solo la usa `8_merge_priority.py`, que `main.py` no corre).
- Repo de scoring antes de la prospección (user, 2026-12-03: "check that a user has the
  enterprise-ko-prospect_scoring-growth_potential_scoring repo before running prospection"): `/correr-prospeccion`
  lo revisa primero y, si falta, lo clona de `sales_priority.repo_url`; sin acceso se detiene. `scoring-inputs`
  también se detiene si faltan `config.py`, los scripts o `main.py`.
- Canal Andina AR (user, 2026-12-03, "Apply and rerun"): `CLIENT_CHANNEL_COL = "pos_channel"` y en
  `POS_CHANNEL_MAP` TRADICIONAL → traditional_trade, COMER & BEBER → on_premise, AUTOSERVICIOS / SUPERMERCADOS /
  HIPERMERCADOS / PETROLERAS → modern_trade, EMERGENTES / MAYORISTA → other. El canal no es feature del GBR: solo
  elige la mediana de la tabla de uplift (canal × grado); los prospectos toman su canal de `business_category`.
- `GRADE_TARGET_DIST` (user, 2026-12-03: "script 1 should modify that with the correct percentages it got (from 0
  to 1) then run script 1 again and then run the others"): el paso 1 del repo reescribe esa línea de su
  `config.py` con la distribución de grados del entrenamiento; el runner corre el paso 1, vuelve a leer
  `config.py`, corre 1 de nuevo y luego 2–6 y 8. Antes se usaba la de Honduras (Silver 38.7%, Gold 30.5%, Bronze
  23.4%, Iron 7.4%). Es el único cambio a archivos del repo y lo hace el repo, no el agente. El `config.py` queda
  con la distribución del último país corrido.

## 2026-11-30: "Solo marcar" franquicias no las borra del CSV entregable

- Qué: el reporte ejecutivo descuenta franquicias del CSV del canal (`…_<canal>_sin_franquicias.csv`) solo si en
  `confirm_franchises` la persona eligió eliminarlas (`remove: true`). Con `remove: false` el CSV sale como
  `…_<canal>.csv` con los registros marcados (`es_franquicia = Sí`).
- Por qué: en cl/embonor (hilo `dataplor-20261130-110505-823b`) la persona eligió "No, solo marcar" y el CSV igual
  quitó 307 franquicias On Premise; el paso gold toma ese CSV como "Dataplor limpio", así que la decisión se perdía.

## 2026-11-09: Agentic flow with LangGraph, Claude Code as the harness

- **LangGraph for the flow.** It passes the skill's 3-of-5 rule: human approval mid-run (4 interrupts), resume
  after a crash or a closed terminal (SQLite checkpointer), explicit and auditable branches (3 modes), retry loops
  on invalid answers, and long steps (the MX Parquet pre-filter takes minutes).
- **No Claude API.** The user asked to use Claude Code, not the API. The graph is deterministic; the "agent" side
  is Claude Code driving the CLI through the `/limpiar-dataplor` skill and asking the person at each interrupt.
  If an LLM step is ever needed, it enters through a new port with a stub for tests.
- **Pydantic at the boundary, TypedDict state.** Every human answer is validated by a Pydantic model
  (`extra="forbid"`). The graph state stores only `model_dump()` output so the SQLite checkpointer and the
  interrupt payloads stay JSON-serialisable.
- **Validation loops via conditional edges**, never `while` around `interrupt()`, and nothing with side effects
  before `interrupt()` (a resumed node re-runs from the top). Capped by `agent.max_input_attempts`.
- **Intermediate steps as Parquet in `data/runs/<thread>/`.** One step per module keeps types and lets a run
  resume from the last finished module.
- **Hexagonal, simple.** `src/` keeps the pure Polars cleaning functions (domain logic, unchanged). The new
  `cleaning_agent/` adds Pydantic contracts, Protocol ports, file-system adapters and the graph. `main.py` is a
  shim to the CLI so there is one flow, not two.
- **Client proximity uses scikit-learn's BallTree (haversine)** instead of the original script's scipy cKDTree:
  scikit-learn is a declared dependency, scipy is not.
- **Thread id = Correlation ID.** It prefixes every log line of the run.

## 2026-11-09: Datamatch (Front) -> QA -> Azure after publishing

- **Datamatch is a human step.** It runs in the Kin web app (Front); the graph only waits for the downloaded file.
  Claude Code gives the link but never signs in or operates the Front.
- **QA_datamatch is called as a subprocess** (`uv run --project`), not imported: it has its own environment
  (scipy, matplotlib, jinja2). Each run writes its own config and outputs under `data/runs/<thread>/datamatch_qa/`.
  `review_sample_*.csv` (labelling sample) is not a deliverable and is not uploaded.
- **Azure upload always needs explicit approval** (outward-facing). Credentials only from environment variables;
  Azure AD only (`AZURE_STORAGE_ACCOUNT_URL` + DefaultAzureCredential, `az login`); no secret is stored.
  SDK retry policy + timeouts + a circuit breaker (org policy). Blobs are overwritten, so re-running is safe.
- **Not reused:** the `azure_utils.py` helpers in `enterprise-coca-sniper-data` embed a storage account key in code
  (reported to the user as an incident to rotate).

## 2026-11-09: Clean/hexagonal layout, intake first, executive report after cleaning

- **One package, four layers** (`domain`, `application`, `adapters`, `entrypoints`). The old `src/` cleaning
  modules and `config/` patterns moved into `domain/`; `utils.py` and `report.py` were split into pure logic
  (domain) and file I/O (adapters). The old `main.py` (last committed version) and `report.ipynb` are kept in
  `legacy/` as reference, not run.
- **The country is chosen per run.** Chain patterns are loaded for the intake's ISO 2 code
  (`do` -> `patterns_rd`); `config.yaml` no longer has a global country or fixed input/output paths.
- **Intake order fixed by the user:** país, bottler, tradicional/moderno, off/on premise/ambos, Dataplor raw,
  then "¿Va a limpiar el Dataplor?" (distancia = GeoJSON, client bottler, no). "No" sends the raw Dataplor
  (CSV or Parquet) straight to the cleaning modules.
- **Executive report** (ex `report.ipynb`, ported to `adapters/executive_report_builder.py`) runs right after
  publishing the cleaned CSV. A report failure is a warning in the lineage, never a lost run.
- **Lineage**: each stage records inputs/outputs (sha256, rows, bytes), code version and timestamps; the final
  `dataplor_pipeline_metadata.json` merges only this run's records.
- **Pending (waiting for the user):** production warehouse paths for the Azure upload and the priorización step.

## 2026-11-11 · Ciclo de Datamatch (Front <-> agente)

- Cada paso: la persona corre Datamatch en el Front con un JSON (`paso1.json`, ...). El agente
  baja el resultado y la base de clientes, toma como encontrados los clientes con
  `total_score > 0.5` (`datamatch.step_cleanup_threshold`) y los quita de la base.
- Salida por paso en `silver/ko/<pais>/<bottler>/data_match_process/qa_process/<fecha>/<paso>/`
  (entidad data_match_process, no dataplor; <fecha> = día del primer paso del ciclo): base
  reducida (`clients_bottler_<cliente>_<paso>.csv`), matches, el JSON del paso, un Excel
  on-brand que explica el paso, y `_metadata.json` de cada archivo. Se sube solo con OK.
- El bucle se repite (la base reducida es el default del siguiente paso) hasta que la persona
  dice que ya; entonces sigue la prospección (QA thresholds, subida, priorización, linaje).
- Excepción explícita a "solo columnas de coordenadas" de la base de clientes: para generar la
  base reducida hay que copiar las filas completas (pedido del usuario). Se copian archivo a
  archivo; al Excel y a los logs solo llegan conteos e identificadores, nunca nombres,
  direcciones ni coordenadas, y del JSON se omite la persona a cargo.
- En el resultado del Front, `.c` es la base de clientes (POS) y `.o` es Dataplor. El config del
  QA_datamatch asume lo contrario (`id.c -> dataplor_id`): revisar antes del QA final.
  **Corregido el 2026-12-03** (ver "Datamatch: quién va en .c y quién en .o"): el proceso original pone el
  censo en `.c`, como QA_datamatch; esta orientación pasó a ser el modo `iteracion`.

## 2026-11-11 · Prospectos en gold

- Al cerrar el ciclo de Datamatch, el Dataplor limpio sin franquicias (silver) pierde los puntos
  `id.o` que hicieron match en cualquier paso: ya son clientes del bottler. Lo que queda son los
  prospectos, primer dato de gold, en `gold/ko/<pais>/<bottler>/prospecting-data/<fecha actual>/`
  (`datamatch.prospects_template`), con `_metadata.json` + `_qa.html` y subida solo con OK.
- Priorización toma por defecto ese CSV. Los pasos viejos de QA thresholds y subida final
  salieron del grafo: el ciclo los reemplaza.

## 2026-11-11 · Paquete gold de entrega (modelo Golfo)

- Tras la priorización, el paso `stage_gold_package` arma en `gold/.../prospecting-data/<fecha>/`:
  Excel de oportunidad + deck (.pptx) en la raíz, y `results_ko/` y `results_bottler/` con su CSV
  y su mapa. Formato DWH (minúsculas, sin espacios) en lugar de "Results for KO/Bottler".
- `prioridad` 1–6 = área (dentro = cliente actual a ≤300 m) × existencia, como Golfo. KO es anónima
  (sin nombre, coordenadas ni cliente); BOTTLER lleva el cliente más cercano (`ref_<col>_cercano`).
  Leer nombre y jefatura de la base de clientes es una excepción explícita (solo versión BOTTLER).
- Mapas sin API (regla del usuario): canvas propio, sin tiles ni CDN. Deck: plantilla derivada del
  deck aprobado de Golfo sin datos del cliente (`scripts/build_prospecting_deck_template.py`), con el
  logo oficial (sin "Let knowledge in"). Las presentaciones para revisión van como Artifact (Slides).
- La base de clientes de Andina trae latitud y longitud intercambiadas: el paquete lo detecta y lo
  corrige para las distancias, y lo deja en alertas / POR VERIFICAR. El Datamatch del Front leyó las
  mismas columnas: por eso solo 92 matches y `distance_score` siempre 0.

## 2026-11-11 · Mapa de prospección: navegación

- Elegir provincia o ciudad filtra y vuela a la selección (encuadre robusto: se ignora el 2% de puntos
  extremos para que un punto mal geocodificado no aleje el mapa). Ciudad sin provincia elegida selecciona
  su provincia. "Encuadrar resultados" y "Limpiar filtros" para cualquier filtro.
- Dataplor escribe una misma provincia de varias formas ("Córdoba", "Provincia de Córdoba", "Cordoba",
  "Santa Fe Province"): los selectores las agrupan en un nombre canónico (la grafía más frecuente). Los
  CSV conservan el valor original.
- A escala país las celdas H3 miden menos de un píxel: se dibuja una capa de densidad; los hexágonos al
  acercarse; los puntos con zoom o cuando la selección tiene ≤ 6.000 puntos. Clic en un hexágono = vista de
  barrio. Teclado (+ − 0 Esc) y pellizco táctil. Sigue sin ninguna API.

## 2026-11-11 · Documentación para replicar

- `docs/` (runbook, spec, dwh-paths, architecture) es la referencia para que otra persona corra el ciclo;
  se actualiza en el mismo cambio que toca un paso, una regla o una ruta.

## 2026-11-11 · Priorización desde los prospectos

- Entrada: los prospectos de gold (datos limpios sin los clientes del Datamatch), base única
  como Golfo (`dataplor_without_datamatch_area`). No hace falta el split por embotellador: los
  prospectos ya son solo del territorio Andina.
- Salidas en `bronze/ko/<pais>/<bottler>/providers/dataplor_on_premise_priority_<bottler>_<pais_nombre>/<fecha actual>/`
  (`priorizacion.output_template`): `1_priority_<bottler>_<pais_nombre>_<AAAAMM>.csv` y el
  entregable `dataplor_on_premise_priority_<bottler>_<pais_nombre>_<AAAAMM>.csv` (minúsculas).
- No hay YAML de Argentina: los parámetros salen de `mexico_golfo.yaml`
  (`priorizacion.base_config`) y las capas geográficas se cambian a las del país, que ya están en
  `bronze/providers/dataplor/<region>/<pais>/WorldPop_Overpass/` (ubicación existente del repo
  de priorización, compartida; este agente solo la lee).
- Priorización escribe sus CSV en Azure al correr (la pregunta es la aprobación); después se
  bajan al espejo local, pasan QA (filas paso 1 <= prospectos, paso 2 = paso 1, 7 columnas
  geográficas) y se suben su `_metadata.json` + `_qa.html` con OK (los CSV se verifican por MD5).

## 2026-11-11 · Excepción: corrida sin Datamatch (antes "Datamatch opcional")

> Reemplazado en su fraseo por **2026-12-02 · Datamatch es obligatorio**: Datamatch no es opcional; esto es
> una excepción que ya no es prospección.

- Qué: en `front_datamatch`, `{"skip": true}` salta Datamatch (desde 2026-12-02 pide además
  `"confirm_no_prospection": true`). Sin pasos hechos va directo a
  `ask_priorizacion` con el CSV limpio de silver (el del reporte ejecutivo, sin franquicias) como entrada,
  y después de subir la priorización termina en `build_lineage`. Con pasos hechos, equivale a "ya estamos".
- Por qué: la persona pidió priorizar Bolivia/Embol sin esperar el Datamatch del Front.
- Costo: esa priorización incluye los clientes que el bottler ya tiene (no son prospectos) y no hay
  prospectos gold. Paquete gold: solo en modo client bottler (ver 2026-11-18). La pregunta de priorización lo avisa en
  `notes`.
- La entrada sale de la ruta del espejo (`data/<blob>` = `prospecting-data/<blob>`), no de `uploaded`,
  que solo guarda la última subida.

## 2026-11-17 · Mapa de prospección: mapa base gratuito y estilo kin-hexmap

- Qué: el mapa se dibuja sobre las teselas de Esri World Light Gray (base bajo los hexágonos, nombres de
  calles y lugares encima), con hexágonos H3 que cambian de resolución con el zoom (6 región, 7 ciudad,
  8 barrio) y un tooltip por hexágono con lo que hay en Dataplor (prospectos, existencia, a ≤300 m de un
  cliente, clientes actuales, score, categoría principal). Colores del lienzo según la skill kin-hexmap
  del equipo: quintiles navy → teal → amarillo → naranja → rojo (opacidad .62), puntos rojo/azul/gris con
  borde negro, fondo #eef0f2, tooltip oscuro. Panel lateral, fuentes y logo siguen Kin.
- Por qué: la persona pidió mapas con calles como su referencia, colores de esa referencia solo en el mapa,
  y una fuente gratuita ("sin API o que sea free"). Reemplaza "mapas sin API": las teselas son la única red;
  sin internet los datos siguen funcionando sobre fondo gris.
- Descartado: CARTO Voyager y Positron (el mapa base de kin-hexmap) responden "API key required"; calles
  OSM embebidas (20+ MB por mapa); Esri World Topo con la paleta de la primera captura (reemplazado por la
  skill). Volumen UC/mes y share/ejecución de kin-hexmap: no están en Dataplor.

## 2026-11-17 · Mapa de prospección: score, resolución y leyenda

- El mapa deja fuera los prospectos sin ciudad, sin provincia o con score 0 (Andina AR: 9.083 de 55.895);
  los CSV del paquete los conservan. Los selectores y chips ya no muestran opciones vacías.
- Resolución H3 a elección: Auto (6/7/8 según zoom) o fija en 6, 7, 8 o 9.
- Color de hexágonos por score promedio (por defecto) o por n.º de prospectos; color de puntos por existencia
  o por score. Leyenda flotante en el mapa con los rangos reales de cada quintil y el n.º de hexágonos; el
  tooltip pone primero la métrica que colorea el hexágono, con su color.
- Por qué: la persona pidió quitar los registros sin datos, elegir la resolución 6–9 y una leyenda que resalte
  el score con su color, más una mejor experiencia (controles segmentados, interruptores, tooltip que no se sale).

## 2026-11-17 · Comando `maps` (rehacer solo los mapas)

- Qué: `uv run python -m cleaning_agent maps --thread <hilo> --gold-dir <carpeta del paquete>` lee la corrida del
  checkpoint (`gold_request`) y llama a `GoldPackagePort.build_maps`, que reescribe solo los dos HTML de mapas.
- Por qué: los mapas cambiaron varias veces después de subir el paquete de Andina; `redo` rehacía todo el paquete
  (CSV, Excel, deck) y cambiaría archivos ya subidos. Con `maps` lo publicado conserva tamaño y MD5, y cualquier
  persona puede rehacer los mapas sin esta sesión.

## 2026-11-17 · Mapa KO solo hexágonos; resoluciones 7/8/9

- Qué: el mapa KO ya no lleva latitud/longitud de prospectos ni de clientes, ni conteo de clientes por hexágono:
  solo hexágonos (los ids H3 ya son columnas del CSV KO; el encuadre usa el centro de la celda res 9). El mapa
  Bottler mantiene puntos y clientes. Resoluciones H3 del mapa: 7, 8 y 9 (Auto: 7 región, 8 ciudad, 9 barrio).
- Por qué: KO es anónimo igual que su CSV (sin nombre, coordenadas ni cliente); el mapa KO anterior embebía
  coordenadas. La persona fijó las resoluciones en 7, 8 y 9.

## 2026-11-17 · CSV del paquete gold con el formato de Golfo

- Qué: KO y BOTTLER se escriben como el CSV aprobado de Golfo (UTF-8 con BOM, coma, CRLF, comillas solo donde hacen
  falta, sin saltos de línea dentro de un campo). Nueva columna `poi_ref` (1…N por prioridad, luego score) como
  clave común; el KO lleva `poi_ref` y ya no `dataplor_id` (con el id se llega al nombre y la ubicación en Dataplor).
  `region` (subterritorio del bottler, como Golfo / Centro Pacífico) solo cuando el GeoJSON del territorio nombra sus
  regiones.
- Por qué: la persona pasó el CSV BOTTLER de Golfo como ejemplo, pidió que el formato no se rompa y que se respete lo
  que es para KO; eligió KO solo con `poi_ref`, y `region` "si no lo tienes no lo pongas" (Andina: un solo polígono
  sin nombre, sin `region`).
- Las columnas `ref_*_cercano` siguen la base de clientes de cada bottler (`gold_package.client_columns.reference`).

## 2026-11-17 · CSV sin campos entre comillas (JSON aplanado)

- Qué: `write_csv` pasa cada texto por `flat_text`: el JSON de Dataplor (`historical_*_scores`, `place_attributes`) se
  aplana a `clave: valor | …` (atributos: solo los nombres; `{}` vacío), comas del texto libre → ` - `, comillas → `'`,
  saltos de línea → espacio. Ningún campo necesita comillas.
- Por qué: al abrir el CSV en LibreOffice/Excel el JSON entre comillas se partía en cada coma y corría el resto de la
  fila (la persona lo vio en las horas). Era CSV válido, pero no se veía bien; el CSV de Golfo tiene el mismo problema.
  Verificado abriendo el BOTTLER de Andina con LibreOffice sin interfaz: 48 columnas, 0 valores fuera de su columna.

## 2026-11-17 · Republicación en gold con la fecha original (Andina AR)

- Qué: se reemplazaron en `prospecting-data/gold/ko/ar/andina/prospecting-data/20261111/` los CSV KO/BOTTLER y los
  dos mapas, con `_metadata.json` + `_qa.html` nuevos (`fecha` 20261111, `actualizacion.fecha` 20261117 y motivo).
  Subida con `AzureBlobStorage.upload(replace=True)`: 12 blobs, tamaño y MD5 verificados. Excel, deck y prospectos
  no se tocaron. Registro: `data/runs/dataplor-20261109-182659-d5b4/republish_gold_20261117.json`.
- Por qué: la persona pidió "actualiza en gold, mantén la fecha anterior". Es una excepción explícita a "no re-subir"
  (Lineamientos v1.1): el KO publicado llevaba coordenadas y `dataplor_id`, y los CSV se descuadraban.

## 2026-11-23 · Validación de la base de clientes bottler igual que Customer Potential

- Qué: `clean-clients` valida la base con las reglas de `dw_validar` (potential-customer-workflow): canal,
  coordenada válida, dentro del país con el polígono oficial IGN sin tolerancia (base invertida y filas con
  lat/lon invertidas o sin signo se corrigen), coordenada única (queda la primera) y no aislado (20 km).
  Reemplaza la versión con caja de coordenadas ± 0.5° del mismo día. Destino: `bronze/ko/{pais}/{bottler}/
  clients/{fecha}/`, la carpeta de clientes validados que ya usa el DWH (antes `clients_bottler_clean`, que
  no estaba en el DWH). Canal por defecto `todos`.
- Por qué: la persona pidió "todos los procesos para validar dato bottler como lo hacemos en
  potential-customer-workflow, mismo QA". Una caja deja pasar puntos en Chile o Uruguay; el polígono no. Sin
  filtro de canal porque la base sirve para sacar de los prospectos a quien ya es cliente, de cualquier canal.
  Andina AR (20261123): 61.023 leídos → 60.103 válidos; 5 sin coordenada, 11 fuera del país, 850 coordenada
  repetida, 54 aislados; base completa invertida y 2 filas con el signo corregido. QA 9/9.

## 2026-11-23 · Mapa de puntos en el QA de clientes bottler, sin APIs

- Qué: el `_qa.html` de `clean-clients` lleva un mapa estático (PNG de matplotlib embebido) con el contorno del
  país y las provincias (IGN local), los clientes válidos y los descartados con ubicación por motivo.
- Por qué: la persona pidió ver dónde están los puntos "sin necesidad de usar herramientas externas" y que "el
  mapa no debe tener APIs". Una imagen no usa red ni JavaScript (a diferencia del mapa de prospección con
  teselas Esri) y no deja las coordenadas de clientes como texto en la página.

## 2026-11-23 · Validación de clientes bottler como paso del flujo

- Qué: nodos `ask_validate_clients*` → `validate_clients` → `confirm_clients*` → `upload_clients` justo antes
  del primer `front_datamatch`. Mismo validador que `clean-clients` (`wiring.client_validator`). El CSV
  validado pasa a ser la base de clientes por defecto del paso 1 del Datamatch. Se pregunta una vez (los pasos
  2+ usan la base reducida); no se pregunta si el país no tiene polígono configurado. Si la persona no aprueba
  la subida, la corrida se detiene como en las demás capas (el Front necesita el archivo en Azure).
- Por qué: la persona pidió "agrega este paso al flujo". Antes del Datamatch es donde entra la base al Front.

## 2026-11-23 · QA HTML por paso de Datamatch y CSV que abren bien en Excel

- Qué: cada paso del Datamatch deja `datamatch_<bottler>_pasoN_qa.html` en su carpeta (distancia real del
  match, evidencia de nombre/dirección, bandas de score, puntos Dataplor repetidos, historial y parámetros
  del Front) y `confirm_layer_upload` lo ofrece como `qa_html`. Los CSV del paso y la base de clientes
  validada se escriben como los de gold (BOM, CRLF, `flat_text`); el escritor pasó a `adapters/excel_csv.py`.
- Por qué: la persona pidió "no veo el reporte en html construyelo para cada paso" y "el csv al abrirlo se
  rompe": el resultado del Front trae `res_10_neighbors` con saltos de línea dentro del campo (15.991 en el
  paso 1 de Andina) y los archivos iban sin BOM. `flat_text` cambia comas por " - " en direcciones (el Front
  normaliza el texto; se confirma en el paso 2 con la base reducida). La base validada ya publicada en bronze
  no se reemplazó.

## 2026-11-23 · Página de umbral por paso de Datamatch (versión Kin del reporte de QA_datamatch)

- Qué: cada paso escribe `datamatch_<bottler>_pasoN_umbral.html` con los escenarios, curvas y pares
  marginales del `threshold_report` de QA_datamatch, calculados dentro del agente (numpy, sin scipy ni
  subproceso) y con la marca Kin. El umbral de limpieza se puede cambiar por paso (`umbral` /
  `redo --umbral`).
- Por qué: la persona pidió "un html donde puedo tomar decisiones, pásalo al brand y créalo también".
  Correrlo dentro del paso evita el otro proyecto, cuyo mapeo `.c`/`.o` es el inverso al del Front actual.
  Los pares llevan nombres y direcciones de clientes porque la decisión es si son el mismo lugar: por eso
  la página queda solo en el espejo local y no entra en la lista de subida (regla de datos de clientes).


## 2026-11-23 · Reporte ejecutivo con los clientes del Datamatch, en gold; decisiones en el linaje

- Qué: al armar los prospectos gold se regenera el reporte ejecutivo (HTML, PDF, Excel) con el paso
  `9 · Ya son clientes del bottler (Datamatch)` y sube con los prospectos. El linaje final trae
  `decisiones` (qué se decidió y por qué) leídas de `data/runs/<hilo>/decisiones.json`.
- Por qué: la persona pidió "primero actualiza el reporte", quitar del CSV silver los que hicieron match
  y que "esos suben a gold", y "en el linaje agregar todo lo que hicimos y por qué". El CSV de silver no
  se reescribe: es la entrada del Front en los tres pasos y lo publicado no se re-sube; el archivo sin
  los clientes es el de prospectos gold.

## 2026-11-23 · ";" y coma decimal en los CSV que abren personas

- Qué: los CSV KO/BOTTLER del paquete gold y los de matches de cada paso del Datamatch se escriben con
  ";" como separador y coma decimal (`excel_csv.write_excel_csv`). Las bases de clientes que vuelven al
  Front y los prospectos que lee la priorización siguen con coma; los lectores del agente detectan el
  separador (`csv_separator`).
- Por qué: en Excel con configuración en español los archivos con coma se abrían "todo en una columna".
  Los archivos que lee un programa no cambian: el Front y la priorización esperan coma, y la priorización
  además hace `json.loads` sobre las columnas JSON de los prospectos.

## 2026-11-23 · Los CSV vuelven a coma y punto decimal

- Qué: los CSV KO/BOTTLER del paquete gold y los `datamatch_matches_*.csv` se escriben otra vez con coma y
  punto decimal (`write_csv`), como el resto. Se retira `write_excel_csv` (";" y coma decimal).
- Por qué: la persona abre los archivos en Google Sheets y LibreOffice; con ";" salían "todo en una
  columna" y lat/long cambiaban de formato. Los lectores del agente siguen detectando ";" en los archivos
  escritos mientras duró ese formato.

## 2026-11-23 · Paso de Datamatch corrido con una base anterior: `filtrar_a_base`

- Qué: si el Front corrió un paso con una base de clientes anterior (más grande), el paso ya no tiene que
  repetirse en el Front: con `filtrar_a_base: true` el agente descarta las filas del resultado cuyo cliente
  no está en la base del paso, cuenta cuántos clientes sacó (`clientes_fuera_de_base`) y lo deja como
  alerta en el QA. Sin la opción, el chequeo "los conteos cuadran" sigue deteniendo el paso.
- Por qué: el paso 4 de Andina AR se corrió con la base del paso 2 (52.095 clientes) en vez de la del
  paso 3 (50.738); la persona eligió filtrar en vez de repetir el Front. Es opt-in para que un error de
  base no pase en silencio.

## 2026-11-23 · Paso 10: fuera los alojamientos tipo Airbnb / departamento

- Qué: al armar los prospectos gold, después de quitar clientes y provincias fuera de territorio, se
  quitan los puntos de alojamiento cuyo nombre dice Airbnb, apartamento, departamento o sus variantes
  (`LODGING_RENTAL_REGEX`). El reporte ejecutivo los muestra como paso 10 y la metadata lleva el regex.
- Por qué: la persona pidió "sacamos los puntos de venta que tengan que ver con airbnb, apartamento,
  departamento y sus variantes", como paso adicional al Datamatch y en el reporte. El regex se calibró con
  Andina AR: solo dentro de `sub_category = lodging` (fuera de ahí caían universidades y bares llamados
  "Departamento"), sin `apto` ("apto celíacos"); hoteles, cabañas, suites y "alquiler temporario" quedan
  hasta que la persona decida.

## 2026-11-23 · Prospectos gold y CSV de priorización también sin comillas

- Qué: los prospectos gold se escriben con `write_csv` (BOM, coma, CRLF, JSON de Dataplor aplanado a
  `clave: valor | …`). En `Priorizacion_On_Premise_code`: `pipeline/csv_text.py` (`flat_text`,
  `parse_scores`), el paso 1 lee `historical_popularity_scores` en JSON o aplanado, `save_csv` escribe sus
  dos CSV con el mismo formato y `load_data` quita el BOM del primer encabezado. Se verificó con los
  40.595 prospectos de Andina: mismos conteos de popularidad con JSON y con texto aplanado; el CSV escrito
  no tiene comillas y se relee con las 65 columnas.
- Por qué: la persona abre los prospectos en Google Sheets / LibreOffice y el JSON entre comillas se partía
  en columnas ("el csv sigue viendose mal"). Antes se dejaba JSON porque la priorización hacía
  `json.loads`; la persona eligió aplanar y ajustar la priorización. Esto reemplaza la excepción de la
  entrada "\";\" y coma decimal" para los prospectos.

## 2026-11-23 · Mapa: también los prospectos con score 0

- Qué: el mapa dibuja los prospectos con ciudad, provincia y score de priorización, incluido 0; solo se
  quedan fuera los que no tienen score.
- Por qué: la persona pidió "en el mapa sí agrega los puntos con score = 0".

## 2026-11-23 · CSV de los alojamientos eliminados

- Qué: junto a los prospectos gold va `<prospectos>_eliminados_alojamiento_airbnb.csv` (id, nombre,
  dirección, categoría, ciudad, provincia, coordenadas y la palabra del regex), y sube con ellos.
- Por qué: "no veo en el repo los que salieron por AIRBNB".

## 2026-11-23 · Excel del ciclo con la fila de alojamiento y priorización completa en gold

- Qué: al armar los prospectos se reescribe el Excel del ciclo de Datamatch (`qa_process_report_<bottler>.xlsx`)
  con una fila final "airbnb" en "Cuántos salieron en cada paso" (puntos Dataplor que salen de los
  prospectos; "Quedan" = prospectos) y sube a su carpeta de silver con los prospectos. El paquete gold
  lleva en la raíz `dataplor_on_premise_priority_<bottler>_<pais>_<AAAAMM>_completa.csv` con todas las
  columnas de la priorización (con nombres y coordenadas: nunca en `results_ko`). El chequeo de privacidad
  del KO relee el CSV con su separador real: con ";" fijo veía una sola columna y no revisaba nada.
- Por qué: "no veo el airbnb acá, colócalo", "me falta un csv con las priorizaciones completas, no hablo
  de bottler ni de KO" y "recuerda que KO no se debe mandar nada que identifique nombre, lat long".

## 2026-11-23 · QA de prospección después del ciclo de Datamatch
- Qué: nuevo paso entre `next_datamatch_step` (done) y `stage_prospects`, adaptado de la skill
  `prospection-qa`: falsos negativos (prospecto a ≤ 300 m de un cliente con nombre distintivo parecido,
  score 0,4·geo + 0,6·nombre ≥ 0,65), lectura por categoría, no_match enriquecido, dos mapas y reporte.
- Decisiones de la persona: los falsos negativos se reportan y **ella decide** si salen de los prospectos;
  el cruce de categorías, las no bebidas y el benchmark de mercado los hace **Claude Code en un
  interrupt** (sin API); los archivos con nombres/coordenadas de clientes quedan **solo en el espejo
  local** y solo sube el reporte agregado.
- Por qué se apartó de la skill: folium carga Leaflet de un CDN (regla de mapas: solo teselas Esri, sin
  librerías) → mapa propio sobre Esri; Nominatim mandaría coordenadas afuera → el país sale del intake;
  la búsqueda web la hace Claude Code con el nombre del país; no se imprimen filas de clientes; el
  no_match enriquecido trae columnas clave y no las 60+ del Dataplor; reporte con la marca Kin.


## 2026-11-23 · Mapas con todos los prospectos, "Quedan hoy" del ciclo y 16 falsos negativos conservados
- Qué: los dos mapas del paquete gold dibujan todo prospecto con lat/long y score (40.595 en Andina AR);
  si falta ciudad o provincia se rotula "Sin ciudad" / "Sin provincia" en vez de descartarlo. El Excel del
  ciclo separa los dos conteos: clientes que siguen sin su punto Dataplor (42.044, base del siguiente paso)
  y prospectos finales (40.595), con la fila airbnb en su propia tabla "Después del ciclo". Los 16 posibles
  falsos negativos del QA de prospección se conservan en los prospectos.
- Por qué: "los mapas deben ser el mismo número que dices en el repo final de datamatch", "el excel
  estaba mal actualizado el quedan hoy arréglalo" (el 42k de clientes se confundía con los 40k prospectos)
  y la respuesta "Keep them" al QA.


## 2026-11-23: mapas sin "Sin ciudad" y metadata solo con direcciones del DWH

- Mapas: un prospecto con coordenadas y sin ciudad/provincia toma la del prospecto más cercano que la tiene
  (haversine, offline). Ninguna coordenada sale a un servicio de geocodificación. Los CSV no cambian.
- Metadata: cada `_metadata.json`, `_qa.html`, metadata de la base de clientes y linaje nombra archivos por
  su dirección en el DWH (`<contenedor>/<blob>`); lo que no está en el DWH queda relativo al proyecto o solo
  con el nombre. Se quita `espejo_local`. Los 53 sidecars del espejo local se reescribieron así.
- Por qué: "el mapa me hace ruido existe un sin… si no tiene ciudad búscala por su lat long… si no
  encuentras dale el punto a la ciudad más cercana" y "el metadata no debe estar ligado a mi local siempre
  y únicamente al dwh porque si no otra persona no va a poder".


## 2026-11-23: Airbnb en la limpieza, clientes obligatorios con territorio, paso 0 y registro de prospección

- Airbnb / departamentos: módulo 7 de la limpieza, siempre activo, con hoja "Airbnb" en el Excel del reporte
  ejecutivo. El cierre del Datamatch queda como red de seguridad (0 en corridas nuevas).
  Por qué: "lo de Airbnb es un paso que se debe agregar al pipeline de limpieza y también sacar su hojita en el
  proceso donde eliminamos las franquicias".
- Validación de clientes bottler obligatoria; pide el GeoJSON del territorio o lo busca en
  `prospection-datacleaning/global_geojson/`, y marca cada cliente dentro/fuera (no se quitan: siguen siendo
  clientes). Por qué: "la limpieza de clientes bottler es obligatoria, adicional pide el geojson o búscalo en el
  dwh, esto para cruzar con la localidad o donde los bottlers trabajan".
- Paso 0 en el reporte ejecutivo: raw, quitados antes del Front, enviados, eliminados en el Front, recibidos.
  Por qué: "agrega en el paso 0 cuántos vienen de raw y cuántos se eliminaron en el front".
- Registro de prospección de 16 campos (nombres y orden del usuario) en cada sidecar gold y en el linaje;
  lo desconocido queda "POR COMPLETAR". "Iteración" = pasos de Datamatch del ciclo (confirmado por el usuario, 2026-11-23).
  Por qué: "la metadata final debe responder Fecha Corrida (Prosp.) … Fecha de Registro (Prosp.)".
- Metadata del espejo ya publicada (36 blobs: 34 sidecars + 2 mapas) reemplazada en su lugar con OK explícito
  ("Replace in place"), verificada por tamaño y MD5.

- El apartado del metadata gold se llama `vtm` (usuario, 2026-11-23: "en gold en el metadato debe existir un apartado vtm con los datos que te solicité").

- Airbnb en el reporte = paso 8 (después del filtro de canal, 7); el módulo corre al final de la limpieza.
  Los departamentos que ya quita el regex final quedan en el paso 5 (Andina: 172 en el paso 5, 242 en el 8).
  Por qué: "no es mejor como ponerle como un paso más para que sea 8", eligiendo la opción que no mueve los
  pasos existentes.

- Los 8 pasos de limpieza (módulos 1–6, canal 7, Airbnb 8) vienen activos por defecto en el plan
  (`config.yaml` y el respaldo de `settings.py`). Por qué: "pero para manten activado por defecto los 8 pasos".
  El módulo 0 (solo nocturnos) sigue opcional: activarlo quita el módulo 5 y deja solo bares.

- El sidecar de linaje por etapa ya no pisa el `_metadata.json` de capa (QA, destinos, `vtm`): se agrega dentro
  como `etapa_linaje`. Por qué: en la corrida Andina 20261123, 7 de 8 sidecars del paquete gold quedaron solo con
  linaje (sin QA ni `vtm`); lo detectó la réplica local e2e del 2026-11-23.

- Comando `sidecars` (2026-11-23): reescribe solo `_metadata.json`/`_qa.html` de un paquete gold ya armado (QA, `vtm`,
  `etapa_linaje` desde el linaje del hilo), sin tocar los datos. Por qué: "actualiza todo y déjalo para que otro pueda usar
  este proceso sin necesidad de esta sesión"; el arreglo de Andina 20261123 no debe depender de un script de la sesión.
  `--clientes-crudos` existe porque los hilos que validaron clientes con `clean-clients` no guardaron la base cruda.
  Andina 20261123 regenerado en local con la base `prospecting-data/drop_zone/ko/ar/andina/clients_bottler/20261020/Listado clientes Andina.csv`.
## 2026-11-18 · Paquete gold sin Datamatch (Bolivia/Embol)

- Qué: si se saltó Datamatch y la corrida usó el pre-filtro por client bottler, el paquete gold (KO /
  BOTTLER, Excel, mapas, deck) se arma con esa base de clientes: cliente más cercano y área de 300 m;
  `matched = 0` y `clientes_total` = filas de la base. Sin base de clientes, la corrida termina en el linaje.
- Por qué: la persona pidió terminar Bolivia/Embol con mapas y CSV sin hacer Datamatch.
- Costo: los resultados incluyen puntos que ya son clientes del bottler. ~~El metadata del paquete lo marca
  en `alertas`~~: desde 2026-12-02 el aviso ya no va en el paquete (entregable al cliente), solo en lo que ve
  el equipo.
- Las columnas de la base de clientes se buscan sin distinguir mayúsculas: Embol manda `POS_ID`,
  `POS_LATITUDE`…, la config las nombra en minúsculas.

## 2026-12-03 · Formatos del reporte ejecutivo a elegir en el plan

- Qué: `confirm_plan` pregunta `report_formats`: `html_excel` (por defecto), `html` o `todos` (HTML + Excel + PDF).
  Vale para toda la corrida, también al regenerar el reporte con el Datamatch. El HTML siempre se escribe (es la
  página de revisión); sin Excel no hay copia del reporte en gold (`stage_gold` se salta). Corridas planeadas antes
  de esta opción siguen con los tres.
- Por qué (usuario, 2026-12-03): "es redundante escribir tanto reporte, html, pdf y excel [...] hagamos opcional la
  salida, ya sea html + excel, solo html o los tres". Se discutió que no cuesta tokens (lo genera Python) pero sí
  archivos en Azure y revisión; el PDF es el único sin dependencias. "Sin reporte" se descartó: "si se pierde el
  embudo entonces quita la opción de ninguno".

## 2026-12-03 · Bronze para el Front: un solo formato, CSV recomendado

- Qué pasó: en Femsa MX Coyoacán (hilo `dataplor-20261202-142553-31e6`) el paso de limpieza Dataplor del Front
  falló con el parquet de bronze: `TypeError: unhashable type: 'list'` en `filter_rows_general_store`
  (`dataplor_rawdata['name'].apply(clean_and_tokenize)`): dentro del Front `name` queda como categórico. Con el
  mismo dato en CSV (UTF-8 sin BOM) funcionó. En nuestro parquet `name` es texto plano: es un bug del Front (arreglo
  sugerido a quien lo mantiene: `name.astype(str)` antes de `clean_and_tokenize`).
- Qué: `confirm_bronze` pregunta en qué formato subir (`format`: `csv` | `parquet`) y sube **solo ese**, con sus
  sidecars; `front_dataplor` entrega ese archivo. Se recomienda CSV; parquet solo si el CSV estimado (~5 × el
  parquet, medido en esta corrida: 8.7 MB vs 1.7 MB) supera `dataplor_raw.bronze_parquet_above_csv_mb` (1024 MB).
  El CSV se escribe solo si se elige y se comprueba que tenga las mismas filas.
- Por qué (usuario, 2026-12-03): "no quiero que se suba siempre el csv, prefiero que pregunte al usuario en que
  formato quiere que se suba, recomendando siempre que sea en csv. Si es un archivo muy pesado entonces recomendar el
  parquet. Esto porque no quiero estar cargando doble archivo en cada ejecución, pero tampoco quiero quitar la opción
  de subir archivos muy grandes en parquet".

## 2026-12-02 · Datamatch es obligatorio

- Qué: Datamatch deja de presentarse como opcional en docs, skill, preguntas y comentarios. Prospección (solución
  de Kin Analytics) entrega los puntos que el bottler todavía no tiene: el censo Dataplor cruzado con la maestra de
  clientes del canal de la corrida (una especie de left join con flag match / no match), y solo los no match se
  priorizan por existencia. Sin Datamatch no es prospección.
- La excepción de 2026-11-11 se conserva para no estorbar el flujo de otra persona, pero:
  - un `{"skip": true}` antes de cualquier paso solo devuelve el aviso y vuelve a preguntar (no cuenta como
    intento fallido); hay que confirmar con `{"skip": true, "confirm_no_prospection": true}`;
  - desde ahí el aviso `NO_DATAMATCH_ALERT` (`domain/datamatch_policy.py`) sale en el log, `status`
    (`alertas_desarrollador`), arriba de `PROGRESS.md`, en cada pregunta de subida, en los sidecars de priorización
    (`alertas`, `POR VERIFICAR`) y en el linaje de la corrida;
  - **nunca** en un entregable al cliente: el paquete gold (Excel, deck, mapas, CSV KO / BOTTLER) y sus sidecars,
    `vtm` incluido, no lo llevan. Por eso tampoco va en `warnings`, que llega a los comentarios del `vtm`.
  - Tras uno o más pasos, `{"skip": true}` sigue siendo "ya estamos", sin confirmación ni aviso.
- Por qué (usuario, 2026-12-02): "El data match no es opcional. Hacerlo sin data match va a ser permitido, ya que no
  vamos a estorbar el flujo que pueda tener otra persona usando este repositorio [...] las alertas tienen que
  dispararse en todos lados posibles." y "ningún entregable a cliente tenga este aviso [...] pero sí necesito que el
  desarrollador lo vea."

## 2026-12-03 · Silver: CSV para el Datamatch y la base de clientes lista en silver

- Qué: `stage_silver` sube un solo archivo de datos, `pdv_<canal>_<premise>_<pais>_<bottler>_<fecha>.csv` en UTF-8
  sin BOM (el parquet solo es la fuente temporal del escritor en streaming y no se sube). `front_datamatch` muestra
  como `file_to_upload` la dirección de ese CSV en Azure (`silver_file`), no la ruta local.
- La base de clientes validada (paso 1 bottler, `clean-clients`) queda en `silver/ko/{pais}/{bottler}/clients/{fecha}`
  (`clients_bottler.output_template`), y su confirmación/subida es de la capa silver. La maestra cruda sigue en bronze.
- Por qué (usuario, 2026-12-03): "todo algoritmo que escribe en gold debe leer todo de silver, es decir la base de
  clientes debía subirse a silver" y "el datamatch ni siquiera acepta parquet [...] agrega también la regla de que se
  suba en csv". El Front tiene dos pasos: Dataplor cleaning (franquicias, custom cats; su resultado es la entrada de
  los módulos) y Datamatch, que lee de silver y escribe el resultado que nos pasan.
- Corrida Femsa Coyoacán (`dataplor-20261202-142553-31e6`): ya estaba en silver con parquet; se subieron a mano el
  CSV de silver y una copia de la base de clientes en silver, con sus sidecars.

## 2026-12-03 · Nombres explícitos: alcance en todas las rutas de la corrida

- Qué: la corrida pregunta `alcance` en el intake (zona y segmento en snake_case, p. ej. `coyoacan_nocturnos`;
  `domain/warehouse.py::scope_folder` quita acentos y rechaza una sola palabra o valores vagos como `todos`,
  `clientes`, `all`). Va como carpeta antes de la fecha en `dwh.path_template` (Dataplor bronze/silver/gold),
  `datamatch.qa_process_template`, `datamatch.prospects_template` (prospectos y paquete gold) y
  `clients_bottler.output_template`; la base validada se llama `clientes_{bottler}_{pais}_{alcance}_{canal}_{fecha}`
  y su metadata trae `alcance`. `clean-clients` exige `--alcance`.
- Corridas anteriores (sin `alcance` en el estado) conservan sus carpetas: el segmento se omite.
- Fuera de alcance por ahora: la salida de priorización (`providers/dataplor_on_premise_priority_...`) y la copia de
  bronze junto al raw en `dataplorraw`.
- Por qué (usuario, 2026-12-03): "tener solo la fecha puede llevar a que otro compañero piense que son todos los
  clientes de femsa, vamos a poner otra regla para poner nombres más explícitos". Eligió aplicarlo a clientes y
  Dataplor. Sigue la convención que ya había en silver (`clients/oxxo_estandar_all/20261124/`).

## 2026-12-03 · Datamatch: quién va en .c y quién en .o (modo de la corrida)

- Qué: el Datamatch del Front es un left join ponderado: cada fila de `.c` (client) se queda con su mejor `.o`
  (options), y un `.o` puede repetirse. Quién va en cada lado ya no se asume: `front_datamatch` pregunta el `modo`
  (`domain/datamatch_steps.py`; `MODE_CHOICES` en `delivery_nodes.py`):
  - `entity_resolution` (por defecto): `.c` = Dataplor (limpio de silver, `dataplor_file` = `silver_file`),
    `.o` = clientes del bottler. Prospectos = `id.c` sin match. Umbral = el del JSON del Front (laxo a propósito),
    salvo que la persona elija otro en la página de umbral. Un paso basta; `datamatch_loop` lo dice y deja un paso
    extra opcional (otros parámetros sobre `dataplor_restante_<cliente>_<paso>.csv`).
  - `iteracion`: el flujo de 2026-11-11 (clientes en `.c`, Dataplor en `.o`, `total_score > 0.5`, la base de clientes
    se reduce paso a paso, prospectos = puntos Dataplor que ningún cliente tomó), con la nota de que Dataplor en `.c` ya
    resuelve el problema.
  - `enriquecimiento`: mismos lados que `iteracion`, umbral alto y pasos repetidos; se entregan los clientes con su
    match en Dataplor. Queda pendiente hasta que alguien lo necesite: se ofrece, pero el agente lo detiene (no
    tiene ruta gold en el DWH y no se inventa).
- El paso es genérico: siempre reduce la base `.c`. Los conteos se llaman `c_inicio` / `c_con_match` /
  `c_restantes` (`step_count` lee también los `clientes_*` de corridas viejas). Cada archivo de matches trae
  `dataplor_id` (el id Dataplor del match, esté en `.c` o en `.o`); prospectos y QA de prospección lo leen (archivos viejos:
  `id.o`). `check_sides` detiene el paso si el JSON del Front pone la base de clientes del lado contrario al modo.
  `step_columns` pasa a `match_c_id` / `match_o_id`. En `entity_resolution` el paquete gold cuenta cada cliente una
  vez aunque sea el match de varios puntos (`clientes_con_match_acumulado`), y el QA del paso cuenta esas repeticiones de `.o`
  como informativas, no como falla. El JSON del paso se sube sin `slack` (persona a cargo).
- Por qué (usuario, 2026-12-03): "Originalmente lo que se hace es poner al censo [...] a la izquierda del lado de
  clientes, es decir, .c, y a los clientes del bottler del lado de las opciones [...] preferimos sacrificar la
  calidad del match entre Dataplot y los clientes, tal que los clientes que no hicieron match con un Dataplot
  efectivamente sean nuevos puntos de venta". Al revés "es más bien un proceso de enriquecimiento". Sobre iterar:
  el Datamatch "garantiza unicidad por id_c [...] siendo laxos con el umbral [...] los .c que no matchearon con un
  .o, daría buen indicio de ser un cliente que aún no está en la base de clientes". Nombres: "mantengamos siempre
  .c y .o [...] preguntando quién es quién". Decisión: "mantengamos por defecto el mecanismo de entity resolution
  [...] permitamos el proceso 'derecho' o de data enrichment [...] el umbral alto y el mecanismo de repeticiones",
  "en el caso de enriquecimiento se entregarán los clientes y su respectivo match" y "se mantendrá la opción de
  hacer la prospección por iteración de match, con la nota diciendo que el datamatch con el censo a la izquierda
  ya resuelve el problema".
- Nombres: como el censo de este agente es Dataplor, el código y los textos dicen "dataplor", no "censo" (usuario,
  2026-12-03: "si el censo es de dataplor, se cambiará 'censo' por 'dataplor' en todas sus referencias").
- Entregas anteriores: se hicieron con el modo `iteracion` y se dan por buenas (usuario, 2026-12-03); no se revisan.

## 2026-12-03 · Datamatch: rechazar un match revisado (`rechazar_matches`)

- Qué: `DatamatchInputs.rechazar_matches` (ids `.c`) deja esas filas sin match aunque pasen el umbral; el paso se
  rehace con `redo --after fetch_datamatch --datamatch '{"rechazar_matches": [...]}'`. Un id que no es match del
  paso detiene el paso. Queda en el resumen (`matches_rechazados`), en las alertas del QA y en el linaje; solo ids.
- Por qué: Coyoacán nocturnos (`dataplor-20261202-142553-31e6`). Una segunda ejecución del Front (pesos 0.25
  fonética / 0.45 nombre / 0.3 posición, H3 9/7) no encontró match para 2 puntos que la primera emparejó solo por
  cercanía (~90–155 m, nombre ~0.2). La persona revisó los pares y decidió: "no son iguales, subimos los no match
  a 40" (~10 % de los 409 clientes). Los 22 matches que solo dio la segunda ejecución (~660 m, nombre ~0.37) se
  descartaron como falsos positivos: se queda la primera ejecución.
- Cierre del paso 1 de Coyoacán (usuario, 2026-12-03): tras revisar pares por percentil, rechazó 3 matches más y
  luego "Pizza vini": 6 rechazados, 44 puntos sin match (~10.8 % de los clientes). "Para los match quédate con el
  que tenga mejor total score entre las 3 ejecuciones": el resultado del paso se armó por punto con el mejor
  `total_score` (columna `ejecucion`; solo para puntos que la ejecución 1 emparejó) y los metadata nombran las 3
  salidas del Front en el DWH. "No subas todas las ejecuciones, solo los match y no match": se subieron los dos
  CSV con su metadata y el `_qa.html` del paso; `paso1.json` y el Excel del ciclo quedaron solo en local.
- Reemplazo del cierre anterior (usuario, 2026-12-03, después de ver el mapa de match / no match): "usa 0.6 como
  umbral, todo lo que esté abajo es nomatch, regla hard porque necesito un entregable". Se rehízo el paso 1 sobre
  el mismo archivo combinado con `umbral` 0.6 y `rechazar_matches` vacío (los 6 rechazados ya quedan abajo de 0.6):
  53 match y 110 prospectos (los 104 sin match del mapa más los 6). Se volvieron a subir, reemplazando, el match /
  no match del paso, los prospectos gold, los sidecars de la priorización y el paquete gold. El reporte ejecutivo
  de la entrega de 44 (`…_195350.*`) se borró de la carpeta gold con OK del usuario ("Sí, bórralo").

## 2026-12-03 · Prospectos y paquete gold en `prospection/`

- Qué: `datamatch.prospects_template` pasa de `{layer}/ko/{pais}/{bottler}/prospecting-data/{alcance}/{fecha}` a
  `{layer}/ko/{pais}/{bottler}/prospection/{alcance}/{fecha}` (prospectos y paquete gold). Es la misma entidad
  donde el Front deja sus salidas de Datamatch (`gold/ko/mx/femsa/prospection/...`).
- Por qué (usuario, 2026-12-03, al subir los prospectos de Coyoacán): "cambia '/prospecting-data/' por
  '/prospection/' en el primer path". Las corridas ya subidas conservan su carpeta.

## 2026-12-03 · Registro de prospección: rutas del DWH

- Qué: `Path Dataplor Clean` toma `silver_file` (el CSV de silver que leyó el Datamatch); antes tomaba la última
  salida de silver del linaje, que podía ser el Excel del ciclo de Datamatch. `fetch_datamatch` guarda las
  direcciones que dio la persona (`datamatch_origen`) y el resumen del paso las usa en vez del espejo local;
  `Path DataMatch` pone `POR COMPLETAR` si el archivo no está en un contenedor del DWH.
- Por qué: en Coyoacán los metadata del paquete gold decían `Path Dataplor Clean` = `qa_process_report_femsa.xlsx`
  (que no se subió) y `Path DataMatch` = un archivo local de `data/runs`. Esa corrida se corrigió a mano: CSV de
  silver y las 3 salidas del Front.
- Priorización: `Priorizacion_On_Premise_code` no tenía en `main` el ajuste del 2026-11-23 (lectura del JSON
  aplanado); se reaplicó en la rama `fix/leer-csv-aplanado` (`pipeline/csv_text.py`), sin commit.

## 2026-12-03 · Paquete gold igual a los entregables de Golfo (CSV y mapas)

- Qué: KO y BOTTLER llevan exactamente el encabezado de los CSV entregados de Golfo
  (`Dataplor_on_premise_priority_Golfo_mx_202610_KO.csv` / `_BOTTLER.csv`): `dataplor_id` como llave en los dos y sin
  `poi_ref`; las columnas del cliente más cercano se llaman como en Golfo (`ref_ID_cercano`,
  `ref_Descripción Estado_cercano`, `ref_NombreCliente_cercano`, `ref_Jefatura_cercano`, configurables en
  `gold_package.client_columns.reference_labels`). Los mapas son la misma página de Golfo
  (`adapters/assets/prospection_map_golfo.html`, Leaflet por unpkg, Esri Dark Gray, hexágonos amarillos por número de
  POIs, H3 res 8); `adapters/golfo_map.py` solo llena sus datos. El KO lleva solo hexágonos. Los nombres en el blob
  siguen en minúsculas y se deja una copia local con los nombres de Golfo en `data/runs/<hilo>/entrega/`.
- Por qué (usuario, 2026-12-03): "te voy a pasar los csv como se entregaron en ejecuciones pasadas y también el
  mapa anterior, quiero que pongas los entregables en ese formato/nombre/esquema y para el mapa colores, estilo, vaya
  todo déjalo igual como esas ejecuciones". Al preguntarle por los choques con decisiones anteriores eligió:
  nombres "minúsculas en el blob y guarda la copia local con el nombre con sus mayúsculas"; llave "dataplor_id
  (Golfo)" (reemplaza `poi_ref` del 2026-11-17); mapa KO "Estilo Golfo, solo hexágonos" (el KO de Golfo traía
  coordenadas de los puntos y de los clientes; aquí no).
- Reemplaza: el mapa de canvas propio con Esri Light Gray y paleta kin-hexmap (2026-11-17) en el paquete gold, y la
  regla "sin CDN" para estos dos mapas (Golfo carga Leaflet de unpkg). Los mapas de QA siguen con su estilo.
- `ref_Descripción Estado_cercano` toma `pos_gerencia`, en el mismo orden en que ya se mapeaban las cuatro columnas de
  referencia; cambiar la etiqueta en `config.yaml` si la base de otro bottler trae otra columna.

## 2026-12-04 · El formato de Golfo pasa a llamarse "formato estandarizado"

- Qué: el paquete gold de la entrada anterior es el formato estandarizado de todo bottler, no algo de Golfo.
  `adapters/golfo_map.py` → `adapters/standard_map.py` (`render_standard_map`),
  `assets/prospection_map_golfo.html` → `assets/prospection_map_estandar.html`; código, config, docs y skill dicen
  "estandarizado". Las entradas anteriores conservan "Golfo" como historia.
- Por qué (usuario, 2026-12-04): primero "vamos a dejar fuera lo del formato Golfo, no es algo que quiero
  generalizar"; luego "podemos dejar de llamarlo formato golfo y llamarlo formato estandarizado".
- Se queda con "golfo": `mexico_golfo.yaml` (archivo real del repo de priorización, donante de parámetros), el
  ejemplo de subterritorio "Golfo / Centro Pacífico" y las pruebas que verifican que "Golfo" no se filtre a una
  página o deck de otro bottler.
- Leaflet desde unpkg (usuario, 2026-12-04: "Acepta la CDN"): los mapas del formato estandarizado cargan Leaflet
  1.9.4 de unpkg en vez de incrustarlo; se aceptan la dependencia de red al abrir el mapa y que la página no lleva
  `integrity` (SRI). Los mapas de QA siguen sin librerías ni CDN.
- `.gitignore`: `data_cleaning/data/` completo (espejo del DWH, checkpoints y corridas tienen datos de cliente; la
  política pide ignorar los volúmenes de datos) y excepción para las plantillas `.html` de `adapters/assets/`, que la
  regla `*.html` de la raíz dejaba fuera. Los 17 archivos de Andina que ya estaban versionados en `data/` salen del
  repo (siguen en el historial).
