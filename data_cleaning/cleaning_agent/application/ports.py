"""Ports: what the graph needs from the outside world, as Protocols.

The graph depends only on these. ``adapters/`` implements them against the file
system; tests swap in in-memory fakes, so the whole flow runs without real data.
"""

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Protocol

import polars as pl

from cleaning_agent.domain.lineage import ArtifactRef, StageRecord
from cleaning_agent.domain.models import (
    ClientValidationResult,
    DatamatchInputs,
    DatamatchStepResult,
    ExecutiveReportOutcome,
    GoldPackageRequest,
    GoldPackageResult,
    OutputPaths,
    PrefilterResult,
    PriorizacionResult,
    PriorizacionRun,
    ProspectionQaPrepared,
    ProspectionQaResult,
    ProspectionQaReview,
    ProspectsResult,
    QAExploreResult,
    QARunResult,
    SalesInputsPrepared,
    SalesPrepared,
    SalesPriorityResult,
    SalesPriorityRun,
    SalesPriorityStaged,
    StepMetric,
    UploadResult,
)
from cleaning_agent.domain.patterns_policy import PatternsStatus


class PrefilterPort(Protocol):
    """Narrows the raw Dataplor export into the CSV the cleaning modules read."""

    def run(self, inputs: OutputPaths, correlation_id: str) -> PrefilterResult: ...


class DatasetPort(Protocol):
    """Reads and writes the datasets of one run."""

    def exists(self, path: str) -> bool: ...

    def matches(self, pattern: str) -> list[str]: ...

    def load_input(self, raw_csv: str) -> pl.DataFrame: ...

    def save_step(self, run_id: str, file_stem: str, df: pl.DataFrame) -> str: ...

    def load_step(self, path: str) -> pl.DataFrame: ...

    def save_dropped(
        self,
        before: pl.DataFrame,
        after: pl.DataFrame,
        file_stem: str,
        dropped: pl.DataFrame | None,
    ) -> None: ...

    def clear_previous_drops(self) -> None: ...

    def publish(self, df: pl.DataFrame, output_csv: str) -> str: ...


class AuditPort(Protocol):
    """Audit trail of a run: tracked-items text file and the HTML drop report."""

    def start(self, items_to_track: list[str]) -> str | None: ...

    def write_step(self, audit_file: str | None, title: str, text: str) -> None: ...

    def finish(
        self, audit_file: str | None, final_df: pl.DataFrame, items_to_track: list[str]
    ) -> None: ...

    def html_report(self, metrics: list[StepMetric], out_dir: Path) -> Path | None: ...


class DatamatchQAPort(Protocol):
    """QA of the Datamatch done in the Front (today: the QA_datamatch project)."""

    def explore(
        self, inputs: DatamatchInputs, run_id: str, output_dir: Path
    ) -> QAExploreResult: ...

    def run(
        self,
        inputs: DatamatchInputs,
        run_id: str,
        match: float,
        super_match: float,
        output_dir: Path,
    ) -> QARunResult: ...


class StoragePort(Protocol):
    """Remote storage for the deliverables (today: Azure Blob Storage)."""

    def is_configured(self) -> bool: ...

    def upload(
        self, files: list[str], container: str, prefix: str, replace: bool = False
    ) -> UploadResult: ...

    def list_blobs(self, container: str, pattern: str) -> list[str]: ...

    def download(
        self,
        container: str,
        pattern: str,
        local_dir: Path,
        progress: Callable[[str, int, int], None] | None = None,
    ) -> list[str]: ...


class LineagePort(Protocol):
    """Describes artifacts (hash, size) and persists the lineage JSON files."""

    def code_version(self) -> str: ...

    def describe(self, path: str, rows: int | None = None) -> ArtifactRef: ...

    def write_sidecars(self, record: StageRecord) -> list[str]: ...

    def write_document(self, document: dict[str, Any], path: Path) -> str: ...

    def read_decisions(self, path: Path) -> list[dict[str, Any]]: ...


class ExecutiveReportPort(Protocol):
    """Executive report of the cleaning (HTML, PDF, Excel), formerly report.ipynb."""

    def generate(
        self,
        raw_csv: str,
        output_csv: str,
        country: str,
        bottler: str,
        premise: str,
        correlation_id: str,
        out_dir: Path,
        xlsx_dir: Path,
        known_clients: dict[str, str] | None = None,
        known_step: str | None = None,
        lodging_rentals: dict[str, str] | None = None,
        upstream: list[tuple[str, int]] | None = None,
        formats: tuple[str, ...] = ("html", "xlsx", "pdf"),
        remove_franchises: bool = True,
    ) -> ExecutiveReportOutcome: ...


class PriorizacionPort(Protocol):
    """On-premise prioritisation (today: the Priorizacion_On_Premise repo)."""

    def list_configs(self) -> list[str]: ...

    def build_config(
        self, base_config: str, run: PriorizacionRun
    ) -> dict[str, Any]: ...

    def run(self, config: dict[str, Any], run_id: str) -> PriorizacionResult: ...


class SalesPriorityPort(Protocol):
    """Sales priority (today: the growth potential scoring repo, run as it is)."""

    def repo_dir(self) -> str: ...

    def missing_repo_files(self) -> list[str]:
        """Scripts the run needs that are not in the repo folder ([] = ready)."""
        ...

    def columns(self, path: str) -> list[str]:
        """Header of an input as the repo reads it (comma CSV or Parquet schema)."""
        ...

    def prepare_sales(self, source: str, target: Path) -> SalesPrepared:
        """Sales in any accepted format -> one row per client with its averages.
        Raises ValueError when the file is in none of the formats."""
        ...

    def exists(self, path: str) -> bool:
        """A local input: a file, or a Parquet folder written by Spark."""
        ...

    def prepare_inputs(
        self,
        files: Mapping[str, str],
        target_dir: Path,
        threshold: float,
    ) -> SalesInputsPrepared:
        """Datamatch (Front or final), Dataplor (silver or repo), AltScore (per point,
        or per client: each point takes the nearest one) and priorización -> the
        repo's layout, AltScore with pos_id = dataplor_id.
        ``files`` are local copies by input key. Raises ValueError, starting with the
        input key, when a file is in none of the formats."""
        ...

    def run(self, run: SalesPriorityRun) -> SalesPriorityResult: ...

    def stage(
        self, result: SalesPriorityResult, priority_file: str, target_dir: Path, name: str
    ) -> SalesPriorityStaged:
        """Writes the deliverable (agent CSV rules) and the reports to the mirror."""
        ...


class LayerStagingPort(Protocol):
    """Local mirror of the DWH and the QA sidecars of each layer file."""

    def count_rows(self, path: str) -> int: ...

    def columns(self, path: str) -> list[str]: ...

    def mirror(self, source: str, target: Path) -> str: ...

    def write_parquet(self, df: pl.DataFrame, target: Path) -> str: ...

    def write_csv(self, source: str, target: Path) -> str: ...

    def file_size(self, path: str) -> int: ...

    def list_files(self, directory: Path) -> list[str]: ...

    def copy(self, source: str, target_dir: Path) -> str: ...

    def write_sidecars(
        self, metadata: dict[str, Any], json_path: Path, html_path: Path
    ) -> list[str]: ...


class CategoryReportPort(Protocol):
    """Bronze Excel of business categories: KEEP (in bronze) and DISCARD (removed)."""

    def write(
        self,
        bronze_file: str,
        discarded: dict[str, int],
        modern: dict[str, int],
        target: Path,
        title: str,
    ) -> str: ...


class DatamatchStepPort(Protocol):
    """One step of the Datamatch loop: drop the matched clients, report, stage files."""

    def run(
        self,
        inputs: DatamatchInputs,
        out_dir: Path,
        report_dir: Path,
        folder: str,
        threshold: float,
        history: list[dict[str, Any]],
        correlation_id: str,
    ) -> DatamatchStepResult: ...

    def build_prospects(
        self,
        cleaned_file: str,
        match_files: list[str],
        target: Path,
        excluded_states: list[str] | None = None,
        false_negatives: Mapping[str, str] | None = None,
        non_beverage: Mapping[str, str] | None = None,
    ) -> ProspectsResult: ...

    def close_cycle_report(
        self,
        report_dir: Path,
        client_name: str,
        history: list[dict[str, Any]],
        lodging_removed: int,
        prospects_left: int,
    ) -> list[str]: ...


class GoldPackagePort(Protocol):
    """Gold delivery package: KO / BOTTLER results, opportunity Excel, maps, deck."""

    def build(self, request: GoldPackageRequest) -> GoldPackageResult: ...

    def build_maps(self, request: GoldPackageRequest) -> list[str]:
        """Rewrite only the KO and BOTTLER maps of a package already built."""
        ...


class PatternsPort(Protocol):
    """Country chain-pattern files and when they were last updated."""

    def path(self, country: str) -> Path: ...

    def status(self, country: str) -> PatternsStatus: ...

    def reload(self, country: str) -> int: ...


class ClientValidationPort(Protocol):
    """Paso 1 bottler: valida la base de clientes antes del Datamatch (canal, coordenadas
    dentro del país, coordenada única, no aislado) y deja CSV + sidecars en el espejo."""

    def validate(
        self,
        src: str,
        country: str,
        bottler: str,
        canal: str,
        fecha: str,
        run_id: str,
        territory: str | None = None,
        alcance: str = "",
    ) -> ClientValidationResult: ...

    def supports(self, country: str) -> bool: ...


class ProspectionQaPort(Protocol):
    """QA de la prospección tras el ciclo de Datamatch: falsos negativos, categorías,
    mapas y reporte. ``prepare`` antes de la revisión de Claude Code, ``build`` después."""

    def prepare(
        self,
        cleaned_file: str,
        match_files: list[str],
        excluded_states: list[str],
        clients_file: str,
        client_cols: Mapping[str, str],
        dataplor_cols: Mapping[str, str],
        out_dir: Path,
    ) -> ProspectionQaPrepared: ...

    def build(
        self,
        prepared: ProspectionQaPrepared,
        review: ProspectionQaReview,
        client: str,
        country: str,
        dataplor_cols: Mapping[str, str],
    ) -> ProspectionQaResult: ...
