"""Orientation of the Front's Datamatch output: .c = Dataplor, .o = client base."""

import polars as pl

from cleaning_agent.application.graph.state import CleaningState
from cleaning_agent.application.graph.warehouse_nodes import non_beverage_to_remove
from cleaning_agent.domain.front_datamatch import (
    CLIENT_ID,
    CLIENT_SECTION,
    PROSPECT_ID,
    PROSPECT_SECTION,
    client_col,
    front_id,
    prospect_col,
)
from cleaning_agent.domain.models import FalseNegativesDecision


def test_dataplor_is_the_c_side_and_clients_the_o_side():
    assert PROSPECT_ID == "id.c" and prospect_col("name") == "name.c"
    assert CLIENT_ID == "id.o" and client_col("latitude") == "latitude.o"
    # In the Front JSON the Dataplor goes in "client" and the client base in "options"
    assert (PROSPECT_SECTION, CLIENT_SECTION) == ("client", "options")


def test_front_id_drops_the_float_suffix_the_front_adds():
    frame = pl.DataFrame({"id.o": ["1234567.0", " 98765 ", "A-10", None, "12.05"]})

    ids = frame.select(front_id("id.o")).get_column("id.o").to_list()

    # "12.05" is not a float-written integer: it stays as it is
    assert ids == ["1234567", "98765", "A-10", None, "12.05"]


# --- Categorías sin venta de bebidas fuera de los prospectos (2026-12-04) ----------


def test_non_beverage_categories_leave_only_when_the_person_says_so():
    review = {"non_beverage": [{"category": "cottage", "reason": "arriendo"}]}
    kept: CleaningState = {
        "prospection_qa": {"review": review, "remove_non_beverage": False}
    }
    removed: CleaningState = {
        "prospection_qa": {"review": review, "remove_non_beverage": True}
    }

    assert non_beverage_to_remove(kept) == {}
    assert non_beverage_to_remove(removed) == {"cottage": "arriendo"}


def test_the_decision_keeps_non_beverage_prospects_by_default():
    assert FalseNegativesDecision(remove=True).remove_non_beverage is False
