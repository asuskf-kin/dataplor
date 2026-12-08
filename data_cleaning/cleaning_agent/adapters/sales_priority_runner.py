"""Runs the growth potential scoring repo as it is, with this run's paths.

Started by ``adapters/sales_priority.py`` as
``python -m cleaning_agent.adapters.sales_priority_runner --spec <json>`` in its own
process: the repo's scripts print to stdout, import a module named ``config`` and keep
models in memory, so they must not share the agent's process.

The agent never edits the repo's files (same rule as priorización's YAML). Its
``config.py`` is executed into a fresh module, every path in it is pointed at this
run's work folder and inputs, and that module is registered as ``config`` before each
script is imported: Python looks in ``sys.modules`` before ``sys.path``, so the
scripts' ``from config import ...`` gets this run's values. ``8_merge_priority.py``
keeps its two paths in the script itself; they are set on the loaded module before
its ``main()`` runs.

The repo's own step 1 rewrites ``GRADE_TARGET_DIST`` in ``config.py`` with the grade
distribution of the training set (user, 2026-12-03). So step 1 runs, ``config.py`` is
read again with this run's values on top, step 1 runs again with it, and then steps
2-6 and 8: steps 4 and 5 calibrate the grades to this country's distribution.
"""

import argparse
import importlib.util
import json
import logging
import os
import sys
import types
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from cleaning_agent.domain.sales_priority import (
    CONFIG_MODULE,
    CONFIG_WRITER,
    MERGE_SCRIPT,
    PIPELINE_SCRIPTS,
)
from cleaning_agent.observability import get_logger

# Input key -> name of the config.py constant that holds its path
CONFIG_INPUTS = {
    "sales_file": "SALES_FILE",
    "clients_file": "CLIENT_BASE",
    "datamatch_file": "MATCH_FILE",
    "dataplor_file": "DATAPLOR_FILE",
    "altscore_file": "ALTSCORE_FILE",
}
# Output folders of config.py; every path below them moves to the work folder
OUTPUT_DIRS = {
    "INTERMEDIATE": "intermediate",
    "REPORTS_DIR": "reports",
    "PREDICTIONS_DIR": "predictions",
}
DELIVERABLE = "sales_priority.csv"


def rebase(value: Path, moves: Mapping[Path, Path]) -> Path:
    """``value`` moved from one of the old folders to its new one (else unchanged)."""
    for old, new in moves.items():
        if value == old or old in value.parents:
            return new / value.relative_to(old)
    return value


def override_config(
    namespace: dict[str, Any], spec: Mapping[str, Any]
) -> dict[str, Any]:
    """The repo's config values with this run's inputs, work folders and channels."""
    work = Path(spec["work_dir"])
    moves = {
        Path(namespace[name]): work / folder
        for name, folder in OUTPUT_DIRS.items()
        if isinstance(namespace.get(name), Path)
    }
    updated = {
        key: rebase(value, moves) if isinstance(value, Path) else value
        for key, value in namespace.items()
    }
    inputs: Mapping[str, str] = spec["inputs"]
    for key, constant in CONFIG_INPUTS.items():
        updated[constant] = Path(inputs[key])
    updated["INPUT_INTERNAL"] = Path(inputs["sales_file"]).parent
    updated["INPUT_EXTERNAL"] = Path(inputs["altscore_file"]).parent
    # Sales priority always runs with AltScore + Dataplor (user, 2026-12-03)
    updated["USE_ALTSCORE_DATAPLOR"] = True
    updated["CLIENT_CHANNEL_COL"] = spec["client_channel_column"]
    if spec.get("channel_map"):
        updated["POS_CHANNEL_MAP"] = dict(spec["channel_map"])
    return updated


def _load(path: Path, name: str) -> types.ModuleType:
    module_spec = importlib.util.spec_from_file_location(name, path)
    if module_spec is None or module_spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return module


def load_config(code_dir: Path, spec: Mapping[str, Any]) -> types.ModuleType:
    """The repo's own config.py, read as it is, with this run's values on top."""
    module = _load(code_dir / CONFIG_MODULE, "config")
    module.__dict__.update(override_config(module.__dict__, spec))
    return module


def run_script(
    code_dir: Path, script: str, overrides: Mapping[str, Any] | None = None
) -> None:
    module = _load(code_dir / script, f"sales_priority_{Path(script).stem}")
    for name, value in (overrides or {}).items():
        setattr(module, name, value)
    main = getattr(module, "main", None)
    if not callable(main):
        raise TypeError(f"{script} has no main()")
    main()


def activate_config(code_dir: Path, spec: Mapping[str, Any]) -> types.ModuleType:
    """config.py as it is on disk now, with this run's values, as module ``config``."""
    config = load_config(code_dir, spec)
    for folder in OUTPUT_DIRS:
        Path(getattr(config, folder)).mkdir(parents=True, exist_ok=True)
    sys.modules["config"] = config
    return config


def run(spec: Mapping[str, Any]) -> dict[str, Any]:
    log = get_logger(str(spec["correlation_id"]))
    code_dir = Path(spec["code_dir"])
    work = Path(spec["work_dir"])
    work.mkdir(parents=True, exist_ok=True)
    config = activate_config(code_dir, spec)
    # Relative writes of any script land in the work folder, never in the repo
    os.chdir(work)
    log.info("Sales priority: %s (writes GRADE_TARGET_DIST)", CONFIG_WRITER)
    run_script(code_dir, CONFIG_WRITER)
    # Read the distribution step 1 just wrote, then step 1 again with it (user rule)
    config = activate_config(code_dir, spec)
    log.info("Sales priority: GRADE_TARGET_DIST = %s", config.GRADE_TARGET_DIST)
    for script in PIPELINE_SCRIPTS:
        log.info("Sales priority: %s", script)
        run_script(code_dir, script)
    deliverable = Path(config.PREDICTIONS_DIR) / DELIVERABLE
    log.info("Sales priority: %s", MERGE_SCRIPT)
    run_script(
        code_dir,
        MERGE_SCRIPT,
        {
            "PRIORITY_FILE": Path(spec["inputs"]["priority_file"]),
            "OUTPUT_PATH": deliverable,
        },
    )
    reports = Path(config.REPORTS_DIR)
    return {
        "grade_target_dist": {
            str(k): float(v) for k, v in dict(config.GRADE_TARGET_DIST).items()
        },
        "deliverable": str(deliverable),
        "predictions": str(config.FINAL_OUTPUT),
        "reports": sorted(
            str(p) for p in reports.iterdir() if p.suffix in {".png", ".txt"}
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", required=True, type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    result = run(spec)
    Path(spec["result_file"]).write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main()
