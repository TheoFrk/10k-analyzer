"""Stable, human-readable financial inputs for PD scoring requests."""

from __future__ import annotations


# The public dataset calls these values X1..X18.  Requests deliberately use
# accounting names; X8 (market capitalisation) is not part of this model.
INPUT_TO_X = {
    "current_assets": "X1",
    "cost_of_goods_sold": "X2",
    "depreciation_and_amortization": "X3",
    "ebitda": "X4",
    "inventory": "X5",
    "net_income": "X6",
    "total_receivables": "X7",
    "net_sales": "X9",
    "total_assets": "X10",
    "long_term_debt": "X11",
    "ebit": "X12",
    "gross_profit": "X13",
    "current_liabilities": "X14",
    "retained_earnings": "X15",
    "total_revenue": "X16",
    "total_liabilities": "X17",
    "operating_expenses": "X18",
}

INPUT_LABELS_DE = {
    "current_assets": "Kurzfristiges Vermögen",
    "cost_of_goods_sold": "Herstellungskosten",
    "depreciation_and_amortization": "Abschreibungen und Amortisation",
    "ebitda": "EBITDA",
    "inventory": "Vorräte",
    "net_income": "Jahresüberschuss",
    "total_receivables": "Forderungen",
    "net_sales": "Nettoverkaufserlöse",
    "total_assets": "Bilanzsumme",
    "long_term_debt": "Langfristige Finanzschulden",
    "ebit": "EBIT",
    "gross_profit": "Bruttoergebnis",
    "current_liabilities": "Kurzfristige Verbindlichkeiten",
    "retained_earnings": "Gewinnrücklagen / kumuliertes Defizit",
    "total_revenue": "Gesamtumsatz",
    "total_liabilities": "Gesamtverbindlichkeiten",
    "operating_expenses": "Betriebsaufwendungen",
}

FINANCIAL_INPUT_FIELDS = tuple(INPUT_TO_X)
