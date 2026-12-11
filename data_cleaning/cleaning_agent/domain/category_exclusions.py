"""Pre-filter rule: categories left out of the prospection.

Unlike ``beverage_categories`` these points DO sell beverages (bars, hotels, gyms...), so the
list lives in config.yaml under ``category_exclusions`` instead of in the global rule.

User, 2026-12-09 (ar/andina feedback): "remover puntos que conversamos (categorías)"; the
categories were sent written with spaces, which become ``_`` to match Dataplor's
``business_category``. User, 2026-12-11: "they should be general, not just for arg, unless
the user explicitely tells you otherwise": ``general`` applies to every country and bottler,
and ``por_bottler.<pais>.<bottler>`` adds categories only when a person asks for one bottler.
"""

from collections.abc import Iterable, Mapping


def normalize_category(value: str) -> str:
    """``"Night Club "`` -> ``"night_club"``: Dataplor's business_category spelling."""
    return "_".join(value.lower().split())


def normalize_categories(values: Iterable[str]) -> list[str]:
    """Normalized, without blanks or repeats, in the order given."""
    seen: dict[str, None] = {}
    for value in values:
        category = normalize_category(value)
        if category:
            seen.setdefault(category, None)
    return list(seen)


def excluded_categories_for(
    general: Iterable[str],
    by_bottler: Mapping[str, Mapping[str, Iterable[str]]],
    country: str,
    bottler: str,
) -> list[str]:
    """The general excluded categories, plus the ones asked for this bottler, if any."""
    for_country = by_bottler.get(country.lower().strip()) or {}
    extra = for_country.get(normalize_category(bottler)) or []
    return normalize_categories([*general, *extra])
