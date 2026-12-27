"""Per-user frontend model visibility (stage 1: frontend filter only).

This module holds the pure helpers for the administrator's "user model
permissions" configuration:

* ``load_model_catalog`` reads the JSON catalog of selectable models (written
  at deploy time from the Open WebUI admin API).  When the file is missing or
  invalid a built-in fallback catalog of the known chatgpt-connect models is
  used so the admin page still renders.
* ``filter_models_payload`` filters an Open WebUI model-list JSON payload down
  to the ids a restricted user is allowed to see.

Scope note: this round only hides restricted models from the frontend model
list (``GET /api/models`` and friends).  Server-side rejection of direct
model calls (chat/completions) is intentionally NOT implemented here and is a
separate follow-up.
"""

from __future__ import annotations

import json
import os
from typing import Any, Iterable

# Open WebUI's frontend (lib/apis/index.ts getModels) calls /api/models and
# /api/models/base; the admin settings page additionally uses /api/models/base.
# /api/v1/models* is included defensively (same {"data": [...]} shape).
MODEL_LIST_PATHS = frozenset(
    {
        "/api/models",
        "/api/models/base",
        "/api/v1/models",
        "/api/v1/models/base",
    }
)

# Fallback catalog used when the deploy-time catalog file is unavailable.
DEFAULT_MODEL_IDS = (
    "gpt-6.3-astra",
    "gpt-6.2-astra",
    "gpt-6.2-sol",
    "gpt-6.1-terra",
    "gpt-6.1-sol",
    "gpt-6-astra",
    "gpt-6-sol",
    "gpt-6-luna",
    "gpt-5.6-luna",
)

_PAYLOAD_LIST_KEYS = ("data", "models")


def _clean_entry(item: Any) -> dict[str, str] | None:
    if not isinstance(item, dict):
        return None
    model_id = item.get("id")
    if not isinstance(model_id, str):
        return None
    model_id = model_id.strip()
    if not model_id:
        return None
    name = item.get("name")
    if not isinstance(name, str) or not name.strip():
        name = model_id
    return {"id": model_id, "name": name.strip()}


def default_catalog() -> list[dict[str, str]]:
    return [{"id": model_id, "name": model_id} for model_id in DEFAULT_MODEL_IDS]


def load_model_catalog(path: str | None) -> list[dict[str, str]]:
    """Return [{"id","name"}] from a JSON catalog file, else the built-in list.

    Accepted file shapes: ``{"models": [{"id","name"}...]}`` or a bare list of
    the same objects.  Any read/parse problem falls back to the built-in list
    (never raises: the admin page must still render).
    """
    if isinstance(path, str) and path:
        try:
            if os.path.isfile(path):
                with open(path, encoding="utf-8") as fh:
                    raw = json.load(fh)
                if isinstance(raw, dict):
                    raw = raw.get("models")
                if isinstance(raw, list):
                    entries: list[dict[str, str]] = []
                    seen: set[str] = set()
                    for item in raw:
                        entry = _clean_entry(item)
                        if entry is None or entry["id"] in seen:
                            continue
                        seen.add(entry["id"])
                        entries.append(entry)
                    if entries:
                        return entries
        except Exception:
            pass
    return default_catalog()


def catalog_ids(catalog: Iterable[dict[str, str]]) -> list[str]:
    out: list[str] = []
    for entry in catalog:
        if isinstance(entry, dict):
            mid = entry.get("id")
            if isinstance(mid, str) and mid and mid not in out:
                out.append(mid)
    return out


def _keep(items: list[Any], allowed: set[str]) -> list[Any]:
    kept: list[Any] = []
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"] in allowed:
            kept.append(item)
    return kept


def filter_models_payload(payload: Any, allowed_ids: Iterable[str]) -> Any:
    """Return payload with list entries limited to ``allowed_ids``.

    Handles ``{"data": [...]}`` / ``{"models": [...]}`` (Open WebUI's model
    list shape) and a bare list.  Anything else is returned unchanged.
    """
    allowed = {str(mid) for mid in allowed_ids}
    if isinstance(payload, list):
        return _keep(payload, allowed)
    if isinstance(payload, dict):
        for key in _PAYLOAD_LIST_KEYS:
            value = payload.get(key)
            if isinstance(value, list):
                out = dict(payload)
                out[key] = _keep(value, allowed)
                return out
    return payload