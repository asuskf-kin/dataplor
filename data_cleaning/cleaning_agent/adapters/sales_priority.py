"""SalesPriorityPort adapter: runs the growth potential scoring repo as it is.

That repo has no CLI and keeps its paths in ``code_base/config.py``, so it runs in a
child process (``sales_priority_runner``) that loads its scripts with this run's
paths, using this project's environment (pandas, scikit-learn, h3, matplotlib and
pyarrow are already here; the repo pins none). The agent never edits its files;
the repo's own step 1 rewrites GRADE_TARGET_DIST in its config.py (user, 2026-12-03).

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
from collections.abc import Mapping
from pathlib import Path

import polars as pl

from cleaning_agent.adapters.excel_csv import csv_separator, write_csv
from cleaning_agent.domain.models import (
    SalesInputsPrepared,
    SalesPrepared,
    SalesPriorityResult,
    SalesPriorityRun,
    SalesPriorityStaged,
)
from cleaning_agent.domain.sales_priority import (
    CLIENT_LAT_COLUMNS,
    CLIENT_LNG_COLUMNS,
    DATAMATCH_FORMATS_HELP,
    DATAPLOR_FORMATS_HELP,
    DISTANCE_COLUMN,
    MATCH,
    NO_MATCH,
    REQUIRED_FILES,
    SALES_FORMATS_HELP,
    AltscoreFormat,
    DatamatchFormat,
    altscore_features,
    altscore_format,
    altscore_sources,
    build_datamatch,
    datamatch_format,
    dataplor_format,
    distance_summary,
    final_matches,
    first_present,
    front_matches,
    missing_columns,
    nearest_altscore,
    non_negative_sales,
    prepare_dataplor,
    prepare_priority,
    prepare_sales,
    priority_renames,
    sales_format,
    spec_for,
)

logger = logging.getLogger(__name__)

MAX_ERROR_CHARS = 1500
RUNNER = "cleaning_agent.adapters.sales_priority_runner"


class SalesPriorityError(RuntimeError):
    pass


def _is_parquet_folder(path: Path) -> bool:
    return path.is_dir() and any(path.glob("*.parquet"))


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

    def exists(self, path: str) -> bool:
        resolved = self._resolve(path)
        return resolved.is_file() or _is_parquet_folder(resolved)

    def columns(self, path: str) -> list[str]:
        """Header as the repo's pandas reads it: Parquet schema, or a comma CSV (a ';'
        file shows up as one column, so its columns are reported missing)."""
        resolved = self._resolve(path)
        if resolved.suffix.lower() == ".parquet":
            return self._scan(resolved).collect_schema().names()
        return (
            pl.scan_csv(resolved, infer_schema=False, encoding="utf8-lossy")
            .collect_schema()
            .names()
        )

    def _scan(self, path: Path) -> pl.LazyFrame:
        if _is_parquet_folder(path):
            # Spark writes a folder of part files (the enriched AltScore from ko-db)
            return pl.scan_parquet(path / "*.parquet")
        if path.suffix.lower() == ".parquet":
            return pl.scan_parquet(path)
        return pl.scan_csv(
            path,
            infer_schema=False,
            separator=csv_separator(path),
            encoding="utf8-lossy",
        )

    def prepare_sales(self, source: str, target: Path) -> SalesPrepared:
        resolved = self._resolve(source)
        frame = self._scan(resolved)
        fmt = sales_format(frame.collect_schema().names())
        if fmt is None:
            raise ValueError(f"formato de ventas no reconocido; {SALES_FORMATS_HELP}")
        # Streaming: the raw Andina file has 32M rows (pos_id x product x month)
        every = prepare_sales(frame, fmt).collect(engine="streaming")
        prepared = every.filter(non_negative_sales())
        target.parent.mkdir(parents=True, exist_ok=True)
        # Intermediate the repo reads with pandas (latin-1): no BOM, never uploaded
        prepared.write_csv(target)
        dropped = every.height - prepared.height
        logger.info(
            "Sales prepared from a %s file: %s clients (%s with negative sales left out)",
            fmt.value,
            prepared.height,
            dropped,
        )
        return SalesPrepared(
            path=str(target),
            source_format=fmt.value,
            clients=prepared.height,
            dropped_negative=dropped,
        )

    def prepare_inputs(
        self,
        files: Mapping[str, str],
        target_dir: Path,
        threshold: float,
    ) -> SalesInputsPrepared:
        dm_frame = self._scan(self._resolve(files["datamatch_file"]))
        dm_format = datamatch_format(dm_frame.collect_schema().names())
        if dm_format is None:
            raise ValueError(
                f"datamatch_file: formato no reconocido; {DATAMATCH_FORMATS_HELP}"
            )
        dp_frame = self._scan(self._resolve(files["dataplor_file"]))
        dp_format = dataplor_format(dp_frame.collect_schema().names())
        if dp_format is None:
            raise ValueError(
                f"dataplor_file: formato no reconocido; {DATAPLOR_FORMATS_HELP}"
            )
        if dm_format is DatamatchFormat.FRONT:
            # The universe is every cleaned Dataplor point: the rest are no_match
            matches = build_datamatch(
                dp_frame.select("dataplor_id"), front_matches(dm_frame, threshold)
            )
        else:
            matches = build_datamatch(
                dp_frame.select("dataplor_id"), final_matches(dm_frame)
            )
        datamatch_out = matches.collect()
        dataplor_out = prepare_dataplor(
            dp_frame, dp_format, datamatch_out.lazy()
        ).collect()
        # The priorización is only for step 8: main.py (steps 1-7) runs without it
        priority_source = files.get("priority_file")
        priority_out: pl.DataFrame | None = None
        pr_columns: list[str] = []
        if priority_source:
            pr_frame = self._scan(self._resolve(priority_source))
            pr_columns = pr_frame.collect_schema().names()
            priority_out = prepare_priority(
                pr_frame, dataplor_out.lazy(), datamatch_out.lazy()
            ).collect()
            missing = missing_columns(spec_for("priority_file"), priority_out.columns)
            if missing:
                raise ValueError(
                    "priority_file: faltan columnas aun preparado: " + ", ".join(missing)
                )
        altscore_out, alt_format = self._altscore(
            files["altscore_file"], files["clients_file"], dataplor_out
        )
        target_dir.mkdir(parents=True, exist_ok=True)
        paths = {
            "datamatch": target_dir / "datamatch_prepared.csv",
            "dataplor": target_dir / "dataplor_prepared.csv",
        }
        altscore_path = str(target_dir / "altscore_prepared.parquet")
        altscore_out.write_parquet(altscore_path)
        store_ids = altscore_out.get_column("pos_id")
        distances = (
            distance_summary(altscore_out.get_column(DISTANCE_COLUMN))
            if DISTANCE_COLUMN in altscore_out.columns
            else {}
        )
        # Prospects: the priorización's no_match points, or without it every no_match
        # point of the Datamatch (what main.py scores)
        prospects = (
            (priority_out if priority_out is not None else datamatch_out)
            .filter(pl.col("match_no_match") == NO_MATCH)
            .get_column("dataplor_id")
        )
        # Intermediates the repo reads with pandas: no BOM, never uploaded
        datamatch_out.write_csv(paths["datamatch"])
        dataplor_out.write_csv(paths["dataplor"])
        priority_path: str | None = None
        matched = 0
        if priority_out is not None:
            priority_path = str(target_dir / "priority_prepared.csv")
            priority_out.write_csv(priority_path)
            matched = priority_out.filter(pl.col("match_no_match") == MATCH).height
        counts = datamatch_out.get_column("match_no_match").value_counts()
        by_status = {str(r[0]): int(r[1]) for r in counts.iter_rows()}
        logger.info(
            "Sales priority inputs prepared: datamatch %s (%s match), dataplor %s",
            dm_format.value,
            by_status.get(MATCH, 0),
            dp_format.value,
        )
        logger.info(
            "AltScore %s: %s Dataplor points (distance to it, m: %s)",
            alt_format.value,
            store_ids.len(),
            distances,
        )
        return SalesInputsPrepared(
            datamatch_file=str(paths["datamatch"]),
            dataplor_file=str(paths["dataplor"]),
            priority_file=priority_path,
            datamatch_format=dm_format.value,
            dataplor_format=dp_format.value,
            threshold=threshold if dm_format is DatamatchFormat.FRONT else None,
            matches=by_status.get(MATCH, 0),
            no_matches=by_status.get(NO_MATCH, 0),
            priority_rows=priority_out.height if priority_out is not None else 0,
            priority_matched=matched,
            priority_renamed=sorted(priority_renames(pr_columns)),
            priority_filled=[
                c
                for c in ("dataplor_address", "match_no_match")
                if priority_out is not None and c not in pr_columns
            ],
            altscore_file=altscore_path,
            altscore_format=alt_format.value,
            altscore_points=store_ids.len(),
            prospects_with_altscore=int(prospects.is_in(store_ids.implode()).sum()),
            prospects_no_match=prospects.len(),
            altscore_distance_m=distances,
        )

    def _altscore(
        self, altscore: str, clients: str, dataplor: pl.DataFrame
    ) -> tuple[pl.DataFrame, AltscoreFormat]:
        """AltScore with pos_id = dataplor_id and no coordinates: as it is when it is
        already per Dataplor point; else every point with its nearest client's row."""
        frame = self._scan(self._resolve(altscore))
        columns = frame.collect_schema().names()
        if "pos_id" not in columns:
            raise ValueError("altscore_file: falta la columna pos_id")
        ids = (
            frame.select(pl.col("pos_id").cast(pl.Utf8).str.strip_chars())
            .collect()
            .get_column("pos_id")
        )
        dataplor_ids = dataplor.get_column("dataplor_id")
        fmt = altscore_format(
            columns, int(ids.is_in(dataplor_ids.implode()).sum()), ids.len()
        )
        if fmt is None:
            raise ValueError("altscore_file: falta la columna pos_id")
        if fmt is AltscoreFormat.POINTS:
            return (
                frame.select(
                    pl.col("pos_id").cast(pl.Utf8).str.strip_chars(),
                    *altscore_features(columns),
                )
                .unique("pos_id", keep="first")
                .collect()
            ), fmt
        client_frame = self._scan(self._resolve(clients))
        names = client_frame.collect_schema().names()
        lat = first_present(names, CLIENT_LAT_COLUMNS)
        lng = first_present(names, CLIENT_LNG_COLUMNS)
        if lat is None or lng is None:
            raise ValueError(
                "clients_file: sin coordenadas para ubicar el AltScore ("
                + " | ".join(CLIENT_LAT_COLUMNS)
                + ", "
                + " | ".join(CLIENT_LNG_COLUMNS)
                + ")"
            )
        # Only the id and coordinates of the client base are read (client data rule)
        coords = client_frame.select(
            "pos_id", pl.col(lat).alias("lat"), pl.col(lng).alias("lng")
        ).collect()
        sources = altscore_sources(frame.collect(), coords)
        if sources.is_empty():
            raise ValueError(
                "altscore_file: ningun pos_id esta en la base de clientes con "
                "coordenadas; no se puede ubicar"
            )
        points = dataplor.select(
            "dataplor_id",
            pl.col("dataplor_latitude").cast(pl.Float64, strict=False).alias("lat"),
            pl.col("dataplor_longitude").cast(pl.Float64, strict=False).alias("lng"),
        )
        return nearest_altscore(points, sources), fmt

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
            grade_target_dist={
                str(k): float(v)
                for k, v in dict(outputs.get("grade_target_dist") or {}).items()
            },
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
