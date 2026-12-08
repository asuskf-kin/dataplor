"""Pre-filter step that removes Dataplor categories which do not sell beverages."""

from collections import Counter
from pathlib import Path

import openpyxl
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from cleaning_agent.adapters.brand import KinBrand
from cleaning_agent.adapters.category_report import FileCategoryReport
from cleaning_agent.adapters.layer_staging import qa_html
from cleaning_agent.adapters.streaming import client_proximity as cp
from cleaning_agent.adapters.streaming.territory import get_logger
from cleaning_agent.application.graph.nodes import form_defaults
from cleaning_agent.domain.beverage_categories import (
    KEEP_CATEGORIES,
    NON_BEVERAGE_CATEGORIES,
    NON_BEVERAGE_MAIN_CATEGORIES,
    is_non_beverage,
    non_beverage_flags,
)
from cleaning_agent.domain.models import CleaningMode
from cleaning_agent.domain.modern_trade import is_modern_trade
from cleaning_agent.domain.qa import prefilter_qa
from cleaning_agent.settings import PROJECT_ROOT
from tests.fakes import make_deps

CLIENT_LAT, CLIENT_LON = -33.4500, -70.6500
BRAND = KinBrand(PROJECT_ROOT / ".claude/skills/brand-guidelines-kin/assets")


@pytest.mark.parametrize(
    ("main", "business"),
    [
        ("transportation_services", "bus_stop"),
        ("civil_society", "church"),
        ("home_services", "housing_complex"),
        ("automotive_services", "car_service"),
        ("healthcare", "doctor"),
        ("uncategorized", "vacation_rental"),
        ("retail", "clothing_store"),
        # A category never seen before in a non-beverage group still leaves
        ("professional_services", "brand_new_category"),
    ],
)
def test_non_beverage_points_leave(main, business):
    assert is_non_beverage(main, business)


@pytest.mark.parametrize(
    ("main", "business"),
    [
        ("dining", "restaurant"),
        ("bars", "pub"),
        ("convenience_and_grocery_stores", "grocery_store"),
        ("retail", "gas_station"),
        ("retail", "liquor_store"),
        ("travel", "hotel"),
        ("entertainment_and_recreation", "sports_club"),
        # Exceptions inside non-beverage groups
        ("healthcare", "pharmacy"),
        ("transportation_services", "rest_stop"),
        ("civil_society", "social_club"),
        # Unknown category in a mixed group stays: a doubtful point reaches the Front
        ("retail", "brand_new_category"),
        # Without business_category there is nothing to judge
        ("healthcare", None),
        (None, ""),
    ],
)
def test_beverage_or_doubtful_points_stay(main, business):
    assert not is_non_beverage(main, business)


def test_lists_do_not_contradict_each_other():
    assert not KEEP_CATEGORIES & NON_BEVERAGE_CATEGORIES
    assert "dining" not in NON_BEVERAGE_MAIN_CATEGORIES
    assert "bars" not in NON_BEVERAGE_MAIN_CATEGORIES


def test_flags_require_aligned_columns():
    assert non_beverage_flags(["healthcare", "dining"], ["doctor", "cafe"]) == [
        True,
        False,
    ]
    with pytest.raises(ValueError):
        non_beverage_flags(["healthcare"], ["doctor", "cafe"])


@pytest.fixture
def clients_csv(tmp_path: Path) -> Path:
    path = tmp_path / "clientes.csv"
    path.write_text(f"Coord_Y,Coord_X\n{CLIENT_LAT},{CLIENT_LON}\n", encoding="utf-8")
    return path


@pytest.fixture
def parquet_file(tmp_path: Path) -> Path:
    near_lat = str(CLIENT_LAT + 0.001)
    path = tmp_path / "part-00000.parquet"
    pq.write_table(
        pa.table(
            {
                "dataplor_id": ["bar", "church", "bus", "closed_doctor", "far_cafe"],
                "latitude": [near_lat, near_lat, near_lat, near_lat, "-20.0"],
                "longitude": [str(CLIENT_LON)] * 4 + ["-70.0"],
                "dataplor_status": ["active"] * 5,
                "open_closed_status": ["open", "open", "open", "closed", "open"],
                "main_category": [
                    "bars",
                    "civil_society",
                    "transportation_services",
                    "healthcare",
                    "dining",
                ],
                "business_category": ["pub", "church", "bus_stop", "doctor", "cafe"],
            }
        ),
        path,
    )
    return path


def _config(tmp_path, parquet_file, clients_csv, **changes) -> cp.ClientProximityConfig:
    options = {
        "parquet_files": [parquet_file],
        "clients_csv": clients_csv,
        "output_csv": tmp_path / "out" / "dataplor_cleaned.csv",
        "radius_m": 900,
        "batch_size": 2,
    }
    options.update(changes)
    return cp.ClientProximityConfig(**options)


def test_client_prefilter_removes_categories_before_the_radius(
    tmp_path, parquet_file, clients_csv
):
    by_category: Counter[str] = Counter()
    config = _config(tmp_path, parquet_file, clients_csv)

    counts = cp.filter_dataplor_by_client_proximity(
        config, get_logger("test-cid"), by_category
    )

    kept = pd.read_csv(config.output_csv, dtype=str)
    assert kept["dataplor_id"].tolist() == ["bar"]
    # The closed doctor counts once, as closed: status runs first
    assert counts == {
        "rows_read": 5,
        "invalid_coordinates": 0,
        "dropped_by_status": 1,
        "non_beverage_category": 2,
        "near_client": 1,
        "far_from_client": 1,
    }
    assert by_category == {"church": 1, "bus_stop": 1}
    qa = prefilter_qa(counts, rows_written=1, removed_by_category=dict(by_category))
    assert qa["qa_ok"]
    assert (
        qa["eliminadas_por_motivo"][
            "Categoría que no vende bebidas (business_category)"
        ]
        == 2
    )


def test_category_step_can_be_turned_off(tmp_path, parquet_file, clients_csv):
    config = _config(tmp_path, parquet_file, clients_csv, exclude_non_beverage=False)

    counts = cp.filter_dataplor_by_client_proximity(config, get_logger("test-cid"))

    assert counts["near_client"] == 3
    assert "non_beverage_category" not in counts


def test_prefilter_qa_flags_a_category_breakdown_that_does_not_add_up():
    counts = {"rows_read": 5, "non_beverage_category": 3, "near_client": 2}

    qa = prefilter_qa(counts, rows_written=2, removed_by_category={"church": 2})

    assert not qa["qa_ok"]
    assert qa["eliminadas_por_categoria"] == {"church": 2}


def test_qa_page_lists_the_removed_categories():
    qa = prefilter_qa(
        {"rows_read": 4, "non_beverage_category": 3, "near_client": 1},
        rows_written=1,
        removed_by_category={"bus_stop": 2, "church": 1},
    )

    page = qa_html({"qa": qa, "capa": "bronze", "archivo": "x.parquet"}, BRAND)

    assert "Categorías que no venden bebidas" in page
    assert "<code>bus_stop</code>" in page


# --- Canal moderno (corrida tradicional) ------------------------------------


@pytest.mark.parametrize(
    ("category", "chain_name", "chain_id", "expected"),
    [
        ("supermarket", None, None, True),
        ("shopping_center", "", "", True),
        ("pharmacy", "Farmacias Cruz Verde", None, True),
        ("gas_station", None, "12345", True),
        # Independent pharmacy, gas station or corner store stays
        ("pharmacy", None, None, False),
        ("gas_station", "  ", None, False),
        ("grocery_store", None, None, False),
        (None, None, None, False),
    ],
)
def test_modern_trade_rule(category, chain_name, chain_id, expected):
    assert is_modern_trade(category, chain_name, chain_id) is expected


@pytest.fixture
def chains_parquet(tmp_path: Path) -> Path:
    near_lat = str(CLIENT_LAT + 0.001)
    path = tmp_path / "part-chains.parquet"
    pq.write_table(
        pa.table(
            {
                "dataplor_id": ["corner", "super", "chain_pharmacy", "church"],
                "latitude": [near_lat] * 4,
                "longitude": [str(CLIENT_LON)] * 4,
                "dataplor_status": ["active"] * 4,
                "open_closed_status": ["open"] * 4,
                "main_category": [
                    "convenience_and_grocery_stores",
                    "retail",
                    "healthcare",
                    "civil_society",
                ],
                "business_category": [
                    "grocery_store",
                    "supermarket",
                    "pharmacy",
                    "church",
                ],
                "chain_name": [None, None, "Farmacias Ahumada", "Iglesia X"],
                # Numeric chain ids in some exports
                "chain_id": pa.array([None, None, 7, 9], pa.int64()),
            }
        ),
        path,
    )
    return path


def test_modern_trade_step_runs_after_the_category_step(
    tmp_path, chains_parquet, clients_csv
):
    modern: Counter[str] = Counter()
    config = _config(tmp_path, chains_parquet, clients_csv, exclude_modern_trade=True)

    counts = cp.filter_dataplor_by_client_proximity(
        config, get_logger("test-cid"), None, modern
    )

    kept = pd.read_csv(config.output_csv, dtype=str)
    assert kept["dataplor_id"].tolist() == ["corner"]
    # The church is a chain too, but leaves as non-beverage: counted once
    assert counts["non_beverage_category"] == 1
    assert counts["modern_trade"] == 2
    assert modern == {"supermarket": 1, "pharmacy": 1}
    qa = prefilter_qa(counts, rows_written=1, removed_modern=dict(modern))
    assert qa["qa_ok"]
    assert qa["eliminadas_canal_moderno"] == {"pharmacy": 1, "supermarket": 1}


def test_modern_trade_step_is_off_unless_asked(tmp_path, chains_parquet, clients_csv):
    config = _config(tmp_path, chains_parquet, clients_csv)

    counts = cp.filter_dataplor_by_client_proximity(config, get_logger("test-cid"))

    assert "modern_trade" not in counts
    assert counts["near_client"] == 3


@pytest.mark.parametrize(
    ("channel", "expected"), [("tradicional", True), ("moderno", False)]
)
def test_form_proposes_the_modern_trade_step_for_traditional_runs(channel, expected):
    deps, *_ = make_deps()
    state = {
        "country": "cl",
        "bottler": "embonor",
        "channel": channel,
        "premise": "ambos",
    }

    defaults = form_defaults(deps, state, CleaningMode.CLIENTES_BOTTLER)

    assert defaults["exclude_modern_trade"] is expected


# --- Excel KEEP / DISCARD de bronze -----------------------------------------


def test_category_excel_has_keep_and_discard_side_by_side(tmp_path):
    bronze = tmp_path / "bronze.parquet"
    pq.write_table(
        pa.table({"business_category": ["restaurant", "restaurant", "bar", None]}),
        bronze,
    )

    path = FileCategoryReport(BRAND).write(
        str(bronze),
        {"church": 5, "bus_stop": 9},
        {"supermarket": 2},
        tmp_path / "out" / "x_custom_bcat.xlsx",
        "CL · embonor",
    )

    wb = openpyxl.load_workbook(path)
    ws = wb["custom_bcat"]
    rows = list(ws.iter_rows(values_only=True))
    header = next(i for i, r in enumerate(rows) if r[1] == "business_category")
    assert rows[header - 1][1] == "KEEP" and rows[header - 1][5] == "DISCARD"
    assert rows[header + 1][1:4] == ("restaurant", 2, "Included")
    assert rows[header + 1][5:8] == ("bus_stop", 9, "Excluded")
    assert ("(sin categoría)", 1, "Included") in [r[1:4] for r in rows]
    modern = [r[1:4] for r in wb["Canal moderno"].iter_rows(values_only=True)]
    assert ("supermarket", 2, "Excluded") in modern
