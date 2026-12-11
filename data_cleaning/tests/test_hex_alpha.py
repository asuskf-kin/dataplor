"""Opacity of the deck's hexagon map (gold package)."""

import pytest

from cleaning_agent.adapters.prospecting_deck import hex_alpha


@pytest.mark.parametrize("peak", range(1, 200))
def test_densest_cell_is_never_above_one(peak):
    # cl/embonor 2026-12-11: 0.8 * count / peak rounded to 1.0000000000000002
    assert hex_alpha(peak, peak) == 1.0


def test_opacity_grows_with_the_count():
    assert hex_alpha(0, 10) == pytest.approx(0.2)
    assert hex_alpha(5, 10) == pytest.approx(0.6)
