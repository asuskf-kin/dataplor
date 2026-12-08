"""Silver: the cleaned result (franchise review applied) is validated before upload."""

from pathlib import Path
from typing import Any, cast

from langgraph.checkpoint.memory import InMemorySaver

from cleaning_agent.application.graph.builder import build_graph
from cleaning_agent.application.graph.gold_nodes import _dataplor_clean
from cleaning_agent.application.graph.state import CleaningState
from cleaning_agent.domain.qa import FRANCHISE_REASON, pipeline_qa
from cleaning_agent.domain.warehouse import pdv_label
from cleaning_agent.entrypoints.cli import run_resume
from tests.fakes import RAW, begin, make_deps, sample_df


def _to_silver(
    flagged: list[dict[str, str]], remove: bool
) -> tuple[Any, Any, dict[str, Any]]:
    deps, datasets, *_ = make_deps()
    datasets.inputs[RAW] = sample_df()
    app = build_graph(deps).compile(checkpointer=InMemorySaver())
    begin(app, "t1", "ninguno")
    run_resume(app, "t1", {})
    run_resume(app, "t1", {"approved": True, "modules": [2]})
    run_resume(
        app,
        "t1",
        {
            "result_file": "data/front/dataplor_front_result.csv",
            "metadata_json": "data/front/dataplor_front_result.json",
        },
    )
    view = run_resume(app, "t1", {"flagged": flagged})
    if flagged:
        view = run_resume(app, "t1", {"remove": remove})
    return app, deps, view


def test_silver_path_has_no_method_folder_and_shows_the_qa():
    _, deps, view = _to_silver([], remove=False)

    pending = view["interrupt"]
    run_date = deps.staging.metadata[-1]["fecha"]
    assert pending["kind"] == "confirm_layer_upload" and pending["layer"] == "silver"
    assert (
        pending["defaults"]["blob_prefix"] == f"silver/ko/mx/femsa/dataplor/coyoacan_nocturnos/{run_date}"
    )
    assert [f.replace("\\", "/").rsplit("/", 1)[-1] for f in pending["files"]] == [
        f"pdv_trad_on_mx_femsa_{run_date}.csv",
        f"pdv_trad_on_mx_femsa_{run_date}_metadata.json",
        f"pdv_trad_on_mx_femsa_{run_date}_qa.html",
    ]
    assert pending["destinations"] == [
        f"prospecting-data/silver/ko/mx/femsa/dataplor/coyoacan_nocturnos/{run_date}"
    ]
    assert pending["qa"]["qa_ok"]


def test_removed_franchises_are_counted_in_the_silver_metadata():
    _, deps, view = _to_silver([{"name": "OXXO", "marca": "OXXO"}], remove=True)

    meta = deps.staging.metadata[-1]
    assert meta["franquicias"] == {
        "marcadas": 1,
        "eliminadas": 1,
        "por_marca": {"OXXO": 1},
    }
    assert meta["por que se limpiaron"][FRANCHISE_REASON] == 1
    assert meta["origen"] == "data/front/dataplor_front_result.csv"
    assert meta["insumos"] == ["data/front/dataplor_front_result.json"]
    assert view["interrupt"]["qa"]["filas_conservadas"] == meta["#"]["utiles"]


def test_report_deletes_franchises_only_when_the_person_chose_to():
    for remove in (False, True):
        _, deps, _ = _to_silver([{"name": "OXXO", "marca": "OXXO"}], remove=remove)

        assert deps.executive_report.remove_franchises is remove


def test_report_keeps_everything_when_nothing_was_flagged():
    _, deps, _ = _to_silver([], remove=False)

    assert deps.executive_report.remove_franchises is False


def test_silver_qa_fails_when_the_file_rows_do_not_match():
    qa = pipeline_qa(
        10, [{"module": "M2", "dropped": 3}], franchises_removed=2, rows_written=4
    )

    assert qa["filas_conservadas"] == 5 and not qa["qa_ok"]
    assert pipeline_qa(10, [{"module": "M2", "dropped": 3}], 2, rows_written=5)["qa_ok"]


def test_pdv_label_names_the_kept_channel_and_premise():
    assert pdv_label("tradicional", "on_premise") == "pdv_trad_on"
    assert pdv_label("moderno", "ambos") == "pdv_mod_on_off"
    assert pdv_label(None, "off_premise") == "pdv_off"


def test_report_files_go_to_silver_and_the_excel_is_copied_to_gold():
    deps, datasets, *_ = make_deps()
    datasets.inputs[RAW] = sample_df()
    deps.executive_report.with_xlsx = True
    app = build_graph(deps).compile(checkpointer=InMemorySaver())
    begin(app, "t1", "ninguno")
    run_resume(app, "t1", {})
    run_resume(app, "t1", {"approved": True, "modules": [2]})
    run_resume(
        app,
        "t1",
        {
            "result_file": "data/front/dataplor_front_result.csv",
            "metadata_json": "data/front/dataplor_front_result.json",
        },
    )
    silver = run_resume(app, "t1", {"flagged": []})["interrupt"]
    run_date = deps.staging.metadata[-1]["fecha"]
    silver_dir = Path(f"data/silver/ko/mx/femsa/dataplor/coyoacan_nocturnos/{run_date}")
    assert all(Path(f).parent == silver_dir for f in silver["report_files"])
    deps.staging.on_disk["silver"] = [
        str(silver_dir / "reporte_mx_Femsa_metadata.json")
    ]

    gold = run_resume(app, "t1", {"approved": True})["interrupt"]

    gold_dir = Path(f"data/gold/ko/mx/femsa/dataplor/coyoacan_nocturnos/{run_date}")
    assert gold["kind"] == "confirm_layer_upload" and gold["layer"] == "gold"
    assert [Path(f) for f in gold["files"]] == [
        gold_dir / "reporte_mx_Femsa.xlsx",
        gold_dir / "reporte_mx_Femsa_metadata.json",
    ]
    assert gold["destinations"] == [
        f"prospecting-data/gold/ko/mx/femsa/dataplor/coyoacan_nocturnos/{run_date}"
    ]

def test_silver_ships_only_the_csv_the_front_datamatch_reads():
    # The Front's Datamatch reads silver and rejects parquet (user, 2026-12-03)
    _, deps, view = _to_silver([], remove=False)

    pending = view["interrupt"]
    run_date = deps.staging.metadata[-1]["fecha"]
    csv = Path(f"data/silver/ko/mx/femsa/dataplor/coyoacan_nocturnos/{run_date}/pdv_trad_on_mx_femsa_{run_date}.csv")
    assert deps.staging.csv_written == [str(csv)]
    assert not [f for f in pending["files"] if f.endswith(".parquet")]
    meta = deps.staging.metadata[-1]
    assert meta["archivo"] == csv.name
    assert meta["destinos"] == [f"prospecting-data/{csv.as_posix().removeprefix('data/')}"]


def _lineage(*outputs: str) -> dict[str, Any]:
    return {
        "run_id": "t1",
        "stage": "executive_report",
        "name": "Reporte ejecutivo",
        "started_at": "2026-11-30T00:00:00+00:00",
        "finished_at": "2026-11-30T00:00:01+00:00",
        "code_version": "x",
        "inputs": [],
        "outputs": [{"path": p} for p in outputs],
    }


def test_cleaned_dataplor_is_the_channel_csv_when_franchises_were_kept():
    silver = "prospecting-data/silver/ko/cl/embonor/dataplor/20261130/"
    kept = _lineage(
        silver + "out_on_premise.csv", silver + "reporte.xlsx", silver + "reporte.pdf"
    )
    removed = _lineage(
        silver + "out_on_premise_sin_franquicias.csv", silver + "reporte.pdf"
    )

    def pick(record: dict[str, Any]) -> str:
        return _dataplor_clean(cast(CleaningState, {"lineage": [record]}))

    assert pick(kept) == silver + "out_on_premise.csv"
    assert pick(removed) == silver + "out_on_premise_sin_franquicias.csv"


def test_redone_report_drops_stale_silver_files_from_the_upload():
    from cleaning_agent.application.graph.delivery_nodes import make_executive_report
    from cleaning_agent.application.graph.nodes import layer_dir
    from cleaning_agent.domain.warehouse import Layer

    deps, *_ = make_deps()
    state = cast(
        CleaningState,
        {
            "run_id": "t1",
            "country": "cl",
            "bottler": "embonor",
            "run_date": "20261130",
            "inputs": {"raw_csv": "raw.csv", "output_csv": "out.csv"},
            "output_path": "out.csv",
        },
    )
    silver = layer_dir(deps, state, Layer.SILVER)
    parquet, stale, new = (
        str(silver / n) for n in ("pdv.parquet", "out_sin_franquicias.csv", "out.csv")
    )
    deps.staging.on_disk["silver"] = [parquet, new]
    state["pending_upload"] = {"layer": "silver", "files": [parquet, stale]}

    update = make_executive_report(deps)(state)

    assert update["pending_upload"]["files"] == [parquet, new]
