"""Prospecting maps of the gold package in the standardized format.

User, 2026-12-03: "para el mapa colores, estilo, vaya todo déjalo igual como esas
ejecuciones"; 2026-12-04: "formato estandarizado"). The page is the approved delivery map itself
(``assets/prospection_map_estandar.html``,
Leaflet + Esri Dark Gray, yellow hexagons by number of POIs, Kin sidebar); only its data
block and run constants are filled here, with the same schema as the approved map.

KO keeps hexagons only (user, 2026-12-03, DECISIONS): no point or
client coordinates are written into the KO page. The BOTTLER page carries points and the
bottler's clients.
"""

import json
import math
from pathlib import Path
from typing import Any

import h3
import polars as pl

from cleaning_agent.adapters.prospection_map import map_prospects
from cleaning_agent.domain.gold_package import (
    EXISTENCE,
    INSIDE,
    OUTSIDE,
    priority_label,
)
from cleaning_agent.domain.models import ClientColumns

TEMPLATE = Path(__file__).parent / "assets" / "prospection_map_estandar.html"
# H3 resolution of the standard hexagons (edge ~0.5 km)
MAP_RESOLUTION = 8
# The approved map's default hexagon breaks were 10/20/22/30/40 POIs for a maximum of 67 per cell:
# the same fractions of each run's maximum
BREAK_SHARES = (0.15, 0.30, 0.33, 0.45, 0.60)
LEVELS = ("high", "moderate", "low")
EXTRA_CATEGORIES = (
    ("prioridad", "Prioridad (área · existencia)"),
    ("area", "Área"),
    ("pop_density", "Densidad de población"),
    ("car_mobility", "Movilidad en auto"),
    ("walk_mobility", "Movilidad a pie"),
)
EXTRA_DISTANCES = (
    ("dist_to_main_road", "Distancia a vía principal"),
    ("dist_to_bus_stop", "Distancia a parada de bus"),
)
PRIORITY_LABELS = [
    priority_label(a, e)[1] for a in (INSIDE, OUTSIDE) for e in EXISTENCE
]


def _text(frame: pl.DataFrame, column: str) -> list[str]:
    if column not in frame.columns:
        return [""] * frame.height
    return [str(v).strip() for v in frame.get_column(column).cast(pl.Utf8).fill_null("").to_list()]


def _codes(values: list[str], order: list[str] | None = None) -> tuple[list[int], list[str]]:
    """Index codes into the unique values (fixed order first, then alphabetical)."""
    fixed = [v for v in (order or []) if v in set(values)]
    rest = sorted({v for v in values if v not in fixed})
    uniq = [*fixed, *rest]
    lookup = {v: i for i, v in enumerate(uniq)}
    return [lookup[v] for v in values], uniq


def _floats(frame: pl.DataFrame, column: str) -> list[float]:
    return [
        float(v) if v is not None else 0.0
        for v in frame.get_column(column).cast(pl.Float64, strict=False).to_list()
    ]


def default_breaks(max_count: int) -> list[int]:
    """Five increasing breaks within 1..max, in the approved map's proportions."""
    breaks: list[int] = []
    for share in BREAK_SHARES:
        value = max(1, round(max_count * share))
        if breaks and value <= breaks[-1]:
            value = breaks[-1] + 1
        breaks.append(value)
    return breaks


def initial_zoom(cells: list[list[list[float]]]) -> int:
    """Zoom that shows every hexagon whole: the approved map's 12 for its ~0.17° grid, same rule
    for any extent (a small zone, such as one borough, opens closer)."""
    lats = [p[0] for cell in cells for p in cell]
    lngs = [p[1] for cell in cells for p in cell]
    span = max(max(lats) - min(lats), max(lngs) - min(lngs), 1e-4)
    return max(5, min(15, math.floor(math.log2(360 / span)) + 1))


def _payload(
    prospects: pl.DataFrame,
    clients: pl.DataFrame,
    audience: str,
    columns: ClientColumns,
) -> tuple[dict[str, Any], dict[str, bool], list[int], int, list[float], int]:
    ko = audience == "ko"
    lats = [round(v, 5) for v in _floats(prospects, "latitude")]
    lngs = [round(v, 5) for v in _floats(prospects, "longitude")]
    cells_of = [h3.latlng_to_cell(a, b, MAP_RESOLUTION) for a, b in zip(lats, lngs, strict=True)]
    cell_index: dict[str, int] = {}
    for cell in cells_of:
        cell_index.setdefault(cell, len(cell_index))
    cells = [
        [[round(p[0], 6), round(p[1], 6)] for p in h3.cell_to_boundary(cell)]
        for cell in cell_index
    ]
    cats, u_cats = _codes(_text(prospects, "business_category"))
    cities, u_cities = _codes(_text(prospects, "city"))
    states, u_states = _codes(_text(prospects, "state"))
    chs, u_chs = _codes(_text(prospects, "channel_cat"))
    exists, u_exists = _codes(
        [v.lower() for v in _text(prospects, "probability_existence_cat")], list(LEVELS)
    )
    xcat = []
    for key, label in EXTRA_CATEGORIES:
        if key not in prospects.columns:
            continue
        order = PRIORITY_LABELS if key == "prioridad" else [INSIDE, OUTSIDE, *LEVELS]
        values = _text(prospects, key)
        if key != "prioridad":
            values = [v.lower() for v in values]
        codes, uniq = _codes(values, order)
        if len(uniq) < 2:
            continue  # a filter with one value filters nothing (e.g. every point "dentro")
        xcat.append({"key": key, "label": label, "codes": codes, "uniq": uniq})
    xnum = []
    for key, label in EXTRA_DISTANCES:
        if key not in prospects.columns:
            continue
        vals = [round(v) for v in _floats(prospects, key)]
        xnum.append({"key": key, "label": label, "vals": vals, "max": max(vals, default=0)})
    if ko:
        names = [f"POI {i + 1}" for i in range(prospects.height)]
    else:
        names = _text(prospects, "name")
    data: dict[str, Any] = {
        # KO: hexagons only, no coordinates of any point (user, 2026-12-03)
        "lats": [] if ko else lats,
        "lngs": [] if ko else lngs,
        "names": names,
        "addrs": [],
        "cats": cats,
        "u_cats": u_cats,
        "cities": cities,
        "u_cities": u_cities,
        "states": states,
        "u_states": u_states,
        "chs": chs,
        "u_chs": u_chs,
        "exists": exists,
        "u_exists": u_exists,
        "xcat": xcat,
        "xnum": xnum,
        "scores": [round(v, 3) for v in _floats(prospects, "weighted_combined_score")],
        "h3": [cell_index[c] for c in cells_of],
        "cells": cells,
        "cLats": [],
        "cLngs": [],
        "cNames": [],
    }
    with_clients = not ko and not clients.is_empty()
    if with_clients:
        data["cLats"] = [round(v, 5) for v in clients.get_column("_lat").to_list()]
        data["cLngs"] = [round(v, 5) for v in clients.get_column("_lon").to_list()]
        name_column = next((c for c in columns.reference if "name" in c.lower()), None)
        data["cNames"] = (
            _text(clients, name_column)
            if name_column
            else [f"Cliente {i + 1}" for i in range(clients.height)]
        )
    flags = {
        "cat": True,
        # A filter with a single value is not shown (user, 2026-12-04, Coyoacán: only
        # Ciudad de México and only On Premise); a run with several keeps them
        "city": len(u_cities) > 1,
        "state": len(u_states) > 1,
        "channel": len(u_chs) > 1,
        "exist": True,
        "grade": False,
        "match": False,
        "excl": False,
        "clients": with_clients,
        "ko": ko,
        "points": not ko,
    }
    counts: dict[int, int] = {}
    for code in data["h3"]:
        counts[code] = counts.get(code, 0) + 1
    max_count = max(counts.values(), default=1)
    center = [round(sum(lats) / len(lats), 5), round(sum(lngs) / len(lngs), 5)]
    return data, flags, default_breaks(max_count), max_count, center, initial_zoom(cells)


def _json(value: Any) -> str:
    # </script> inside a JSON string would close the tag: escape the slash
    return json.dumps(value, ensure_ascii=False).replace("</", "<\\/")


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _es(n: int) -> str:
    """1091 -> '1.091' (the standard number format)."""
    return f"{n:,}".replace(",", ".")


def render_standard_map(
    prospects: pl.DataFrame,
    clients: pl.DataFrame,
    title: str,
    audience: str,
    columns: ClientColumns,
) -> str:
    """The standard map page for ``audience`` ('ko' or 'bottler'), rows in CSV order."""
    if audience not in ("ko", "bottler"):
        raise ValueError(f"unknown audience {audience!r}")
    # Same points as before: a prospect without coordinates cannot be drawn, a point
    # without city takes its nearest neighbour's (prospection_map.map_prospects)
    prospects = map_prospects(prospects)
    if prospects.is_empty():
        raise ValueError("no prospects to draw")
    data, flags, breaks, max_count, center, zoom = _payload(
        prospects, clients, audience, columns
    )
    total = _es(prospects.height)
    sub = (
        f"Versión KO · solo hexágonos · {total} POIs"
        if audience == "ko"
        else f"Versión Bottler · {total} POIs"
    )
    page = TEMPLATE.read_text(encoding="utf-8")
    for marker, value in (
        ("__DATA__", _json(data)),
        ("__FLAGS__", _json(flags)),
        ("__BREAKS__", _json(breaks)),
        ("__MAX_VAL__", str(max_count)),
        ("__CENTER__", _json(center)),
        ("__ZOOM__", str(zoom)),
        ("__TITLE__", _escape(title)),
        ("__SUB__", _escape(sub)),
    ):
        if marker not in page:
            raise ValueError(f"map template has no {marker}")
        page = page.replace(marker, value)
    return page
