"""Pre-filter rule: categories a bottler asked to leave out of its prospection.

Unlike ``beverage_categories`` these points DO sell beverages (bars, hotels, gyms...): the
bottler decided it does not want them as prospects, so the list lives in config.yaml under
``category_exclusions.<pais>.<bottler>`` instead of in the global rule.

User, 2026-12-09 (ar/andina feedback): "remover puntos que conversamos (categorías)"; the
categories were sent written with spaces, which become ``_`` to match Dataplor's
``business_category``.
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
    exclusions: Mapping[str, Mapping[str, Iterable[str]]],
    country: str,
    bottler: str,
) -> list[str]:
    """The bottler's excluded categories for that country; empty when it has none."""
    by_bottler = exclusions.get(country.lower().strip()) or {}
    return normalize_categories(by_bottler.get(normalize_category(bottler)) or [])
