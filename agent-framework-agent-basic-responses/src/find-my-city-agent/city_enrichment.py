from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from pathlib import Path


DATA_DIR = Path(__file__).resolve().parent / "data"


@dataclass(frozen=True)
class CityStateResult:
    legal_name: str
    dot_number: str | None
    city: str
    state: str
    source: str
    confidence: float
    status: str
    notes: str


def resolve_city_state(legal_name: str, dot_number: str | None = None) -> str:
    """
    Resolve city and state for a carrier business.

    Returns JSON. Never invents city/state; unresolved records return UNKNOWN.
    """
    legal_name = legal_name.strip()
    dot_number = str(dot_number).strip() if dot_number else None
    row = _find_seed_row(legal_name=legal_name, dot_number=dot_number)
    if not row:
        result = CityStateResult(
            legal_name=legal_name,
            dot_number=dot_number,
            city="Unknown",
            state="UNKNOWN",
            source="unresolved",
            confidence=0.0,
            status="needs_review",
            notes=(
                "City/state was not verified from the current enrichment source. "
                "Route downstream opportunity to Inside Sales Queue for review."
            ),
        )
    else:
        result = CityStateResult(
            legal_name=legal_name,
            dot_number=dot_number,
            city=row["city"],
            state=row["state"],
            source=row.get("source", "city_state_seed.csv"),
            confidence=float(row.get("confidence", "0.0")),
            status="resolved",
            notes="City/state resolved from governed enrichment source.",
        )
    return json.dumps(asdict(result), indent=2)


def _find_seed_row(legal_name: str, dot_number: str | None) -> dict[str, str] | None:
    path = DATA_DIR / "city_state_seed.csv"
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    if dot_number:
        for row in rows:
            if row["dot_number"].strip() == dot_number:
                return row

    normalized_name = _norm(legal_name)
    for row in rows:
        if _norm(row["legal_name"]) == normalized_name:
            return row
    return None


def _norm(value: str) -> str:
    return " ".join(value.upper().split())
