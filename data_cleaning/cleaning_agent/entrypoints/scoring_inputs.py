"""Comando ``scoring-inputs``: lleva los archivos que la persona pegó en el repo de
scoring (growth potential) al formato que leen sus scripts, para correr su ``main.py``.

La persona pega ventas, clientes, datamatch y Dataplor en ``input_data/internal/<pais>``
y el AltScore en ``input_data/external/<pais>`` (carpetas que crea el ``config.py`` del
repo). Tal como llegan, ``main.py`` falla o puntúa casi nada: el AltScore viene por
cliente y con lat/lng, y el datamatch final trae solo los match (user, 2026-12-03). Este
comando escribe al lado ``*_prepared.*`` con las mismas reglas que el paso sales priority
del flujo, nunca pisa ni borra lo pegado e imprime solo conteos (nunca filas). Devuelve
las líneas de ``config.py`` que apuntan a los archivos preparados.
"""

import uuid
from argparse import Namespace
from pathlib import Path
from typing import Any

from cleaning_agent.observability import get_logger
from cleaning_agent.wiring import (
    datamatch_step_threshold,
    sales_priority_port,
    sales_priority_repo_url,
)

SALES_OUT = "sales_prepared.csv"
MAIN_SCRIPT = "main.py"


def _in(folder: Path, name: str) -> Path:
    path = Path(name)
    return path if path.is_absolute() else folder / path


def scoring_inputs_command(args: Namespace) -> dict[str, Any]:
    if args.umbral is not None and not 0 < args.umbral < 1:
        raise SystemExit("--umbral va entre 0 y 1")
    run_id = f"scoring-inputs-{args.pais.lower()}-{uuid.uuid4().hex[:8]}"
    log = get_logger(run_id)
    port = sales_priority_port(Path(args.repo).resolve() if args.repo else None)
    repo = Path(port.repo_dir())
    # Without the scoring repo (or with an incomplete copy) there is nothing to prepare for
    missing_code = port.missing_repo_files()
    if not missing_code and not (port.code_dir / MAIN_SCRIPT).is_file():
        missing_code = [MAIN_SCRIPT]
    if missing_code:
        raise SystemExit(
            f"No está el repo de scoring en {repo} (falta {', '.join(missing_code)}); "
            f"clónalo: git clone {sales_priority_repo_url()} {repo}"
        )
    pais = args.pais.lower()
    internal = repo / "input_data" / "internal" / pais
    external = repo / "input_data" / "external" / pais
    files = {
        "sales_file": _in(internal, args.ventas),
        "clients_file": _in(internal, args.clientes),
        "datamatch_file": _in(internal, args.datamatch),
        "dataplor_file": _in(internal, args.dataplor),
        "altscore_file": _in(external, args.altscore),
    }
    missing = [f"{key}: {path}" for key, path in files.items() if not port.exists(str(path))]
    if missing:
        raise SystemExit("Faltan archivos en el repo: " + "; ".join(missing))
    clients_columns = port.columns(str(files["clients_file"]))
    if args.canal_col and args.canal_col not in clients_columns:
        raise SystemExit(
            f"La base de clientes no tiene la columna de canal {args.canal_col!r} "
            "(CLIENT_CHANNEL_COL en config.py)"
        )
    log.info("Preparing scoring inputs in %s", repo)
    try:
        sales = port.prepare_sales(str(files["sales_file"]), internal / SALES_OUT)
        threshold = args.umbral or datamatch_step_threshold()
        prepared = port.prepare_inputs(
            {key: str(path) for key, path in files.items()}, internal, threshold
        )
    except ValueError as exc:
        # A format the prep does not know: the person fixes the file, nothing is half-run
        raise SystemExit(str(exc)) from exc
    # The repo reads the AltScore from the external folder (ALTSCORE_FILE)
    altscore = external / Path(prepared.altscore_file).name
    Path(prepared.altscore_file).replace(altscore)
    log.info("Scoring inputs ready: %s clients with sales", sales.clients)
    return {
        "run_id": run_id,
        "repo": str(repo),
        "pais": pais,
        "config_py": {
            "PAIS": repr(pais),
            "SALES_FILE": f'INPUT_INTERNAL / "{SALES_OUT}"',
            "CLIENT_BASE": f'INPUT_INTERNAL / "{files["clients_file"].name}"',
            "MATCH_FILE": f'INPUT_INTERNAL / "{Path(prepared.datamatch_file).name}"',
            "DATAPLOR_FILE": f'INPUT_INTERNAL / "{Path(prepared.dataplor_file).name}"',
            "ALTSCORE_FILE": f'INPUT_EXTERNAL / "{altscore.name}"',
        },
        "columnas_clientes": clients_columns,
        "ventas": sales.model_dump(exclude={"path"}),
        "insumos": prepared.model_dump(
            exclude={"datamatch_file", "dataplor_file", "priority_file", "altscore_file"}
        ),
    }
