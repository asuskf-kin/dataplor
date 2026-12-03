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
    INPUTS,
    MERGE_SCRIPT,
    PIPELINE_SCRIPTS,
    missing_columns,
    output_name,
    required_columns,
    sales_priority_qa,
)
from cleaning_agent.domain.warehouse import Layer, layer_prefix

SALES_PRIORITY_ERRORS = (RuntimeError, OSError, ValueError, KeyError)
QUESTION = (
    "¿Corro sales priority? Estima grado y cajas físicas por mes de cada prospecto "
    "con las ventas de los clientes. Necesito el path de cada archivo; sin alguno no corre."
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
                        "repo; 7_build_map.py no (su mapa usa teselas de un CDN)."
                    ),
                    (
                        "Los archivos intermedios (ventas de clientes) quedan solo en "
                        "la carpeta local de la corrida."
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
            errors += check_remote(deps, key, with_dwh_container(deps, path))
        if errors:
            return {**_retry(state, errors), "sales_priority": decision}
        return {"sales_priority": decision, **_ok()}

    return ask_sales_priority


def after_ask_sales_priority(state: CleaningState) -> str:
    return "run" if (state.get("sales_priority") or {}).get("run") else "skip"


def _fetch(deps: Dependencies, path: str) -> tuple[str, ArtifactRef]:
    """Local copy of an input: a local file as it is, a blob downloaded to the mirror."""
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
                copy, ref = _fetch(deps, path)
                local[key] = copy
                sources.append(ref)
        except (RuntimeError, OSError) as exc:
            _logger(state).error("Sales priority download failed: %s", exc)
            return {"status": "failed", "error": f"Sales priority (descarga): {exc}"}
        column = str(decision.client_channel_column)
        errors = []
        for key, copy in local.items():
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
        run = SalesPriorityRun(
            inputs=local,
            work_dir=str(deps.runs_dir / state["run_id"] / "sales_priority"),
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
            {"repo": port.repo_dir(), "client_channel_column": column},
        )
        return {
            "sales_priority_result": {
                **result.model_dump(),
                "priority_file": local["priority_file"],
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
            {k: v for k, v in info.items() if k != "priority_file"}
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
        alerts = (
            [f"{100 - qa['pct_con_prediccion']:.2f}% de los prospectos sin predicción"]
            if qa["pct_con_prediccion"] < 100
            else []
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
