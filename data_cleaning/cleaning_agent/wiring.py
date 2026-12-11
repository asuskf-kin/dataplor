"""Composition root: the only place that binds ports to real adapters and config."""

from functools import partial
from pathlib import Path
from typing import Any

from cleaning_agent.adapters.azure_storage import AzureBlobStorage
from cleaning_agent.adapters.brand import KinBrand
from cleaning_agent.adapters.category_report import FileCategoryReport
from cleaning_agent.adapters.clients_bottler import ClientBottlerValidator
from cleaning_agent.adapters.datamatch_steps import FileDatamatchSteps
from cleaning_agent.adapters.dwh_paths import DwhPathResolver
from cleaning_agent.adapters.executive_report import FileExecutiveReport
from cleaning_agent.adapters.filesystem import FileSystemAudit, FileSystemDatasets
from cleaning_agent.adapters.gold_package import FileGoldPackage
from cleaning_agent.adapters.layer_staging import FileLayerStaging
from cleaning_agent.adapters.lineage import FileLineage
from cleaning_agent.adapters.patterns_files import FilePatterns
from cleaning_agent.adapters.prefilters import (
    ClientProximityPrefilter,
    TerritoryPrefilter,
)
from cleaning_agent.adapters.priorizacion import PriorizacionSubprocess
from cleaning_agent.adapters.prospection_qa import FileProspectionQa
from cleaning_agent.adapters.qa_datamatch import QADatamatchSubprocess
from cleaning_agent.adapters.sales_priority import SalesPrioritySubprocess
from cleaning_agent.application.cleaning_catalog import catalog_for
from cleaning_agent.application.graph.nodes import Dependencies
from cleaning_agent.domain.models import CleaningMode
from cleaning_agent.settings import (
    AGENT_SETTINGS,
    AZURE_SETTINGS,
    BRAND_SETTINGS,
    CATEGORY_EXCLUSIONS,
    CLIENT_SETTINGS,
    CLIENTS_BOTTLER_SETTINGS,
    DATA_DIR,
    DATAMATCH_SETTINGS,
    DWH_SETTINGS,
    GENERAL_CATEGORY_EXCLUSIONS,
    GOLD_PACKAGE_SETTINGS,
    NIGHTLIFE_SETTINGS,
    PRIORIZACION_SETTINGS,
    PROJECT_ROOT,
    RAW_SETTINGS,
    REGISTRY_SETTINGS,
    REPORT_SETTINGS,
    SALES_PRIORITY_SETTINGS,
    TERRITORY_SETTINGS,
)


def dwh_paths() -> DwhPathResolver:
    """Metadata names warehouse addresses, so anyone can follow it from the DWH."""
    return DwhPathResolver(
        PROJECT_ROOT,
        PROJECT_ROOT / str(DWH_SETTINGS["mirror_dir"]),
        str(DWH_SETTINGS["container"]),
        (str(RAW_SETTINGS["front_container"]),),
    )


def client_validator() -> ClientBottlerValidator:
    """Paso 1 bottler: el mismo validador para el grafo y para ``clean-clients``."""
    return ClientBottlerValidator(
        CLIENTS_BOTTLER_SETTINGS,
        PROJECT_ROOT,
        PROJECT_ROOT / str(DWH_SETTINGS["mirror_dir"]),
        PROJECT_ROOT / str(BRAND_SETTINGS["assets_dir"]),
        dwh_paths(),
    )


def form_defaults() -> dict[CleaningMode, dict[str, Any]]:
    # raw_csv / output_csv / parquet are filled from the intake of each run
    return {
        CleaningMode.GEOJSON: dict(TERRITORY_SETTINGS),
        CleaningMode.CLIENTES_BOTTLER: dict(CLIENT_SETTINGS),
        CleaningMode.NINGUNO: {},
    }


def checkpoints_path() -> Path:
    path = PROJECT_ROOT / str(AGENT_SETTINGS["checkpoints"])
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def sales_priority_port(repo_dir: Path | None = None) -> SalesPrioritySubprocess:
    """The scoring repo (growth potential): repo_dir, or where config.yaml points."""
    return SalesPrioritySubprocess(
        repo_dir or (PROJECT_ROOT / str(SALES_PRIORITY_SETTINGS["repo_dir"])).resolve(),
        PROJECT_ROOT,
        timeout_s=float(SALES_PRIORITY_SETTINGS["timeout_s"]),
        code_dir=str(SALES_PRIORITY_SETTINGS["code_dir"]),
    )


def sales_priority_repo_url() -> str:
    return str(SALES_PRIORITY_SETTINGS.get("repo_url") or "")


def datamatch_step_threshold() -> float:
    return float(DATAMATCH_SETTINGS.get("step_cleanup_threshold", 0.5))


def default_dependencies() -> Dependencies:
    # One brand instance: every deliverable (QA pages, drop report, executive report)
    # embeds the same fonts, tokens and logo files
    brand = KinBrand(PROJECT_ROOT / str(BRAND_SETTINGS["assets_dir"]))
    return Dependencies(
        prefilters={
            CleaningMode.GEOJSON: TerritoryPrefilter(PROJECT_ROOT),
            CleaningMode.CLIENTES_BOTTLER: ClientProximityPrefilter(PROJECT_ROOT),
        },
        datasets=FileSystemDatasets(
            PROJECT_ROOT, DATA_DIR, PROJECT_ROOT / str(AGENT_SETTINGS["runs_dir"])
        ),
        audit=FileSystemAudit(DATA_DIR, brand),
        qa=QADatamatchSubprocess(
            PROJECT_ROOT,
            (PROJECT_ROOT / str(DATAMATCH_SETTINGS["qa_project_dir"])).resolve(),
            PROJECT_ROOT / str(AGENT_SETTINGS["runs_dir"]),
            brand,
            timeout_s=float(DATAMATCH_SETTINGS["qa_timeout_s"]),
        ),
        lineage=FileLineage(PROJECT_ROOT, dwh_paths()),
        executive_report=FileExecutiveReport(
            PROJECT_ROOT,
            DATA_DIR / "dropped",
            str(REPORT_SETTINGS["nombre"]),
            brand,
        ),
        priorizacion=PriorizacionSubprocess(
            (PROJECT_ROOT / str(PRIORIZACION_SETTINGS["repo_dir"])).resolve(),
            PROJECT_ROOT / str(AGENT_SETTINGS["runs_dir"]),
            timeout_s=float(PRIORIZACION_SETTINGS["timeout_s"]),
        ),
        sales_priority=sales_priority_port(),
        sales_priority_folder=str(SALES_PRIORITY_SETTINGS["folder"]),
        sales_priority_channels={
            str(bottler): dict(channel)
            for bottler, channel in (SALES_PRIORITY_SETTINGS["channels"] or {}).items()
        },
        modules_for=partial(catalog_for, nightlife=NIGHTLIFE_SETTINGS),
        raw_container=str(RAW_SETTINGS["container"]),
        front_container=str(RAW_SETTINGS["front_container"]),
        bronze_parquet_above_csv_mb=float(
            str(RAW_SETTINGS["bronze_parquet_above_csv_mb"])
        ),
        raw_local_dir=PROJECT_ROOT / str(RAW_SETTINGS["local_dir"]),
        staging=FileLayerStaging(brand, dwh_paths()),
        category_report=FileCategoryReport(brand),
        gold_package=FileGoldPackage(
            PROJECT_ROOT,
            brand,
            PROJECT_ROOT / str(GOLD_PACKAGE_SETTINGS["deck_template"]),
        ),
        gold_client_label=str(GOLD_PACKAGE_SETTINGS["client_label"]),
        gold_contacts=tuple(str(c) for c in GOLD_PACKAGE_SETTINGS["contacts"] or []),
        registry_responsible=str(REGISTRY_SETTINGS["responsable"] or ""),
        registry_registered_by=str(REGISTRY_SETTINGS["registrado_por"] or ""),
        gold_client_columns=dict(GOLD_PACKAGE_SETTINGS["client_columns"] or {}),
        gold_client_columns_by_bottler={
            str(k): dict(v or {})
            for k, v in (
                GOLD_PACKAGE_SETTINGS["client_columns_by_bottler"] or {}
            ).items()
        },
        prospection_qa=FileProspectionQa(PROJECT_ROOT, brand),
        datamatch_steps=FileDatamatchSteps(
            PROJECT_ROOT,
            brand,
            {
                str(k): str(v)
                for k, v in (DATAMATCH_SETTINGS.get("step_columns") or {}).items()
            },
        ),
        qa_process_template=str(
            DATAMATCH_SETTINGS.get(
                "qa_process_template",
                "{layer}/ko/{pais}/{bottler}/data_match_process/qa_process/{alcance}/{fecha}",
            )
        ),
        prospects_template=str(
            DATAMATCH_SETTINGS.get(
                "prospects_template",
                "{layer}/ko/{pais}/{bottler}/prospection/{alcance}/{fecha}",
            )
        ),
        priorizacion_base_config=str(
            PRIORIZACION_SETTINGS.get("base_config", "mexico_golfo.yaml")
        ),
        priorizacion_output_template=str(
            PRIORIZACION_SETTINGS.get(
                "output_template",
                "{layer}/ko/{pais}/{bottler}/providers/"
                "dataplor_on_premise_priority_{bottler}_{pais_nombre}/{fecha}",
            )
        ),
        datamatch_step_threshold=datamatch_step_threshold(),
        patterns=FilePatterns(
            PROJECT_ROOT, PROJECT_ROOT / "cleaning_agent" / "domain" / "patterns"
        ),
        dwh_container=str(DWH_SETTINGS["container"]),
        dwh_path_template=str(DWH_SETTINGS["path_template"]),
        mirror_root=PROJECT_ROOT / str(DWH_SETTINGS["mirror_dir"]),
        runs_dir=PROJECT_ROOT / str(AGENT_SETTINGS["runs_dir"]),
        storage=AzureBlobStorage(
            timeout_s=float(AZURE_SETTINGS["timeout_s"]),
            max_attempts=int(AZURE_SETTINGS["max_attempts"]),
        ),
        defaults=form_defaults(),
        category_exclusions=CATEGORY_EXCLUSIONS,
        general_category_exclusions=GENERAL_CATEGORY_EXCLUSIONS,
        default_modules=[int(m) for m in AGENT_SETTINGS["default_modules"]],
        items_to_track=[str(i) for i in AGENT_SETTINGS["items_to_track"]],
        max_attempts=int(AGENT_SETTINGS["max_input_attempts"]),
        front_url=str(DATAMATCH_SETTINGS["front_url"]),
        client_validation=client_validator(),
        datamatch_defaults={
            "clients_file": str(DATAMATCH_SETTINGS["clients_file"]),
            "thresholds": dict(DATAMATCH_SETTINGS["thresholds"]),
        },
        upload_defaults={
            "container": str(AZURE_SETTINGS["container"]),
            "blob_prefix": str(AZURE_SETTINGS["blob_prefix"]),
        },
    )
