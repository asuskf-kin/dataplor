"""Delivery nodes, after the cleaned CSV is published locally:

    ¿Datamatch?* --sí--> Front (datamatch)* -> QA explore -> thresholds* -> QA run --+
         |                                                                         v
         +---------------------------no------------------------------> confirm_upload* -> upload -> Fin

Datamatch itself is run by a person in the Kin web app (the "Front"); the graph
waits for its output file and then runs the QA. Nothing leaves the machine until
the upload is explicitly approved. Same interrupt rules as nodes.py.
"""

from datetime import datetime
from pathlib import Path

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
    franchises_removed,
    layer_dir,
    record_stage,
    report_formats,
    upstream_of,
)
from cleaning_agent.application.graph.progress import STEP_ORDER
from cleaning_agent.application.graph.state import CleaningState
from cleaning_agent.application.graph.warehouse_nodes import (
    check_remote,
    own_silver,
    with_dwh_container,
)
from cleaning_agent.domain.datamatch_policy import (
    NO_DATAMATCH_ALERT,
    SKIP_ANSWER,
    UNCONFIRMED_SKIP,
    developer_alerts,
    skip_request,
)
from cleaning_agent.domain.datamatch_steps import (
    ENRICHMENT,
    ENTITY_RESOLUTION,
    ITERATION,
)
from cleaning_agent.domain.lineage import (
    DECISIONS_FILE,
    LINEAGE_FILE,
    StageRecord,
    build_lineage_document,
    now_iso,
)
from cleaning_agent.domain.models import (
    DatamatchInputs,
    ThresholdDecision,
    UploadDecision,
)
from cleaning_agent.domain.warehouse import Layer

# The QA adapter raises RuntimeError subclasses; files/config problems are OSError/ValueError
DELIVERY_ERRORS = (RuntimeError, OSError, ValueError)


def _bottler(state: CleaningState) -> str:
    return bottler_folder(state.get("bottler", ""))


# The three ways to run the Front's Datamatch (user, 2026-12-03): every .c row keeps
# its best .o, so the side Dataplor is on decides what "no match" means
MODE_CHOICES = {
    ENTITY_RESOLUTION: (
        "Por defecto. .c (client) = Dataplor (limpio de silver), .o (options) = "
        "clientes del bottler. Un punto de Dataplor sin match es un punto de venta nuevo: "
        "prospectos = id.c sin match, con el umbral del Front (laxo a propósito)."
    ),
    ITERATION: (
        "Prospección por iteración de match. .c = clientes del bottler, .o = Dataplor. Los "
        "clientes con match salen de la base paso a paso (umbral alto) y los puntos Dataplor "
        "que nadie tomó es la lista de prospectos. Nota: con Dataplor en .c el Datamatch ya "
        "resuelve esto en un paso."
    ),
    ENRICHMENT: (
        "Enriquecimiento. .c = clientes del bottler, .o = Dataplor, umbral alto y pasos "
        "repetidos; se entregan los clientes con su match en Dataplor (no prospectos). "
        "Pendiente hasta que alguien lo necesite."
    ),
}
ENRICHMENT_PENDING = (
    "El modo enriquecimiento queda pendiente hasta que alguien lo necesite (no tiene "
    "ruta de entrega en el DWH). Elige entity_resolution o iteracion."
)


def make_front_datamatch(deps: Dependencies) -> NodeFn:
    def front_datamatch(state: CleaningState) -> Update:
        """HITL 6. Done when the Datamatch output from the Front and the client base exist.

        Datamatch is mandatory (user, 2026-12-02). Skipping it before any step is an
        exception that needs ``{"skip": true, "confirm_no_prospection": true}``; after one
        or more steps, ``{"skip": true}`` just means "done"."""
        fields = DatamatchInputs.model_fields
        has_steps = bool(state.get("datamatch_history"))
        defaults = {
            "modo": ENTITY_RESOLUTION,
            "datamatch_file": "",
            # Entity resolution: Dataplor in .c is the silver CSV the Front read
            "dataplor_file": state.get("silver_file") or "",
            "client_name": _bottler(state),
            # datamatch_defaults also holds the QA thresholds: keep only this form's fields
            **{k: v for k, v in deps.datamatch_defaults.items() if k in fields},
            **(state.get("datamatch") or {}),
        }
        answer = interrupt(
            {
                "kind": "front_datamatch",
                "question": (
                    "Datamatch es obligatorio: separa los puntos que el bottler ya tiene "
                    "como clientes (match) de los prospectos (no match). En el Front, corre "
                    "Datamatch con el CSV limpio de silver y la base de clientes de silver "
                    "(el Datamatch lee de silver y no acepta parquet). Luego indica dónde "
                    "quedó el resultado, el JSON del paso y el modo: quién está en .c "
                    "(client) y quién en .o (options)."
                    if not has_steps
                    else "Corre el siguiente paso de Datamatch en el Front e indica dónde "
                    'quedó el resultado, o responde {"skip": true} si ya terminaste.'
                ),
                # Who is on each side is asked, never assumed (user, 2026-12-03)
                "modos": MODE_CHOICES,
                "front_url": deps.front_url,
                # Azure address: the Front reads the DWH, not this machine
                "file_to_upload": state.get("silver_file") or state.get("output_path"),
                "default_container": deps.dwh_container,
                "defaults": defaults,
                "schema": DatamatchInputs.model_json_schema(),
                # The old exception stays answerable, but labelled as what it costs
                **(
                    {
                        "excepcion_sin_datamatch": {
                            "aviso": NO_DATAMATCH_ALERT,
                            "respuesta": SKIP_ANSWER,
                        }
                    }
                    if not has_steps
                    else {"done_answer": {"skip": True}}
                ),
                "errors": state.get("errors", []),
            }
        )
        request = skip_request(answer)
        if request != "none" and has_steps:
            return {"datamatch_skipped": True, **_ok()}  # "done": prospects exist
        if request == "unconfirmed":
            # Not a failed attempt (it would cancel the run): only confirm or run Datamatch
            return {"errors": [UNCONFIRMED_SKIP]}
        if request == "confirmed":
            # Exception (Bolivia/Embol, 2026-11-11): output keeps the bottler's clients.
            # Not in "warnings": those reach the gold sidecars, which the client gets
            _logger(state).warning(NO_DATAMATCH_ALERT)
            return {"datamatch_skipped": True, **_ok()}
        if isinstance(answer, dict):
            answer = {**defaults, **answer, "country": state.get("country", "")}
        parsed = _validate(DatamatchInputs, answer)
        if isinstance(parsed, list):
            return {
                **_retry(state, parsed),
                "datamatch": answer if isinstance(answer, dict) else None,
            }
        if parsed.modo == ENRICHMENT:
            # Available as a choice (user, 2026-12-03), but its gold path is not in the
            # DWH table yet: never invent one, ask for it first
            return {
                **_retry(state, [ENRICHMENT_PENDING]),
                "datamatch": parsed.model_dump(),
            }
        if parsed.modo != ENTITY_RESOLUTION:
            parsed = parsed.model_copy(update={"dataplor_file": ""})
        # Local file or blob; DWH paths without a container go to prospecting-data
        parsed = parsed.model_copy(
            update={
                "datamatch_file": with_dwh_container(deps, parsed.datamatch_file),
                "clients_file": with_dwh_container(deps, parsed.clients_file),
                "dataplor_file": with_dwh_container(deps, parsed.dataplor_file)
                if parsed.dataplor_file
                else "",
                "step_json": with_dwh_container(deps, parsed.step_json)
                if parsed.step_json
                else "",
            }
        )
        missing = check_remote(
            deps, "datamatch_file", parsed.datamatch_file
        ) + check_remote(deps, "clients_file", parsed.clients_file)
        if parsed.step_json:
            missing += check_remote(deps, "step_json", parsed.step_json)
        # The run's own silver CSV is in its local mirror (fetch uses it); any other
        # Dataplor file must exist in Azure
        if parsed.dataplor_file and not own_silver(state, parsed.dataplor_file):
            missing += check_remote(deps, "dataplor_file", parsed.dataplor_file)
        if missing:
            return {**_retry(state, missing), "datamatch": parsed.model_dump()}
        return {"datamatch": parsed.model_dump(), **_ok()}

    return front_datamatch


def make_qa_explore(deps: Dependencies) -> NodeFn:
    def qa_explore(state: CleaningState) -> Update:
        """Done when the QA threshold report (HTML, on-brand) is in the gold mirror with
        its metadata, or the run failed."""
        inputs = DatamatchInputs.model_validate(state["datamatch"])
        started = now_iso()
        try:
            # The QA deliverables belong to gold (user, 2026-11-11)
            result = deps.qa.explore(
                inputs, state["run_id"], layer_dir(deps, state, Layer.GOLD)
            )
        except DELIVERY_ERRORS as exc:
            _logger(state).error("QA explore failed: %s", exc)
            return {"status": "failed", "error": f"QA datamatch (explore): {exc}"}
        lineage = record_stage(
            deps,
            state,
            "qa_explore",
            "QA Datamatch: reporte de thresholds",
            started,
            # Client base: only its path is recorded in the run, never its rows
            [deps.lineage.describe(inputs.datamatch_file)],
            [deps.lineage.describe(result.report_html)],
            {"client_name": inputs.client_name},
        )
        return {"qa_report": result.report_html, **lineage}

    return qa_explore


def make_choose_thresholds(deps: Dependencies) -> NodeFn:
    def choose_thresholds(state: CleaningState) -> Update:
        """HITL 7. Done when match <= super_match, both in [0, 1]."""
        defaults = state.get("thresholds") or dict(
            deps.datamatch_defaults.get("thresholds", {})
        )
        answer = interrupt(
            {
                "kind": "qa_thresholds",
                "question": "Revisa el reporte de thresholds del QA y fija match / super_match.",
                "qa_report": state.get("qa_report"),
                "defaults": defaults,
                "answer_format": {"match": 0.71, "super_match": 0.8},
                "errors": state.get("errors", []),
            }
        )
        if isinstance(answer, dict):
            answer = {**defaults, **answer}
        parsed = _validate(ThresholdDecision, answer)
        if isinstance(parsed, list):
            return _retry(state, parsed)
        return {"thresholds": parsed.model_dump(), **_ok()}

    return choose_thresholds


def make_qa_run(deps: Dependencies) -> NodeFn:
    def qa_run(state: CleaningState) -> Update:
        """Done when the QA wrote the final Datamatch CSVs, or the run failed."""
        inputs = DatamatchInputs.model_validate(state["datamatch"])
        thresholds = ThresholdDecision.model_validate(state["thresholds"])
        try:
            result = deps.qa.run(
                inputs,
                state["run_id"],
                thresholds.match,
                thresholds.super_match,
                layer_dir(deps, state, Layer.GOLD),
            )
        except DELIVERY_ERRORS as exc:
            _logger(state).error("QA run failed: %s", exc)
            return {"status": "failed", "error": f"QA datamatch (run): {exc}"}
        return {"qa_outputs": result.files}

    return qa_run


def _deliverables(state: CleaningState) -> list[str]:
    files = [str(state["output_path"])] if state.get("output_path") else []
    return files + list(state.get("qa_outputs") or [])


def make_confirm_upload(deps: Dependencies) -> NodeFn:
    def confirm_upload(state: CleaningState) -> Update:
        """HITL 8. Done when the upload target is approved (and storage is configured) or declined."""
        template = str(
            deps.upload_defaults.get(
                "blob_prefix", "prospeccion/{country}/{bottler}/{date}"
            )
        )
        defaults = {
            "container": str(deps.upload_defaults.get("container", "")),
            "blob_prefix": template.format(
                country=state.get("country", ""),
                bottler=_bottler(state),
                date=f"{datetime.now():%Y%m%d}",
            ),
            **(state.get("upload_target") or {}),
        }
        answer = interrupt(
            {
                "kind": "confirm_upload",
                "question": "¿Guardo estos archivos en Azure?",
                "files": _deliverables(state),
                "defaults": defaults,
                "storage_configured": deps.storage.is_configured(),
                "answer_format": {
                    "approved": True,
                    "container": "<container>",
                    "blob_prefix": "<ruta>",
                },
                "errors": state.get("errors", []),
            }
        )
        if isinstance(answer, dict):
            answer = {**defaults, **answer}
        parsed = _validate(UploadDecision, answer)
        if isinstance(parsed, list):
            return {
                **_retry(state, parsed),
                "upload_target": answer if isinstance(answer, dict) else None,
            }
        if not parsed.approved:
            _logger(state).info("Upload to Azure declined; deliverables stay local")
            return {"status": "kept_local", "note": parsed.note, **_ok()}
        if not deps.storage.is_configured():
            return _retry(
                state,
                [
                    (
                        "Azure is not configured: set AZURE_STORAGE_ACCOUNT_URL, run "
                        "`az login` and answer again"
                    )
                ],
            )
        return {
            "upload_target": {
                "container": parsed.container,
                "blob_prefix": parsed.blob_prefix,
            },
            **_ok(),
        }

    return confirm_upload


def make_upload(deps: Dependencies) -> NodeFn:
    def upload(state: CleaningState) -> Update:
        """Done when every deliverable is in Azure (overwrite: rerun-safe), or the run failed."""
        target = state["upload_target"] or {}
        try:
            result = deps.storage.upload(
                _deliverables(state), target["container"], target["blob_prefix"]
            )
        except DELIVERY_ERRORS as exc:
            _logger(state).error("Upload failed: %s", exc)
            return {"status": "failed", "error": f"Azure upload: {exc}"}
        return {"status": "uploaded", "uploaded": result.uploaded}

    return upload


def make_executive_report(deps: Dependencies) -> NodeFn:
    def executive_report(state: CleaningState) -> Update:
        """Done when the executive report (HTML, PDF, Excel) exists, or a warning explains why not.

        A report failure never loses the cleaned data: it is logged and listed in the
        lineage's 'por_verificar'.
        """
        started = now_iso()
        inputs = state.get("inputs") or {}
        try:
            outcome = deps.executive_report.generate(
                str(inputs["raw_csv"]),
                str(inputs.get("output_csv") or state["output_path"]),
                state.get("country", ""),
                state.get("bottler", ""),
                state.get("premise", ""),
                state["run_id"],
                # Every report file is a silver deliverable, the Excel included; gold
                # gets a copy of the Excel + metadata later (user, 2026-11-10)
                layer_dir(deps, state, Layer.SILVER),
                layer_dir(deps, state, Layer.SILVER),
                upstream=upstream_of(state),
                formats=report_formats(state),
                remove_franchises=franchises_removed(state),
            )
        except DELIVERY_ERRORS + (KeyError,) as exc:
            _logger(state).warning("Executive report failed: %s", exc)
            return {"warnings": [f"Reporte ejecutivo no generado: {exc}"]}
        lineage = record_stage(
            deps,
            state,
            "executive_report",
            "Reporte ejecutivo (ex report.ipynb)",
            started,
            [deps.lineage.describe(str(state["output_path"]))],
            [deps.lineage.describe(path) for path in outcome.files],
            outcome.summary,
        )
        update: Update = {
            "report_files": outcome.files,
            "report_summary": outcome.summary,
            **lineage,
        }
        pending = state.get("pending_upload") or {}
        if pending.get("layer") == Layer.SILVER.value:
            # The silver upload is the whole silver mirror folder (cleaned parquet,
            # drop report, executive HTML/PDF, channel CSV and their metadata)
            silver_dir = layer_dir(deps, state, Layer.SILVER)
            listed = deps.staging.list_files(silver_dir)
            raw_files = pending.get("files")
            files = [str(f) for f in raw_files] if isinstance(raw_files, list) else []
            if listed:
                # A redo carries the pending list of the run it forks: drop the silver
                # files a previous report wrote and that are no longer in the mirror
                on_disk = {Path(f) for f in listed}
                files = [
                    f
                    for f in files
                    if Path(f) in on_disk or Path(f).parent != Path(silver_dir)
                ]
            update["pending_upload"] = {
                **pending,
                "files": files + [f for f in listed if f not in files],
            }
        return update

    return executive_report


def make_build_lineage(deps: Dependencies) -> NodeFn:
    def build_lineage(state: CleaningState) -> Update:
        """Done when the run's lineage document (only THIS run's stages) is on disk."""
        records = [StageRecord.model_validate(r) for r in state.get("lineage", [])]
        run = {
            "run_id": state.get("run_id"),
            "run_date": state.get("run_date"),
            "country": state.get("country"),
            "bottler": state.get("bottler"),
            "channel": state.get("channel"),
            "premise": state.get("premise"),
            "mode": state.get("mode"),
            "modules": state.get("modules"),
            "status": state.get("status"),
            "code_version": deps.lineage.code_version(),
        }
        run_dir = deps.runs_dir / state["run_id"]
        document = build_lineage_document(
            records,
            run,
            list(state.get("warnings", [])),
            deps.lineage.read_decisions(run_dir / DECISIONS_FILE),
        )
        alerts = developer_alerts(state)
        if alerts:
            # Run-level record for the team (local runs folder), never a client file
            document = {"alertas_desarrollador": alerts, **document}
        if state.get("registro_prospeccion"):
            # The final metadata answers the team's prospection log (user, 2026-11-23)
            document = {"vtm": state["registro_prospeccion"], **document}
        path = deps.lineage.write_document(
            document, run_dir / LINEAGE_FILE
        )
        return {"lineage_path": path}

    return build_lineage


def datamatch_cycle_reset(after: str, state: CleaningState) -> Update:
    """State to clear when a redo goes back to before the Datamatch loop.

    Rewinding there means a new Datamatch cycle (e.g. with a validated client base):
    the old steps must not count as done, and the new cycle gets today's qa_process
    folder instead of writing on top of the one already published. Only the client
    name is kept from the old Front answer.
    """
    order = [name for name, _ in STEP_ORDER]
    if after not in order or order.index(after) >= order.index("front_datamatch"):
        return {}
    client = (state.get("datamatch") or {}).get("client_name")
    return {
        "datamatch": {"client_name": client} if client else None,
        "datamatch_history": [],
        "datamatch_loop_done": False,
        "datamatch_skipped": False,
        "qa_process_date": "",
        "clients_validation": None,
    }

