"""Bundled, offline pricing table for dollar-estimate display only. Ported
from meshai-claude-code's bundled fallback table (that module also fetches
live rates over the network; ghostspan is fully offline, so only the
fallback dict is kept here, with no network path at all). Detection always
runs on tokens, never on dollars; dollar figures are computed exclusively
from this table or a user-supplied --price-map, never fetched."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

# Date the rates below were last verified against provider pricing pages.
PRICES_AS_OF = "2026-07-06"

# model -> (input $ per 1K tokens, output $ per 1K tokens)
PRICING_TABLE: dict[str, tuple[float, float]] = {
    "claude-fable-5": (0.010, 0.050),
    "claude-opus-4-8": (0.005, 0.025),
    "claude-opus-4-7": (0.005, 0.025),
    "claude-opus-4-6": (0.005, 0.025),
    "claude-sonnet-5": (0.003, 0.015),
    "claude-sonnet-4-6": (0.003, 0.015),
    "claude-haiku-4-5": (0.001, 0.005),
}


def load_price_map(path: str) -> dict[str, tuple[float, float]]:
    """Load a user-supplied --price-map JSON file. Shape:
    {"model-name": {"input_per_1k": 0.003, "output_per_1k": 0.015}, ...}

    Raises ValueError (not a bare AttributeError/TypeError/KeyError) on any
    structural mismatch, with a message naming the offending entry, so the
    CLI can turn it into a clean usage error instead of a traceback.
    """
    raw = json.loads(Path(path).read_text())
    if not isinstance(raw, dict):
        raise ValueError(f"--price-map must be a JSON object of model -> rates, got {type(raw).__name__}")
    out: dict[str, tuple[float, float]] = {}
    for model, v in raw.items():
        if not isinstance(v, dict):
            raise ValueError(
                f"--price-map entry {model!r} must be an object with input_per_1k/output_per_1k, "
                f"got {type(v).__name__}"
            )
        if "input_per_1k" not in v or "output_per_1k" not in v:
            raise ValueError(f"--price-map entry {model!r} is missing input_per_1k/output_per_1k")
        try:
            out[model] = (float(v["input_per_1k"]), float(v["output_per_1k"]))
        except (TypeError, ValueError) as e:
            raise ValueError(f"--price-map entry {model!r} has non-numeric rates: {e}")
    return out


def estimate_cost_usd(
    model: Optional[str],
    input_tokens: Optional[int],
    output_tokens: Optional[int],
    price_map: Optional[dict[str, tuple[float, float]]] = None,
) -> Optional[float]:
    if not model or input_tokens is None or output_tokens is None:
        return None
    table = price_map if price_map is not None else PRICING_TABLE
    pair = table.get(model)
    if pair is None:
        return None
    inp, out = pair
    cost = (input_tokens / 1000) * inp + (output_tokens / 1000) * out
    return round(cost, 6)
