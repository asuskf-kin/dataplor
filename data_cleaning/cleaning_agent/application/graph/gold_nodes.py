"""Gold delivery package (last data step, after priorización).

    upload_priorizacion -> stage_gold_package -> confirm_gold_package* -> upload -> lineage

Standardized format (approved delivery package): KO / BOTTLER results, opportunity Excel,
offline maps and the results deck, in the gold folder of the prospects
(user, 2026-11-11). Everything is built in the local mirror first, passes a QA, ships
with its metadata + QA page and is uploaded only after the person approves.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from cleaning_agent.application.graph.nodes import (
    Dependencies,
    NodeFn,
    Update,
    _logger,
    bottler_folder,
    record_stage,
)
from cleaning_agent.application.graph.state import CleaningState
from cleaning_agent.application.graph.warehouse_nodes import local_mirror
from cleaning_agent.domain.category_exclusions import excluded_categories_for
from cleaning_agent.domain.datamatch_policy import developer_alerts
from cleaning_agent.domain.datamatch_steps import ITERATION, dataplor_in_c, step_count
from cleaning_agent.domain.gold_package import package_qa, period_label
from cleaning_agent.domain.lineage import StageRecord, now_iso
from cleaning_agent.domain.models import (
    ClientColumns,
    GoldPackageRequest,
    GoldPackageResult,
    PriorizacionDecision,
    blob_location,
)
from cleaning_agent.domain.priorizacion import country_name
from cleaning_agent.domain.registry import (
    TO_COMPLETE,
    date_in_path,
    prospection_registry,
)
from cleaning_agent.domain.warehouse import Layer, layer_prefix

GOLD_ERRORS = (ValueError, OSError, RuntimeError, KeyError)


def prefilter_clients(state: CleaningState) -> str:
    """Local client base of the 'client bottler' pre-filter ('' in the other modes)."""
    return str((state.get("inputs") or {}).get("clients_csv") or "")


def client_columns_for(deps: Dependencies, country: str, bottler: str) -> ClientColumns:
    """Client-base columns the package reads, with the bottler's own names if set.

    Embonor CL (2026-12-04) names them "Clientes - Cliente ID"… instead of pos_*.
    """
    key = f"{country}_{bottler_folder(bottler)}".lower()
    own = deps.gold_client_columns_by_bottler.get(key) or {}
    return ClientColumns(**{**deps.gold_client_columns, **own})


def gold_request(
    deps: Dependencies, state: CleaningState, out_dir: Path
) -> GoldPackageRequest:
    decision = PriorizacionDecision.model_validate(state["priorizacion"])
    outputs = [str(o) for o in state.get("priorizacion_outputs") or []]
    deliverable = blob_location(outputs[-1]) if outputs else None
    if deliverable is None or decision.period is None:
        raise ValueError("priorización has no deliverable to package")
    history = [dict(h) for h in state.get("datamatch_history") or []]
    if history:
        # The state holds JSON values: counts come back as plain ints written by the loop
        clients_file = local_mirror(deps, str(history[0]["clients_file"]))
        if dataplor_in_c(str(history[0].get("modo") or ITERATION)):
            # Clients in .o: the steps count Dataplor points, not clients; a client may be
            # the match of several points, so count each one once
            matched = int(str(history[-1].get("clientes_con_match_acumulado", 0)))
            clients_total = deps.staging.count_rows(clients_file)
        else:
            matched = sum(step_count(h, "con_match") for h in history)
            clients_total = step_count(history[0], "inicio")
    else:
        # Exception without Datamatch (2026-11-18; Datamatch is mandatory, 2026-12-02):
        # the pre-filter's client base gives the nearest client; nothing was matched, so
        # known clients stay in the results
        clients_file = prefilter_clients(state)
        if not clients_file:
            raise ValueError(
                "no Datamatch step and no client base: nearest clients are unknown"
            )
        matched = 0
        clients_total = deps.staging.count_rows(clients_file)
    country, bottler = state.get("country", ""), state.get("bottler", "")
    scored_local = deps.mirror_root / deliverable[1]
    scored_rows = deps.staging.count_rows(str(scored_local))
    label = bottler_folder(bottler).replace("_", " ").title()
    return GoldPackageRequest(
        scored_file=str(scored_local),
        clients_file=clients_file,
        territory_geojson=str((state.get("inputs") or {}).get("geojson") or ""),
        out_dir=out_dir,
        bottler=bottler_folder(bottler),
        bottler_label=label,
        client_label=deps.gold_client_label.format(bottler=label),
        country=country,
        country_name=country_name(country),
        country_label=country_name(country).title(),
        period=decision.period,
        period_label=period_label(decision.period),
        clients_total=clients_total,
        dataplor_total=scored_rows + matched,
        matched=matched,
        run_name=state["run_id"],
        contacts=list(deps.gold_contacts),
        client_columns=client_columns_for(deps, country, bottler),
        # Standardized delivery names, local only (git-ignored run folder, never uploaded)
        local_copy_dir=deps.runs_dir / state["run_id"] / "entrega",
        excluded_categories=excluded_categories_for(
            deps.general_category_exclusions, deps.category_exclusions, country, bottler
        ),
    )


def _dataplor_clean(state: CleaningState) -> str:
    """The cleaned Dataplor published in silver (``…_sin_franquicias.csv`` if any).

    ``silver_file`` (2026-12-03) is the CSV the Front's Datamatch read; before it, the
    last silver output of the lineage could be a Datamatch report (qa_process)."""
    silver = str(state.get("silver_file") or "")
    if silver:
        return silver
    outputs = [
        StageRecord.model_validate(r).outputs for r in state.get("lineage") or []
    ]
    paths = [o.path for group in outputs for o in group]
    in_silver = [
        p
        for p in paths
        if "silver" in p.replace("\\", "/").split("/") and p.endswith(".csv")
        and "data_match_process" not in p.replace("\\", "/").split("/")
    ]
    clean = [p for p in in_silver if p.endswith("_sin_franquicias.csv")]
    # With "solo marcar" there is no _sin_franquicias file: the channel CSV is the
    # cleaned Dataplor, not whatever silver file (PDF, Excel) was recorded last
    csvs = [p for p in in_silver if p.endswith(".csv")]
    return (clean or csvs or in_silver or [str(state.get("output_path") or "")])[-1]


def _dwh_or_unknown(path: str, containers: Sequence[str]) -> str:
    """A DWH address, or the registry's unknown marker for a file that only exists here
    (``data/runs/...`` would also parse as container ``data``)."""
    location = blob_location(path)
    return path if location is not None and location[0] in containers else TO_COMPLETE


def registry_for(
    deps: Dependencies,
    state: CleaningState,
    today: str,
    prefix: str,
    figures: Mapping[str, Any],
    alerts: list[str],
) -> dict[str, Any]:
    """Registro de prospección (user, 2026-11-23): the 16 fields of the final metadata."""
    history = list(state.get("datamatch_history") or [])
    validation = state.get("clients_validation") or {}
    raw_clients = str(
        validation.get("clients_file")
        or (history[0].get("clients_file") if history else "")
    )
    return prospection_registry(
        run_date=today,
        iteration=len(history),
        total_prospects=int(figures.get("no_match_total", 0)),
        high_moderate=int(figures.get("hm_total", 0)),
        categories=[(str(c), int(n)) for c, n in figures.get("categories") or []],
        clients_master_date=date_in_path(raw_clients),
        responsible=deps.registry_responsible,
        client_channel=str(validation.get("canal") or ""),
        dataplor_clean=_dataplor_clean(state),
        datamatch=[
            _dwh_or_unknown(
                str(h.get("datamatch_file", "")), (deps.dwh_container, deps.front_container)
            )
            for h in history
        ],
        dataplor_used=str((state.get("intake") or {}).get("dataplor_raw", "")),
        raw_clients=raw_clients,
        azure_results=f"{deps.dwh_container}/{prefix}",
        comments=[*alerts, *(str(w) for w in state.get("warnings") or [])],
        registered_by=deps.registry_registered_by,
        registered_at=datetime.now().strftime("%Y-%m-%d"),
    )


def write_package_sidecars(
    deps: Dependencies,
    state: CleaningState,
    request: GoldPackageRequest,
    result: GoldPackageResult,
    prefix: str,
    today: str,
) -> tuple[dict[str, list[str]], dict[str, Any], dict[str, Any]]:
    """``_metadata.json`` + ``_qa.html`` (with the section ``vtm``) next to each package file.

    Used by the node and by the CLI ``sidecars`` command, which rewrites them for a
    package already built (2026-11-23: the lineage writer had replaced them).

    Returns:
        ``(staged, registry, qa)``: files per folder ("" / results_ko / results_bottler)
        with their sidecars, the registro de prospección and the package QA. Nothing is
        written when the QA fails.
    """
    qa = package_qa(
        result.rows,
        result.ko_rows,
        result.bottler_rows,
        result.ko_column_names,
        result.prioritized,
        result.excluded_by_category,
    )
    if not qa["qa_ok"]:
        return {}, {}, qa
    alerts = (
        [
            (
                "La base de clientes trae latitud y longitud intercambiadas: se corrigieron "
                "para las distancias (área 300 m y cliente más cercano). Revisar la base y el "
                "Datamatch del Front, que leyó las mismas columnas."
            )
        ]
        if result.client_coordinates_swapped
        else []
    )
    if alerts:
        _logger(state).warning(alerts[0])
    # A run without Datamatch is flagged to the team (log, status, upload question,
    # lineage) but never inside the package: these files and their sidecars go to the
    # client (user, 2026-12-02: no unnecessary alerts on client deliverables)
    for alert in developer_alerts(state):
        _logger(state).warning(alert)
    registry = registry_for(deps, state, today, prefix, result.figures, alerts)
    groups = (
        ("", result.root),
        ("results_ko", result.ko),
        ("results_bottler", result.bottler),
    )
    staged: dict[str, list[str]] = {}
    for folder, files in groups:
        sidecars: list[str] = []
        for path in files:
            stem = Path(path).stem
            metadata: dict[str, Any] = {
                "origen": request.scored_file,
                "archivo": Path(path).name,
                "fecha": today,
                "canal": state.get("channel"),
                "analisis": "paquete_gold_prospeccion",
                "audiencia": folder.replace("results_", "") or "ambas",
                "#": {"total": qa["filas_leidas"], "utiles": result.ko_rows},
                "% datos utiles": round(100.0 - qa["pct_eliminado"], 2),
                "por que se limpiaron": qa["eliminadas_por_motivo"],
                "alertas": alerts,
                "POR VERIFICAR": alerts,
                "insumos": [request.scored_file, request.clients_file],
                "capa": Layer.GOLD.value,
                "destinos": [
                    f"{deps.dwh_container}/{prefix}/{folder + '/' if folder else ''}{Path(path).name}"
                ],
                "espejo_local": path,
                "pais": state.get("country"),
                "bottler": state.get("bottler"),
                "periodo": request.period,
                "run_id": state["run_id"],
                "code_version": deps.lineage.code_version(),
                "qa": qa,
                # Section "vtm" (user, 2026-11-23): the 16 fields of the team log
                "vtm": registry,
                "cifras": {
                    k: v
                    for k, v in result.figures.items()
                    if isinstance(v, (int, float, str))
                },
            }
            sidecars += deps.staging.write_sidecars(
                metadata,
                Path(path).with_name(f"{stem}_metadata.json"),
                Path(path).with_name(f"{stem}_qa.html"),
            )
        staged[folder] = [*files, *sidecars]
    return staged, registry, qa


def make_stage_gold_package(deps: Dependencies) -> NodeFn:
    def stage_gold_package(state: CleaningState) -> Update:
        """Done when the package (KO / BOTTLER results, Excel, maps, deck) is in the gold
        mirror with its metadata + QA pages and queued for approval, or the QA failed."""
        today = datetime.now().strftime("%Y%m%d")  # same gold folder as the prospects
        prefix = layer_prefix(
            Layer.GOLD,
            state.get("country", ""),
            state.get("bottler", ""),
            today,
            deps.prospects_template,
            alcance=str(state.get("alcance") or ""),
        )
        out_dir = deps.mirror_root / prefix
        started = now_iso()
        try:
            request = gold_request(deps, state, out_dir)
            result = deps.gold_package.build(request)
        except GOLD_ERRORS as exc:
            # Full traceback in the log: the package touches many files and renderers
            _logger(state).exception("Gold package failed: %s", exc)
            return {"status": "failed", "error": f"Paquete gold: {exc}"}
        staged, registry, qa = write_package_sidecars(
            deps, state, request, result, prefix, today
        )
        if not qa["qa_ok"]:
            failed = [c["check"] for c in qa["checks"] if not c["ok"]]
            return {"status": "failed", "error": f"QA del paquete gold falló: {failed}"}

        lineage = record_stage(
            deps,
            state,
            "stage_gold_package",
            "Gold: paquete de entrega (KO, BOTTLER, Excel, mapas, deck)",
            started,
            [deps.lineage.describe(request.scored_file)],
            [
                deps.lineage.describe(p)
                for p in (*result.root, *result.ko, *result.bottler)
            ],
            {k: v for k, v in qa.items() if k != "checks"},
        )
        return {
            **lineage,
            "registro_prospeccion": registry,
            "pending_upload": {
                "layer": Layer.GOLD.value,
                "files": staged[""],
                "container": deps.dwh_container,
                "blob_prefix": prefix,
                "copies": [],
                "extra": [
                    {
                        "files": staged[folder],
                        "container": deps.dwh_container,
                        "blob_prefix": f"{prefix}/{folder}",
                    }
                    for folder in ("results_ko", "results_bottler")
                ],
                "qa": dict(qa),
            },
        }

    return stage_gold_package
