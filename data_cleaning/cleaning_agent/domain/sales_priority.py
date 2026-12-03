"""Sales priority: the inputs it needs, its output names and the QA of its deliverable.

Sales priority (growth potential scoring, its own repo) trains on the matched clients'
sales and predicts, for every prospect, a grade (Iron < Bronze < Silver < Gold) and
the physical cases it could sell per month. It is the last, optional step of the
flow (user, 2026-12-03): it runs only when its repo exists and every input file is
there; it never guesses a missing file.
"""

from dataclasses import dataclass
from typing import Any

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
        "Ventas por cliente (promedio anual y mensual de cajas físicas)",
        (".csv",),
        ("pos_id", "avg_per_year", "avg_per_month"),
    ),
    InputSpec(
        "clients_file",
        "Base de clientes del bottler (pos_id + canal)",
        (".csv",),
        ("pos_id",),
    ),
    InputSpec(
        "datamatch_file",
        "Datamatch final (match / no_match con pos_id)",
        (".csv",),
        ("dataplor_id", "pos_id", "match_no_match"),
    ),
    InputSpec(
        "dataplor_file",
        "Dataplor con match / no_match y atributos (popularidad, reseñas, horarios)",
        (".csv",),
        (
            "dataplor_id",
            "pos_id",
            "dataplor_name",
            "dataplor_address",
            "dataplor_latitude",
            "dataplor_longitude",
            "business_category",
            "match_no_match",
            "historical_popularity_scores",
            "historical_sentiment_scores",
            "number_of_reviews",
            *HOUR_COLUMNS,
        ),
    ),
    InputSpec(
        "altscore_file",
        "AltScore (visitas por horario; pos_id = dataplor_id)",
        (".parquet",),
        ("pos_id",),
        (("lat", "latitude"), ("lng", "longitude")),
    ),
    InputSpec(
        "priority_file",
        "Priorización (salida del paso 2) a la que se suman las predicciones",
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
CONFIG_MODULE = "config.py"
REQUIRED_FILES = (CONFIG_MODULE, *PIPELINE_SCRIPTS, MERGE_SCRIPT)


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
