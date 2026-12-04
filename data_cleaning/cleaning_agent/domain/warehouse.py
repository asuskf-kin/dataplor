"""Production data-warehouse layout (user-defined; never invent other paths).

Layers: drop_zone -> bronze -> silver -> gold, in container ``prospecting-data`` by
default, with the run date (yyyymmdd) in every path, e.g.
``bronze/ko/ar/andina/dataplor/20261109/``. The local mirror uses the same relative path.
"""

import re
import unicodedata
from enum import StrEnum
from typing import Literal

DEFAULT_PATH_TEMPLATE = "{layer}/ko/{pais}/{bottler}/dataplor/{alcance}/{fecha}"

# Scope of a run (user, 2026-12-03): a folder with only a date made a teammate think
# a zone's client base was all of the bottler's clients. Zone + segment, never a word
# that could mean "everything".
SCOPE_PATTERN = r"[a-z0-9]+(?:_[a-z0-9]+)+"
VAGUE_SCOPE_WORDS = frozenset(
    {"all", "todos", "todo", "general", "clientes", "clients", "base", "datos", "data",
     "dataplor", "prueba", "test", "nuevo", "final"}
)


def scope_folder(value: str) -> str:
    """``"Coyoacán nocturnos"`` -> ``coyoacan_nocturnos``; rejects vague or one-word scopes."""
    plain = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    cleaned = re.sub(r"[^a-z0-9]+", "_", plain.lower()).strip("_")
    if not re.fullmatch(SCOPE_PATTERN, cleaned):
        raise ValueError(
            f"alcance {value!r}: zona y segmento en snake_case, p. ej. coyoacan_nocturnos"
        )
    if set(cleaned.split("_")) <= VAGUE_SCOPE_WORDS or cleaned.isdigit():
        raise ValueError(f"alcance {value!r} es ambiguo: di la zona y el segmento")
    return cleaned


class Layer(StrEnum):
    DROP_ZONE = "drop_zone"
    BRONZE = "bronze"
    SILVER = "silver"
    GOLD = "gold"


def folder(value: str) -> str:
    """Lowercase, spaces to underscores: blob paths are case-sensitive."""
    cleaned = "_".join(value.strip().lower().split())
    if not re.fullmatch(r"[a-z0-9_-]+", cleaned):
        raise ValueError(f"Cannot use {value!r} in a warehouse path")
    return cleaned


def layer_prefix(
    layer: Layer,
    country: str,
    bottler: str,
    run_date: str,
    template: str = DEFAULT_PATH_TEMPLATE,
    alcance: str = "",
) -> str:
    """``bronze/ko/ar/andina/dataplor/coyoacan_nocturnos/20261109`` for the run's country,
    bottler, scope and date. Runs started before the scope rule have none: the
    ``{alcance}`` folder is left out so their paths do not move."""
    if not re.fullmatch(r"\d{8}", run_date):
        raise ValueError("run_date must be yyyymmdd")
    if not alcance:
        template = template.replace("/{alcance}", "").replace("{alcance}/", "")
    return template.format(
        layer=layer.value,
        pais=folder(country),
        bottler=folder(bottler),
        fecha=run_date,
        alcance=scope_folder(alcance) if alcance else "",
    ).strip("/")


# Short tags for the silver file name: it says which PDVs survived (user, 2026-11-10),
# e.g. tradicional + on_premise -> "pdv_trad_on" (no modern, no off premise).
_CHANNEL_TAG = {"tradicional": "trad", "moderno": "mod"}
_PREMISE_TAG = {"on_premise": "on", "off_premise": "off", "ambos": "on_off"}


def pdv_label(channel: str | None, premise: str | None) -> str:
    """'pdv' plus the kept channel and premise; unknown values are left out, not guessed."""
    tags = [_CHANNEL_TAG.get(str(channel)), _PREMISE_TAG.get(str(premise))]
    return "_".join(["pdv", *(t for t in tags if t)])


# Bronze file for the Front (user, 2026-12-03): one format per run, chosen by the person.
# CSV is recommended because the Front's Dataplor step failed on a bronze parquet
# ('name' categorical in filter_rows_general_store) and worked on the same data as CSV;
# parquet stays available for very heavy files.
BronzeFormat = Literal["csv", "parquet"]
# CSV / parquet size of the same bronze (Femsa MX 20261202: 8.7 MB vs 1.7 MB)
CSV_TO_PARQUET_RATIO = 5.0
FRONT_PARQUET_WARNING = (
    "El paso de limpieza Dataplor del Front falló con un parquet de bronze "
    "(TypeError: unhashable type: 'list' en filter_rows_general_store) y funcionó con "
    "el mismo dato en CSV."
)


def recommend_bronze_format(
    parquet_bytes: int, parquet_above_csv_mb: float
) -> tuple[BronzeFormat, float]:
    """Recommended format and the estimated CSV size (MB) of a bronze parquet.

    CSV unless its estimated size is above ``parquet_above_csv_mb``: then the file is
    very heavy and parquet is recommended. The person always has the last word.
    """
    csv_mb = round(parquet_bytes * CSV_TO_PARQUET_RATIO / 2**20, 1)
    return ("parquet" if csv_mb > parquet_above_csv_mb else "csv"), csv_mb
