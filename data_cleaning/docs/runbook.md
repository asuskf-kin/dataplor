# Runbook — run a Dataplor prospecting cycle end to end

This is the operator guide: what to have ready, what the agent asks at each step, what to answer and
where every file lands. The functional rules are in [spec.md](spec.md); every warehouse path is in
[dwh-paths.md](dwh-paths.md).

A full cycle (raw Dataplor → bronze → Front → cleaning → silver → Datamatch loop → gold prospects →
priorización → gold delivery package) takes about half a day of wall time, most of it waiting for the
Front and for priorización.

---

## 1. Before you start (once per machine)

| Need | How to check | Notes |
|---|---|---|
| `uv` (Python package manager) | `uv --version` | Installs the Python 3.12+ environment for you. |
| This repo, dependencies installed | `uv sync` in `data_cleaning/` | Includes `h3` and `python-pptx` (gold package). |
| `Priorizacion_On_Premise` next to this repo | `ls ../../Priorizacion_On_Premise` | Path in `config.yaml` → `priorizacion.repo_dir`. Missing: `/limpiar-dataplor` clones it from `priorizacion.repo_url` (https://github.com/asuskf-kin/Priorizacion_On_Premise.git) and runs `uv sync` before the run starts. |
| Azure access for **this** repo | `AZURE_STORAGE_ACCOUNT_URL` (in `.env` or your user environment) + `az login` | Azure AD only, no secret. Template: `.env.example`. Your user needs the *Storage Blob Data Contributor* role. |
| Azure access for **priorización** | its own `.env` with `AZURE_STORAGE_ACCOUNT_URL` + the same `az login` (see its README) | Priorización reads and writes Azure itself. |
| Sales priority repo (optional, last step) | `ls ../../enterprise-ko-prospect_scoring-growth_potential_scoring/code_base` | Path in `config.yaml` → `sales_priority.repo_dir`. A git copy of the folder its author sent (`enterprise-ko-prospect_scoring-growth_potential_scoring-dev_amadeo`); its data folders are git-ignored. Runs with this repo's environment; reads no `.env`. Missing: clone it from `sales_priority.repo_url` (`git clone https://github.com/jcp-95/enterprise-ko-prospect_scoring-growth_potential_scoring.git ../../enterprise-ko-prospect_scoring-growth_potential_scoring`); without access, the sales priority step can only be skipped and `/correr-prospeccion` stops. |
| Access to the Kin Front | https://kin-analytics.web.app/home | You run two Front steps by hand: Dataplor cleaning and Datamatch. |
| Claude Code | the `/limpiar-dataplor` skill in `.claude/skills/` | Recommended way to run the agent: it asks you every question. |
| LibreOffice (optional) | `soffice --version` | Only to preview the .pptx as PDF/PNG. |

Verify the repo before a real run (definition of done, also in `CLAUDE.md`):

```bash
uv run pytest -q
uvx ruff check cleaning_agent tests
```

---

## 2. Start a run

In Claude Code: type `/limpiar-dataplor`. Claude runs the CLI, shows you each question and sends your
answer back; it never answers for you.

Without Claude Code (same questions, JSON on stdout, logs on stderr):

```bash
uv run python -m cleaning_agent start
uv run python -m cleaning_agent status  --thread <thread_id>
uv run python -m cleaning_agent resume  --thread <thread_id> --answer '<json>'
uv run python -m cleaning_agent redo    --thread <thread_id> --after <node>   # rerun from a step
uv run python -m cleaning_agent maps    --thread <thread_id> --gold-dir <gold package folder>   # rebuild only the maps
uv run python -m cleaning_agent sidecars --thread <thread_id> --gold-dir <gold package folder>  # rewrite only the gold metadata (vtm)
```

Every run is a thread saved in `data/checkpoints.sqlite`: close the terminal between questions and resume
later. `data/runs/<thread_id>/PROGRESS.md` always shows where the run stands.

---

## 3. The questions, in order

Each row is one stop of the agent (`interrupt.kind`). "You" = the operator.

| # | The agent asks | You answer | What happens next |
|---|---|---|---|
| 1 | **Intake**: country (ISO 2), bottler, tradicional/moderno, on/off premise/ambos, alcance (zone + segment, e.g. `coyoacan_nocturnos`: a folder in every DWH path), Dataplor raw path | e.g. `ar`, `andina`, `tradicional`, `on_premise`, `dataplor_raw_parquet/2026-10-15_ar.csv.parquet/part-0000…snappy.parquet` (container `dataplorraw` by default) | The raw starts downloading in the background. |
| 2 | **¿Va a limpiar el Dataplor?** | sí por distancia (GeoJSON) · sí por client bottler · no | Decides the pre-filter. |
| 3 | **Inputs**: GeoJSON of the territory or the client CSV | e.g. `prospection-datacleaning/global_geojson/Argentina_Andina.geojson` | Downloaded next to the raw (`data/raw/<pais>/<bottler>/insumos/`). |
| 4 | **Plan** (mode, paths, modules 1–7, **report formats**) | approve, or change modules; `report_formats`: `html_excel` (default), `html` (no gold copy of the report) or `todos` (+ PDF to send or print) | The 8 cleaning steps come on by default (modules 1–6, channel filter 7, Airbnb 8 = module 7). Module 7 always runs, even if left out; module 0 (nightlife only) is opt-in and skips module 5. Pre-filter runs (minutes on a full country). |
| 5 | **Bronze upload** — QA page + metadata of the pre-filtered data, and **in which format** to upload it (`formato`) | approve / keep local; `format`: `csv` (recommended) or `parquet` (recommended only for very heavy files, CSV > ~1 GB) | Only the chosen format (+ sidecars) goes to bronze + a copy beside the raw (`…/distance/<fecha>/`). CSV is the default because the Front's Dataplor step failed on a parquet. |
| 6 | **Front (Dataplor)** — the agent gives you the bronze file in the format you chose | Run the Dataplor step in the Front, then give the result CSV path and its `json_config.json` | Default container: `prospection-datacleaning`. |
| 7 | **Patterns** (only when the country file is missing or > 6 months old) | review Claude's diff of `patterns_<iso2>.py`, approve | Chain/franchise regex updated. |
| 8 | **Franchise review** — Claude lists remaining franchises (OXXO, Costco…) | confirm the list, then *remove* yes/no | Marked rows; `_sin_franquicias.csv` (and the channel CSV without them) only when removed — "solo marcar" keeps them in every deliverable. The Airbnb points (module 7) are already out of it. |
| 9 | **Silver upload** — cleaned CSV (UTF-8 without BOM: the Front's Datamatch reads it from silver and does not accept parquet), drop report, executive report (HTML/PDF/Excel) | approve | `silver/ko/<pais>/<bottler>/dataplor/<fecha>/`. The report opens with **Paso 0** (raw rows → removed before the Front → sent to the Front → removed in the Front → received) and the Excel has an **Airbnb** sheet (each rented flat removed, with the word that matched). |
| 10 | **Gold upload** — executive Excel + metadata | approve | `gold/ko/<pais>/<bottler>/dataplor/<fecha>/`. |
| 10b | **Validación de clientes bottler — obligatoria** (once, before the first Datamatch step) | the client CSV (default: the one given earlier), the channel (`todos` by default) and the **GeoJSON of the bottler's territory** (default: the run's own, or the one found in `prospection-datacleaning/global_geojson/` whose name carries the bottler; `territory_candidates` lists them). It cannot be skipped. | Validated base (+ `territorio_bottler` column: zone or "Fuera del territorio"; clients outside are marked, never removed) + metadata + QA with map in `bronze/ko/<pais>/<bottler>/clients/<fecha>/`; after you approve the upload it becomes the default client base of step 11. Only a country without configured limits skips it (warning in the log). |
| 11 | **Front (Datamatch) — step N — obligatorio** | Run Datamatch in the Front with the step JSON (`paso1.json`…). Give the result path (e.g. `silver/ko/ar/andina/<…>_data_match_process/<fecha>/final_output.csv`, container `prospecting-data`), the client base path and the JSON | The agent downloads both. |
| 12 | **Datamatch step upload** — the `.c` base left (Dataplor or clients, by mode), matches, JSON, step `_qa.html`, cycle Excel | approve | `silver/…/data_match_process/qa_process/<fecha>/pasoN/` + report in `<fecha>/`. |
| 13 | **¿Otro paso o seguimos?** | another step → back to 11 with the reduced client base as default · done → continue | Loop until you say done. |
| 13b | **QA de prospección** — Claude Code maps the categories and looks up the market; then, if it found prospects that look like clients (false negatives), you decide | remove · keep | Report in `silver/…/qa_process/<fecha>/` (goes up with the prospects); maps, Excel files and the false-negative list stay in the local mirror (`…/prospection_qa/`). |
| 14 | **Gold prospects** — cleaned Dataplor minus every matched point | approve | `gold/ko/<pais>/<bottler>/prospection/<fecha>/prospects_*.csv`. |
| 15 | **Priorización** — config, period, input (the prospects), output dir | run (it writes to Azure itself, 15–50 min) | `bronze/ko/<pais>/<bottler>/providers/dataplor_on_premise_priority_<bottler>_<pais>/<fecha>/`. |
| 16 | **Priorización metadata** — QA of both outputs | approve | Sidecars uploaded; the CSVs are verified, not re-sent. |
| 17 | **Gold delivery package** — KO/BOTTLER CSVs and maps, opportunity Excel, deck | approve | `gold/…/prospection/<fecha>/` + `results_ko/` + `results_bottler/`. Every sidecar carries the section `vtm` (the 16 fields of the team's log, spec §5.1). |
| 18 | **Sales priority** (optional, last) — the agent checks the scoring repo is there, then asks each file as a link (`<container>/<blob>` or DWH path) or a local file: sales (processed, resumed `unit_cases_month` or raw per month with `unit_cases` + `month_445`: the agent averages per month and per year = month × 12), client base + its channel column, Datamatch (Front `id.c`/`id.o`/`total_score` or final; match = score > `datamatch_threshold`, default the loop's), cleaned Dataplor (silver or `dataplor_*`), AltScore parquet (file or Spark folder; per point, or per client: each Dataplor point takes the closest client's row, `pos_id` = `dataplor_id`), priorización step 2 (default; renamed and completed by the agent) | `{"run": false}` to skip · `{"run": true, "sales_file": …, …}` | Runs 10–30 min in `data/runs/<thread>/sales_priority/`; a missing file or column is asked again. Then approve the upload to `gold/…/prospection/<fecha>/sales_priority/` (CSV with grade and monthly physical cases + model reports). |
| — | **Lineage** | — | `data/runs/<thread>/dataplor_pipeline_metadata.json`, with the `vtm` section first. |

Every upload shows the files, the destination and the QA before anything leaves the machine. Answer
`{"approved": false}` to keep a layer local. An existing blob is never overwritten unless you answer
`"replace": true`; after every upload the agent checks size and MD5.

### The Datamatch loop (step 11–13)

The agent validates the client base itself at step 10b. To do it outside a run (canal `todos` keeps every
channel: a prospect that is already a client of another channel is still a client):

```bash
uv run python -m cleaning_agent clean-clients --src "data/drop_zone/ko/ar/andina/clients_bottler/20261020/Listado clientes Andina.csv" --country ar --bottler andina --alcance gba_nocturnos --canal todos
```

Review `<name>_qa.html` in `data/bronze/ko/<pais>/<bottler>/clients/<fecha>/` and use the CSV as the client
base of step 1. The country polygon is read from `data/reference/limites/<pais>/` (IGN for AR, no network).

The Front's Datamatch keeps, for every row of `.c` (client), its best `.o` (options). The agent asks the
**mode**, that is, who is on each side:

| Mode | `.c` (client) | `.o` (options) | Result |
|---|---|---|---|
| `entity_resolution` (default) | Dataplor: the silver CSV of the run | the bottler's clients (silver) | prospects = Dataplor points with no match, at the Front's threshold; one step is enough |
| `iteracion` | the bottler's clients | Dataplor | prospects = Dataplor points no client took; clients with `total_score > 0.5` leave the base step after step |
| `enriquecimiento` | the bottler's clients | Dataplor | clients with their Dataplor match, no prospects (pending until someone needs it: the agent stops) |

1. In the Front, run Datamatch with the sides of the chosen mode and the step JSON (`pasoN.json`).
2. Give the agent the result (`final_output.csv`), the JSON and the mode. If the JSON puts the client base on
   the other side, the step stops and asks you to pick the right mode.
3. The agent removes the `.c` rows that have their match, writes the rest (`dataplor_restante_<bottler>_pasoN.csv`
   or `clients_bottler_<bottler>_pasoN.csv`) and the cycle Excel, and asks before uploading.
4. In `entity_resolution` answer "done": the Dataplor points with no match are the prospect list. An extra step (other
   parameters on the Dataplor points left) is optional. In `iteracion`, upload the reduced client base as `.c` and repeat.
5. **Datamatch is not optional.** Prospección = Dataplor minus the bottler's clients; without Datamatch the
   deliverable still contains current clients. Ask for the client master of the run's channel before
   starting.

> **Exception only (not prospección):** to go on without Datamatch, answer
> `{"skip": true, "confirm_no_prospection": true}` at step 11 (a bare `{"skip": true}` only shows the
> warning and asks again). Priorización (step 15) then reads the silver cleaned CSV, which still includes
> the bottler's current clients; steps 12–14 do not run. The gold package (17) is built only if the run
> used the 'client bottler' pre-filter; otherwise the run ends after priorización. The team sees
> "SIN DATAMATCH" in `status`, `PROGRESS.md`, every upload question, the priorización metadata and the
> lineage; the client deliverables never show it.

---

## 4. After the run

- **Presentation**: build/refresh the deck as a Slides Artifact on the "Kin Design System - Kin Official"
  (Claude does it from the gold figures); the .pptx in gold is the agent's own render.
- **Share**: Artifacts are private until shared from their Share menu.
- **CSVs**: `results_ko/…_ko.csv` (no names, coordinates or clients) and `results_bottler/…_bottler.csv`
  (everything + nearest client), with the exact header of the standardized format. Both open in Excel as is
  (UTF-8 BOM, CRLF); cross them by `dataplor_id`. The same files with the standardized names
  (`Dataplor_on_premise_priority_<Bottler>_<pais>_<AAAAMM>_KO.csv`, `prospection_map_<Bottler>_KO.html`…) are
  copied to `data/runs/<thread>/entrega/` (local only; the blob keeps the lowercase names). `region` appears only when the territory GeoJSON names its regions. No field is
  quoted (JSON columns are flattened), so the columns stay aligned in LibreOffice and Excel. With a Spanish
  locale Excel may read decimals with `.` as text: use Datos › Desde texto/CSV with decimal separator `.`.
- **Maps**: open `results_ko/prospection_map_<bottler>_ko.html` and `results_bottler/…_bottler.html` in a
  browser with internet (Leaflet from unpkg and the Esri Dark Gray tiles). The standardized map page:
  **Capas**, **Filtros** (canal, existencia, categoría, ciudad, estado, prioridad, área, movilidad, distancias),
  **Hexágonos — breaks** (sliders, more yellow = more POIs) and **Leyenda**. The **KO** map has hexagons only (no
  points, no clients, no coordinates), like the KO CSV; the **Bottler** map adds points and clients when zoomed in. A prospect without city or province
  takes the one of the nearest prospect that has it (offline, no geocoding service); only a point without
  coordinates or without a priorización score is left out (score 0 is drawn). The CSVs keep the data as delivered.
- **Metadata is portable**: every `_metadata.json`, `_qa.html` and the lineage name files by their warehouse
  address (`prospecting-data/<layer>/…`, `dataplorraw/…`, `prospection-datacleaning/…`), never a path on your
  disk, so another person can follow them from the DWH.
- **Registro de prospección**: copy the `vtm` section from the lineage (or any gold `_metadata.json`) into
  the team's log. Fields it cannot know say `POR COMPLETAR`: set `registro_prospeccion.responsable` and
  `registrado_por` in `config.yaml` before the run to fill them.
- **Rebuild the maps after a map change** (code in `cleaning_agent/adapters/prospection_map.py`), without
  rerunning the package: `uv run python -m cleaning_agent maps --thread <thread_id> --gold-dir
  data/gold/ko/<pais>/<bottler>/prospection/<fecha>`. Only the two map HTMLs change; CSV, Excel and deck keep
  their bytes. Files already in Azure are not replaced (no re-upload rule): publishing the new maps is a separate
  decision (new dated folder, with the person's OK).
- **Rewrite the gold metadata of an older package** (built before 2026-11-23: its `_metadata.json` hold lineage
  only, no QA and no `vtm`): `uv run python -m cleaning_agent sidecars --thread <thread_id> --gold-dir
  data/gold/ko/<pais>/<bottler>/prospection/<fecha>`. If the client validation ran outside the thread
  (`clean-clients`), add `--clientes-crudos <container>/<blob of the original client base>` so the `vtm` names the raw
  base and its date. Only `_metadata.json` / `_qa.html` change (data files keep their bytes); the stage lineage stays
  inside as `etapa_linaje`; running it twice gives the same files. Replacing the sidecars in Azure is a separate,
  confirmed upload (`"replace": true`).
- **Commit**: code changes only; `data/` and `.env` are git-ignored.

### Prospección de potencial de ventas sola (`main.py` del repo de scoring)

Skill `/correr-prospeccion` (user, 2026-12-03). Steps:

0. Check that the scoring repo is there (`code_base/config.py` and `main.py`). If not, clone it (row above).
   Without access, stop. `scoring-inputs` also stops with the clone command.
1. Pick the country. It is `PAIS` in `<repo>/code_base/config.py`, the lowercase name: `'argentina'`.
2. Run `uv run python <repo>/code_base/config.py`. It creates `input_data/{internal,external}/<pais>` and
   `output_data/…/<pais>`.
3. Paste the files:
   - `internal/<pais>`: sales, client base, datamatch and Dataplor.
   - `external/<pais>`: AltScore.
   - Columns as in `config.py` and the repo's README.
4. Add the client channel values to `POS_CHANNEL_MAP`. Values not in the map become `"other"`.
5. Run `uv run python -m cleaning_agent scoring-inputs --pais <pais> --ventas … --clientes … --datamatch …
   --dataplor … --altscore … --canal-col <col>`.
   - It writes `*_prepared.*` next to the pasted files and changes none of them.
   - It prints the `config.py` lines.
6. Put those lines in `config.py`.
7. Run `uv run python <repo>/code_base/main.py`. It takes several minutes.
   - Step 1 writes `GRADE_TARGET_DIST`.
   - Results go to `output_data/<pais>/{reports,predictions}`.

Everything under `input_data/` and `output_data/` is git-ignored in that repo.

---

## 5. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Map changed in code but the run's maps are old | maps are built once with the package | `maps --thread <id> --gold-dir <package folder>` (section 4). |
| Gold `_metadata.json` without `vtm` or QA (only `run_id`, `stage`, …) | package built before 2026-11-23: the lineage writer replaced the sidecars | `sidecars --thread <id> --gold-dir <package folder>` (section 4). |
| A step failed after a code fix | the thread keeps the old result | `redo --after <previous node>`; a failed status is reset automatically. |
| Client validation asks again with "territorio_geojson" | no territory GeoJSON given or found | give `<container>/<blob>` of the bottler's territory (e.g. `prospection-datacleaning/global_geojson/Argentina_Andina.geojson`) or a local file. |
| `paso 0` missing in the report | run without a bronze prefilter (mode "no") | expected: only "received from the Front" is known. |
| "ya existe con otro contenido" at an upload | the blob exists with other bytes | answer `"replace": true` only if you mean to replace it. |
| Sales priority asks again with "faltan columnas" | the file lacks a column the repo reads, or it is a `;` CSV | give a comma CSV with those columns (the repo's pandas reads comma only). |
| Priorización CSVs "exist with other content" | priorización uploads without Content-MD5 | handled: only sidecars are uploaded, CSVs are verified by the download. |
| Very few Datamatch matches, `distance_score` always 0 | client base with latitude/longitude swapped | the gold package detects and flags it; fix the column mapping in the Front JSON (latitude = the column that really holds latitudes) and rerun Datamatch. |
| Map shows data on a plain gray background, note "Sin conexión" | no internet: the basemap tiles (Esri World Light Gray) did not load | open it with internet; hexagons, points and filters work offline. |
| Map shows nothing at country zoom | (old maps) H3 cells under one pixel | regenerate: maps now draw a density layer at low zoom. |
| Province appears twice in the map selector | Dataplor spellings ("Provincia de Córdoba", "Cordoba") | regenerate: the map groups spellings into one canonical name. |
| PDF/Excel without the Kin logo | `cairosvg` not installed | optional; the brand rule leaves the slot empty rather than redraw the logo. |
| A map (6–9 MB) does not open from the file explorer preview | large local file | open it in a browser, or serve `data/` locally: `python -m http.server 8765 --bind 127.0.0.1 --directory data` (also `.claude/launch.json` → `preview-data`) and browse to `http://127.0.0.1:8765/gold/…/results_ko/prospection_map_<bottler>_ko.html`. Nothing leaves the machine. |
