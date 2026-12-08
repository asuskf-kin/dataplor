"""Day hours of a Dataplor that splits them into open / close (Chile, 2026-12-04)."""

from pathlib import Path

import polars as pl

from cleaning_agent.adapters.datamatch_steps import FileDatamatchSteps
from cleaning_agent.domain.cleaning.hours_filter import DAY_COLS, with_day_hours
from tests.test_datamatch_steps import BRAND


def _split_hours(**extra: list[str | None]) -> pl.DataFrame:
    days = {
        f"{d.removesuffix('_hours')}_{side}": ["09:00", None, " "]
        for d in DAY_COLS
        for side in ("open", "close")
    }
    return pl.DataFrame({"dataplor_id": ["d1", "d2", "d3"], **days, **extra})


def test_open_and_close_become_the_hours_text_priorizacion_reads():
    out = with_day_hours(
        _split_hours().with_columns(
            pl.Series("monday_close", ["23:00", "18:00", "18:00"])
        )
    )

    assert all(c in out.columns for c in DAY_COLS)
    # No open, or a blank one, is how Dataplor writes a day without hours
    assert out["monday_hours"].to_list() == [
        "09:00-23:00",
        "Not available",
        "Not available",
    ]


def test_an_export_that_already_has_hours_is_left_alone():
    df = pl.DataFrame(
        {
            "monday_hours": ["18:00-23:00"],
            "monday_open": ["01:00"],
            "monday_close": ["02:00"],
        }
    )

    assert with_day_hours(df)["monday_hours"].to_list() == ["18:00-23:00"]
    # Neither open/close nor hours: nothing to build
    assert with_day_hours(pl.DataFrame({"x": [1]})).columns == ["x"]


def test_prospects_carry_the_hours_when_silver_has_only_open_close(tmp_path: Path):
    _split_hours().write_csv(tmp_path / "cleaned.csv")
    pl.DataFrame({"id.c": ["c1"], "id.o": ["d3"]}).write_csv(tmp_path / "m1.csv")

    result = FileDatamatchSteps(tmp_path, BRAND).build_prospects(
        "cleaned.csv", ["m1.csv"], tmp_path / "gold/prospects.csv"
    )

    kept = pl.read_csv(result.file, infer_schema=False)
    assert kept["monday_hours"].to_list() == ["09:00-09:00", "Not available"]
