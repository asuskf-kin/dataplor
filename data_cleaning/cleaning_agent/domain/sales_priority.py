"""Sales priority: the inputs it needs, its output names and the QA of its deliverable.

Sales priority (growth potential scoring, its own repo) trains on the matched clients'
sales and predicts, for every prospect, a grade (Iron < Bronze < Silver < Gold) and
the physical cases it could sell per month. It is the last, optional step of the
flow (user, 2026-12-03): it runs only when its repo exists and every input file is
there; it never guesses a missing file.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import numpy as np
import polars as pl
from numpy.typing import NDArray
from scipy.spatial import cKDTree

from cleaning_agent.domain.front_datamatch import CLIENT_ID, PROSPECT_ID, front_id

# Prediction columns its merge step (8_merge_priority.py) adds to the priority file
PREDICTION_COLUMNS = (
    "predicted_grade",
    "grade_confidence_pct",
    "predicted_monthly_physical_case",
)
GRADES = ("Iron", "Bronze", "Silver", "Gold")
HOUR_COLUMNS = tuple(
    f"{day}_hours"
    for day in (
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    )
)
# Client data that must never reach the deliverable (it goes to gold)
CLIENT_COLUMNS = ("pos_id", "pos_name", "annual_physical_case", "monthly_physical_case")


@dataclass(frozen=True)
class InputSpec:
    """One input file: what it is, its format and the columns the repo reads."""

    key: str
    label: str
    suffixes: tuple[str, ...]
    columns: tuple[str, ...]
    # Groups where any one column is enough (e.g. lat or latitude)
    one_of: tuple[tuple[str, ...], ...] = ()


# Order = order of the question; columns = what the repo's scripts read from each file
INPUTS: tuple[InputSpec, ...] = (
    InputSpec(
        "sales_file",
        "Ventas por cliente (link o archivo): procesadas, resumidas o crudas por mes; "
        "el agente saca el promedio de cajas por mes y por año",
        (".csv", ".parquet"),
        ("pos_id",),
    ),
    InputSpec(
        "clients_file",
        "Base de clientes del bottler (pos_id + canal)",
        (".csv",),
        ("pos_id",),
    ),
    InputSpec(
        "datamatch_file",
        "Datamatch: el del Front (id.c, id.o, total_score; match = score > umbral) o "
        "el final del repo (dataplor_id, pos_id, match_no_match)",
        (".csv",),
        (),
    ),
    InputSpec(
        "dataplor_file",
        "Dataplor limpio (silver: name, address, latitude, longitude, popularidad, "
        "reseñas, horarios) o ya con las columnas dataplor_* del repo",
        (".csv",),
        (),
    ),
    InputSpec(
        "altscore_file",
        "AltScore enriched (.parquet, archivo o carpeta de Spark): por punto "
        "(pos_id = dataplor_id con lat/lng) o por cliente; el de clientes se lleva a "
        "cada punto de Dataplor desde el cliente más cercano",
        (".parquet",),
        ("pos_id",),
    ),
    InputSpec(
        "priority_file",
        "Priorización (salida del paso 2) a la que se suman las predicciones; "
        "name / latitude / longitude se renombran y address y match_no_match se "
        "completan desde el Dataplor y el Datamatch",
        (".csv",),
        (
            "dataplor_id",
            "dataplor_name",
            "dataplor_address",
            "dataplor_latitude",
            "dataplor_longitude",
            "business_category",
            *HOUR_COLUMNS,
            "match_no_match",
            "city",
            "number_of_reviews",
            "validity_score",
            "channel_cat",
            "historical_popularity_scores_in_last_6_months",
            "weighted_combined_score",
            "probability_existence_cat",
        ),
    ),
)
INPUT_KEYS = tuple(spec.key for spec in INPUTS)
# Inputs the agent prepares before the run: their columns are checked when prepared
PREPARED_INPUTS = (
    "sales_file",
    "datamatch_file",
    "dataplor_file",
    "altscore_file",
    "priority_file",
)
# Scripts of the repo the agent runs, in order. 7_build_map.py is left out: its map
# loads CARTO tiles from a CDN and the agent's maps never call an API (spec §2).
PIPELINE_SCRIPTS = (
    "1_internal_data_organizer.py",
    "2_external_data_organizer.py",
    "3_features_preparation.py",
    "4_model.py",
    "5_analysis_output.py",
    "6_final_output.py",
)
MERGE_SCRIPT = "8_merge_priority.py"
# Step 1 writes GRADE_TARGET_DIST into config.py: it runs once before the pipeline
# (which runs it again with the new config) so steps 4 and 5 read this country's
CONFIG_WRITER = PIPELINE_SCRIPTS[0]
CONFIG_MODULE = "config.py"
REQUIRED_FILES = (CONFIG_MODULE, *PIPELINE_SCRIPTS, MERGE_SCRIPT)


SALES_COLUMNS = ("pos_id", "avg_per_year", "avg_per_month")
MONTHS_PER_YEAR = 12
# Month column of a raw sales file: yyyymm (Andina AR: month_445 = "202410")
RAW_MONTH_COLUMNS = ("month_445", "month", "period", "yyyymm")


class SalesFormat(StrEnum):
    """How the person's sales file comes (user, 2026-12-03: "if the sales are processed
    good, otherwise ... the average of unit cases per month and per year")."""

    PROCESSED = "procesado"  # pos_id, avg_per_year, avg_per_month: used as is
    SUMMARY = "resumido"  # pos_id, unit_cases_month (unit_cases_year): renamed
    RAW = "crudo"  # pos_id x product x month with unit_cases: averaged


def sales_format(columns: list[str]) -> SalesFormat | None:
    have = set(columns)
    if have >= set(SALES_COLUMNS):
        return SalesFormat.PROCESSED
    if have >= {"pos_id", "unit_cases_month"}:
        return SalesFormat.SUMMARY
    if have >= {"pos_id", "unit_cases"} and have & set(RAW_MONTH_COLUMNS):
        return SalesFormat.RAW
    return None


SALES_FORMATS_HELP = (
    "ventas: procesadas (pos_id, avg_per_year, avg_per_month), resumidas "
    "(pos_id, unit_cases_month) o crudas por mes (pos_id, unit_cases y "
    + " | ".join(RAW_MONTH_COLUMNS)
    + " en aaaamm)"
)


def _pos_id() -> pl.Expr:
    return _pos_id_of("pos_id")


def normalised_pos_id(column: str) -> pl.Expr:
    """Client id as every input joins on it: text, no decimals, no leading zeros."""
    return _pos_id_of(column)


def _pos_id_of(column: str) -> pl.Expr:
    # Sales send 10 digits ("0123456789"), the client base 9: both join without zeros
    return (
        pl.col(column)
        .cast(pl.Utf8)
        .str.strip_chars()
        .str.replace(r"\.0+$", "")
        .str.strip_chars_start("0")
    )


def non_negative_sales() -> pl.Expr:
    """Last cut of the prepared sales (user, 2026-12-03: "just remove the negative of
    sales at the end"). Returns can exceed purchases (Andina: 152 of 68,288 with a
    negative month average); the repo models log1p(sales), NaN below -1, which stops
    its regressor. Zero stays. A null (only a processed file can bring one) is
    dropped too, since the comparison is never true for it."""
    return pl.col("avg_per_month") >= 0


def prepare_sales(frame: pl.LazyFrame, fmt: SalesFormat) -> pl.LazyFrame:
    """One row per client with its average physical cases per month and per year.

    Per year is the monthly average x 12, never the total over the calendar years the
    data touches: 24 months from 202410 to 202609 touch 3 years, and total / 3 gives
    8 months' worth (the resumed Andina file has that ratio). The monthly average is
    over the months the client bought, as in that file's ``num_months``.
    """
    if fmt is SalesFormat.PROCESSED:
        monthly = frame.select(
            _pos_id().alias("pos_id"),
            pl.col("avg_per_month").cast(pl.Float64),
            pl.col("avg_per_year").cast(pl.Float64),
        )
        return monthly.filter(pl.col("pos_id") != "").select(SALES_COLUMNS)
    if fmt is SalesFormat.SUMMARY:
        monthly = frame.select(
            _pos_id().alias("pos_id"),
            pl.col("unit_cases_month").cast(pl.Float64).alias("avg_per_month"),
        )
    else:
        month = next(
            c for c in RAW_MONTH_COLUMNS if c in frame.collect_schema().names()
        )
        monthly = (
            frame.select(
                _pos_id().alias("pos_id"),
                pl.col(month).cast(pl.Utf8).str.strip_chars().alias("month"),
                pl.col("unit_cases").cast(pl.Float64),
            )
            .group_by("pos_id", "month")
            .agg(pl.col("unit_cases").sum())
            .group_by("pos_id")
            .agg(pl.col("unit_cases").mean().alias("avg_per_month"))
        )
    return (
        monthly.filter(pl.col("pos_id") != "")
        .group_by("pos_id")
        .agg(pl.col("avg_per_month").sum())
        .with_columns((pl.col("avg_per_month") * MONTHS_PER_YEAR).alias("avg_per_year"))
        .select(SALES_COLUMNS)
        .sort("pos_id")
    )


# --- datamatch, Dataplor and priorización in the repo's layout -------------------
# (user, 2026-12-03: "make that step to prepare the other inputs as well")

MATCH, NO_MATCH = "match", "no_match"
DATAMATCH_COLUMNS = ("dataplor_id", "pos_id", "match_no_match")
# Datamatch as the Front leaves it: Dataplor side ".c", client side ".o"
# (front_datamatch.py); the id of a side is empty when there was no candidate
FRONT_DATAMATCH = (PROSPECT_ID, CLIENT_ID, "total_score")
# Cleaned Dataplor (silver) -> the names the repo reads
DATAPLOR_RENAMES = {
    "name": "dataplor_name",
    "address": "dataplor_address",
    "latitude": "dataplor_latitude",
    "longitude": "dataplor_longitude",
}
DATAPLOR_FEATURES = (
    "business_category",
    "historical_popularity_scores",
    "historical_sentiment_scores",
    "number_of_reviews",
    *HOUR_COLUMNS,
)
DATAPLOR_ATTRIBUTES = ("dataplor_id", *DATAPLOR_RENAMES.values(), *DATAPLOR_FEATURES)
DATAPLOR_COLUMNS = (*DATAPLOR_ATTRIBUTES, "pos_id", "match_no_match")
SILVER_COLUMNS = ("dataplor_id", *DATAPLOR_RENAMES, *DATAPLOR_FEATURES)
# Priorización -> the names its merge step (8_merge_priority.py) reads
PRIORITY_RENAMES = {
    "name": "dataplor_name",
    "latitude": "dataplor_latitude",
    "longitude": "dataplor_longitude",
}


class DatamatchFormat(StrEnum):
    FRONT = "front"  # id.c, id.o, total_score: matches decided with the threshold
    FINAL = "final"  # dataplor_id, pos_id, match_no_match: used as is


class DataplorFormat(StrEnum):
    SILVER = "silver"  # cleaned Dataplor: renamed to dataplor_*
    REPO = "repo"  # already in the repo's layout


DATAMATCH_FORMATS_HELP = (
    "datamatch: del Front ("
    + ", ".join(FRONT_DATAMATCH)
    + ") o final ("
    + ", ".join(DATAMATCH_COLUMNS)
    + ")"
)
DATAPLOR_FORMATS_HELP = (
    "dataplor: silver (" + ", ".join(SILVER_COLUMNS[:5]) + ", popularidad, reseñas, "
    "horarios) o con las columnas dataplor_* del repo"
)


def datamatch_format(columns: list[str]) -> DatamatchFormat | None:
    have = set(columns)
    if have >= set(DATAMATCH_COLUMNS):
        return DatamatchFormat.FINAL
    if have >= set(FRONT_DATAMATCH):
        return DatamatchFormat.FRONT
    return None


def dataplor_format(columns: list[str]) -> DataplorFormat | None:
    have = set(columns)
    if have >= set(DATAPLOR_ATTRIBUTES):
        return DataplorFormat.REPO
    if have >= set(SILVER_COLUMNS):
        return DataplorFormat.SILVER
    return None


def _dataplor_id() -> pl.Expr:
    return pl.col("dataplor_id").cast(pl.Utf8).str.strip_chars()


def front_matches(front: pl.LazyFrame, threshold: float) -> pl.LazyFrame:
    """dataplor_id -> pos_id of the Front pairs scored strictly above the threshold,
    the rule of the Datamatch loop (``matched_rows``). A Dataplor point two clients
    matched keeps the best scored one: the repo trains one row per point."""
    return (
        front.select(
            front_id(PROSPECT_ID).alias("dataplor_id"),
            _pos_id_of(CLIENT_ID).alias("pos_id"),
            pl.col("total_score").cast(pl.Float64, strict=False).alias("score"),
        )
        .filter(
            pl.col("score").is_not_null()
            & (pl.col("score") > threshold)
            & pl.col("dataplor_id").is_not_null()
            & (pl.col("dataplor_id") != "")
            & (pl.col("pos_id") != "")
        )
        .sort("score", descending=True)
        .unique("dataplor_id", keep="first")
        .drop("score")
    )


def build_datamatch(dataplor_ids: pl.LazyFrame, matches: pl.LazyFrame) -> pl.LazyFrame:
    """Every Dataplor point as match (with its client) or no_match (pos_id empty, as
    the repo asserts). The repo predicts only the no_match points."""
    return (
        dataplor_ids.select(_dataplor_id())
        .unique()
        .join(matches, on="dataplor_id", how="left")
        .with_columns(
            pl.when(pl.col("pos_id").is_not_null())
            .then(pl.lit(MATCH))
            .otherwise(pl.lit(NO_MATCH))
            .alias("match_no_match")
        )
        .select(DATAMATCH_COLUMNS)
        .sort("dataplor_id")
    )


def final_matches(frame: pl.LazyFrame) -> pl.LazyFrame:
    """dataplor_id -> pos_id of the match rows of a datamatch already in the repo's
    layout. It can list each client (Andina AR: one row per client, so a point twice
    and only matched points): the universe and the no_match come from the Dataplor
    file (``build_datamatch``), and a point two clients matched keeps one."""
    status = pl.col("match_no_match").cast(pl.Utf8).str.strip_chars()
    return (
        frame.filter(status == MATCH)
        .select(_dataplor_id(), _pos_id_of("pos_id").alias("pos_id"))
        .filter(
            pl.col("dataplor_id").is_not_null()
            & (pl.col("dataplor_id") != "")
            & pl.col("pos_id").is_not_null()
            & (pl.col("pos_id") != "")
        )
        .sort("dataplor_id", "pos_id")
        .unique("dataplor_id", keep="first")
    )


def prepare_dataplor(
    dataplor: pl.LazyFrame, fmt: DataplorFormat, datamatch: pl.LazyFrame
) -> pl.LazyFrame:
    """The Dataplor file the repo reads: dataplor_* names, its attributes, and the
    client (pos_id) and match / no_match of the Datamatch."""
    named = (
        dataplor if fmt is DataplorFormat.REPO else dataplor.rename(DATAPLOR_RENAMES)
    )
    return (
        named.select(DATAPLOR_ATTRIBUTES)
        .with_columns(_dataplor_id())
        .unique("dataplor_id", keep="first", maintain_order=True)
        .join(
            datamatch.select(DATAMATCH_COLUMNS),
            on="dataplor_id",
            how="left",
            maintain_order="left",
        )
        .with_columns(pl.col("match_no_match").fill_null(NO_MATCH))
        .select(DATAPLOR_COLUMNS)
    )


def priority_renames(columns: list[str]) -> dict[str, str]:
    """name / latitude / longitude -> dataplor_* when the file has no dataplor_* yet."""
    have = set(columns)
    return {
        old: new
        for old, new in PRIORITY_RENAMES.items()
        if old in have and new not in have
    }


def prepare_priority(
    priority: pl.LazyFrame, dataplor: pl.LazyFrame, datamatch: pl.LazyFrame
) -> pl.LazyFrame:
    """The priorización with the columns its merge step reads: names renamed, the
    address from the Dataplor and match / no_match from the Datamatch when missing.
    Rows and their order stay as they are."""
    columns = priority.collect_schema().names()
    frame = priority.rename(priority_renames(columns)).with_columns(_dataplor_id())
    if "dataplor_address" not in columns:
        frame = frame.join(
            dataplor.select("dataplor_id", "dataplor_address"),
            on="dataplor_id",
            how="left",
            maintain_order="left",
        )
    if "match_no_match" not in columns:
        frame = frame.join(
            datamatch.select("dataplor_id", "match_no_match"),
            on="dataplor_id",
            how="left",
            maintain_order="left",
        ).with_columns(pl.col("match_no_match").fill_null(NO_MATCH))
    return frame


# --- AltScore of the nearest point ---------------------------------------------------
# The repo reads AltScore with pos_id = dataplor_id: its rows are the stores it scores
# (user, 2026-12-03: "we should have pos_id in each altscore data, but that id should be
# the dataplor_id"). Andina AR's enriched file is keyed by client pos_id instead, so
# every Dataplor point takes the row of the closest client in it (user, 2026-12-03: "it
# should look to the closest point and use that data").

EARTH_RADIUS_M = 6_371_000.0
# Run columns of the enriched file: not features
ALTSCORE_META = ("pos_id", "model_version", "run_ts", "run_date")
LAT_COLUMNS = ("lat", "latitude")
LNG_COLUMNS = ("lng", "longitude")
CLIENT_LAT_COLUMNS = ("pos_latitude", "latitude", "lat")
CLIENT_LNG_COLUMNS = ("pos_longitude", "longitude", "lng", "lon")
DISTANCE_COLUMN = "altscore_distance_m"


class AltscoreFormat(StrEnum):
    POINTS = "puntos"  # pos_id = dataplor_id with its coordinates: used as is
    CLIENTS = "clientes"  # per client, no coordinates: nearest client to each point


def altscore_format(
    columns: list[str], ids_in_dataplor: int, rows: int
) -> AltscoreFormat | None:
    """By its ids, not its columns: per point when most of its pos_id are Dataplor ids,
    per client otherwise (Andina AR: 9-digit client ids, none in Dataplor)."""
    if "pos_id" not in columns:
        return None
    if rows and ids_in_dataplor / rows > 0.5:
        return AltscoreFormat.POINTS
    return AltscoreFormat.CLIENTS


def altscore_features(columns: list[str]) -> list[str]:
    """Columns that go to the repo besides pos_id. No coordinates: with lat/lng the
    repo's 2_external_data_organizer.py builds neighbourhood stats on columns that do
    not exist yet (LocationID, channel_type, rating) and stops; it takes each store's
    coordinates from the Dataplor file instead."""
    dropped = {*ALTSCORE_META, *LAT_COLUMNS, *LNG_COLUMNS}
    return [c for c in columns if c not in dropped]


def first_present(columns: list[str], candidates: tuple[str, ...]) -> str | None:
    return next((c for c in candidates if c in columns), None)


def _valid_coordinates() -> pl.Expr:
    return (
        pl.col("lat").is_not_null()
        & pl.col("lng").is_not_null()
        & pl.col("lat").is_between(-90, 90)
        & pl.col("lng").is_between(-180, 180)
    )


def altscore_sources(
    altscore: pl.DataFrame, client_coords: pl.DataFrame
) -> pl.DataFrame:
    """AltScore rows with the coordinates of their client (``client_coords``: pos_id,
    lat, lng). A client without coordinates cannot be the nearest of anything."""
    features = altscore_features(altscore.columns)
    coords = client_coords.with_columns(
        normalised_pos_id("pos_id"),
        pl.col("lat").cast(pl.Float64, strict=False),
        pl.col("lng").cast(pl.Float64, strict=False),
    ).unique("pos_id", keep="first")
    return (
        altscore.with_columns(normalised_pos_id("pos_id"))
        .unique("pos_id", keep="first")
        .join(coords, on="pos_id", how="inner")
        .filter(_valid_coordinates())
        .sort("pos_id")
        .select("lat", "lng", *features)
    )


def _unit_vectors(lat: pl.Series, lng: pl.Series) -> NDArray[np.float64]:
    phi = np.radians(lat.to_numpy().astype(np.float64))
    lam = np.radians(lng.to_numpy().astype(np.float64))
    return np.column_stack(
        (np.cos(phi) * np.cos(lam), np.cos(phi) * np.sin(lam), np.sin(phi))
    )


def nearest_altscore(points: pl.DataFrame, sources: pl.DataFrame) -> pl.DataFrame:
    """AltScore as the repo reads it: one row per Dataplor point with pos_id =
    dataplor_id, the features of the closest AltScore point and how far that is
    (``altscore_distance_m``, great-circle). Points without valid coordinates are left
    out: the repo cannot score them."""
    placed = points.with_columns(
        pl.col("lat").cast(pl.Float64, strict=False),
        pl.col("lng").cast(pl.Float64, strict=False),
    ).filter(_valid_coordinates())
    if placed.is_empty() or sources.is_empty():
        raise ValueError("no Dataplor point or AltScore row has coordinates")
    tree = cKDTree(_unit_vectors(sources.get_column("lat"), sources.get_column("lng")))
    chord, index = tree.query(
        _unit_vectors(placed.get_column("lat"), placed.get_column("lng")), k=1
    )
    # Chord on the unit sphere -> arc length on the Earth
    distance = 2 * EARTH_RADIUS_M * np.arcsin(np.clip(np.asarray(chord) / 2, 0, 1))
    features = sources.drop("lat", "lng")[np.asarray(index, dtype=np.int64)]
    return pl.concat(
        [
            placed.select(pl.col("dataplor_id").alias("pos_id")).with_columns(
                pl.Series(DISTANCE_COLUMN, np.round(distance, 1))
            ),
            features,
        ],
        how="horizontal",
    )


def distance_summary(distance: pl.Series) -> dict[str, float]:
    """Median, p90, p99 and max distance (m) to the AltScore point used."""
    if distance.is_empty():
        return {}
    return {
        name: round(float(distance.quantile(q, interpolation="nearest") or 0.0), 1)
        for name, q in (("p50", 0.5), ("p90", 0.9), ("p99", 0.99), ("max", 1.0))
    }


def spec_for(key: str) -> InputSpec:
    return next(spec for spec in INPUTS if spec.key == key)


def required_columns(key: str, channel_column: str | None = None) -> InputSpec:
    """The spec of one input; the client base also needs its channel column."""
    spec = spec_for(key)
    if key == "clients_file" and channel_column:
        return InputSpec(
            spec.key,
            spec.label,
            spec.suffixes,
            (*spec.columns, channel_column),
            spec.one_of,
        )
    return spec


def missing_columns(spec: InputSpec, present: list[str]) -> list[str]:
    """Columns the repo would fail on; ``a|b`` when any of a group is missing."""
    have = set(present)
    missing = [c for c in spec.columns if c not in have]
    missing += ["|".join(group) for group in spec.one_of if not have & set(group)]
    return missing


def output_name(bottler: str, country: str, fecha: str) -> str:
    """Deliverable name (lowercase, DWH rule), next to the gold package."""
    return f"sales_priority_{bottler}_{country}_{fecha}".lower()


def sales_priority_qa(
    priority_rows: int,
    output_rows: int,
    columns: list[str],
    predicted_rows: int,
    duplicated_ids: int,
    grades: dict[str, int],
) -> dict[str, Any]:
    """Checks of the deliverable before its metadata and upload are queued."""
    missing = [c for c in ("dataplor_id", *PREDICTION_COLUMNS) if c not in columns]
    leaked = [c for c in CLIENT_COLUMNS if c in columns]
    unknown_grades = sorted(g for g in grades if g not in GRADES)
    coverage = round(predicted_rows / output_rows * 100, 2) if output_rows else 0.0
    checks = [
        {
            "check": "La salida tiene prospectos",
            "ok": output_rows > 0,
            "detail": f"{output_rows:,} filas",
        },
        {
            "check": "La salida no tiene más filas que la priorización",
            "ok": output_rows <= priority_rows,
            "detail": f"{output_rows:,} de {priority_rows:,}",
        },
        {
            "check": "Trae dataplor_id y las columnas de predicción",
            "ok": not missing,
            "detail": "faltan: " + ", ".join(missing) if missing else "completas",
        },
        {
            "check": "Un prospecto por dataplor_id",
            "ok": duplicated_ids == 0,
            "detail": f"{duplicated_ids:,} repetidos",
        },
        {
            "check": "Hay prospectos con predicción",
            "ok": predicted_rows > 0,
            "detail": f"{predicted_rows:,} ({coverage}%)",
        },
        {
            "check": "Los grados son Iron, Bronze, Silver o Gold",
            "ok": not unknown_grades,
            "detail": ", ".join(unknown_grades) or "ok",
        },
        {
            "check": "No lleva datos de clientes (pos_id, ventas)",
            "ok": not leaked,
            "detail": ", ".join(leaked) or "ok",
        },
    ]
    return {
        "filas_leidas": priority_rows,
        "filas_conservadas": output_rows,
        "filas_eliminadas": priority_rows - output_rows,
        "pct_eliminado": round((priority_rows - output_rows) / priority_rows * 100, 2)
        if priority_rows
        else 0.0,
        # Step 8 keeps only no_match prospects with existence high or moderate
        "eliminadas_por_motivo": {
            "match o existencia baja (paso 8)": priority_rows - output_rows
        },
        "con_prediccion": predicted_rows,
        "pct_con_prediccion": coverage,
        "grados": dict(grades),
        "checks": checks,
        "qa_ok": all(c["ok"] for c in checks),
    }
