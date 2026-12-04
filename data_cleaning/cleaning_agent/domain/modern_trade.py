"""Pre-filter rule for a 'tradicional' run: modern-trade points leave before bronze.

User, 2026-12-03 (cl/embonor, "agrega un paso de filtrar canal moderno"), following the
prospecting guide (step 1, point 4): supermarkets and chains are not traditional trade.

A point is modern trade when:
- Dataplor names its chain (``chain_name`` or ``chain_id``): pharmacies, gas stations and
  convenience stores leave only this way, an independent one stays; or
- its ``business_category`` is a modern-trade format, chain or not (supermarkets, malls,
  department stores, hypermarkets, wholesale clubs...).
"""

from collections.abc import Iterable

MODERN_TRADE_CATEGORIES = frozenset(
    {
        "department_store",
        "discount_store",
        "hypermarket",
        "outlet_mall",
        "outlet_store",
        "shopping_center",
        "supermarket",
        "warehouse_club",
        "warehouse_store",
        "wholesale_club",
        "wholesaler",
    }
)


def _filled(value: str | None) -> bool:
    return bool(value and value.strip())


def is_modern_trade(
    business_category: str | None, chain_name: str | None, chain_id: str | None
) -> bool:
    """True when the point belongs to modern trade (a chain or a modern format)."""
    if _filled(chain_name) or _filled(chain_id):
        return True
    return business_category in MODERN_TRADE_CATEGORIES


def modern_trade_flags(
    business_categories: Iterable[str | None],
    chain_names: Iterable[str | None],
    chain_ids: Iterable[str | None],
) -> list[bool]:
    """``is_modern_trade`` row by row, over three aligned columns."""
    return [
        is_modern_trade(category, name, chain)
        for category, name, chain in zip(
            business_categories, chain_names, chain_ids, strict=True
        )
    ]
