"""Bound reads even when servers omit Content-Length or never finish a line."""

import json
from typing import Any, BinaryIO

JSON_LIMIT = 8 * 1024 * 1024


def read_json(response: BinaryIO, limit: int = JSON_LIMIT) -> Any:
    data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("JSON response too large")
    return json.loads(data)
