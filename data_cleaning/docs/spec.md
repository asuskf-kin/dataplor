# Spec — Dataplor prospecting agent

Functional specification of the cycle: what each step does, its inputs, outputs, rules and checks.
How to run it: [runbook.md](runbook.md). Paths: [dwh-paths.md](dwh-paths.md). Code layout:
[architecture.md](architecture.md). Why each rule exists: `../DECISIONS.md`.

## 1. Purpose

Turn a raw Dataplor export of one country into a prioritised list of **on-premise prospects** for one
bottler — points of sale that exist, are not already clients, ranked by how likely they exist and how
close they are to current routes — and deliver it to the warehouse and to the client (KO / bottler).

## 2. Principles

- **Human in the loop**: every decision and every upload is a question (`interrupt`); the agent never
  answers for the person, and Claude Code never answers an interrupt on the user's behalf.
- **Warehouse discipline**: mirror under `data/` first, QA gate, `_metadata.json` + `_qa.html` per file,
  ask before upload, no re-upload, size + MD5 verified (see dwh-paths.md).
- **Traceable**: the thread id is the Correlation ID on every log line; every step writes a lineage record
  (inputs, outputs, sha256, rows, code version). The final lineage also carries `decisiones`: what the
  person decided at each point and why, from `data/runs/<thread>/decisiones.json` (a JSON list of
  `{fecha, etapa, decision, por_que}` kept by Claude Code during the run).
- **Private data**: client bases are personal/commercial data. Only the columns a step needs are read; rows
  never reach a log, the KO files or a report. The BOTTLER version carries the nearest client's id, name,
  region and jefatura (explicit exception).
- **Brand**: every HTML/PDF/Excel/deck follows the Kin brand (fonts, tokens, logo files, never the
  "Let knowledge in" tagline). **Maps never call an API**.

## 3. Flow (59 steps)

`*` = waits for the person. Status of every step: `data/runs/<thread>/PROGRESS.md`.

| Phase | Steps |
|---|---|
| Intake | `intake*` → `choose_cleaning*` → `fetch_raw` → `collect_inputs*` → `fetch_inputs` → `confirm_plan*` |
| Bronze | `prefilter` → `stage_bronze` → `confirm_bronze*` → `upload_bronze` (skipped when "no cleaning") |
| Front (Dataplor) | `front_dataplor*` → `fetch_front` |
| Patterns | `check_patterns` → `update_patterns*` (only when missing or > 6 months) |
| Cleaning | `load_input` → `run_module` × modules 1–7 (7 = Airbnb, always) → `finalize` |
| Franchises | `prepare_franchise_review` → `franchise_review*` → `confirm_franchises*` |
| Silver | `stage_silver` → `publish` → `executive_report` → `confirm_silver*` → `upload_silver` |
| Gold (report) | `stage_gold` → `confirm_gold*` → `upload_gold` |
| Client base (step 1 bottler) | `ask_validate_clients*` → `validate_clients` → `confirm_clients*` → `upload_clients` (once, mandatory; skipped only when the country has no boundary configured) |
| Datamatch loop | `front_datamatch*` → `fetch_datamatch` → `stage_datamatch_step` → `confirm_datamatch_step*` → `upload_datamatch_step` → `next_datamatch_step*` (→ `front_datamatch` again, or on) |
| Prospection QA | `prepare_prospection_qa` → `prospection_qa_review*` (Claude Code) → `build_prospection_qa` → `confirm_false_negatives*` (only when there are false negatives) |
| Gold prospects | `stage_prospects` → `confirm_prospects*` → `upload_prospects` |
| Priorización | `ask_priorizacion*` → `run_priorizacion` → `stage_priorizacion` → `confirm_priorizacion*` → `upload_priorizacion` |
| Gold package | `stage_gold_package` → `confirm_gold_package*` → `upload_gold_package` |
| Sales priority (optional) | `ask_sales_priority*` → `run_sales_priority` → `stage_sales_priority` → `confirm_sales_priority*` → `upload_sales_priority` (asked once the rest is done; `{"run": false}` skips it) |
| Close | `build_lineage` |

## 4. Steps and rules

### 4.1 Intake and pre-filter
- Intake order is fixed: country ISO 2 → bottler → tradicional/moderno → on/off premise/ambos → raw path.
- Pre-filter modes: **distancia** (points inside the territory GeoJSON) or **client bottler** (points within
  `radius_m` of a client). Both keep only active + open points and stream the parquet in batches.
- Both also drop the points whose category cannot sell beverages (`exclude_non_beverage`, on by default;
  `domain/beverage_categories.py`): every `business_category` of the groups `civil_society`, `healthcare`,
  `professional_services`, `automotive_services`, `home_services`, `beauty` and `transportation_services`
  except `KEEP_CATEGORIES` (pharmacy, rest/truck stops, social clubs, confectionery…), plus the listed
  categories of mixed groups (clothing or hardware stores, playgrounds, tour agencies, `vacation_rental`…).
  A category not listed in a mixed group stays; a point without `business_category` stays.
- Both also drop the categories left out of the prospection (`excluded_categories`, proposed from
  `config.yaml` `category_exclusions`: `general` for every country and bottler, plus
  `por_bottler.<pais>.<bottler>` only when a person explicitly asks for one bottler (user, 2026-12-11);
  `domain/category_exclusions.py`). These do sell beverages, so they are not in the non-beverage rule. Names are Dataplor's `business_category`
  (spaces become `_`); counted under `excluded_category`, after the non-beverage step. General list: 525
  categories: 40 from the Andina AR feedback (bars, nightlife, lodging, gyms, schools, universities…;
  2026-12-09), 451 from the review of every category in the cl/embonor gold (producers, wineries,
  bottled water and drink wholesalers, food suppliers, farms, attractions and museums, zoos, gyms, spas,
  fields and pools, remaining lodging, nightlife and gambling, wholesale stores, non-food shops and
  services; 2026-12-11; pharmacy, cake_shop, liquor stores, clubs, catering and delivery stay) and 34 venues that do not buy on their own (airports, cinemas, big theatres and concert halls,
  theatre companies, stadiums, arenas, race tracks, theme and water parks; 2026-12-11). Shops inside an
  airport keep their own category and stay; `dinner_theater` and small venues that sell (children's
  amusement centres, indoor playgrounds, arcades, circus, fairground, small theatres) stay. The `ninguno` mode
  has no pre-filter, so it does not apply there.
- A **tradicional** run also drops modern trade (`exclude_modern_trade`, proposed on when the intake says
  tradicional; `domain/modern_trade.py`): every point with `chain_name` or `chain_id`, and the modern
  formats (supermarket, hypermarket, shopping_center, department_store, outlet, warehouse/wholesale club,
  discount_store, wholesaler) even without a chain. An independent pharmacy, gas station or convenience
  store stays. Order per point: coordinates → status → category → bottler's excluded categories → modern
  trade → territory/radius, each
  removed point counted once.
- Bronze QA: rows read = removed (by reason) + kept; the file has the kept rows. The QA page lists the
  removed categories (non-beverage plus the bottler's exclusions) and the modern-trade points per
  `business_category`, and a check makes each list add up to its reasons.
- Bronze also ships `<name>_custom_bcat.xlsx` (`adapters/category_report.py`), the team's custom_bcat layout:
  KEEP (categories in the bronze file, count, `Included`) beside DISCARD (non-beverage categories removed,
  count, `Excluded`), plus a sheet "Canal moderno". Category names and counts only; it is the starting point
  of the Front's custom business category file (guide, "BCAT Tagging").
- Bronze format (2026-12-03): one format is uploaded, the one the person picks at `confirm_bronze`
  (`format`: `csv` | `parquet`). CSV (UTF-8 without BOM, comma) is recommended because the Front's Dataplor
  step failed on a bronze parquet; parquet is recommended when the estimated CSV (~5 × the parquet) is above
  `dataplor_raw.bronze_parquet_above_csv_mb` (1024). The CSV is written only if chosen (same rows checked) and
  `front_dataplor` hands over the uploaded file (`bronze_format`).

### 4.2 Cleaning (modules 1–7) and franchises
| # | Module | Removes |
|---|---|---|
| 1 | Normalization | exact duplicates by name + coordinates |
| 2 | Chain filter | country chain regex (`patterns_<iso2>.py`) + names over `max_appearances` |
| 3 | BallTree dedup | same name within 50 m |
| 4 | Hours & fuzzy | mislabeled names, too few or night-only hours, fuzzy duplicates within 100 m |
| 5 | Final regex | keyword blacklist (with keep-words) |
| 6 | Crowded property | 4+ points piled in the same parent location within 100 m |
| 7 | Airbnb / departamento | rented flats inside `sub_category = lodging` (always runs; §7) |
- Patterns older than 6 months (or missing) are recreated by Claude Code; the person approves the diff.
- Franchise review: Claude marks remaining franchises (OXXO, Costco, best-known brands of the country);
  the person decides whether to remove them.
- Silver QA: input = Σ removed per module + franchises + kept; the silver CSV has the kept rows.
- Silver ships one CSV, UTF-8 without BOM (2026-12-03): the Front's Datamatch reads silver and does not accept
  parquet. The ready-to-use client base (step 1 bottler) also ends in silver: everything that writes gold reads silver only.

### 4.3 Datamatch loop
- Before step 1, the flow validates the client base — mandatory since 2026-11-23, with the bottler's
  territory GeoJSON (§7) — (`ask_validate_clients`; also
  available outside the graph as `clean-clients`), with the same rules as the Customer Potential
  `dw_validar`, so "valid client" means the same in both workflows), in this order, each dropped row
  counted once in the first rule it fails: channel (optional, `todos` = no filter) · valid coordinate
  (numeric, ≠ 0, lat ±90 / lon ±180) · inside the country (official IGN polygon, no tolerance; the whole
  base is swapped when more points fall inside with lat/lon exchanged, and one row outside is fixed when
  swapping or flipping a sign puts it inside) · unique coordinate (6 decimals, the first row stays) · not
  isolated (another client of any channel within 20 km). Province and municipality by coordinate are
  added. Alerts (low precision, coordinate shared by ≥ 5, duplicated `pos_id`) inform and never drop.
  QA re-reads the written CSV: rows = valid, valid + dropped = read, same values except lat/lon, all
  inside the polygon, unique coordinates; any failure stops and leaves no metadata.
  The `_qa.html` carries a static map (matplotlib PNG embedded, no API, tiles, CDN or JS): country and
  province outlines from the same local IGN files, valid clients, and the dropped ones that have a location
  (outside, isolated, other channel) plus the corrected rows, in the `MAP_PALETTE` colours.
- Each step: the Front matches the cleaned Dataplor (`.c` columns, possible prospects; JSON block `client`)
  against the client base (`.o` columns; JSON block `options`) with the step JSON (user, 2026-12-04;
  `domain/front_datamatch.py`). Numeric ids the Front writes as `1234567.0` are compared without the `.0`.
  The prospects are the silver Dataplor minus the points matched in any step, so the Front's Datamatch runs
  on silver. With weights position 0.6 / name 0.4 the step is answered with `umbral: 0.7` (runbook,
  "Datamatch in the Front").
  A client with `total_score > 0.5` (`datamatch.step_cleanup_threshold`) already has
  its Dataplor point and leaves the base.
- Step outputs: reduced base (`clients_bottler_<bottler>_pasoN.csv`), matches, the JSON, the step QA
  page `datamatch_<bottler>_pasoN_qa.html`, and one cycle Excel for all steps (history, score bands, Front
  parameters, matches with identifiers only).
- Step QA page (counts only, offline, Kin brand): real client→Dataplor distance (haversine, bands
  ≤25/50/100/250 m and median; the Front's `distance` unit changed between versions), text evidence
  (name or address ≥ 0.8, proximity only = both < 0.5), score bands, cycle history and Front parameters
  without `slack`. Checks: counts add up, no client twice, no Dataplor point given to two clients, scores in
  (threshold, 1]. Alerts: matches beyond 250 m, more than 25% proximity-only.
- Step CSVs and the validated client base are written Excel-safe like gold (`adapters/excel_csv.py`:
  UTF-8 BOM, CRLF, no field that needs quotes): the Front's list columns (`res_10_neighbors`) carry line
  breaks that split the row in Excel.
- Threshold page `datamatch_<bottler>_pasoN_umbral.html` (Kin port of QA_datamatch's threshold report,
  `domain/datamatch_thresholds.py`): scenarios (current cleanup threshold, Front threshold, elbow of the
  sensitivity curve, KDE valleys) with matches, Δ vs current, median distance and proximity-only share;
  distribution, sensitivity and component charts (embedded PNG); the 10 most marginal pairs above each
  threshold from 0.95 down to the Front threshold. It shows Dataplor and client names side by side, so it
  stays in the local mirror and is never in the upload list. Another threshold for a step:
  `redo --after fetch_datamatch --umbral <0-1>` (or `umbral` in the `front_datamatch` answer); it stays
  for later steps until changed.
- Check: base at start = matched + remaining. The loop ends only when the person says so.
- Front run with an older base (e.g. step 4 run with the step 2 base): the counts do not add up and the
  step fails. With `filtrar_a_base: true` (answer field, or `redo --after fetch_datamatch --datamatch
  '{"filtrar_a_base": true}'`) the result rows whose client is not in `clients_file` are dropped before
  matching; the count is kept as `clientes_fuera_de_base` and shown as an alert on the step QA page.
- **Datamatch is mandatory.** Prospección delivers the points the bottler does not serve yet: the
  Dataplor census minus its client master (only the no-match rows are prospects). A run without
  Datamatch is not prospección.
- Exception, kept so existing flows do not break (Bolivia/Embol, 2026-11-11): before any step,
  `{"skip": true, "confirm_no_prospection": true}` at `front_datamatch` goes straight to priorización
  on the silver cleaned CSV (it still holds the bottler's known clients); no gold prospects. A bare
  `{"skip": true}` only returns the warning and asks again (not counted as a failed attempt). The gold
  package is built only in 'client bottler' mode, with the pre-filter's client base for the nearest
  client (matched = 0); in the other modes the run ends with the lineage. After one or more steps,
  `{"skip": true}` just means "done" (no confirmation, no alert).
- Developer alert of that exception (`domain/datamatch_policy.py::NO_DATAMATCH_ALERT`): in the
  `front_datamatch` question, the log, `status` (`alertas_desarrollador`), the top of `PROGRESS.md`, every
  later upload question, the priorización sidecars (`alertas`, `POR VERIFICAR`) and the run lineage.
  **Never** in a client deliverable: the gold package files and their sidecars (incl. `vtm`) carry no
  such alert.
- Client columns of the gold package are matched case-insensitively (Embol `POS_ID` = `pos_id`).

### 4.3b Prospection QA (after the last Datamatch step)
User, 2026-11-23 ("agrega este qa después de pasar los pasos"), adapted from the `prospection-qa` skill.
- **Populations.** `match` = Dataplor points matched in any step; `no_match` = the would-be prospects
  (cleaned Dataplor − matched − out of territory − rented flats); client base = the one given to the
  **first** step (full base). Columns come from the first step's Front JSON (`client.columns`,
  `options.columns`); category columns are picked from `DATAPLOR_CATEGORY_COLUMNS` /
  `CLIENT_CATEGORY_COLUMNS` (`domain/prospection_qa.py`).
- **False negative** = a `no_match` whose best client has `combined = 0.4·geo + 0.6·name ≥ 0.65`, with
  `geo = max(0, 1 − d/300 m)` (haversine) and `name = 0.5·token_sort_ratio + 0.5·TF-IDF cosine` (IDF over
  every name of both bases; accents dropped). Only clients within 300 m are compared (exact: beyond it
  `combined ≤ 0.6`). Reason: `both_strong` (both ≥ 0.6), else `proximity_dominant` / `name_dominant`.
- **`prospection_qa_review*` is Claude Code's**: reads `categories_for_review.json` (category names and
  counts only) and answers `category_mapping` (High/Medium/Low), `non_beverage` and `benchmark`
  (Coca-Cola penetration found on the web, searching with the country name only; `penetration_pct` null
  when there is no reliable figure). Verdict: `under_matched` if penetration > 60 % and match rate
  < 20 %, `insufficient` without a figure, else `consistent`.
- **Outputs** in `silver/…/qa_process/<fecha>/prospection_qa/` of the mirror. **Local only** (client
  names / coordinates): `mistakes_report.csv`, `category_mapping.xlsx`, `category_issues.xlsx`,
  `no_match_enriched.xlsx` (no_match with `excluding_suggestion`, `mapped_category`,
  `mapped_category_confidence`; priority both_strong > proximity > name > category > no_beverage),
  `prospection_qa_map_overview_<cliente>.html` and `prospection_qa_map_mistakes_<cliente>.html` (Esri
  tiles, no library or CDN). **Uploaded** with the prospects, to `qa_process/<fecha>/`:
  `prospection_qa_report_<cliente>.html` + sidecars (counts, rates, categories, ids; no names or coordinates).
- **`confirm_false_negatives*` is the person's**: `{"remove": true}` drops those Dataplor ids from the
  prospects (counted with the Datamatch clients in the executive report's step 10, and in the prospects QA
  as "falsos negativos"); `{"remove": false}` keeps them. No false negatives → no question.
- The QA never blocks the prospects: an error is a warning and the flow goes on to `stage_prospects`.

### 4.4 Gold prospects
- Datamatch mode (asked in `front_datamatch`, 2026-12-03): `entity_resolution` (default; Dataplor in `.c`, clients
  in `.o`, the Front's threshold), `iteracion` (clients in `.c`, Dataplor in `.o`, `total_score > 0.5`, the client
  base shrinks step by step) or `enriquecimiento` (same sides as `iteracion`; deliverable = clients with their
  match; pending until someone needs it, the agent stops). Every matches file carries `dataplor_id`, the
  Dataplor id of the match.
- Prospects = cleaned Dataplor without franchises − every `dataplor_id` matched in any step (`id.o` in older
  files) − provinces out of
  territory (if any) − rented flats − the prospection-QA false negatives the person chose to remove.
- Rented flats (extra step after the Datamatch, `LODGING_RENTAL_REGEX` in `domain/datamatch_steps.py`):
  name matches, case-insensitive,
  `\b(?:air\s*-?\s*b\s*-?\s*n\s*-?\s*b|apart(?:a?ments?|amentos?|s)?|apart\s*-?\s*hotel(?:es|s)?|departamentos?|deptos?|dptos?|depas?|dtos?|monoambientes?)\b`
  and only inside `sub_category = lodging` when the file has it (so universities' "Departamento de …" and
  bars named "Departamento" stay). `apto` is left out ("apto celíacos"); hotels, cabañas and suites stay.
  A point is counted once, by its first reason (client, then territory, then rental). The regex travels in
  the prospects metadata (`regex_alojamiento`).
- The removed rentals are written next to the prospects as `<prospects>_eliminados_alojamiento_airbnb.csv`
  (Dataplor id, name, address, categories, city, state, coordinates, `termino_regex`) and uploaded with them.
- The prospects CSV is written like every CSV (BOM, comma, CRLF, Dataplor JSON flattened); priorización
  parses `historical_popularity_scores` in JSON or flattened form (`pipeline/csv_text.py` in its repo).
- QA: input = known clients + out of territory + rented flats + prospects; every matched id is present in
  the cleaned file; ≥ 1 prospect.
- Executive report formats (2026-12-03), chosen in the plan for the whole run (`report_formats`): `html_excel`
  (default), `html` or `todos` (+ PDF). HTML is always written; the Excel feeds the gold copy of the report
  (without it `stage_gold` is skipped). There is no "no report" option: it would lose the funnel.
- The executive report is regenerated next to the prospects (gold) with a closing funnel step
  `10 · Ya son clientes del bottler (Datamatch)`: each matched Dataplor point counted once, with the first
  step that found it, then `11 · Alojamiento tipo Airbnb (red de seguridad tras el Datamatch)` (card, funnel row, Excel
  summary). No channel CSV is written there: the prospects file is the deliverable. The silver CSV
  is never rewritten (it is the Front's input for every step, and published files are not re-uploaded).

### 4.5 Priorización (external repo)
- Single source: the gold prospects (the silver cleaned CSV when Datamatch was skipped). Parameters from `priorizacion.base_config` (`mexico_golfo.yaml`) when
  the country has no YAML; geo layers switched to the country's (`bronze/providers/dataplor/<region>/<pais>/WorldPop_Overpass/`).
- Step 1 = score (popularity, reviews, open confidence → `weighted_combined_score`,
  `probability_existence_cat` low < 0.40 ≤ moderate < 0.80 ≤ high). Step 2 = H3 hexagon, population,
  distances, mobility terciles (36 columns).
- QA: step 1 rows ≤ prospects; step 2 rows = step 1; the 7 geo columns present.

### 4.5b Sales priority (external repo, optional, last; user 2026-12-03)
- Asked after everything else (gold package uploaded, or the run ended after priorización). The person chooses
  whether to run it. First the agent checks that the repo is there (`sales_priority.repo_dir`, today the folder
  `enterprise-ko-prospect_scoring-growth_potential_scoring`, a git copy of `enterprise-ko-prospect_scoring-growth_potential_scoring-dev_amadeo` sent by its author):
  `code_base/config.py`, scripts 1–6 and `8_merge_priority.py`. Missing repo → it cannot run.
- Then it asks the path of **every** file (local or `<container>/<blob>`); any missing file, or a file without a
  column the repo reads, is asked again — it never runs with a file missing:

  | Input | Format | Columns the repo reads |
  |---|---|---|
  | `sales_file` | CSV or Parquet | any of 3 formats (below); the repo gets `pos_id`, `avg_per_year`, `avg_per_month` |
  | `clients_file` | CSV | `pos_id` + the channel column (`client_channel_column`; `sales_priority.channels.<bottler>.column`) |
  | `datamatch_file` | CSV | Front (`id.c`, `id.o`, `total_score`) or final (`dataplor_id`, `pos_id`, `match_no_match`); prepared (below) |
  | `dataplor_file` | CSV | silver cleaned Dataplor (`dataplor_id`, `name`, `address`, `latitude`, `longitude`, `business_category`, `historical_popularity_scores`, `historical_sentiment_scores`, `number_of_reviews`, the 7 `*_hours`) or the same with `dataplor_*` names; prepared (below) |
  | `altscore_file` | Parquet file or Spark folder | per point (`pos_id` = `dataplor_id` + `lat`/`latitude`, `lng`/`longitude`) or per client (`pos_id` of the client base, no coordinates); prepared (below) |
  | `priority_file` | CSV | priorización step 2 (default): `dataplor_id`, name, address, lat/long, category, hours, `match_no_match`, `city`, `number_of_reviews`, `validity_score`, `channel_cat`, `historical_popularity_scores_in_last_6_months`, `weighted_combined_score`, `probability_existence_cat` |
- Sales (user, 2026-12-03: "if the sales are processed good, otherwise ... the average of unit cases per month
  and per year and rename everything properly"), prepared before the run into
  `data/runs/<thread>/sales_priority/inputs/sales_prepared.csv` (local only, no BOM: the repo reads latin-1):
  - **procesado** (`pos_id`, `avg_per_year`, `avg_per_month`): kept.
  - **resumido** (`pos_id`, `unit_cases_month`[, `unit_cases_year`]): `avg_per_month` = `unit_cases_month`.
  - **crudo** (`pos_id`, `unit_cases`, month `month_445|month|period|yyyymm` in yyyymm, e.g. product × month): unit
    cases summed per client and month, then averaged over the months the client bought.
  - `avg_per_year` = `avg_per_month` × 12 for resumido and crudo. Not total / calendar years: 24 months from
    202410 to 202609 touch 3 years, so that gives 8 months' worth (Andina's resumed file has that ratio).
  - `pos_id` loses leading zeros (sales send 10 digits, the client base 9). Another layout is asked again.
  - At the end, clients with a negative average (returns above purchases) are left out; zero stays. The repo
    models `log1p(sales)`, NaN below -1. Their count goes to the lineage and metadata (`clientes_con_ventas_negativas`).
- Datamatch, Dataplor and priorización (user, 2026-12-03: "make that step to prepare the other inputs as well"),
  prepared into `data/runs/<thread>/sales_priority/inputs/` (local only, no BOM):
  - **Datamatch Front** (Dataplor side `.c`, client side `.o`): match = `total_score >`
    threshold (answer `datamatch_threshold`, default `datamatch.step_cleanup_threshold`, the loop's rule); a point
    two clients matched keeps the best scored. Every other Dataplor point is `no_match` with an empty `pos_id`
    (the repo asserts it). A **final** datamatch gives only its `match` rows (it may list each client, so a point
    twice and only matched points); the universe and the `no_match` come from the Dataplor file, as with Front.
  - **Dataplor**: silver names → `dataplor_name`, `dataplor_address`, `dataplor_latitude`, `dataplor_longitude`;
    only the columns the repo reads, one row per `dataplor_id`, plus `pos_id` / `match_no_match` of the datamatch.
  - **Priorización**: `name`/`latitude`/`longitude` → `dataplor_*` when missing; `dataplor_address` from the
    Dataplor and `match_no_match` from the datamatch when missing (an id not there is `no_match`). Rows and order
    stay. Still missing a column → asked again. Prospects the datamatch calls `match` leave the deliverable in
    step 8: their count is a POR VERIFICAR alert (`insumos_preparados.priorizacion_con_match`).
  - **AltScore**: the repo reads it with `pos_id` = `dataplor_id` (its rows are the stores it scores; user,
    2026-12-03). Its kind is told by its ids: most `pos_id` in Dataplor = per point, kept; otherwise per client
    (Andina AR), placed with the client base coordinates (only id and coordinates are read), and every Dataplor
    point takes the row of the **closest** client (user, 2026-12-03: "it should look to the closest point and
    use that data"), written with its `dataplor_id` and `altscore_distance_m`. Never with `lat`/`lng`: with them
    the repo's step 2 builds neighbourhood stats on columns it does not have yet (`LocationID`, `channel_type`,
    `rating`) and stops; it takes the coordinates from the Dataplor file. Distance p50/p90/p99/max goes to the metadata (`altscore_distancia_m`). Only points
    without coordinates are left out.
- Run: the repo runs as it is, in a child process with this project's environment
  (`adapters/sales_priority_runner.py`): its `config.py` is loaded, every path is moved to
  `data/runs/<thread>/sales_priority/` and the inputs, `USE_ALTSCORE_DATAPLOR = True`, `CLIENT_CHANNEL_COL` and the
  bottler's `POS_CHANNEL_MAP` (when configured) set. Script 1 runs first on its own: it rewrites the
  `GRADE_TARGET_DIST` line of the repo's `config.py` with the grade distribution of the training set (0 to 1;
  user, 2026-12-03). `config.py` is then read again, and scripts 1–6 and 8 run with it (paths of 8 set on the
  script), so 4 and 5 calibrate the grades to this country. The distribution goes to the metadata
  (`grade_target_dist`). `7_build_map.py` is not run: its map loads CARTO tiles from a CDN (maps never call an
  API). The agent never edits the repo's files; only that line of `config.py` is changed, by the repo's own
  script 1.
- Model (repo): grade classifier (RandomForest) + sales regressor (GBR) trained on the matched clients' sales,
  blended 50/50 with the channel × grade median. Step 8 keeps `no_match` prospects with existence high/moderate.
- Deliverable: `sales_priority_<bottler>_<pais>_<fecha>.csv` (priority columns + `predicted_grade`,
  `grade_confidence_pct`, `predicted_monthly_physical_case`, agent CSV rules) + the model reports
  (`validation_report.png`, `feature_importance.png`, `01_grade_histogram.png`, `model_summary.txt`) in
  `gold/ko/<pais>/<bottler>/prospection/<fecha>/sales_priority/`. The intermediate files (they carry the
  clients' sales) stay in the run folder and are never uploaded.
- QA: rows > 0 and ≤ priority rows; `dataplor_id` + the 3 prediction columns present; one row per
  `dataplor_id`; at least one prediction (share without prediction goes to `POR VERIFICAR`); grades only
  Iron/Bronze/Silver/Gold; no client column (`pos_id`, sales).

### 4.6 Gold delivery package (standardized format)
- **Excluded categories** (`category_exclusions`, general + per bottler, §pre-filter) leave the priorización
  first, so no file of the package carries them, even when the bronze predates the rule. The package QA counts
  them as removed ("Categoría excluida de la prospección") and the deck's Dataplor total drops them.
- **Nearest client** (haversine BallTree) for every prospect → `ref_<column>_cercano`, `dist_ref_m`.
- **Area**: `dentro` when `dist_ref_m ≤ 300`, else `fuera`.
- **Priority**: 1 Dentro·High, 2 Dentro·Moderate, 3 Dentro·Low, 4 Fuera·High, 5 Fuera·Moderate, 6 Fuera·Low.
- **Hexagons**: `hex_7`, `hex_8`, `hex_9` (H3).
- **Order and key**: rows sorted by `prioridad_orden`, then score (desc), then `dataplor_id`; `dataplor_id` is
  the shared key of the KO and BOTTLER files, as in the standardized format (user, 2026-12-03; `poi_ref` of
  2026-11-17 is gone).
- **region**: the bottler's sub-territory, only when the territory GeoJSON features carry a region name
  (`region`, `Region`, `REGION`, `region_name`, `nombre_region`); otherwise the column is not written (Andina AR:
  one unnamed polygon, no `region`).
- **KO CSV** (19 columns, +`region` when known; standard header): `dataplor_id, prioridad, prioridad_orden, area, [region],
  probability_existence_cat, business_category, channel_cat, city, state, country, pop_density, car_mobility,
  walk_mobility, dist_to_main_road, dist_to_bus_stop, weighted_combined_score, hex_7, hex_8, hex_9`. Never
  name, address, coordinates or client columns.
- **Full priorización CSV** (package root, `..._completa.csv`): every priorización column, 40k rows with
  names and coordinates; never in `results_ko`.
- **Cycle Excel closing row**: when the prospects are built, the Datamatch cycle Excel gets an "airbnb" row
  (rented flats removed from the prospects; "Quedan" = prospects) and goes back to its silver folder.
- **BOTTLER CSV** (standard header): `dataplor_id, prioridad, prioridad_orden`, every priorización column,
  `ref_ID_cercano, ref_Descripción Estado_cercano, ref_NombreCliente_cercano, ref_Jefatura_cercano, dist_ref_m,
  area, [region], hex_7, hex_8, hex_9` (labels from `gold_package.client_columns.reference_labels`, one per
  `reference` column: pos_id, pos_gerencia, pos_name, pos_jefatura).
- **Names**: blob in lowercase (`dataplor_on_premise_priority_<bottler>_<pais>_<AAAAMM>_ko.csv`,
  `prospection_map_<bottler>_ko.html`); local copy with the standardized names
  (`Dataplor_on_premise_priority_<Bottler>_<pais>_<AAAAMM>_KO.csv`, `prospection_map_<Bottler>_KO.html`, same for
  BOTTLER) in `data/runs/<thread>/entrega/`, never uploaded.
- **CSV format** (both): UTF-8 with BOM, comma, decimal point (values as received), CRLF, and **no field
  ever needs quotes** (`excel_csv.write_csv`). Same for the Datamatch match CSVs, the Front client bases and
  the prospects. User 2026-11-23: the `;` + decimal comma version opened in one column in Google Sheets and
  LibreOffice and changed lat/long; the readers still detect `;` in files written meanwhile.
  Quoting rule
  (`adapters/gold_package.py::flat_text` / `write_csv`): Dataplor's JSON columns (`historical_*_scores`,
  `place_attributes`) become flat text (`2024-11: 0.9942 | 2024-12: 0.5`; attribute flags `environment_cozy |
  service_takeout`; `{}` empty), commas inside free text become ` - `, double quotes `'`, line breaks a space.
  Quoted JSON is valid CSV but LibreOffice/Excel (Spanish locale) split it at every comma and shifted the row
  (the hours landed under other headers); now even a naive comma split gives the same width on every line.
- **Opportunity Excel**: Resumen_Ejecutivo (universe = prospects + current clients), Por_Ciudad,
  Por_Provincia.
- **Maps** (KO and BOTTLER): the standardized map page (`adapters/assets/prospection_map_estandar.html`, user
  2026-12-03: "colores, estilo, vaya todo déjalo igual"): Leaflet 1.9.4 from unpkg, Esri World Dark Gray base +
  reference tiles, Kin dark sidebar (Capas, Filtros, Hexágonos — breaks, Leyenda). `adapters/standard_map.py` fills
  only the data block with the standard schema: H3 res 8 hexagons, yellow with opacity by number of POIs (default
  breaks = the approved map's 10/20/22/30/40 of 67 as shares of the run's maximum), points coloured by existence, extra
  filters prioridad, área, densidad, movilidad and distances (a filter with a single value, such as one city,
  one state, one channel or every point "dentro", is not shown; 2026-12-04), view centred on the points' mean at the zoom that
  shows every hexagon. KO: hexagons only (no prospect or client coordinates; names "POI n"); BOTTLER: points with
  names and the bottler's clients, drawn when zoomed in. A prospect without coordinates is left out of the map
  only; one without city takes its nearest neighbour's. `maps` CLI rebuilds only the maps of a finished run
  (`GoldPackagePort.build_maps`), never the uploaded CSV/Excel/deck.
- **Deck** (.pptx): `cleaning_agent/adapters/assets/prospecting_deck_template.pptx` filled by shape id.
- **Client coordinates swapped** (latitude in the longitude column): detected against the prospects'
  extent, fixed for distances, flagged in every file's metadata (`alertas`, `POR VERIFICAR`).
- QA: KO rows = BOTTLER rows = priorización rows; KO has no name/coordinates/`dataplor_id`/client columns; every row has
  a priority.

## 5. Metadata of every layer file (`<archivo>_metadata.json`)

Keys in this order (Lineamientos): `origen, archivo, fecha, canal, analisis, #, % datos utiles,
por que se limpiaron, alertas, POR VERIFICAR`, then `insumos, capa, destinos, pais, bottler,
premise, proceso, run_id, code_version, qa` and step-specific keys (franchises, modules, cycle steps…).

**Paths are warehouse addresses only** (user, 2026-11-23: the metadata must not be tied to one person's
machine). `adapters/dwh_paths.py::DwhPathResolver` rewrites every value before a sidecar or lineage file is
written: a mirror file → `<container>/<blob>` (`data/<layer>/…` → `prospecting-data/<layer>/…`,
`data/prospection-datacleaning/…` as is); a downloaded file → the blob its download stage recorded; a
working file (`data/runs`, reports) → its path relative to the project; anything outside the project → the
file name only. `espejo_local` is dropped. Applies to `_metadata.json`, the `_qa.html` built from it, the
client-base metadata and `dataplor_pipeline_metadata.json`.
The per-stage lineage record never replaces a layer sidecar: when one exists it is added inside it as
`etapa_linaje` (`adapters/lineage.py`).

### Prospect maps: places without a city

A prospect with valid coordinates but no `city` (or `state`) takes the one of the nearest prospect that
has it (haversine, `domain/gold_package.py::fill_place_from_nearest`), so "Sin ciudad" no longer shows on
the map. Done offline: no coordinate is sent to a geocoding service. Only a point without coordinates keeps
the "Sin ciudad" / "Sin provincia" label. The CSVs keep the data as Dataplor delivered it.

### 5.1 Registro de prospección (final metadata)

User, 2026-11-23: "la metadata final debe responder" these 16 fields, in this order and with these names
(`domain/registry.py::REGISTRY_FIELDS`). Built at `stage_gold_package`, written into every gold sidecar
(section `vtm`) and at the top of `dataplor_pipeline_metadata.json`. Paths become DWH addresses.

| Field | Source |
|---|---|
| Fecha Corrida (Prosp.) | gold package date (yyyymmdd) |
| Iteración (Prosp.) | number of Datamatch steps in the cycle |
| Total Prospectar | prospects in the package (no match) |
| High & Moderate No Match | prospects with existence High or Moderate |
| Top Categorías Negocio (Prosp.) | top 5 High & Moderate categories with counts |
| Fecha Maestra Clientes (Prosp.) | yyyymmdd folder of the raw client base path |
| Responsable Prospección | `config.yaml` `registro_prospeccion.responsable` |
| Canal de Clientes | channel chosen in the client validation |
| Path Dataplor Clean | cleaned Dataplor in silver (`…_sin_franquicias.csv` when franchises were removed, else the channel CSV `…_<canal>.csv`) |
| Path DataMatch | `final_output.csv` of every Datamatch step |
| Path Dataplor Utilizado | Dataplor raw blob of the intake |
| Path Info Cruda Clientes | client base as given (before validation) |
| Path Resultados Azure (Prosp.) | gold package folder in the DWH |
| Comentarios (Prosp.) | package alerts and run warnings |
| Registrado por (Prosp.) | `config.yaml` `registro_prospeccion.registrado_por` |
| Fecha de Registro (Prosp.) | date the package was built |

A value the run cannot know is `POR COMPLETAR`.

## 6. Presentation

The results deck for review is a **Slides Artifact** on the "Kin Design System - Kin Official":
cover, agenda, objective, project cycle, algorithm, priorización system, results (starting point, cities,
categories, detail, hexagon map, priorities, impact by stages), next steps, glossary, data preview, closing.
Tables: Kin-yellow header row, ≥ 26 px. Numbers come from `deck_figures` (domain), the same function the
.pptx uses.

## 7. Out of scope / known limits

- The Front steps are manual by design (the person operates the Front).
- `approve_output`, `qa_explore`/`qa_thresholds` and the old final `confirm_upload` exist in code but are not
  wired in the graph (replaced by silver and the Datamatch loop).
- The Kin logo in PDF/Excel needs `cairosvg`; without it the slot stays empty.


## 7. Rules added on 2026-11-23

- **Module 7 · Airbnb / departamento** (`domain/cleaning/lodging_filter.py`): same regex as before
  (`LODGING_RENTAL_REGEX`, only inside `sub_category = lodging`), now in the cleaning pipeline and mandatory
  (`MANDATORY_MODULES`) and runs last, after modules 0–6. Drops go to `07_airbnb_lodging_removed.csv`; the
  executive report shows them as **step 8** (user: "un paso más para que sea 8") and in the Excel sheet
  "Airbnb". Report numbering: 0–6 modules, 7 channel, 8 Airbnb, 9 franchises by hand, 10 bottler clients
  (Datamatch), 11 Airbnb safety net after the Datamatch (0 for runs cleaned with module 7). Rented flats the
  final regex (step 5) already removed stay counted there (Andina: 172 in step 5, 242 in step 8).
- **Client validation is mandatory** and crosses each client with the bottler's territory GeoJSON (asked, or found
  in `prospection-datacleaning/global_geojson/`): column `territorio_bottler`, counts in the metadata and QA.
  Clients outside are marked, not removed (they are still clients and must not come back as prospects).
- **Paso 0** (`domain/upstream.py`): raw rows read, removed before the Front (status, coordinates, out of
  territory/far from clients), sent to the Front (bronze), removed in the Front, received from the Front. In the
  report HTML/PDF, the Excel "Resumen" and the report summary (`paso0: …`).
