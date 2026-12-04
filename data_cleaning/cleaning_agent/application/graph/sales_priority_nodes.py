"""Sales priority (last, optional step; user 2026-12-03), after everything else.

    ... -> ask_sales_priority* -> run_sales_priority -> stage_sales_priority
        -> confirm_sales_priority* -> upload_sales_priority -> build_lineage

The question comes when the rest of the flow is done (gold package uploaded, or
priorización / the run ended without one). First the agent checks that the scoring
repo is there; then the person gives the path of every file it needs. It never runs
with a file or a column missing: a missing one is asked again.

The repo writes its intermediate files (clients' sales) to the run folder only; the
deliverable and its reports go to ``gold/.../prospecting-data/<fecha>/sales_priority/``.
"""

from datetime import datetime
from pathlib import Path
from typing import Any

from langgraph.types import interrupt

from cleaning_agent.application.graph.nodes import (
    Dependencies,
    NodeFn,
    Update,
    _logger,
    _ok,
    _retry,
    _validate,
    bottler_folder,
    record_stage,
)
from cleaning_agent.application.graph.state import CleaningState
from cleaning_agent.application.graph.warehouse_nodes import (
    check_remote,
    mirror_dir,
    with_dwh_container,
)
from cleaning_agent.application.ports import SalesPriorityPort
from cleaning_agent.domain.lineage import ArtifactRef, now_iso
from cleaning_agent.domain.models import (
    SalesPriorityDecision,
    SalesPriorityResult,
    SalesPriorityRun,
    blob_location,
)
from cleaning_agent.domain.sales_priority import (
    DATAMATCH_FORMATS_HELP,
    DATAPLOR_FORMATS_HELP,
    INPUTS,
    MERGE_SCRIPT,
    PIPELINE_SCRIPTS,
    PREPARED_INPUTS,
    SALES_FORMATS_HELP,
    missing_columns,
    output_name,
    required_columns,
    sales_priority_qa,
)
from cleaning_agent.domain.warehouse import Layer, layer_prefix

SALES_PRIORITY_ERRORS = (RuntimeError, OSError, ValueError, KeyError)
QUESTION = (
    "¿Corro sales priority? Estima grado y cajas físicas por mes de cada prospecto "
    "con las ventas de los clientes. Pásame cada archivo como link (<contenedor>/<blob> "
    "o ruta del DWH) o archivo local; sin alguno no corre."
)


def _port(deps: Dependencies) -> SalesPriorityPort:
    if deps.sales_priority is None:
        raise ValueError(
            "sales priority is not wired: the node should not be in the graph"
        )
    return deps.sales_priority


def _channels(deps: Dependencies, state: CleaningState) -> dict[str, Any]:
    return dict(
        deps.sales_priority_channels.get(bottler_folder(state.get("bottler", ""))) or {}
    )


def _defaults(deps: Dependencies, state: CleaningState, ready: bool) -> dict[str, Any]:
    outputs = [str(o) for o in state.get("priorizacion_outputs") or []]
    defaults: dict[str, Any] = {
        "run": ready,
        **{spec.key: None for spec in INPUTS},
        # Priorización's step 2 is the file its merge step reads (when it ran)
        "priority_file": outputs[-1] if outputs else None,
        "client_channel_column": _channels(deps, state).get("column"),
    }
    return {**defaults, **(state.get("sales_priority") or {})}


def gold_folder(deps: Dependencies, state: CleaningState, today: str) -> str:
    prefix = layer_prefix(
        Layer.GOLD,
        state.get("country", ""),
        state.get("bottler", ""),
        today,
        deps.prospects_template,
    )
    return f"{prefix}/{deps.sales_priority_folder}"


def make_ask_sales_priority(deps: Dependencies) -> NodeFn:
    def ask_sales_priority(state: CleaningState) -> Update:
        """HITL. Done when the person declined sales priority, or chose to run it with
        the repo in place and every file found (locally or in Azure)."""
        port = _port(deps)
        missing_repo = port.missing_repo_files()
        defaults = _defaults(deps, state, not missing_repo)
        today = datetime.now().strftime("%Y%m%d")
        answer = interrupt(
            {
                "kind": "ask_sales_priority",
                "question": QUESTION,
                "repo": {
                    "dir": port.repo_dir(),
                    "ready": not missing_repo,
                    "missing": missing_repo,
                },
                "files": [
                    {
                        "key": spec.key,
                        "label": spec.label,
                        "format": " o ".join(spec.suffixes),
                        "columns": [
                            *spec.columns,
                            *("|".join(group) for group in spec.one_of),
                        ],
                    }
                    for spec in INPUTS
                ],
                "defaults": defaults,
                "output_dir": f"{deps.dwh_container}/{gold_folder(deps, state, today)}",
                "notes": [
                    (
                        f"Corre {', '.join(PIPELINE_SCRIPTS)} y {MERGE_SCRIPT} del "
                        "repo; 7_build_map.py no (su mapa usa teselas de un CDN). El "
                        "paso 1 corre antes una vez: escribe GRADE_TARGET_DIST en "
                        "config.py con la distribución de grados del entrenamiento."
                    ),
                    (
                        "Los archivos intermedios (ventas de clientes) quedan solo en "
                        "la carpeta local de la corrida."
                    ),
                    (
                        f"Formatos de {SALES_FORMATS_HELP}. Si no vienen procesadas, el "
                        "agente saca el promedio de cajas por mes por cliente y por año "
                        "(mes x 12) y renombra las columnas."
                    ),
                    (
                        f"Formatos de {DATAMATCH_FORMATS_HELP}; {DATAPLOR_FORMATS_HELP}. "
                        "Con el Datamatch del Front, match = total_score > "
                        f"{deps.datamatch_step_threshold} (datamatch_threshold para "
                        "otro); el resto del Dataplor es no_match. A la priorización "
                        "se le renombran name / latitude / longitude y se le suman "
                        "dataplor_address y match_no_match si no los trae."
                    ),
                    (
                        "AltScore: el repo lo lee con pos_id = dataplor_id. Si viene "
                        "por cliente (sin lat/lng), cada punto de Dataplor toma los "
                        "datos del cliente más cercano (coordenadas de la base de "
                        "clientes). Acepta carpetas Parquet de Spark."
                    ),
                ],
                "answer_format": {"run": True, "sales_file": "<path>", "...": "..."},
                "errors": state.get("errors", []),
            }
        )
        if isinstance(answer, dict):
            answer = {**defaults, **answer}
        parsed = _validate(SalesPriorityDecision, answer)
        if isinstance(parsed, list):
            return {
                **_retry(state, parsed),
                "sales_priority": answer if isinstance(answer, dict) else None,
            }
        decision = parsed.model_dump()
        if not parsed.run:
            _logger(state).info("Sales priority declined")
            return {"sales_priority": decision, **_ok()}
        if missing_repo:
            return {
                **_retry(
                    state,
                    [
                        f"repo de sales priority incompleto en {port.repo_dir()}: falta "
                        + ", ".join(missing_repo)
                        + ' (responde {"run": false} para terminar sin él)'
                    ],
                ),
                "sales_priority": decision,
            }
        errors: list[str] = []
        for key, path in parsed.files().items():
            if port.exists(path):  # a local file or Spark Parquet folder
                continue
            errors += check_remote(deps, key, with_dwh_container(deps, path))
        if errors:
            return {**_retry(state, errors), "sales_priority": decision}
        return {"sales_priority": decision, **_ok()}

    return ask_sales_priority


def after_ask_sales_priority(state: CleaningState) -> str:
    return "run" if (state.get("sales_priority") or {}).get("run") else "skip"


def _fetch(
    deps: Dependencies, port: SalesPriorityPort, path: str
) -> tuple[str, ArtifactRef]:
    """Local copy of an input: a local file as it is, a blob downloaded to the mirror."""
    if port.exists(path):
        return path, deps.lineage.describe(path)
    full = with_dwh_container(deps, path)
    location = None if deps.datasets.exists(full) else blob_location(full)
    if location is None:
        return full, deps.lineage.describe(full)
    files = deps.storage.download(*location, mirror_dir(deps, *location))
    if not files:
        raise FileNotFoundError(f"no blob matches {full}")
    return files[0], ArtifactRef(path=full, blob=f"{location[0]}/{location[1]}")


def make_run_sales_priority(deps: Dependencies) -> NodeFn:
    def run_sales_priority(state: CleaningState) -> Update:
        """Done when the repo wrote the deliverable and its reports to the run folder,
        a file lacks a column it reads (asked again), or the run failed."""
        port = _port(deps)
        decision = SalesPriorityDecision.model_validate(state["sales_priority"])
        started = now_iso()
        local: dict[str, str] = {}
        sources: list[ArtifactRef] = []
        try:
            for key, path in decision.files().items():
                copy, ref = _fetch(deps, port, path)
                local[key] = copy
                sources.append(ref)
        except (RuntimeError, OSError) as exc:
            _logger(state).error("Sales priority download failed: %s", exc)
            return {"status": "failed", "error": f"Sales priority (descarga): {exc}"}
        column = str(decision.client_channel_column)
        errors = []
        for key, copy in local.items():
            if key in PREPARED_INPUTS:
                continue  # several formats each; checked when prepared, below
            try:
                present = port.columns(copy)
            except (OSError, ValueError, RuntimeError) as exc:
                errors.append(f"{key}: no se pudo leer el encabezado ({exc})")
                continue
            missing = missing_columns(required_columns(key, column), present)
            if missing:
                errors.append(
                    f"{key}: faltan columnas {', '.join(missing)} "
                    "(el repo lee CSV con coma)"
                )
        if errors:
            return _retry(state, errors)
        work_dir = deps.runs_dir / state["run_id"] / "sales_priority"
        try:
            # Processed sales are kept; resumed or raw ones are averaged per client
            sales = port.prepare_sales(
                local["sales_file"], work_dir / "inputs" / "sales_prepared.csv"
            )
        except ValueError as exc:
            return _retry(state, [f"sales_file: {exc}"])
        except (RuntimeError, OSError) as exc:
            _logger(state).error("Sales preparation failed: %s", exc)
            return {"status": "failed", "error": f"Sales priority (ventas): {exc}"}
        threshold = decision.datamatch_threshold or deps.datamatch_step_threshold
        try:
            prepared = port.prepare_inputs(local, work_dir / "inputs", threshold)
        except ValueError as exc:
            return _retry(state, [str(exc)])
        except (RuntimeError, OSError) as exc:
            _logger(state).error("Sales priority input preparation failed: %s", exc)
            return {"status": "failed", "error": f"Sales priority (insumos): {exc}"}
        local = {
            **local,
            "sales_file": sales.path,
            "datamatch_file": prepared.datamatch_file,
            "dataplor_file": prepared.dataplor_file,
            "priority_file": prepared.priority_file or local["priority_file"],
            "altscore_file": prepared.altscore_file,
        }
        inputs_info = {
            "formato_datamatch": prepared.datamatch_format,
            "umbral_datamatch": prepared.threshold,
            "formato_dataplor": prepared.dataplor_format,
            "dataplor_match": prepared.matches,
            "dataplor_no_match": prepared.no_matches,
            "priorizacion_filas": prepared.priority_rows,
            # Step 8 keeps only no_match prospects: these leave the deliverable
            "priorizacion_con_match": prepared.priority_matched,
            "priorizacion_renombradas": prepared.priority_renamed,
            "priorizacion_completadas": prepared.priority_filled,
            # puntos = per Dataplor point; clientes = nearest client to each point
            "formato_altscore": prepared.altscore_format,
            "altscore_puntos": prepared.altscore_points,
            "altscore_distancia_m": prepared.altscore_distance_m,
            # The repo predicts only no_match prospects that have AltScore
            "prospectos_no_match": prepared.prospects_no_match,
            "prospectos_con_altscore": prepared.prospects_with_altscore,
        }
        run = SalesPriorityRun(
            inputs=local,
            work_dir=str(work_dir),
            client_channel_column=column,
            channel_map={
                str(k): str(v)
                for k, v in (_channels(deps, state).get("map") or {}).items()
            },
            correlation_id=state["run_id"],
        )
        try:
            result = port.run(run)
        except SALES_PRIORITY_ERRORS as exc:
            _logger(state).error("Sales priority failed: %s", exc)
            return {"status": "failed", "error": f"Sales priority: {exc}"}
        lineage = record_stage(
            deps,
            state,
            "sales_priority",
            "Sales priority (growth potential scoring)",
            started,
            sources,
            [deps.lineage.describe(result.deliverable)],
            {
                "repo": port.repo_dir(),
                "client_channel_column": column,
                "formato_ventas": sales.source_format,
                "clientes_con_ventas": sales.clients,
                "clientes_con_ventas_negativas": sales.dropped_negative,
                **inputs_info,
            },
        )
        return {
            "sales_priority_result": {
                **result.model_dump(),
                "priority_file": local["priority_file"],
                "sales_format": sales.source_format,
                "sales_dropped": sales.dropped_negative,
                "inputs": inputs_info,
            },
            **_ok(),
            **lineage,
        }

    return run_sales_priority


def make_stage_sales_priority(deps: Dependencies) -> NodeFn:
    def stage_sales_priority(state: CleaningState) -> Update:
        """Done when the deliverable and its reports are in the gold mirror with their
        metadata + QA pages and queued for approval, or the QA failed."""
        port = _port(deps)
        info = dict(state.get("sales_priority_result") or {})
        result = SalesPriorityResult.model_validate(
            {
                k: v
                for k, v in info.items()
                if k not in {"priority_file", "sales_format", "sales_dropped", "inputs"}
            }
        )
        today = datetime.now().strftime("%Y%m%d")  # same gold folder as the package
        prefix = gold_folder(deps, state, today)
        country = state.get("country", "")
        name = output_name(bottler_folder(state.get("bottler", "")), country, today)
        started = now_iso()
        try:
            staged = port.stage(
                result, str(info["priority_file"]), deps.mirror_root / prefix, name
            )
        except SALES_PRIORITY_ERRORS as exc:
            _logger(state).error("Sales priority staging failed: %s", exc)
            return {"status": "failed", "error": f"Sales priority (QA): {exc}"}
        qa = sales_priority_qa(
            staged.priority_rows,
            staged.rows,
            staged.columns,
            staged.predicted_rows,
            staged.duplicated_ids,
            staged.grades,
        )
        if not qa["qa_ok"]:
            failed = [c["check"] for c in qa["checks"] if not c["ok"]]
            return {
                "status": "failed",
                "error": f"QA de sales priority falló: {failed}",
            }
        decision = SalesPriorityDecision.model_validate(state["sales_priority"])
        inputs = [with_dwh_container(deps, p) for p in decision.files().values()]
        raw_inputs = info.get("inputs")
        inputs_info: dict[str, Any] = (
            dict(raw_inputs) if isinstance(raw_inputs, dict) else {}
        )
        alerts = (
            [f"{100 - qa['pct_con_prediccion']:.2f}% de los prospectos sin predicción"]
            if qa["pct_con_prediccion"] < 100
            else []
        )
        without = int(inputs_info.get("prospectos_no_match", 0)) - int(
            inputs_info.get("prospectos_con_altscore", 0)
        )
        if without > 0:
            alerts.append(
                f"{without:,} prospectos no_match sin AltScore (sin coordenadas): "
                "sin predicción"
            )
        if inputs_info.get("priorizacion_con_match"):
            alerts.append(
                f"{inputs_info['priorizacion_con_match']:,} prospectos de la "
                "priorización son match en el Datamatch y no llevan predicción"
            )
        sidecars: list[str] = []
        for path in staged.files:
            stem = Path(path).stem
            metadata: dict[str, Any] = {
                "origen": with_dwh_container(deps, str(decision.priority_file)),
                "archivo": Path(path).name,
                "fecha": today,
                "canal": state.get("channel"),
                "analisis": "sales_priority",
                "#": {"total": qa["filas_leidas"], "utiles": qa["filas_conservadas"]},
                "% datos utiles": round(100 - qa["pct_eliminado"], 2),
                "por que se limpiaron": qa["eliminadas_por_motivo"],
                "alertas": alerts,
                "POR VERIFICAR": alerts,
                "insumos": inputs,
                "capa": Layer.GOLD.value,
                "destinos": [f"{deps.dwh_container}/{prefix}/{Path(path).name}"],
                "espejo_local": path,
                "pais": country,
                "bottler": state.get("bottler"),
                "premise": state.get("premise"),
                "proceso": "Sales priority (grado + cajas físicas por mes estimadas)",
                "columna_canal_clientes": decision.client_channel_column,
                # procesado | resumido | crudo: how the sales came (per year = month x 12)
                "formato_ventas": info.get("sales_format"),
                # Clients left out of training: negative net sales (returns)
                "clientes_con_ventas_negativas": info.get("sales_dropped", 0),
                # Grade mix of this country's training set (step 1 -> config.py)
                "grade_target_dist": info.get("grade_target_dist"),
                # How the datamatch, Dataplor and priorización were brought to the repo
                "insumos_preparados": inputs_info,
                "run_id": state["run_id"],
                "code_version": deps.lineage.code_version(),
                "qa": qa,
            }
            sidecars += deps.staging.write_sidecars(
                metadata,
                Path(path).with_name(f"{stem}_metadata.json"),
                Path(path).with_name(f"{stem}_qa.html"),
            )
        lineage = record_stage(
            deps,
            state,
            "stage_sales_priority",
            "Sales priority: espejo gold + QA",
            started,
            [deps.lineage.describe(result.deliverable)],
            [deps.lineage.describe(p) for p in staged.files],
            {k: v for k, v in qa.items() if k != "checks"},
        )
        return {
            **lineage,
            "pending_upload": {
                "layer": Layer.GOLD.value,
                "files": [*staged.files, *sidecars],
                "container": deps.dwh_container,
                "blob_prefix": prefix,
                "copies": [],
                "qa": dict(qa),
            },
        }

    return stage_sales_priority
