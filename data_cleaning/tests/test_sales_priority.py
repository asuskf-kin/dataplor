"""Sales priority: last optional step (user, 2026-12-03). Domain, adapter and graph."""

import dataclasses
import json
from argparse import Namespace
from pathlib import Path
from typing import Any

import polars as pl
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
    DATAPLOR_COLUMNS,
    DISTANCE_COLUMN,
    FRONT_DATAMATCH,
    REQUIRED_FILES,
    SILVER_COLUMNS,
    AltscoreFormat,
    DatamatchFormat,
    DataplorFormat,
    InputSpec,
    SalesFormat,
    altscore_features,
    altscore_format,
    altscore_sources,
    build_datamatch,
    datamatch_format,
    dataplor_format,
    distance_summary,
    final_matches,
    front_matches,
    missing_columns,
    nearest_altscore,
    non_negative_sales,
    output_name,
    prepare_dataplor,
    prepare_priority,
    prepare_sales,
    priority_renames,
    required_columns,
    sales_format,
    sales_priority_qa,
    spec_for,
)
from cleaning_agent.entrypoints.cli import run_resume as cli_resume
from cleaning_agent.entrypoints.scoring_inputs import scoring_inputs_command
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
    spec = InputSpec(
        "x", "x", (".csv",), ("pos_id",), (("lat", "latitude"), ("lng", "longitude"))
    )
    assert missing_columns(spec, ["pos_id", "latitude", "lng"]) == []
    assert missing_columns(spec, ["lat"]) == ["pos_id", "lng|longitude"]


def test_the_client_base_also_needs_its_channel_column():
    spec = required_columns("clients_file", "pos_channel")
    assert missing_columns(spec, ["pos_id"]) == ["pos_channel"]
    # Sales come in 3 formats: only pos_id is common, the format decides the rest
    assert required_columns("sales_file", "pos_channel").columns == ("pos_id",)


def test_output_name_is_lowercase():
    assert (
        output_name("Andina", "AR", "20261203") == "sales_priority_andina_ar_20261203"
    )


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


# --- sales: processed, resumed or raw -> averages per client ---------------------


def test_sales_format_is_detected_from_the_columns():
    assert (
        sales_format(["pos_id", "avg_per_year", "avg_per_month"])
        is SalesFormat.PROCESSED
    )
    assert sales_format(["pos_id", "unit_cases_month", "unit_cases_year"]) is (
        SalesFormat.SUMMARY
    )
    assert sales_format(["pos_id", "product_id", "month_445", "unit_cases"]) is (
        SalesFormat.RAW
    )
    assert sales_format(["pos_id", "unit_cases"]) is None  # raw without a month


def test_raw_sales_sum_products_per_month_then_average_per_client():
    raw = pl.LazyFrame(
        {
            "pos_id": ["0000000012", "0000000012", "0000000012", "0000000034"],
            "product_id": ["a", "b", "a", "a"],
            "month_445": ["202410", "202410", "202411", "202410"],
            "unit_cases": [3.0, 1.0, 2.0, 5.0],
        }
    )
    out = prepare_sales(raw, SalesFormat.RAW).collect()
    # client 12: 4 in 202410 and 2 in 202411 -> 3 per month, 36 per year
    assert out.rows() == [("12", 36.0, 3.0), ("34", 60.0, 5.0)]
    assert out.columns == ["pos_id", "avg_per_year", "avg_per_month"]


def test_resumed_sales_are_renamed_and_annualised_by_twelve_months():
    resumed = pl.LazyFrame(
        {
            "pos_id": [7, 8],
            "num_months": [24, 24],
            "unit_cases_month": [10.0, 2.0],
            # Total over the 3 calendar years the 24 months touch: 8 months' worth
            "unit_cases_year": [80.0, 16.0],
        }
    )
    out = prepare_sales(resumed, SalesFormat.SUMMARY).collect()
    assert out.rows() == [("7", 120.0, 10.0), ("8", 24.0, 2.0)]


def test_processed_sales_keep_their_values():
    processed = pl.LazyFrame(
        {"pos_id": ["09"], "avg_per_year": ["100"], "avg_per_month": ["9"]}
    )
    out = prepare_sales(processed, SalesFormat.PROCESSED).collect()
    assert out.rows() == [("9", 100.0, 9.0)]


def test_adapter_prepares_a_raw_parquet_for_the_repo(tmp_path: Path):
    source = tmp_path / "ventas.parquet"
    pl.DataFrame(
        {
            "pos_id": ["0000000012", "0000000012"],
            "month_445": ["202410", "202411"],
            "unit_cases": [1.0, 3.0],
        }
    ).write_parquet(source)
    adapter = SalesPrioritySubprocess(tmp_path, PROJECT_ROOT)

    prepared = adapter.prepare_sales(str(source), tmp_path / "out" / "sales.csv")

    assert prepared.source_format == "crudo" and prepared.clients == 1
    text = (tmp_path / "out" / "sales.csv").read_text(encoding="utf-8")
    assert text.splitlines() == ["pos_id,avg_per_year,avg_per_month", "12,24.0,2.0"]


def test_clients_with_negative_sales_are_left_out_and_counted(tmp_path: Path):
    # Returns above purchases give a negative average: log1p(< -1) stops the repo
    source = tmp_path / "ventas.csv"
    source.write_text("pos_id,unit_cases_month\n1,5\n2,0\n3,-2.5\n", encoding="utf-8")
    target = tmp_path / "out" / "sales.csv"

    prepared = SalesPrioritySubprocess(tmp_path, PROJECT_ROOT).prepare_sales(
        str(source), target
    )

    assert (prepared.clients, prepared.dropped_negative) == (2, 1)
    assert target.read_text(encoding="utf-8").splitlines() == [
        "pos_id,avg_per_year,avg_per_month",
        "1,60.0,5.0",
        "2,0.0,0.0",
    ]


def test_only_negative_sales_are_cut():
    frame = pl.DataFrame({"avg_per_month": [1.0, 0.0, -3.0]})
    kept = frame.filter(non_negative_sales()).get_column("avg_per_month")
    assert kept.to_list() == [1.0, 0.0]


# --- datamatch, Dataplor and priorización -> the repo's layout --------------------


def _front() -> pl.LazyFrame:
    return pl.LazyFrame(
        {
            "id.c": ["000000011", "000000022", "000000033", "000000044"],
            "id.o": ["d1", "d2", None, "d1"],
            "total_score": ["0.9", "0.5", "0.95", "0.7"],
        }
    )


def test_front_matches_are_strictly_above_the_threshold_one_per_point():
    out = front_matches(_front(), 0.5).collect()
    # d2 is at 0.5 (not above); d1 keeps its best client (11, 0.9 over 44, 0.7)
    assert out.rows() == [("d1", "11")]


def test_every_dataplor_point_is_match_or_no_match_without_client():
    ids = pl.LazyFrame({"dataplor_id": ["d1", "d2", "d3"]})
    out = build_datamatch(ids, front_matches(_front(), 0.5)).collect()
    assert out.rows() == [
        ("d1", "11", "match"),
        ("d2", None, "no_match"),
        ("d3", None, "no_match"),
    ]


def test_a_final_datamatch_covers_every_dataplor_point():
    # One row per client, as Andina AR's: d1 twice, d3 not listed at all
    final = pl.LazyFrame(
        {
            "dataplor_id": ["d1", "d1", "d2", None],
            "pos_id": ["022", "011.0", "33", "44"],
            "match_no_match": ["match", "match", "no_match", "match"],
        }
    )
    ids = pl.LazyFrame({"dataplor_id": ["d1", "d2", "d3"]})
    assert final_matches(final).collect().rows() == [("d1", "11")]
    assert build_datamatch(ids, final_matches(final)).collect().rows() == [
        ("d1", "11", "match"),
        ("d2", None, "no_match"),
        ("d3", None, "no_match"),
    ]


# Buenos Aires (d1, next to client 11) and Cordoba (d2, no client around)
BA, CORDOBA = (-34.6037, -58.3816), (-31.4201, -64.1888)


def _silver() -> pl.LazyFrame:
    return pl.LazyFrame(
        {
            **{c: ["x", "y"] for c in SILVER_COLUMNS},
            "dataplor_id": ["d1", "d2"],
            "name": ["Bar A", "Bar B"],
            "address": ["Calle 1", "Calle 2"],
            "latitude": [str(BA[0]), str(CORDOBA[0])],
            "longitude": [str(BA[1]), str(CORDOBA[1])],
            "phone": ["1", "2"],  # not read by the repo: left out
        }
    )


# --- AltScore per client: each Dataplor point takes the nearest one -----------------


def _altscore_by_client() -> pl.DataFrame:
    # The run columns are not features
    return pl.DataFrame(
        {
            "pos_id": ["000000011", "000000012"],
            "visit_index_night": [0.4, 0.9],
            "run_date": ["2026-11-05", "2026-11-05"],
        }
    )


def _client_coords() -> pl.DataFrame:
    # Client 11 in Buenos Aires, 12 in Cordoba; 13 has AltScore-less coordinates
    return pl.DataFrame(
        {
            "pos_id": ["11", "0012", "13"],
            "lat": [str(BA[0]), str(CORDOBA[0]), "0"],
            "lng": [str(BA[1]), str(CORDOBA[1]), "0"],
        }
    )


def test_altscore_format_by_its_ids():
    assert altscore_format(["pos_id", "x"], 9, 10) is AltscoreFormat.POINTS
    assert altscore_format(["pos_id", "x"], 0, 10) is AltscoreFormat.CLIENTS
    assert altscore_format(["x"], 0, 10) is None


def test_altscore_goes_without_coordinates_or_run_columns():
    # With lat/lng the repo's step 2 builds stats on columns it does not have yet
    columns = ["pos_id", "lat", "longitude", "run_date", "visit_index_night"]
    assert altscore_features(columns) == ["visit_index_night"]


def test_altscore_rows_get_their_client_coordinates():
    sources = altscore_sources(_altscore_by_client(), _client_coords())
    assert sources.columns == ["lat", "lng", "visit_index_night"]
    assert sources.get_column("visit_index_night").to_list() == [0.4, 0.9]


def test_each_point_takes_the_nearest_altscore_with_its_dataplor_id():
    sources = altscore_sources(_altscore_by_client(), _client_coords())
    points = pl.DataFrame(
        {
            "dataplor_id": ["d1", "d2", "d3", "d4"],
            # d3 is ~1 km from client 11; d4 has no coordinates
            "lat": [BA[0], CORDOBA[0], BA[0] + 0.009, None],
            "lng": [BA[1], CORDOBA[1], BA[1], None],
        }
    )

    out = nearest_altscore(points, sources)

    assert out.columns == ["pos_id", DISTANCE_COLUMN, "visit_index_night"]
    assert out.select("pos_id", "visit_index_night").rows() == [
        ("d1", 0.4),
        ("d2", 0.9),
        ("d3", 0.4),
    ]
    distance = out.get_column(DISTANCE_COLUMN).to_list()
    assert distance[:2] == [0.0, 0.0] and 990 < distance[2] < 1010


def test_distance_summary_reports_quantiles():
    summary = distance_summary(pl.Series([0.0, 10.0, 20.0, 1000.0]))
    assert summary["max"] == 1000.0 and summary["p50"] in {10.0, 20.0}
    assert distance_summary(pl.Series([], dtype=pl.Float64)) == {}


def test_silver_dataplor_is_renamed_and_joined_to_the_datamatch():
    ids = pl.LazyFrame({"dataplor_id": ["d1", "d2"]})
    datamatch = build_datamatch(ids, front_matches(_front(), 0.5))
    assert dataplor_format(_silver().collect_schema().names()) is DataplorFormat.SILVER

    out = prepare_dataplor(_silver(), DataplorFormat.SILVER, datamatch).collect()

    assert out.columns == list(DATAPLOR_COLUMNS)
    kept = out.select("dataplor_id", "dataplor_name", "pos_id", "match_no_match")
    assert kept.rows() == [
        ("d1", "Bar A", "11", "match"),
        ("d2", "Bar B", None, "no_match"),
    ]


def test_priority_is_renamed_and_completed_keeping_its_rows():
    priority = pl.LazyFrame(
        {
            "dataplor_id": ["d2", "d1", "d9"],
            "name": ["Bar B", "Bar A", "Bar Z"],
            "latitude": ["1", "2", "3"],
            "longitude": ["4", "5", "6"],
        }
    )
    dataplor = pl.LazyFrame(
        {"dataplor_id": ["d1", "d2"], "dataplor_address": ["Calle 1", "Calle 2"]}
    )
    datamatch = pl.LazyFrame(
        {"dataplor_id": ["d1", "d2"], "match_no_match": ["match", "no_match"]}
    )
    assert priority_renames(priority.collect_schema().names()) == {
        "name": "dataplor_name",
        "latitude": "dataplor_latitude",
        "longitude": "dataplor_longitude",
    }

    out = prepare_priority(priority, dataplor, datamatch).collect()

    kept = out.select(
        "dataplor_id", "dataplor_name", "dataplor_address", "match_no_match"
    )
    assert kept.rows() == [
        ("d2", "Bar B", "Calle 2", "no_match"),
        ("d1", "Bar A", "Calle 1", "match"),
        ("d9", "Bar Z", None, "no_match"),
    ]


def test_datamatch_and_dataplor_formats_are_detected():
    assert datamatch_format(list(FRONT_DATAMATCH)) is DatamatchFormat.FRONT
    assert datamatch_format(["dataplor_id", "pos_id", "match_no_match"]) is (
        DatamatchFormat.FINAL
    )
    assert datamatch_format(["id.c", "id.o"]) is None
    assert dataplor_format(["dataplor_id", "name"]) is None


def test_adapter_prepares_the_inputs_and_checks_the_priority(tmp_path: Path):
    _front().collect().write_csv(tmp_path / "datamatch.csv")
    _silver().collect().write_csv(tmp_path / "dataplor.csv")
    as_given = {
        "dataplor_name": "name",
        "dataplor_latitude": "latitude",
        "dataplor_longitude": "longitude",
    }
    columns = [
        as_given.get(c, c)
        for c in spec_for("priority_file").columns
        if c not in ("dataplor_address", "match_no_match")
    ]
    pl.DataFrame(
        {c: ["d1", "d2"] if c == "dataplor_id" else ["v", "w"] for c in columns}
    ).write_csv(tmp_path / "priority.csv")
    # AltScore as Spark leaves it: a folder of part files, keyed by client
    (tmp_path / "altscore.parquet").mkdir()
    _altscore_by_client().write_parquet(
        tmp_path / "altscore.parquet" / "part-0.parquet"
    )
    pl.DataFrame(
        {
            "pos_id": ["000000011", "000000012"],
            "pos_name": ["private", "private"],
            "pos_latitude": [str(BA[0])] * 2,
            "pos_longitude": [str(BA[1])] * 2,
        }
    ).write_csv(tmp_path / "clientes.csv")
    adapter = SalesPrioritySubprocess(tmp_path, PROJECT_ROOT)
    files = {
        key: str(tmp_path / name)
        for key, name in (
            ("datamatch_file", "datamatch.csv"),
            ("dataplor_file", "dataplor.csv"),
            ("priority_file", "priority.csv"),
            ("altscore_file", "altscore.parquet"),
            ("clients_file", "clientes.csv"),
        )
    }
    assert adapter.exists(files["altscore_file"])
    assert adapter.columns(files["altscore_file"])[0] == "pos_id"

    prepared = adapter.prepare_inputs(files, tmp_path / "out", 0.5)

    assert (prepared.matches, prepared.no_matches) == (1, 1)
    # Both clients are in Buenos Aires: d2 (Cordoba, the no_match) still takes the
    # nearest one, and the AltScore pos_id is the dataplor_id
    assert prepared.altscore_format == "clientes"
    assert prepared.altscore_points == 2
    assert (prepared.prospects_no_match, prepared.prospects_with_altscore) == (1, 1)
    assert prepared.altscore_distance_m["max"] > 600_000
    stores = pl.read_parquet(prepared.altscore_file)
    assert stores.get_column("pos_id").to_list() == ["d1", "d2"]
    assert "pos_name" not in stores.columns
    assert prepared.priority_matched == 1  # d1 is a client: step 8 leaves it out
    assert prepared.priority_filled == ["dataplor_address", "match_no_match"]
    assert prepared.priority_file is not None
    header = Path(prepared.priority_file).read_text(encoding="utf-8").splitlines()[0]
    assert not missing_columns(spec_for("priority_file"), header.split(","))

    pl.DataFrame({"dataplor_id": ["d1"]}).write_csv(tmp_path / "priority.csv")
    with pytest.raises(ValueError, match="priority_file: faltan columnas"):
        adapter.prepare_inputs(files, tmp_path / "out", 0.5)


def _paste_scoring_inputs(repo: Path) -> None:
    """The files a person pastes in the scoring repo, as they come (not prepared)."""
    code = repo / "code_base"
    code.mkdir()
    for name in (*REQUIRED_FILES, "main.py"):
        (code / name).write_text("", encoding="utf-8")
    internal = repo / "input_data" / "internal" / "argentina"
    external = repo / "input_data" / "external" / "argentina"
    internal.mkdir(parents=True)
    external.mkdir(parents=True)
    _front().collect().write_csv(internal / "datamatch.csv")
    _silver().collect().write_csv(internal / "dataplor.csv")
    _altscore_by_client().write_parquet(external / "altscore.parquet")
    pl.DataFrame(
        {
            "pos_id": ["000000011", "000000012"],
            "pos_channel": ["On Premise", "Traditional"],
            "pos_latitude": [str(BA[0])] * 2,
            "pos_longitude": [str(BA[1])] * 2,
        }
    ).write_csv(internal / "clientes.csv")
    pl.DataFrame(
        {"pos_id": ["11", "12"], "avg_per_month": [5.0, -1.0], "avg_per_year": [60.0, -12.0]}
    ).write_csv(internal / "ventas.csv")


def test_adapter_prepares_the_inputs_without_a_priority(tmp_path: Path):
    """main.py (steps 1-7) has no priorización: the prospects are the Datamatch no_match."""
    _paste_scoring_inputs(tmp_path)
    internal = tmp_path / "input_data" / "internal" / "argentina"
    files = {
        "datamatch_file": str(internal / "datamatch.csv"),
        "dataplor_file": str(internal / "dataplor.csv"),
        "clients_file": str(internal / "clientes.csv"),
        "altscore_file": str(
            tmp_path / "input_data" / "external" / "argentina" / "altscore.parquet"
        ),
    }

    prepared = SalesPrioritySubprocess(tmp_path, PROJECT_ROOT).prepare_inputs(
        files, tmp_path / "out", 0.5
    )

    assert prepared.priority_file is None
    assert (prepared.priority_rows, prepared.priority_matched) == (0, 0)
    assert prepared.priority_filled == []
    assert (prepared.prospects_no_match, prepared.prospects_with_altscore) == (1, 1)
    assert not (tmp_path / "out" / "priority_prepared.csv").exists()


def test_scoring_inputs_command_prepares_the_pasted_files(tmp_path: Path):
    _paste_scoring_inputs(tmp_path)
    internal = tmp_path / "input_data" / "internal" / "argentina"
    external = tmp_path / "input_data" / "external" / "argentina"
    pasted = sorted(p.name for p in [*internal.iterdir(), *external.iterdir()])
    args = Namespace(
        pais="Argentina",
        ventas="ventas.csv",
        clientes="clientes.csv",
        datamatch="datamatch.csv",
        dataplor="dataplor.csv",
        altscore="altscore.parquet",
        canal_col="pos_channel",
        umbral=None,
        repo=str(tmp_path),
    )

    out = scoring_inputs_command(args)

    assert out["config_py"] == {
        "PAIS": "'argentina'",
        "SALES_FILE": 'INPUT_INTERNAL / "sales_prepared.csv"',
        "CLIENT_BASE": 'INPUT_INTERNAL / "clientes.csv"',
        "MATCH_FILE": 'INPUT_INTERNAL / "datamatch_prepared.csv"',
        "DATAPLOR_FILE": 'INPUT_INTERNAL / "dataplor_prepared.csv"',
        "ALTSCORE_FILE": 'INPUT_EXTERNAL / "altscore_prepared.parquet"',
    }
    # The pasted files stay as they were; the prepared ones sit beside them
    for name in pasted:
        assert (internal / name).exists() or (external / name).exists()
    assert (external / "altscore_prepared.parquet").is_file()
    assert not (internal / "altscore_prepared.parquet").exists()
    assert out["ventas"] == {"source_format": "procesado", "clients": 1, "dropped_negative": 1}
    assert (out["insumos"]["matches"], out["insumos"]["no_matches"]) == (1, 1)
    # Only counts and headers: no client row reaches the output
    assert "000000011" not in json.dumps(out)


def test_scoring_inputs_command_stops_without_the_scoring_repo(tmp_path: Path):
    args = Namespace(
        pais="argentina",
        ventas="v.csv",
        clientes="c.csv",
        datamatch="d.csv",
        dataplor="p.csv",
        altscore="a.parquet",
        canal_col=None,
        umbral=None,
        repo=str(tmp_path / "nope"),
    )
    with pytest.raises(SystemExit, match="git clone https://github.com/"):
        scoring_inputs_command(args)
    _paste_scoring_inputs(tmp_path)
    (tmp_path / "code_base" / "main.py").unlink()
    with pytest.raises(SystemExit, match="falta main.py"):
        scoring_inputs_command(Namespace(**{**vars(args), "repo": str(tmp_path)}))


def test_scoring_inputs_command_stops_on_a_missing_file_or_channel(tmp_path: Path):
    _paste_scoring_inputs(tmp_path)
    base = {
        "pais": "argentina",
        "ventas": "ventas.csv",
        "clientes": "clientes.csv",
        "datamatch": "datamatch.csv",
        "dataplor": "dataplor.csv",
        "altscore": "altscore.parquet",
        "canal_col": None,
        "umbral": None,
        "repo": str(tmp_path),
    }
    with pytest.raises(SystemExit, match="ventas_x.csv"):
        scoring_inputs_command(Namespace(**{**base, "ventas": "ventas_x.csv"}))
    with pytest.raises(SystemExit, match="pos_subchannel"):
        scoring_inputs_command(Namespace(**{**base, "canal_col": "pos_subchannel"}))
    with pytest.raises(SystemExit, match="entre 0 y 1"):
        scoring_inputs_command(Namespace(**{**base, "umbral": 1.5}))


def test_adapter_rejects_sales_in_no_known_format(tmp_path: Path):
    source = tmp_path / "ventas.csv"
    source.write_text("pos_id;monto\n1;2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="procesadas"):
        SalesPrioritySubprocess(tmp_path, PROJECT_ROOT).prepare_sales(
            str(source), tmp_path / "s.csv"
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

    assert (
        config["INT_TRAINING"] == tmp_path / "intermediate" / "01_internal_training.csv"
    )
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
GRADE_TARGET_DIST = {"Silver": 0.387, "Gold": 0.305, "Bronze": 0.234, "Iron": 0.074}
"""
# Each pipeline step records the config it saw; step 6 writes the predictions
FAKE_STEP = """
import json
from config import (
    CLIENT_CHANNEL_COL,
    GRADE_TARGET_DIST,
    INTERMEDIATE,
    SALES_FILE,
    USE_ALTSCORE_DATAPLOR,
)


def main():
    assert USE_ALTSCORE_DATAPLOR and SALES_FILE.is_file()
    (INTERMEDIATE / "{name}.json").write_text(
        json.dumps({{"channel": CLIENT_CHANNEL_COL, "grades": GRADE_TARGET_DIST}}),
        encoding="utf-8",
    )
"""
# Like the real step 1: rewrites GRADE_TARGET_DIST in config.py, and counts its runs
FAKE_STEP1 = """
import re
from pathlib import Path
from config import INTERMEDIATE

CONFIG_FILE = Path(__file__).parent / "config.py"


def main():
    runs = INTERMEDIATE / "step1_runs.txt"
    runs.write_text(str(int(runs.read_text()) + 1 if runs.exists() else 1))
    text = CONFIG_FILE.read_text(encoding="utf-8")
    line = 'GRADE_TARGET_DIST = {"Gold": 0.6, "Iron": 0.4}'
    CONFIG_FILE.write_text(
        re.sub(r"^GRADE_TARGET_DIST\\s*=.*$", line, text, flags=re.M), encoding="utf-8"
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
        if script.startswith("1_"):
            body = FAKE_STEP1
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
    seen = json.loads((work / "intermediate" / "4_model.json").read_text("utf-8"))
    # Step 1 ran twice; step 4 saw the distribution it wrote, not the repo's old one
    assert (work / "intermediate" / "step1_runs.txt").read_text() == "2"
    assert seen == {"channel": "pos_channel", "grades": {"Gold": 0.6, "Iron": 0.4}}
    assert result.grade_target_dist == {"Gold": 0.6, "Iron": 0.4}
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
    path.write_text("pos_id;pos_channel\n1;TRADICIONAL\n", encoding="utf-8")
    columns = SalesPrioritySubprocess(tmp_path, PROJECT_ROOT).columns(str(path))
    # The client base goes to the repo as it is: its pandas would not split it either
    assert missing_columns(
        required_columns("clients_file", "pos_channel"), columns
    ) == [
        "pos_id",
        "pos_channel",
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
    # The repo reads the prepared sales, not the file the person gave
    assert run.inputs["sales_file"].endswith("sales_prepared.csv")
    # ... and the datamatch, Dataplor and priorización in its layout
    assert run.inputs["datamatch_file"].endswith("datamatch_prepared.csv")
    assert run.inputs["dataplor_file"].endswith("dataplor_prepared.csv")
    assert run.inputs["priority_file"].endswith("priority_prepared.csv")
    assert set(run.inputs) == {*LOCAL_INPUTS, "priority_file"}
    assert _kind(staged) == "confirm_layer_upload"
    pending = staged["interrupt"]
    assert pending["layer"] == "gold" and pending["qa"]["qa_ok"]
    prefix = pending["defaults"]["blob_prefix"]
    assert prefix.startswith("gold/ko/mx/femsa/prospecting-data/")
    assert prefix.endswith("/sales_priority")
    names = [Path(f).name for f in pending["files"]]
    assert any(
        n.startswith("sales_priority_femsa_mx_") and n.endswith(".csv") for n in names
    )
    assert any(n.endswith("_metadata.json") for n in names)
    metadata = deps.staging.metadata[-1]
    assert metadata["analisis"] == "sales_priority"
    # Front datamatch without a threshold of its own: the Datamatch loop's
    assert metadata["insumos_preparados"]["umbral_datamatch"] == 0.5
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
    sales = FakeSalesPriority(absent={"pos_channel"})
    app, *_ = _to_sales_priority(sales)

    again = cli_resume(app, "t1", {"run": True, **LOCAL_INPUTS})

    assert _kind(again) == "ask_sales_priority"
    assert any("pos_channel" in e for e in again["interrupt"]["errors"])
    assert not sales.runs


def test_a_datamatch_in_no_known_format_is_asked_again():
    sales = FakeSalesPriority(inputs_error="datamatch_file: formato no reconocido")
    app, *_ = _to_sales_priority(sales)

    again = cli_resume(app, "t1", {"run": True, **LOCAL_INPUTS})

    assert _kind(again) == "ask_sales_priority"
    assert any(e.startswith("datamatch_file:") for e in again["interrupt"]["errors"])
    assert not sales.runs


def test_prospects_without_altscore_are_flagged_for_review():
    app, deps, _ = _to_sales_priority(FakeSalesPriority(prospects_with_altscore=2))

    cli_resume(app, "t1", {"run": True, **LOCAL_INPUTS})

    metadata = deps.staging.metadata[-1]
    assert metadata["insumos_preparados"]["altscore_distancia_m"]["p50"] == 40.0
    assert any(
        "4 prospectos no_match sin AltScore" in a for a in metadata["POR VERIFICAR"]
    )


def test_prospects_the_datamatch_calls_match_are_flagged_for_review():
    app, deps, _ = _to_sales_priority(FakeSalesPriority(priority_matched=4))

    cli_resume(app, "t1", {"run": True, **LOCAL_INPUTS, "datamatch_threshold": 0.7})

    metadata = deps.staging.metadata[-1]
    assert metadata["insumos_preparados"]["umbral_datamatch"] == 0.7
    assert any("son match en el Datamatch" in a for a in metadata["POR VERIFICAR"])


def test_sales_in_no_known_format_are_asked_again():
    sales = FakeSalesPriority(sales_format=None)
    app, *_ = _to_sales_priority(sales)

    again = cli_resume(app, "t1", {"run": True, **LOCAL_INPUTS})

    assert _kind(again) == "ask_sales_priority"
    assert any(e.startswith("sales_file:") for e in again["interrupt"]["errors"])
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
