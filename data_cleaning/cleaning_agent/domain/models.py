"""Domain contracts (Pydantic). They validate every human answer at the boundary.

The graph state stores only JSON-friendly ``model_dump()`` output: the SQLite
checkpointer and the ``interrupt`` payloads must stay serialisable.
"""

import re
from enum import StrEnum
from pathlib import Path
from typing import Any, ClassVar, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    ValidationInfo,
    field_validator,
    model_validator,
)

from cleaning_agent.domain.category_exclusions import normalize_categories
from cleaning_agent.domain.sales_priority import INPUT_KEYS as SALES_PRIORITY_INPUTS
from cleaning_agent.domain.sales_priority import spec_for
from cleaning_agent.domain.warehouse import scope_folder

MAX_PATH_LENGTH = 1024
# Azure container rules: 3-63 chars, lowercase letters, digits and single hyphens
AZURE_CONTAINER = r"^(?!-)(?!.*--)[a-z0-9-]{3,63}(?<!-)$"
MAX_NOTE_LENGTH = 2000


class CleaningMode(StrEnum):
    """How the raw Dataplor export is narrowed before the cleaning modules."""

    GEOJSON = "geojson"
    CLIENTES_BOTTLER = "clientes_bottler"
    NINGUNO = "ninguno"


MODE_LABELS: dict[CleaningMode, str] = {
    CleaningMode.GEOJSON: "GeoJSON: cruzar Dataplor con el territorio del embotellador",
    CleaningMode.CLIENTES_BOTTLER: "Clientes bottler: Dataplor cerca de los clientes del embotellador",
    CleaningMode.NINGUNO: "Ninguno: usar un CSV de Dataplor ya preparado",
}


class _Answer(BaseModel):
    # Unknown fields are rejected: a typo in a key must not be silently ignored
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ModeAnswer(_Answer):
    mode: CleaningMode


class Channel(StrEnum):
    TRADICIONAL = "tradicional"
    MODERNO = "moderno"


class Premise(StrEnum):
    OFF_PREMISE = "off_premise"
    ON_PREMISE = "on_premise"
    AMBOS = "ambos"


class IntakeAnswer(_Answer):
    """First questions of every run, in the order the user asked for."""

    country: str = Field(
        pattern=r"^[A-Za-z]{2}$", description="País, ISO 2 (mx, pe, br...)"
    )
    bottler: str = Field(pattern=r"^[A-Za-z0-9 _-]{1,60}$", description="Embotellador")
    channel: Channel = Field(description="tradicional | moderno")
    premise: Premise = Field(description="off_premise | on_premise | ambos")
    alcance: str = Field(
        description="Zona y segmento de la corrida, p. ej. coyoacan_nocturnos: va en las rutas"
    )
    dataplor_raw: str = Field(
        description="Dataplor raw: .parquet (or glob part-*.parquet) or .csv"
    )

    @field_validator("country")
    @classmethod
    def _lower(cls, value: str) -> str:
        return value.lower()

    @field_validator("alcance")
    @classmethod
    def _scope(cls, value: str) -> str:
        return scope_folder(value)

    @field_validator("dataplor_raw")
    @classmethod
    def _raw(cls, value: str) -> str:
        return _check_path(value, (".parquet", ".csv"))


def raw_blob_location(path: str, raw_container: str) -> tuple[str, str] | None:
    """``dataplorraw/<blob>`` -> (container, blob). Only the raw Dataplor uses this default.

    Anything else (an existing local file, a path in another container) returns None
    and is treated as a local path.
    """
    normalized = path.replace("\\", "/").strip()
    for prefix in (f"{raw_container}/", f"az://{raw_container}/"):
        if normalized.startswith(prefix) and len(normalized) > len(prefix):
            return raw_container, normalized[len(prefix) :]
    return None


def blob_location(path: str) -> tuple[str, str] | None:
    """``<container>/<blob>`` -> (container, blob) when the first segment is a valid
    Azure container name. Callers check the local disk first: a local path wins."""
    normalized = path.replace("\\", "/").strip().removeprefix("az://")
    container, _, blob = normalized.partition("/")
    if blob and re.fullmatch(AZURE_CONTAINER, container):
        return container, blob
    return None


class CleaningType(StrEnum):
    DISTANCIA = "distancia"  # GeoJSON of the bottler territory
    CLIENT_BOTTLER = "client_bottler"  # bottler client base


class CleaningChoice(_Answer):
    """¿Va a limpiar el Dataplor? and, if so, how."""

    clean: bool
    type: CleaningType | None = None

    @model_validator(mode="after")
    def _type_when_cleaning(self) -> Self:
        if self.clean and self.type is None:
            raise ValueError(
                "type is required when clean is true (distancia | client_bottler)"
            )
        return self

    @property
    def mode(self) -> CleaningMode:
        if not self.clean:
            return CleaningMode.NINGUNO
        if self.type == CleaningType.DISTANCIA:
            return CleaningMode.GEOJSON
        return CleaningMode.CLIENTES_BOTTLER


def _check_path(value: str, suffixes: tuple[str, ...]) -> str:
    if not value or len(value) > MAX_PATH_LENGTH:
        raise ValueError(f"path must have 1-{MAX_PATH_LENGTH} characters")
    if "\x00" in value:
        raise ValueError("path contains a null byte")
    if not value.lower().endswith(suffixes):
        raise ValueError(f"path must end with {' or '.join(suffixes)}")
    return value


class OutputPaths(_Answer):
    """Where the cleaning input CSV lives (or is written) and where the result goes."""

    raw_csv: str = Field(description="CSV that the cleaning modules read")
    output_csv: str = Field(description="Final cleaned CSV")

    # Which files may feed the cleaning modules (subclasses widen it)
    RAW_SUFFIXES: ClassVar[tuple[str, ...]] = (".csv",)

    @field_validator("raw_csv", "output_csv")
    @classmethod
    def _csv(cls, value: str, info: ValidationInfo) -> str:
        suffixes = cls.RAW_SUFFIXES if info.field_name == "raw_csv" else (".csv",)
        return _check_path(value, suffixes)

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        if Path(self.raw_csv) == Path(self.output_csv):
            raise ValueError("raw_csv and output_csv must be different files")
        return self


class _ParquetSource(_Answer):
    parquet: str = Field(
        description="Raw Dataplor Parquet path or glob (part-*.parquet)"
    )
    only_active_open: bool = True
    # Categories that do not sell beverages leave before bronze (domain/beverage_categories.py)
    exclude_non_beverage: bool = True
    # Chains and modern formats leave before bronze; proposed on when the run is
    # 'tradicional' (domain/modern_trade.py)
    exclude_modern_trade: bool = False
    # Categories the bottler asked to leave out of its prospection (config.yaml
    # category_exclusions), proposed per country and bottler; spaces become "_"
    excluded_categories: list[str] = Field(
        default_factory=list,
        description="business_category values removed before bronze (bottler's request)",
    )
    batch_size: PositiveInt = Field(200_000, le=2_000_000)
    max_batches: PositiveInt | None = Field(None, description="null = whole file")

    @field_validator("parquet")
    @classmethod
    def _parquet(cls, value: str) -> str:
        return _check_path(value, (".parquet",))

    @field_validator("excluded_categories")
    @classmethod
    def _categories(cls, values: list[str]) -> list[str]:
        return normalize_categories(values)


class GeojsonInputs(OutputPaths, _ParquetSource):
    geojson: str
    bottler: str = Field("", max_length=100, description="Empty = folder of raw_csv")
    territory_columns: list[str] = Field(default_factory=list, max_length=20)
    save_outside: bool = False

    @field_validator("geojson")
    @classmethod
    def _geojson(cls, value: str) -> str:
        return _check_path(value, (".geojson", ".json"))


class ClientInputs(OutputPaths, _ParquetSource):
    clients_csv: str
    client_lat_col: str = Field("Coord_Y", min_length=1, max_length=100)
    client_lon_col: str = Field("Coord_X", min_length=1, max_length=100)
    radius_m: float = Field(900, gt=0, le=50_000)

    @field_validator("clients_csv")
    @classmethod
    def _clients(cls, value: str) -> str:
        return _check_path(value, (".csv",))


class NoPrefilterInputs(OutputPaths):
    """Mode 'ninguno': the raw Dataplor goes straight to the cleaning modules."""

    RAW_SUFFIXES: ClassVar[tuple[str, ...]] = (".csv", ".parquet")


INPUT_MODELS: dict[CleaningMode, type[OutputPaths]] = {
    CleaningMode.GEOJSON: GeojsonInputs,
    CleaningMode.CLIENTES_BOTTLER: ClientInputs,
    CleaningMode.NINGUNO: NoPrefilterInputs,
}


# Executive report formats (user, 2026-12-03). HTML always: it is the review page. The
# Excel feeds the gold copy of the report and is regenerated with the Datamatch step; the
# PDF only serves to send or print. "No report" is not offered: it loses the funnel.
ReportFormats = Literal["html_excel", "html", "todos"]
DEFAULT_REPORT_FORMATS: ReportFormats = "html_excel"
REPORT_FORMAT_FILES: dict[str, tuple[str, ...]] = {
    "html_excel": ("html", "xlsx"),
    "html": ("html",),
    "todos": ("html", "xlsx", "pdf"),
}
REPORT_FORMAT_LABELS: dict[str, str] = {
    "html_excel": "HTML + Excel (recomendado)",
    "html": "Solo HTML: sin Excel no hay copia del reporte en gold",
    "todos": "HTML + Excel + PDF (para mandar o imprimir)",
}


class PlanDecision(_Answer):
    """Answer to the plan review: approve, and optionally change the module list."""

    approved: bool
    modules: list[int] | None = Field(None, max_length=10)
    note: str | None = Field(None, max_length=MAX_NOTE_LENGTH)
    report_formats: ReportFormats = DEFAULT_REPORT_FORMATS


class OutputDecision(_Answer):
    """Answer to the final review: publish the cleaned CSV or discard it."""

    approved: bool
    note: str | None = Field(None, max_length=MAX_NOTE_LENGTH)


class PrefilterResult(BaseModel):
    """What a pre-filter adapter reports back to the graph."""

    output_csv: str
    counts: dict[str, int]
    extra_outputs: list[str] = Field(default_factory=list)
    # business_category -> points removed as non-beverage, most removed first (bronze QA)
    removed_by_category: dict[str, int] = Field(default_factory=dict)
    # business_category -> points removed as modern trade (bronze QA)
    removed_modern: dict[str, int] = Field(default_factory=dict)


class StepMetric(BaseModel):
    """Rows dropped by one cleaning module (feeds the HTML report and the review)."""

    module_id: int
    step_name: str
    rows_before: int
    rows_after: int
    top_dropped: list[tuple[str, int]] = Field(default_factory=list)

    @property
    def dropped(self) -> int:
        return self.rows_before - self.rows_after


# --- Datamatch (Front) + QA + Azure -------------------------------------------------
SAFE_NAME = r"^[A-Za-z0-9_-]{1,60}$"


class DatamatchChoice(_Answer):
    run_datamatch: bool


class ClientChannel(StrEnum):
    """Canal de la base de clientes a validar; ``todos`` no filtra (default)."""

    TODOS = "todos"
    TRADICIONAL = "tradicional"
    MODERNO = "moderno"
    AMBOS = "ambos"


class ClientValidationAnswer(_Answer):
    """HITL: base de clientes bottler + territorio del bottler (paso 1, obligatorio).

    User, 2026-11-23: "la limpieza de clientes bottler es obligatoria; pide el geojson o
    búscalo en el DWH para cruzar con la localidad o donde los bottlers trabajan".
    ``validate_clients`` stays for the payload's shape but only ``True`` is accepted.
    """

    validate_clients: bool = True
    clients_file: str = Field("", description="Base de clientes bottler (CSV)")
    canal: ClientChannel = ClientChannel.TODOS
    territorio_geojson: str = Field(
        "", description="GeoJSON del territorio donde trabaja el bottler"
    )

    @model_validator(mode="after")
    def _needs_files(self) -> Self:
        if not self.validate_clients:
            raise ValueError(
                "la validación de clientes bottler es obligatoria antes del Datamatch"
            )
        for name, value, suffixes in (
            ("clients_file", self.clients_file, (".csv",)),
            ("territorio_geojson", self.territorio_geojson, (".geojson", ".json")),
        ):
            try:
                _check_path(value, suffixes)
            except ValueError as exc:
                raise ValueError(f"{name}: {exc}") from exc
        return self


class ClientValidationResult(BaseModel):
    """Lo que deja la validación en el espejo local (sin filas de clientes)."""

    csv: str
    metadata: str
    qa: str
    # Carpeta DWH relativa (bronze/ko/{pais}/{bottler}/clients/{fecha})
    blob_prefix: str
    rows_read: int
    rows_valid: int
    qa_ok: bool
    summary: dict[str, Any] = Field(default_factory=dict)


DatamatchMode = Literal["entity_resolution", "iteracion", "enriquecimiento"]


class DatamatchInputs(_Answer):
    """Files coming back from the Front (Datamatch is run in the Kin web app)."""

    # Who is in .c and who in .o (user, 2026-12-03): the Front does a weighted left
    # join that keeps every .c row with its best .o. entity_resolution (default): Dataplor
    # in .c, the bottler's clients in .o; a .c with no match is a new point of sale.
    # iteracion: clients in .c, Dataplor in .o, the matched clients leave the base step
    # after step and the Dataplor points nobody took are the prospect list. enriquecimiento: same
    # sides as iteracion, but the deliverable is each client with its Dataplor match.
    modo: DatamatchMode = "entity_resolution"
    datamatch_file: str = Field(description="Matcher output downloaded from the Front")
    clients_file: str = Field(description="Bottler POS client base")
    # Dataplor in .c for this step (entity_resolution only); empty = the run's silver CSV
    dataplor_file: str = Field("", description="Cleaned Dataplor in .c")
    client_name: str = Field(pattern=SAFE_NAME, description="Used in the QA file names")
    # JSON of the Front step (parameters of that Datamatch run); its file name names
    # the step folder in silver (paso1.json -> .../qa_process/<fecha>/paso1/)
    step_json: str = Field("", description="Front JSON of this Datamatch step")
    # Threshold chosen on the step's threshold page. None = the Front's own threshold in
    # entity_resolution (lax on purpose), the config default in the other modes
    umbral: float | None = Field(
        None, gt=0, lt=1, description="total_score above which a .c row has its match"
    )
    # Also a match: a client whose Dataplor candidate is this close, whatever its score
    distancia_match_m: float | None = Field(
        None, gt=0, le=250, description="metres; None = only the score decides"
    )
    # Only the distance rule finds clients in this step (the score does not)
    solo_distancia: bool = False
    # The Front ran this step with an older base: drop result rows whose client is not
    # in clients_file (counted and flagged in the step QA) instead of failing the step
    filtrar_a_base: bool = False
    # .c ids whose match the person reviewed and rejected (not the same place): they
    # stay in the .c base. User, 2026-12-03, Coyoacán: "no son iguales, subimos los no
    # match a 40". Ids only (Dataplor ids in entity resolution), never names
    rechazar_matches: list[str] = Field(default_factory=list, max_length=10_000)
    # Free note for the cycle log ("enfoque en nombres"); empty = taken from the JSON
    enfoque: str = Field("", max_length=200)
    # Filled from the run context, not asked again
    country: str = Field("", max_length=2)

    @field_validator("step_json")
    @classmethod
    def _step_json(cls, value: str) -> str:
        return _check_path(value, (".json",)) if value else value

    @model_validator(mode="after")
    def _distance_only(self) -> DatamatchInputs:
        if self.solo_distancia and self.distancia_match_m is None:
            raise ValueError("solo_distancia needs distancia_match_m")
        return self

    @field_validator("datamatch_file")
    @classmethod
    def _datamatch(cls, value: str) -> str:
        return _check_path(value, (".csv", ".xlsx", ".parquet"))

    @field_validator("clients_file")
    @classmethod
    def _clients(cls, value: str) -> str:
        return _check_path(value, (".csv", ".xlsx"))

    @field_validator("dataplor_file")
    @classmethod
    def _dataplor_file(cls, value: str) -> str:
        return _check_path(value, (".csv",)) if value else value


class ThresholdDecision(_Answer):
    """Thresholds chosen after reading the QA explore report."""

    match: float = Field(ge=0, le=1)
    super_match: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.super_match < self.match:
            raise ValueError("super_match cannot be lower than match")
        return self


class UploadDecision(_Answer):
    """Explicit approval before anything leaves the machine."""

    approved: bool
    container: str = Field("", max_length=63)
    blob_prefix: str = Field("", max_length=MAX_PATH_LENGTH)
    # Guideline: existing blobs are never replaced unless the person says so explicitly
    replace: bool = False
    note: str | None = Field(None, max_length=MAX_NOTE_LENGTH)
    # Bronze only (user, 2026-12-03): the format uploaded for the Front; None = the
    # recommended one. Other layers ignore it.
    format: Literal["csv", "parquet"] | None = None

    @model_validator(mode="after")
    def _target(self) -> Self:
        if not self.approved:
            return self
        if not re.fullmatch(AZURE_CONTAINER, self.container):
            raise ValueError(
                "container: 3-63 lowercase letters, digits or single hyphens"
            )
        parts = self.blob_prefix.strip("/").split("/")
        if not self.blob_prefix.strip("/") or any(p in {"", ".", ".."} for p in parts):
            raise ValueError("blob_prefix: non-empty, no empty, '.' or '..' segments")
        return self


class QAExploreResult(BaseModel):
    report_html: str
    output_dir: str


class QARunResult(BaseModel):
    files: list[str]
    output_dir: str


class DatamatchStepResult(BaseModel):
    """One Datamatch step: the .c base left, the matches and the Excel report."""

    files: list[str]
    c_file: str
    summary: dict[str, Any]


class ProspectsResult(BaseModel):
    """Cleaned Dataplor minus the points the bottler already has as clients."""

    file: str
    known_ids: int
    known_in_file: int
    rows_in: int
    rows_out: int
    # Dataplor id -> the loop step that matched it first (for the executive report)
    known_points: dict[str, str] = Field(default_factory=dict)
    # Dataplor id -> province, for the points dropped as out of territory
    out_of_territory: dict[str, str] = Field(default_factory=dict)
    # Dataplor id -> the word that made it a rented flat (Airbnb / departamento)
    lodging_rentals: dict[str, str] = Field(default_factory=dict)
    # CSV with the removed rented flats ("" = none removed)
    lodging_file: str = ""
    # Dataplor id -> reason, for the false negatives of the prospection QA the person
    # chose to remove (they are bottler clients the Datamatch did not match)
    false_negatives: dict[str, str] = Field(default_factory=dict)
    # Dataplor id -> business_category, for the prospects in categories the prospection
    # QA marked as not selling beverages and the person chose to remove (2026-12-04)
    non_beverage: dict[str, str] = Field(default_factory=dict)


class CategoryMapping(_Answer):
    """One Dataplor category and its closest category in the client base."""

    prospection_category: str = Field(min_length=1, max_length=200)
    client_category: str = Field("", max_length=200)
    confidence: Literal["High", "Medium", "Low"]
    notes: str = Field("", max_length=500)


class NonBeverageCategory(_Answer):
    """A Dataplor category that clearly does not sell drinks."""

    category: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=500)


class BenchmarkSource(_Answer):
    title: str = Field(min_length=1, max_length=300)
    url: str = Field(pattern=r"^https://\S+$", max_length=1000)


class MarketBenchmark(_Answer):
    """Coca-Cola penetration in the market, found by Claude Code (web search)."""

    country: str = Field(min_length=2, max_length=100)
    # Share of outlets / volume share found; None = no reliable figure
    penetration_pct: float | None = Field(None, ge=0, le=100)
    penetration_text: str = Field("", max_length=1000)
    paragraph: str = Field(min_length=1, max_length=MAX_NOTE_LENGTH)
    sources: list[BenchmarkSource] = Field(default_factory=list, max_length=20)


class ProspectionQaReview(_Answer):
    """Claude Code's part of the prospection QA: category crosswalk, non-beverage
    categories and the market benchmark."""

    category_mapping: list[CategoryMapping] = Field(default_factory=list, max_length=5000)
    non_beverage: list[NonBeverageCategory] = Field(default_factory=list, max_length=5000)
    benchmark: MarketBenchmark | None = None
    # A long crosswalk does not fit in a CLI answer: the same fields in a JSON file
    review_file: str | None = None

    @field_validator("review_file")
    @classmethod
    def _json_file(cls, value: str | None) -> str | None:
        return None if value is None else _check_path(value, (".json",))


class FalseNegativesDecision(_Answer):
    """The person's call on the false negatives found by the prospection QA."""

    remove: bool
    # The prospects in the categories marked as not selling beverages leave too
    # (user, 2026-12-04: "Ambos"); off by default, they stay flagged in the report
    remove_non_beverage: bool = False
    note: str | None = Field(None, max_length=MAX_NOTE_LENGTH)


class ProspectionQaPrepared(BaseModel):
    """First half of the prospection QA (before Claude Code's review)."""

    out_dir: str
    match: int
    no_match: int
    clients: int
    mistakes: int
    by_reason: dict[str, int]
    prospection_category_col: str = ""
    client_category_col: str = ""
    # JSON with the unique categories of both bases, for Claude Code to map
    categories_file: str
    # Local only: client names and coordinates
    mistakes_file: str
    # Dataplor id -> match reason, for the person's decision and the removal
    mistake_ids: dict[str, str] = Field(default_factory=dict)


class ProspectionQaResult(BaseModel):
    """Files and figures of the finished prospection QA."""

    # Aggregate report (counts, rates, ids only): uploadable to silver qa_process
    report: str
    # Local mirror only (names / coordinates): never in an upload list
    local_files: list[str]
    summary: dict[str, Any]


class DatamatchLoopDecision(_Answer):
    """After each step: run another Datamatch step, or the loop is done."""

    done: bool
    note: str | None = Field(None, max_length=MAX_NOTE_LENGTH)


class UploadResult(BaseModel):
    uploaded: list[str]
    # Already in the blob with the same size and MD5: not uploaded again (guideline)
    skipped: list[str] = Field(default_factory=list)


# --- Priorización ---------------------------------------------------------------------
class PriorizacionDecision(_Answer):
    """Whether to run priorización and with which base run YAML of that repo."""

    run: bool
    base_config: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{1,80}\.ya?ml$")
    period: str | None = Field(
        None, pattern=r"^20\d{2}(0[1-9]|1[0-2])$", description="AAAAMM"
    )
    # Cleaned CSV in Azure (<container>/<blob>) and the folder for the outputs
    input_blob: str | None = Field(None, max_length=MAX_PATH_LENGTH)
    output_dir: str = Field("", max_length=MAX_PATH_LENGTH)

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if self.run and (self.base_config is None or self.period is None):
            raise ValueError("base_config and period are required to run priorización")
        return self


class PriorizacionRun(BaseModel):
    """What a priorización run reads and writes (resolved before building its YAML)."""

    input_blob: str
    input_container: str
    output_container: str
    output_dir: str
    step1_name: str
    step2_name: str
    geodata_prefix: str
    run_name: str


class ClientColumns(BaseModel):
    """Columns of the bottler's client base the gold package reads."""

    id: str = "pos_id"
    latitude: str = "pos_latitude"
    longitude: str = "pos_longitude"
    city: str = "pos_city"
    # Nearest-client columns of the BOTTLER version (ref_<label>_cercano)
    reference: list[str] = Field(
        default_factory=lambda: ["pos_id", "pos_gerencia", "pos_name", "pos_jefatura"]
    )
    # Header label of each reference column, in the same order: the standardized
    # BOTTLER file says ref_ID_cercano, ref_Descripción Estado_cercano, … (user,
    # 2026-12-03: "pon los entregables en ese formato/nombre/esquema"). Empty = the
    # column name itself
    reference_labels: list[str] = Field(
        default_factory=lambda: ["ID", "Descripción Estado", "NombreCliente", "Jefatura"]
    )

    def reference_headers(self) -> list[str]:
        """ref_<label>_cercano for each reference column."""
        labels = self.reference_labels
        return [
            f"ref_{labels[i] if i < len(labels) and labels[i] else column}_cercano"
            for i, column in enumerate(self.reference)
        ]


class GoldPackageRequest(BaseModel):
    """One gold delivery package (KO / BOTTLER results, Excel, maps, deck)."""

    scored_file: str
    clients_file: str
    territory_geojson: str = ""
    out_dir: Path
    bottler: str
    bottler_label: str
    # How the client is named on the deck (e.g. "Coca-Cola Andina")
    client_label: str
    country: str
    country_name: str
    country_label: str
    period: str
    period_label: str
    clients_total: int
    dataplor_total: int
    matched: int
    run_name: str
    contacts: list[str] = Field(default_factory=list)
    client_columns: ClientColumns = Field(default_factory=ClientColumns)
    # Local copy of the KO / BOTTLER CSVs and maps with the standardized delivery names
    # (Dataplor_on_premise_priority_Femsa_mx_202612_KO.csv…). Never uploaded: the blob
    # keeps the lowercase names (user, 2026-12-03). None = no copy
    local_copy_dir: Path | None = None
    # Categories the bottler asked to leave out (config category_exclusions): removed from
    # the priorización before anything is written, also for runs whose bronze predates the
    # rule (user, 2026-12-09: filter the existing ar/andina gold)
    excluded_categories: list[str] = Field(default_factory=list)

    @field_validator("excluded_categories")
    @classmethod
    def _excluded(cls, values: list[str]) -> list[str]:
        return normalize_categories(values)

    def names(self) -> dict[str, str]:
        base = f"{self.bottler}_{self.country}_{self.period}"
        return {
            "xlsx": f"{self.bottler}_{self.country_name}_analisis_oportunidad_on_premise_{self.period}.xlsx",
            "deck": f"prospecting_{self.bottler}_{self.country_name}_{self.period}.pptx",
            "ko_csv": f"dataplor_on_premise_priority_{base}_ko.csv",
            "bottler_csv": f"dataplor_on_premise_priority_{base}_bottler.csv",
            "full_csv": f"dataplor_on_premise_priority_{base}_completa.csv",
            "ko_map": f"prospection_map_{self.bottler}_ko.html",
            "bottler_map": f"prospection_map_{self.bottler}_bottler.html",
        }

    def delivery_names(self) -> dict[str, str]:
        """Standardized delivery names, for the local copy only (mixed case, as delivered)."""
        label = self.bottler_label
        base = f"Dataplor_on_premise_priority_{label}_{self.country}_{self.period}"
        return {
            "ko_csv": f"{base}_KO.csv",
            "bottler_csv": f"{base}_BOTTLER.csv",
            "ko_map": f"prospection_map_{label}_KO.html",
            "bottler_map": f"prospection_map_{label}_BOTTLER.html",
        }


class GoldPackageResult(BaseModel):
    root: list[str]
    ko: list[str]
    bottler: list[str]
    rows: int
    ko_rows: int
    bottler_rows: int
    ko_column_names: list[str]
    bottler_columns: int
    prioritized: int
    # The client base had latitude/longitude in each other's column (fixed, flagged)
    client_coordinates_swapped: bool = False
    figures: dict[str, Any]
    # Priorización rows removed per business_category at the bottler's request
    excluded_by_category: dict[str, int] = Field(default_factory=dict)


class PriorizacionResult(BaseModel):
    config_path: str
    outputs: list[str]  # container/blob paths written by priorización


SALES_PRIORITY_FILES = SALES_PRIORITY_INPUTS


class SalesPriorityDecision(_Answer):
    """Whether to run sales priority and the path of each file it needs (user,
    2026-12-03: it never runs with a file missing)."""

    run: bool
    sales_file: str | None = Field(None, max_length=MAX_PATH_LENGTH)
    clients_file: str | None = Field(None, max_length=MAX_PATH_LENGTH)
    datamatch_file: str | None = Field(None, max_length=MAX_PATH_LENGTH)
    dataplor_file: str | None = Field(None, max_length=MAX_PATH_LENGTH)
    altscore_file: str | None = Field(None, max_length=MAX_PATH_LENGTH)
    priority_file: str | None = Field(None, max_length=MAX_PATH_LENGTH)
    # Column of the client base with the channel (pos_channel, pos_subchannel...)
    client_channel_column: str | None = Field(
        None, pattern=r"^[A-Za-z0-9_ -]{1,80}$"
    )
    # Match = total_score above it, for a Front datamatch; empty = the Datamatch
    # loop's cleanup threshold (config datamatch.step_cleanup_threshold)
    datamatch_threshold: float | None = Field(None, gt=0, lt=1)

    @field_validator(*SALES_PRIORITY_FILES)
    @classmethod
    def _path(cls, value: str | None, info: ValidationInfo) -> str | None:
        if value is None or value == "":
            return None
        return _check_path(value, spec_for(str(info.field_name)).suffixes)

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if not self.run:
            return self
        missing = [name for name in SALES_PRIORITY_FILES if getattr(self, name) is None]
        if self.client_channel_column is None:
            missing.append("client_channel_column")
        if missing:
            raise ValueError(
                "sales priority needs every file to run; missing: " + ", ".join(missing)
            )
        return self

    def files(self) -> dict[str, str]:
        return {
            name: str(getattr(self, name))
            for name in SALES_PRIORITY_FILES
            if getattr(self, name) is not None
        }


class SalesPriorityRun(BaseModel):
    """One run of the scoring repo: local copies of its inputs and its work folder."""

    inputs: dict[str, str]  # input key -> local file
    work_dir: str
    client_channel_column: str
    # Client channel value -> on_premise | modern_trade | traditional_trade | other;
    # empty = the repo's own map
    channel_map: dict[str, str] = Field(default_factory=dict)
    correlation_id: str


class SalesPriorityResult(BaseModel):
    """What the scoring repo left in the work folder (local paths)."""

    deliverable: str  # priority file + predictions (8_merge_priority.py)
    predictions: str  # every no-match prospect with its features (6_final_output.py)
    reports: list[str]  # validation PNGs and model_summary.txt (5_analysis_output.py)
    log: str
    # Grade distribution of the training set that step 1 wrote to config.py
    grade_target_dist: dict[str, float] = Field(default_factory=dict)


class SalesPrepared(BaseModel):
    """The sales file as the repo reads it: pos_id, avg_per_year, avg_per_month."""

    path: str
    source_format: str  # SalesFormat value: procesado | resumido | crudo
    clients: int  # clients written
    dropped_negative: int = 0  # clients left out: negative net sales (returns)


class SalesInputsPrepared(BaseModel):
    """Datamatch, Dataplor and priorización as the repo reads them (local files)."""

    datamatch_file: str
    dataplor_file: str
    priority_file: str | None = None  # None when no priorización was given (main.py)
    datamatch_format: str  # DatamatchFormat value: front | final
    dataplor_format: str  # DataplorFormat value: silver | repo
    threshold: float | None = None  # used only with a Front datamatch
    matches: int
    no_matches: int
    priority_rows: int = 0
    # Prospects of the priorización the Datamatch calls match: step 8 leaves them out
    priority_matched: int = 0
    priority_renamed: list[str] = Field(default_factory=list)
    priority_filled: list[str] = Field(default_factory=list)
    altscore_file: str
    altscore_format: str  # AltscoreFormat value: puntos | clientes
    altscore_points: int  # Dataplor points with AltScore (the repo's stores)
    # no_match prospects (of the priorización, or of the Datamatch without one) with
    # AltScore: only those get a prediction
    prospects_with_altscore: int
    prospects_no_match: int
    # Distance (m) from each point to the AltScore point it took: p50, p90, p99, max
    altscore_distance_m: dict[str, float] = Field(default_factory=dict)


class SalesPriorityStaged(BaseModel):
    """Deliverable and reports copied to the gold mirror, with the figures of the QA."""

    files: list[str]  # deliverable CSV first, then the reports
    priority_rows: int
    rows: int
    predicted_rows: int
    duplicated_ids: int
    grades: dict[str, int]
    columns: list[str]


class ExecutiveReportOutcome(BaseModel):
    files: list[str]
    summary: dict[str, int | float | str]


class FrontResult(_Answer):
    """Result of the Front step after bronze: the file to clean and its JSON (blobs or local)."""

    result_file: str = Field(description="Result of the Front step (.csv or .parquet)")
    metadata_json: str = Field(description="JSON of that step")

    @field_validator("result_file")
    @classmethod
    def _result(cls, value: str) -> str:
        return _check_path(value, (".csv", ".parquet"))

    @field_validator("metadata_json")
    @classmethod
    def _json(cls, value: str) -> str:
        return _check_path(value, (".json",))


class PatternsDecision(_Answer):
    """OK to the created/updated country patterns (after seeing the diff)."""

    approved: bool
    note: str | None = Field(None, max_length=MAX_NOTE_LENGTH)


class FranchiseFlag(_Answer):
    name: str = Field(min_length=1, max_length=200)
    marca: str = Field(min_length=1, max_length=100)


class FranchiseReview(_Answer):
    """Claude Code's review: franchises still present (exact names) or a CSV with them."""

    flagged: list[FranchiseFlag] = Field(default_factory=list, max_length=20_000)
    flagged_file: str | None = None

    @field_validator("flagged_file")
    @classmethod
    def _csv_file(cls, value: str | None) -> str | None:
        return None if value is None else _check_path(value, (".csv",))


class FranchiseDecision(_Answer):
    remove: bool
    note: str | None = Field(None, max_length=MAX_NOTE_LENGTH)
