"""Which side of the Front's Datamatch output is which (user, 2026-12-04).

The Front writes every input column twice, once per side, with a suffix:
``.c`` holds the possible prospects (the cleaned Dataplor, the JSON block ``client``) and
``.o`` holds the bottler's own clients (the client base, the JSON block ``options``).
Everything that reads a Front result names its columns through this module, so the
orientation lives in one place.
"""

import polars as pl

PROSPECT_SUFFIX = ".c"
CLIENT_SUFFIX = ".o"
# Front JSON blocks: the Dataplor goes in "client", the client base in "options"
PROSPECT_SECTION = "client"
CLIENT_SECTION = "options"


def prospect_col(name: str) -> str:
    """Front column of the Dataplor side, e.g. ``id`` -> ``id.c``."""
    return f"{name}{PROSPECT_SUFFIX}"


def client_col(name: str) -> str:
    """Front column of the client-base side, e.g. ``id`` -> ``id.o``."""
    return f"{name}{CLIENT_SUFFIX}"


PROSPECT_ID = prospect_col("id")
CLIENT_ID = client_col("id")

# The Front writes a numeric id as a float ("1234567.0"); the client base keeps it as
# the integer it is ("1234567"), so ids are compared without that trailing ".0"
_FLOAT_SUFFIX = r"\.0+$"


def front_id(column: str) -> pl.Expr:
    """An id column of the Front output as text, trimmed and without a float ``.0``."""
    return pl.col(column).cast(pl.Utf8).str.strip_chars().str.replace(_FLOAT_SUFFIX, "")
