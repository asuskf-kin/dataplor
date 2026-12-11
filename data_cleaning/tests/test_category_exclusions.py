"""Categories left out of every prospection, plus per-bottler additions (config category_exclusions)."""

from collections import Counter
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from pydantic import ValidationError

from cleaning_agent.adapters.streaming import client_proximity as cp
from cleaning_agent.adapters.streaming.territory import get_logger
from cleaning_agent.application.graph.nodes import form_defaults
from cleaning_agent.domain.category_exclusions import (
    excluded_categories_for,
    normalize_categories,
    normalize_category,
)
from cleaning_agent.domain.models import CleaningMode, ClientInputs
from cleaning_agent.domain.qa import prefilter_qa
from cleaning_agent.settings import CATEGORY_EXCLUSIONS, GENERAL_CATEGORY_EXCLUSIONS
from tests.fakes import make_deps

CLIENT_LAT, CLIENT_LON = -34.6, -58.4


def test_spaces_become_underscores_like_dataplor():
    assert normalize_category("  Night Club ") == "night_club"
    assert normalize_category("extended stay hotel") == "extended_stay_hotel"
    assert normalize_categories(["Hotel", "hotel", " ", "gym"]) == ["hotel", "gym"]


def test_general_list_applies_to_every_country_and_bottler():
    general = ["night club", "gym"]

    # User, 2026-12-11: "they should be general, not just for arg"
    for country, bottler in (("AR", "Andina"), ("cl", "embonor"), ("mx", "femsa")):
        assert excluded_categories_for(general, {}, country, bottler) == ["night_club", "gym"]


def test_bottler_additions_only_where_asked_and_on_top_of_general():
    by_bottler = {"ar": {"andina": ["Hotel", "gym"]}}

    assert excluded_categories_for(["gym"], by_bottler, "ar", "Andina") == ["gym", "hotel"]
    assert excluded_categories_for(["gym"], by_bottler, "ar", "embonor") == ["gym"]
    assert excluded_categories_for(["gym"], by_bottler, "cl", "andina") == ["gym"]
    assert excluded_categories_for([], {}, "cl", "embonor") == []


def test_config_carries_the_list_as_general():
    # User, 2026-12-09: 40 categories from the Andina AR feedback, typos fixed against the
    # AR Dataplor; 2026-12-11: general, with no bottler-only additions yet, plus 34 venues
    # that do not buy on their own (airports, cinemas, big theatres, stadiums, theme parks)
    # and 451 from the review of the cl/embonor gold (producers, suppliers, attractions...)
    assert len(GENERAL_CATEGORY_EXCLUSIONS) == 525
    assert len(set(GENERAL_CATEGORY_EXCLUSIONS)) == 525
    assert {"alcohol_manufacturer", "zoo", "bottled_water_supplier", "tourist_attraction",
            "wholesale_food_store"} <= set(GENERAL_CATEGORY_EXCLUSIONS)
    assert {"hotel", "gym", "night_club", "espresso_bar", "snack_bar"} <= set(
        GENERAL_CATEGORY_EXCLUSIONS
    )
    assert {"airport", "movie_theater", "stadium", "theme_park"} <= set(
        GENERAL_CATEGORY_EXCLUSIONS
    )
    # places that do sell stay (user, 2026-12-11: dinner_theater "is ok to keep it")
    assert not {"dinner_theater", "children_amusement_center", "video_arcade"} & set(
        GENERAL_CATEGORY_EXCLUSIONS
    )
    # and the review keeps (user, 2026-12-11: "keep pharmacy and cake_shop"), plus the
    # channels that sell food and drinks: liquor stores, clubs, catering, delivery
    assert not {"pharmacy", "cake_shop", "liquor_store", "sports_club", "social_club",
                "catering_service", "meal_delivery", "truck_stop"} & set(
        GENERAL_CATEGORY_EXCLUSIONS
    )
    assert all(" " not in c for c in GENERAL_CATEGORY_EXCLUSIONS)
    assert CATEGORY_EXCLUSIONS == {}
    for country, bottler in (("ar", "andina"), ("cl", "embonor"), ("mx", "femsa")):
        assert len(
            excluded_categories_for(
                GENERAL_CATEGORY_EXCLUSIONS, CATEGORY_EXCLUSIONS, country, bottler
            )
        ) == 525


@pytest.mark.parametrize(
    ("country", "bottler", "expected"),
    [
        ("ar", "Andina", ["night_club", "pub"]),
        ("cl", "embonor", ["night_club"]),
    ],
)
def test_form_proposes_general_plus_bottler_exclusions(country, bottler, expected):
    deps, *_ = make_deps()
    deps = type(deps)(
        **{
            **deps.__dict__,
            "general_category_exclusions": ["night club"],
            "category_exclusions": {"ar": {"andina": ["pub"]}},
        }
    )
    state = {"country": country, "bottler": bottler, "premise": "on_premise"}

    defaults = form_defaults(deps, state, CleaningMode.CLIENTES_BOTTLER)

    assert defaults["excluded_categories"] == expected


def test_form_answer_normalizes_the_categories(tmp_path: Path):
    answer = ClientInputs.model_validate(
        {
            "parquet": "data/raw/ar/andina/part-*.parquet",
            "clients_csv": "data/clientes.csv",
            "raw_csv": "data/raw/ar/andina/dataplor_cleaned.csv",
            "output_csv": "data/processed/ar/andina/out.csv",
            "excluded_categories": ["Ice Cream Shop", "ice_cream_shop", "pub"],
        }
    )

    assert answer.excluded_categories == ["ice_cream_shop", "pub"]


def test_form_answer_rejects_a_non_list():
    with pytest.raises(ValidationError):
        ClientInputs.model_validate(
            {
                "parquet": "data/raw/ar/andina/part-*.parquet",
                "clients_csv": "data/clientes.csv",
                "raw_csv": "data/raw/ar/andina/dataplor_cleaned.csv",
                "output_csv": "data/processed/ar/andina/out.csv",
                "excluded_categories": 5,
            }
        )


@pytest.fixture
def clients_csv(tmp_path: Path) -> Path:
    path = tmp_path / "clientes.csv"
    path.write_text(f"Coord_Y,Coord_X\n{CLIENT_LAT},{CLIENT_LON}\n", encoding="utf-8")
    return path


@pytest.fixture
def parquet_file(tmp_path: Path) -> Path:
    near = str(CLIENT_LAT + 0.001)
    path = tmp_path / "part-00000.parquet"
    pq.write_table(
        pa.table(
            {
                "dataplor_id": ["resto", "hotel", "club", "church", "kiosk"],
                "latitude": [near] * 5,
                "longitude": [str(CLIENT_LON)] * 5,
                "dataplor_status": ["active"] * 5,
                "open_closed_status": ["open"] * 5,
                "main_category": [
                    "dining",
                    "travel",
                    "bars",
                    "civil_society",
                    "retail",
                ],
                "business_category": [
                    "restaurant",
                    "hotel",
                    "night_club",
                    "church",
                    None,
                ],
            }
        ),
        path,
    )
    return path


def _config(tmp_path, parquet_file, clients_csv, excluded) -> cp.ClientProximityConfig:
    return cp.ClientProximityConfig(
        parquet_files=[parquet_file],
        clients_csv=clients_csv,
        output_csv=tmp_path / "out" / "dataplor_cleaned.csv",
        radius_m=900,
        batch_size=2,
        excluded_categories=frozenset(excluded),
    )


def test_prefilter_drops_the_excluded_categories(tmp_path, parquet_file, clients_csv):
    by_category: Counter[str] = Counter()
    config = _config(
        tmp_path, parquet_file, clients_csv, {"hotel", "night_club", "church"}
    )

    counts = cp.filter_dataplor_by_client_proximity(
        config, get_logger("test-cid"), by_category
    )

    kept = pd.read_csv(config.output_csv, dtype=str)
    assert kept["dataplor_id"].tolist() == ["resto", "kiosk"]
    # The church leaves as non-beverage first: each point counted for one reason
    assert counts["non_beverage_category"] == 1
    assert counts["excluded_category"] == 2
    assert by_category == {"church": 1, "hotel": 1, "night_club": 1}
    qa = prefilter_qa(counts, rows_written=2, removed_by_category=dict(by_category))
    assert qa["qa_ok"]
    assert (
        qa["eliminadas_por_motivo"][
            "Categoría excluida de la prospección (business_category)"
        ]
        == 2
    )


def test_no_list_removes_nothing(tmp_path, parquet_file, clients_csv):
    config = _config(tmp_path, parquet_file, clients_csv, set())

    counts = cp.filter_dataplor_by_client_proximity(config, get_logger("test-cid"))

    assert "excluded_category" not in counts
    assert counts["near_client"] == 4
