"""ExecutiveReportPort adapter: the executive report formerly built by report.ipynb."""

from pathlib import Path

from cleaning_agent.adapters.brand import KinBrand
from cleaning_agent.adapters.executive_report_builder import (
    DATAMATCH_STEP,
    generate_executive_report,
)
from cleaning_agent.adapters.filesystem import resolve
from cleaning_agent.domain.models import ExecutiveReportOutcome

# Premise answered in the intake -> channel label used by the report and its file names
PREMISE_CHANNEL = {
    "on_premise": "On Premise",
    "off_premise": "Off Premise",
    "ambos": None,
}


class FileExecutiveReport:
    def __init__(
        self,
        project_root: Path,
        dropped_dir: Path,
        name_template: str,
        brand: KinBrand,
    ) -> None:
        self.project_root = project_root
        self.brand = brand
        self.dropped_dir = dropped_dir
        self.name_template = name_template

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
    ) -> ExecutiveReportOutcome:
        result = generate_executive_report(
            resolve(self.project_root, raw_csv),
            resolve(self.project_root, output_csv),
            self.dropped_dir,
            out_dir,
            country=country,
            bottler=bottler,
            channel=PREMISE_CHANNEL.get(premise),
            name_template=self.name_template,
            correlation_id=correlation_id,
            brand=self.brand,
            xlsx_dir=xlsx_dir,
            known_clients=known_clients,
            # With known clients the deliverable CSV is the prospects file itself
            export_channel_csv=not known_clients,
            known_step=known_step or DATAMATCH_STEP,
            lodging_rentals=lodging_rentals,
            upstream=upstream,
            formats=formats,
            # "Solo marcar" in confirm_franchises keeps the marked rows in the deliverable
            apply_manual_deletions=remove_franchises,
        )
        return ExecutiveReportOutcome(
            files=[str(f) for f in result.files], summary=result.summary
        )
