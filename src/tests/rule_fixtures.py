"""Read source rule fixtures from Excel, never a duplicated JSON catalogue."""

from pathlib import Path

from src.catalogue import build_catalogue
from src.workbooks import load_rules

ROOT = Path(__file__).resolve().parents[2]
REFERENCE_WORKBOOK = ROOT / "inputs" / "requirements_rules.xlsx"
SOURCE_WORKBOOK = REFERENCE_WORKBOOK if REFERENCE_WORKBOOK.is_file() else ROOT / "misc" / "rules.xlsx"
SOURCE_RULES = load_rules(SOURCE_WORKBOOK)
# Tests needing interpretation fields obtain them through the same runtime
# catalogue builder as the interfaces; descriptions and weights come from Excel.
CANONICAL = {spec["id"]: spec for spec in build_catalogue(SOURCE_RULES)}
