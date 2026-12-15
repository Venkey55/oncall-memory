"""Read the synthetic incident datasets shipped with the repo."""
from __future__ import annotations

import json
from typing import Any

from .config import ROOT
from .models import Alert, HistoricalIncident

DATA_DIR = ROOT / "data"


def _read_json(name: str) -> Any:
    with open(DATA_DIR / name, encoding="utf-8") as fh:
        return json.load(fh)


def load_alerts() -> list[Alert]:
    return [Alert.model_validate(item) for item in _read_json("demo_alerts.json")]


def load_seed_incidents() -> list[dict]:
    return [HistoricalIncident.model_validate(item).model_dump() for item in _read_json("seed_incidents.json")]


def load_runbooks() -> list[dict]:
    return _read_json("runbooks.json")
