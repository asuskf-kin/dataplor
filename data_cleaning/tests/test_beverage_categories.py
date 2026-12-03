"""Pre-filter step that removes Dataplor categories which do not sell beverages."""

from collections import Counter
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from cleaning_agent.adapters.brand import KinBrand
from cleaning_agent.adapters.layer_staging import qa_html
from cleaning_agent.adapters.streaming import client_proximity as cp
from cleaning_agent.adapters.streaming.territory import get_logger
from cleaning_agent.domain.beverage_categories import (
    KEEP_CATEGORIES,
    NON_BEVERAGE_CATEGORIES,
    NON_BEVERAGE_MAIN_CATEGORIES,
    is_non_beverage,
    non_beverage_flags,
)
from cleaning_agent.domain.qa import prefilter_qa
from cleaning_agent.settings import PROJECT_ROOT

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
