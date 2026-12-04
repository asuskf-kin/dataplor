"""Datamatch is mandatory in prospección (user, 2026-12-02).

Prospección delivers the points the bottler does not serve yet: the Dataplor census
minus the bottler's client master (Datamatch, run by a person in the Kin Front). A run
without Datamatch still delivers the bottler's current clients, so it is not
prospección.

The old exception (``{"skip": true}`` at ``front_datamatch``, Bolivia/Embol 2026-11-11)
is kept so nobody's flow breaks, but it now needs an explicit confirmation and leaves a
developer alert everywhere the run is inspected: the interrupt, ``status`` /
``PROGRESS.md``, every upload confirmation, the lineage and the priorización sidecars.
The alert never goes into what the client receives (the gold package and its sidecars):
the user asked for no unnecessary alerts on client deliverables.
"""

from collections.abc import Mapping
from typing import Any, Literal

CONFIRM_FIELD = "confirm_no_prospection"
SKIP_ANSWER: dict[str, bool] = {"skip": True, CONFIRM_FIELD: True}

NO_DATAMATCH_ALERT = (
    "SIN DATAMATCH: esta corrida NO es prospección. Datamatch es obligatorio; sin él la "
    "salida incluye puntos que el bottler ya tiene como clientes (no se separaron "
    "match / no match). Aviso solo para el equipo: no va en los entregables del cliente."
)

UNCONFIRMED_SKIP = (
    f"{NO_DATAMATCH_ALERT} Para seguir sin Datamatch de todos modos, responde "
    f"{{\"skip\": true, \"{CONFIRM_FIELD}\": true}}; si no, corre Datamatch en el Front."
)

SkipRequest = Literal["confirmed", "unconfirmed", "none"]


def skip_request(answer: object) -> SkipRequest:
    """How an answer to ``front_datamatch`` asks to skip Datamatch, if it does."""
    if not isinstance(answer, Mapping) or answer.get("skip") is not True:
        return "none"
    return "confirmed" if answer.get(CONFIRM_FIELD) is True else "unconfirmed"


def without_datamatch(values: Mapping[str, Any]) -> bool:
    """True when Datamatch was skipped before any step: nothing separates clients.

    Skipping after one or more steps means "done" (the prospects exist), not this case.
    """
    return bool(values.get("datamatch_skipped")) and not values.get("datamatch_history")


def developer_alerts(values: Mapping[str, Any]) -> list[str]:
    """Alerts for whoever runs or inspects the run (never for client deliverables)."""
    return [NO_DATAMATCH_ALERT] if without_datamatch(values) else []
