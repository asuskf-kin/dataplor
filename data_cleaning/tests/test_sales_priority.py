"""Sales priority: last optional step (user, 2026-12-03). Domain, adapter and graph."""

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from cleaning_agent.adapters.sales_priority import SalesPrioritySubprocess
from cleaning_agent.adapters.sales_priority_runner import override_config, rebase
from cleaning_agent.domain.models import (
    SalesPriorityDecision,
    SalesPriorityResult,
    SalesPriorityRun,
)
from cleaning_agent.domain.sales_priority import (
    REQUIRED_FILES,
    missing_columns,
    output_name,
    required_columns,
    sales_priority_qa,
    spec_for,
)
from cleaning_agent.entrypoints.cli import run_resume as cli_resume
from cleaning_agent.settings import PROJECT_ROOT
from tests.fakes import (
    DATAMATCH_FILE,
    FakeDatasets,
    FakeSalesPriority,
    FakeStorage,
    make_deps,
)
from tests.test_delivery import _kind, _to_front_datamatch, run_resume

LOCAL_INPUTS = {
    "sales_file": "data/sp/ventas.csv",
    "clients_file": "data/sp/clientes.csv",
    "datamatch_file": "data/sp/datamatch_final.csv",
    "dataplor_file": "data/sp/dataplor.csv",
    "altscore_file": "data/sp/altscore.parquet",
}


# --- domain ------------------------------------------------------------------


def test_missing_columns_reports_each_column_and_any_of_groups():
    spec = spec_for("altscore_file")
    assert missing_columns(spec, ["pos_id", "latitude", "lng"]) == []
    assert missing_columns(spec, ["lat"]) == ["pos_id", "lng|longitude"]


def test_the_client_base_also_needs_its_channel_column():
    spec = required_columns("clients_file", "pos_channel")
    assert missing_columns(spec, ["pos_id"]) == ["pos_channel"]
    assert required_columns("sales_file", "pos_channel").columns == (
        "pos_id",
        "avg_per_year",
        "avg_per_month",
    )


def test_output_name_is_lowercase():
    assert output_name("Andina", "AR", "20261203") == "sales_priority_andina_ar_20261203"


def _qa(**overrides: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "priority_rows": 10,
        "output_rows": 6,
        "columns": [
            "dataplor_id",
            "predicted_grade",
            "grade_confidence_pct",
            "predicted_monthly_physical_case",
        ],
        "predicted_rows": 6,
        "duplicated_ids": 0,
        "grades": {"Gold": 1, "Iron": 5},
        **overrides,
    }
    return sales_priority_qa(**args)


def test_qa_passes_a_complete_deliverable():
    qa = _qa()
    assert qa["qa_ok"] and qa["pct_con_prediccion"] == 100.0
    assert qa["filas_eliminadas"] == 4


@pytest.mark.parametrize(
    "overrides",
    [
        {"output_rows": 0, "predicted_rows": 0},
        {"output_rows": 11},
        {"columns": ["dataplor_id"]},
        {"duplicated_ids": 2},
        {"grades": {"Diamond": 1}},
        {"columns": ["dataplor_id", "pos_id", "predicted_grade"]},
    ],
)
def test_qa_fails_on_empty_bigger_incomplete_duplicated_or_leaking_outputs(
    overrides: dict[str, Any],
):
    assert not _qa(**overrides)["qa_ok"]


def test_decision_needs_every_file_and_the_channel_column_to_run():
    with pytest.raises(ValidationError, match="altscore_file"):
        SalesPriorityDecision.model_validate(
            {
                "run": True,
                **{k: v for k, v in LOCAL_INPUTS.items() if k != "altscore_file"},
                "priority_file": "data/sp/priority.csv",
                "client_channel_column": "pos_channel",
            }
        )
    assert not SalesPriorityDecision.model_validate({"run": False}).run


def test_decision_checks_each_file_format():
    with pytest.raises(ValidationError, match=r"\.parquet"):
        SalesPriorityDecision.model_validate(
            {"run": False, "altscore_file": "data/sp/altscore.csv"}
        )


# --- runner: the repo's config with this run's paths ----------------------------


def test_override_config_moves_every_output_path_and_sets_the_inputs(tmp_path: Path):
    root = Path("/repo")
    namespace: dict[str, Any] = {
        "INTERMEDIATE": root / "output_data" / "intermediate" / "Venezuela",
        "INT_TRAINING": root
        / "output_data"
        / "intermediate"
        / "Venezuela"
        / "01_internal_training.csv",
        "REPORTS_DIR": root / "output_data" / "Venezuela" / "reports",
        "PREDICTIONS_DIR": root / "output_data" / "Venezuela" / "predictions",
        "FINAL_OUTPUT": root
        / "output_data"
        / "Venezuela"
        / "predictions"
        / "potential_sales_final.csv",
        "USE_ALTSCORE_DATAPLOR": False,
        "CLIENT_CHANNEL_COL": "pos_subchannel",
        "POS_CHANNEL_MAP": {"On Premise": "on_premise"},
        "CV_FOLDS": 5,
    }
    inputs = {**LOCAL_INPUTS, "priority_file": "p.csv"}
    spec = {
        "work_dir": str(tmp_path),
        "inputs": {k: str(tmp_path / "in" / Path(v).name) for k, v in inputs.items()},
        "client_channel_column": "pos_channel",
        "channel_map": {},
    }

    config = override_config(namespace, spec)

    assert config["INT_TRAINING"] == tmp_path / "intermediate" / "01_internal_training.csv"
    assert config["FINAL_OUTPUT"] == (
        tmp_path / "predictions" / "potential_sales_final.csv"
    )
    assert config["SALES_FILE"] == tmp_path / "in" / "ventas.csv"
    assert config["ALTSCORE_FILE"] == tmp_path / "in" / "altscore.parquet"
    assert config["USE_ALTSCORE_DATAPLOR"] is True
    assert config["CLIENT_CHANNEL_COL"] == "pos_channel"
    # No map for the bottler: the repo's own map stays
    assert config["POS_CHANNEL_MAP"] == {"On Premise": "on_premise"}
    assert config["CV_FOLDS"] == 5


def test_rebase_leaves_paths_outside_the_moved_folders():
    moves = {Path("/a/out"): Path("/w/out")}
    assert rebase(Path("/a/out/x/y.csv"), moves) == Path("/w/out/x/y.csv")
    assert rebase(Path("/a/in/z.csv"), moves) == Path("/a/in/z.csv")


# --- adapter against a small copy of the repo's layout ---------------------------

FAKE_CONFIG = """
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
INPUT_INTERNAL = ROOT / "input_data" / "internal" / "X"
SALES_FILE = INPUT_INTERNAL / "ventas.csv"
CLIENT_BASE = INPUT_INTERNAL / "clientes.csv"
MATCH_FILE = INPUT_INTERNAL / "datamatch.csv"
DATAPLOR_FILE = INPUT_INTERNAL / "dataplor.csv"
ALTSCORE_FILE = ROOT / "input_data" / "external" / "altscore.parquet"
USE_ALTSCORE_DATAPLOR = False
INTERMEDIATE = ROOT / "output_data" / "intermediate" / "X"
INT_TRAINING = INTERMEDIATE / "01_internal_training.csv"
REPORTS_DIR = ROOT / "output_data" / "X" / "reports"
PREDICTIONS_DIR = ROOT / "output_data" / "X" / "predictions"
FINAL_OUTPUT = PREDICTIONS_DIR / "potential_sales_final.csv"
CLIENT_CHANNEL_COL = "pos_subchannel"
POS_CHANNEL_MAP = {"On Premise": "on_premise"}
"""
# Each pipeline step records the config it saw; step 6 writes the predictions
FAKE_STEP = """
import json
from config import INTERMEDIATE, SALES_FILE, USE_ALTSCORE_DATAPLOR, CLIENT_CHANNEL_COL


def main():
    assert USE_ALTSCORE_DATAPLOR and SALES_FILE.is_file()
    (INTERMEDIATE / "{name}.json").write_text(
        json.dumps({{"channel": CLIENT_CHANNEL_COL}}), encoding="utf-8"
    )
"""
FAKE_REPORTS = """
from config import REPORTS_DIR


def main():
    (REPORTS_DIR / "model_summary.txt").write_text("spearman 0.6", encoding="utf-8")
    (REPORTS_DIR / "validation_report.png").write_bytes(b"png")
"""
FAKE_FINAL = """
from config import FINAL_OUTPUT


def main():
    FINAL_OUTPUT.write_text(
        "LocationID,predicted_grade,predicted_annual_physical_case\\n"
        "d1,Gold,120\\nd2,Iron,12\\n",
        encoding="utf-8",
    )
"""
# Like the real step 8: its two paths live in the script, not in config.py
FAKE_MERGE = """
import csv
from config import FINAL_OUTPUT, INPUT_INTERNAL, PREDICTIONS_DIR

PRIORITY_FILE = INPUT_INTERNAL / "Priority_Femsa_Mexico.csv"
OUTPUT_PATH = PREDICTIONS_DIR / "Prospeccion_Femsa_Mexico.csv"


def main():
    with open(FINAL_OUTPUT, encoding="utf-8") as f:
        preds = {r["LocationID"]: r for r in csv.DictReader(f)}
    with open(PRIORITY_FILE, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    with open(OUTPUT_PATH, "w", encoding="utf-8", newline="") as f:
        out = csv.writer(f)
        out.writerow(["dataplor_id", "dataplor_name", "predicted_grade",
                      "grade_confidence_pct", "predicted_monthly_physical_case"])
        for r in rows:
            p = preds.get(r["dataplor_id"], {})
            annual = p.get("predicted_annual_physical_case")
            out.writerow([r["dataplor_id"], r["dataplor_name"],
                          p.get("predicted_grade", ""), "80",
                          f"{float(annual) / 12:.2f}" if annual else ""])
"""


def _fake_repo(root: Path) -> Path:
    code = root / "code_base"
    code.mkdir(parents=True)
    (code / "config.py").write_text(FAKE_CONFIG, encoding="utf-8")
    for script in REQUIRED_FILES[1:-1]:
        body = FAKE_STEP.format(name=Path(script).stem)
        if script.startswith("5_"):
            body = FAKE_REPORTS
        if script.startswith("6_"):
            body = FAKE_FINAL
        (code / script).write_text(body, encoding="utf-8")
    (code / REQUIRED_FILES[-1]).write_text(FAKE_MERGE, encoding="utf-8")
    return root


def _inputs(folder: Path) -> dict[str, str]:
    folder.mkdir(parents=True)
    paths = {k: str(folder / Path(v).name) for k, v in LOCAL_INPUTS.items()}
    for path in paths.values():
        Path(path).write_text("pos_id\n1\n", encoding="utf-8")
    priority = folder / "priority.csv"
    priority.write_text(
        'dataplor_id,dataplor_name\nd1,"Bar, la esquina"\nd2,Kiosko\nd3,Sin dato\n',
        encoding="utf-8",
    )
    return {**paths, "priority_file": str(priority)}


def test_missing_repo_files_lists_what_the_run_needs(tmp_path: Path):
    adapter = SalesPrioritySubprocess(tmp_path / "nope", PROJECT_ROOT)
    assert adapter.missing_repo_files() == [str(tmp_path / "nope" / "code_base")]
    repo = _fake_repo(tmp_path / "repo")
    (repo / "code_base" / "4_model.py").unlink()
    assert SalesPrioritySubprocess(repo, PROJECT_ROOT).missing_repo_files() == [
        "4_model.py"
    ]


def test_runs_the_repo_with_this_run_paths_and_never_writes_inside_it(tmp_path: Path):
    repo = _fake_repo(tmp_path / "repo")
    adapter = SalesPrioritySubprocess(repo, PROJECT_ROOT, timeout_s=120)
    assert adapter.missing_repo_files() == []
    work = tmp_path / "run"

    result = adapter.run(
        SalesPriorityRun(
            inputs=_inputs(tmp_path / "inputs"),
            work_dir=str(work),
            client_channel_column="pos_channel",
            channel_map={"COMER & BEBER": "on_premise"},
            correlation_id="t-sp",
        )
    )

    assert result.deliverable == str(work / "predictions" / "sales_priority.csv")
    assert [Path(r).name for r in result.reports] == [
        "model_summary.txt",
        "validation_report.png",
    ]
    seen = json.loads(
        (work / "intermediate" / "1_internal_data_organizer.json").read_text("utf-8")
    )
    assert seen == {"channel": "pos_channel"}
    assert not (repo / "output_data").exists()  # the repo folder is never written

    staged = adapter.stage(
        result, str(tmp_path / "inputs" / "priority.csv"), tmp_path / "gold", "sp_x"
    )

    raw = (tmp_path / "gold" / "sp_x.csv").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and b"\r\n" in raw and b'"' not in raw
    assert "Bar - la esquina" in raw.decode("utf-8-sig")
    assert staged.priority_rows == 3 and staged.rows == 3
    assert staged.predicted_rows == 2 and staged.duplicated_ids == 0
    assert staged.grades == {"Gold": 1, "Iron": 1}
    assert [Path(f).name for f in staged.files] == [
        "sp_x.csv",
        "sp_x_model_summary.txt",
        "sp_x_validation_report.png",
    ]


def test_a_failing_repo_script_raises_with_its_error(tmp_path: Path):
    repo = _fake_repo(tmp_path / "repo")
    (repo / "code_base" / "4_model.py").write_text(
        "def main():\n    raise ValueError('modelo roto')\n", encoding="utf-8"
    )
    adapter = SalesPrioritySubprocess(repo, PROJECT_ROOT, timeout_s=120)
    with pytest.raises(RuntimeError, match="modelo roto"):
        adapter.run(
            SalesPriorityRun(
                inputs=_inputs(tmp_path / "inputs"),
                work_dir=str(tmp_path / "run"),
                client_channel_column="pos_channel",
                correlation_id="t-sp",
            )
        )


def test_columns_reads_a_semicolon_csv_as_one_column(tmp_path: Path):
    path = tmp_path / "x.csv"
    path.write_text("pos_id;avg_per_year\n1;2\n", encoding="utf-8")
    columns = SalesPrioritySubprocess(tmp_path, PROJECT_ROOT).columns(str(path))
    assert missing_columns(spec_for("sales_file"), columns) == [
        "pos_id",
        "avg_per_year",
        "avg_per_month",
    ]


# --- graph -----------------------------------------------------------------------


def _to_sales_priority(
    sales: FakeSalesPriority,
) -> tuple[Any, Any, dict[str, Any]]:
    """Prospects -> priorización -> gold package uploaded -> the sales question."""
    storage = FakeStorage()
    deps, *_ = make_deps(storage=storage)
    deps = dataclasses.replace(
        deps,
        sales_priority=sales,
        sales_priority_channels={"femsa": {"column": "pos_channel"}},
    )
    assert isinstance(deps.datasets, FakeDatasets)
    deps.datasets.files |= set(LOCAL_INPUTS.values())
    app = _to_front_datamatch(deps)
    run_resume(app, "t1", {"datamatch_file": DATAMATCH_FILE})  # prospects wait
    cli_resume(app, "t1", {"approved": True})  # prospects -> priorización question
    cli_resume(app, "t1", {"run": True})  # priorización sidecars wait
    cli_resume(app, "t1", {"approved": True})  # -> gold package waits
    view = cli_resume(app, "t1", {"approved": True})  # package up -> sales priority
    return app, deps, view


def test_sales_priority_is_asked_after_the_gold_package_and_can_be_skipped():
    app, _, view = _to_sales_priority(FakeSalesPriority())

    assert _kind(view) == "ask_sales_priority"
    steps = {s["step"]: s["status"] for s in view["steps"]}
    assert steps["upload_gold_package"] == "done"
    question = view["interrupt"]
    assert question["repo"]["ready"]
    assert [f["key"] for f in question["files"]] == [
        "sales_file",
        "clients_file",
        "datamatch_file",
        "dataplor_file",
        "altscore_file",
        "priority_file",
    ]
    defaults = question["defaults"]
    assert "dataplor_on_premise_priority_femsa_mexico_" in defaults["priority_file"]
    assert defaults["client_channel_column"] == "pos_channel"
    assert question["output_dir"].startswith(
        "prospecting-data/gold/ko/mx/femsa/prospecting-data/"
    ) and question["output_dir"].endswith("/sales_priority")

    done = cli_resume(app, "t1", {"run": False})

    steps = {s["step"]: s["status"] for s in done["steps"]}
    assert steps["build_lineage"] == "done"
    assert steps["run_sales_priority"] != "done"


def test_sales_priority_runs_and_uploads_to_the_gold_package_folder():
    sales = FakeSalesPriority()
    app, deps, _ = _to_sales_priority(sales)

    staged = cli_resume(app, "t1", {"run": True, **LOCAL_INPUTS})

    run = sales.runs[-1]
    assert run.client_channel_column == "pos_channel" and run.correlation_id == "t1"
    assert set(run.inputs) == {*LOCAL_INPUTS, "priority_file"}
    assert _kind(staged) == "confirm_layer_upload"
    pending = staged["interrupt"]
    assert pending["layer"] == "gold" and pending["qa"]["qa_ok"]
    prefix = pending["defaults"]["blob_prefix"]
    assert prefix.startswith("gold/ko/mx/femsa/prospecting-data/")
    assert prefix.endswith("/sales_priority")
    names = [Path(f).name for f in pending["files"]]
    assert any(n.startswith("sales_priority_femsa_mx_") and n.endswith(".csv") for n in names)
    assert any(n.endswith("_metadata.json") for n in names)
    metadata = deps.staging.metadata[-1]
    assert metadata["analisis"] == "sales_priority"
    assert metadata["POR VERIFICAR"]  # 1 of 6 prospects without prediction

    done = cli_resume(app, "t1", {"approved": True})

    steps = {s["step"]: s["status"] for s in done["steps"]}
    assert steps["upload_sales_priority"] == steps["build_lineage"] == "done"
    assert deps.storage.uploads[-1][2] == prefix


def test_sales_priority_does_not_run_without_its_repo():
    app, _, view = _to_sales_priority(FakeSalesPriority(missing=["4_model.py"]))
    assert not view["interrupt"]["repo"]["ready"]
    assert view["interrupt"]["defaults"]["run"] is False

    again = cli_resume(app, "t1", {"run": True, **LOCAL_INPUTS})

    assert _kind(again) == "ask_sales_priority"
    assert "4_model.py" in again["interrupt"]["errors"][0]


def test_sales_priority_asks_again_for_a_missing_file():
    sales = FakeSalesPriority()
    app, *_ = _to_sales_priority(sales)

    again = cli_resume(
        app, "t1", {"run": True, **LOCAL_INPUTS, "sales_file": "data/sp/otra.csv"}
    )

    assert _kind(again) == "ask_sales_priority"
    assert any("sales_file" in e for e in again["interrupt"]["errors"])
    assert not sales.runs


def test_sales_priority_asks_again_when_a_file_lacks_a_column():
    sales = FakeSalesPriority(absent={"avg_per_month"})
    app, *_ = _to_sales_priority(sales)

    again = cli_resume(app, "t1", {"run": True, **LOCAL_INPUTS})

    assert _kind(again) == "ask_sales_priority"
    assert any("avg_per_month" in e for e in again["interrupt"]["errors"])
    assert not sales.runs


def test_sales_priority_qa_stops_a_deliverable_with_client_data():
    app, *_ = _to_sales_priority(FakeSalesPriority(leak=True))

    failed = cli_resume(app, "t1", {"run": True, **LOCAL_INPUTS})

    assert failed["status"] == "failed" and "datos de clientes" in failed["error"]


def test_result_model_round_trips_the_runner_output(tmp_path: Path):
    result = SalesPriorityResult(
        deliverable="d.csv", predictions="p.csv", reports=[], log="l.txt"
    )
    assert SalesPriorityResult.model_validate(result.model_dump()) == result
