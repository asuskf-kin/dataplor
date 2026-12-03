"""SalesPriorityPort adapter: runs the growth potential scoring repo as it is.

That repo has no CLI and keeps its paths in ``code_base/config.py``, so it runs in a
child process (``sales_priority_runner``) that loads its scripts with this run's
paths, using this project's environment (pandas, scikit-learn, h3, matplotlib and
pyarrow are already here; the repo pins none). Its files are never edited.

Everything the repo writes stays in the run folder (``data/runs/<thread>/
sales_priority/``): its intermediate files carry the clients' sales and are never
uploaded. Only the deliverable (the priority file plus the predictions) and the
model reports go to the gold mirror, through ``stage``.
"""

import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

import polars as pl

from cleaning_agent.adapters.excel_csv import write_csv
from cleaning_agent.domain.models import (
    SalesPriorityResult,
    SalesPriorityRun,
    SalesPriorityStaged,
)
from cleaning_agent.domain.sales_priority import REQUIRED_FILES

logger = logging.getLogger(__name__)

MAX_ERROR_CHARS = 1500
RUNNER = "cleaning_agent.adapters.sales_priority_runner"


class SalesPriorityError(RuntimeError):
    pass


class SalesPrioritySubprocess:
    def __init__(
        self,
        repo_dir: Path,
        project_root: Path,
        timeout_s: float = 3600,
        code_dir: str = "code_base",
    ) -> None:
        self._repo_dir = repo_dir
        self.code_dir = repo_dir / code_dir
        self.project_root = project_root
        self.timeout_s = timeout_s

    def repo_dir(self) -> str:
        return str(self._repo_dir)

    def missing_repo_files(self) -> list[str]:
        if not self.code_dir.is_dir():
            return [str(self.code_dir)]
        return [name for name in REQUIRED_FILES if not (self.code_dir / name).is_file()]

    def _resolve(self, path: str) -> Path:
        # The child process runs in its work folder: every input must be absolute
        candidate = Path(path)
        return (
            candidate if candidate.is_absolute() else self.project_root / candidate
        ).resolve()

    def columns(self, path: str) -> list[str]:
        """Header as the repo's pandas reads it: Parquet schema, or a comma CSV (a ';'
        file shows up as one column, so its columns are reported missing)."""
        resolved = self._resolve(path)
        if resolved.suffix.lower() == ".parquet":
            return list(pl.read_parquet_schema(resolved))
        return (
            pl.scan_csv(resolved, infer_schema=False, encoding="utf8-lossy")
            .collect_schema()
            .names()
        )

    def run(self, run: SalesPriorityRun) -> SalesPriorityResult:
        work_dir = self._resolve(run.work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        spec_path = work_dir / "sales_priority_spec.json"
        result_path = work_dir / "sales_priority_result.json"
        result_path.unlink(missing_ok=True)
        spec = {
            "code_dir": str(self.code_dir.resolve()),
            "work_dir": str(work_dir),
            "inputs": {k: str(self._resolve(v)) for k, v in run.inputs.items()},
            "client_channel_column": run.client_channel_column,
            "channel_map": run.channel_map,
            "correlation_id": run.correlation_id,
            "result_file": str(result_path),
        }
        spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")
        log_path = work_dir / "sales_priority.log"
        logger.info(
            "[cid=%s] Running sales priority (%s)", run.correlation_id, self.code_dir
        )
        try:
            completed = subprocess.run(
                [sys.executable, "-m", RUNNER, "--spec", str(spec_path)],
                cwd=self.project_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_s,
                env={
                    **os.environ,
                    "PYTHONIOENCODING": "utf-8",
                    # The scripts draw with pyplot: no window, files only
                    "MPLBACKEND": "Agg",
                },
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise SalesPriorityError(
                f"Sales priority exceeded {self.timeout_s:.0f} s"
            ) from exc
        # Local only: the scripts print counts and model metrics, never uploaded
        log_path.write_text(
            f"{completed.stdout}\n--- stderr ---\n{completed.stderr}", encoding="utf-8"
        )
        if completed.returncode != 0 or not result_path.is_file():
            tail = (completed.stderr or completed.stdout)[-MAX_ERROR_CHARS:]
            raise SalesPriorityError(f"Sales priority failed:\n{tail}")
        outputs = json.loads(result_path.read_text(encoding="utf-8"))
        return SalesPriorityResult(
            deliverable=str(outputs["deliverable"]),
            predictions=str(outputs["predictions"]),
            reports=[str(r) for r in outputs["reports"]],
            log=str(log_path),
        )

    def stage(
        self,
        result: SalesPriorityResult,
        priority_file: str,
        target_dir: Path,
        name: str,
    ) -> SalesPriorityStaged:
        target_dir.mkdir(parents=True, exist_ok=True)
        frame = pl.read_csv(result.deliverable, infer_schema=False)
        deliverable = target_dir / f"{name}.csv"
        write_csv(frame, deliverable)  # BOM, comma, CRLF, no quoted field (user rule)
        reports = []
        for report in map(Path, result.reports):
            target = target_dir / f"{name}_{report.name}"
            shutil.copy2(report, target)
            reports.append(str(target))
        grades = (
            frame.get_column("predicted_grade").drop_nulls().value_counts()
            if "predicted_grade" in frame.columns
            else pl.DataFrame({"predicted_grade": [], "count": []})
        )
        predicted = (
            frame.filter(
                pl.col("predicted_monthly_physical_case").is_not_null()
                & (pl.col("predicted_monthly_physical_case") != "")
            ).height
            if "predicted_monthly_physical_case" in frame.columns
            else 0
        )
        ids = (
            frame.get_column("dataplor_id").n_unique()
            if "dataplor_id" in frame.columns
            else frame.height
        )
        priority_rows = (
            pl.scan_csv(self._resolve(priority_file), infer_schema=False)
            .select(pl.len())
            .collect()
            .item()
        )
        return SalesPriorityStaged(
            files=[str(deliverable), *reports],
            priority_rows=int(priority_rows),
            rows=frame.height,
            predicted_rows=predicted,
            duplicated_ids=frame.height - ids,
            grades={
                str(row["predicted_grade"]): int(row["count"])
                for row in grades.iter_rows(named=True)
            },
            columns=frame.columns,
        )
