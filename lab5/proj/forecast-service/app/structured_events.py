"""Emit a single structured forecast event without leaking incoming PII."""
import json
import sys
import threading
from datetime import datetime, timezone
from typing import Any


_write_lock = threading.Lock()


def emit(event: str, *, level: str = "info", **details: Any) -> None:
    record = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "level": level,
        "event": event,
        **details,
    }
    with _write_lock:
        sys.stdout.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        sys.stdout.flush()
