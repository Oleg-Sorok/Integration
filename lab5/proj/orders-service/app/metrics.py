"""Pricing domain metrics.

For RQ, PROMETHEUS_MULTIPROC_DIR is configured *before* importing this
module. Worker child processes write counter and histogram values to the
multiprocess directory; the worker metrics server aggregates them.
"""
import time
from prometheus_client import Counter, Histogram

ORDERS_TOTAL = Counter(
    "orders_total",
    "Orders reaching a persisted terminal state, exactly once per completion",
    ["status"],
)
PRICING_SECONDS = Histogram(
    "pricing_seconds",
    "Wall-clock duration of a pricing operation in seconds",
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 7.5, 10.0, 30.0, float("inf")),
)
# Export both statuses even before traffic. Never label with order_id.
ORDERS_TOTAL.labels(status="priced")
ORDERS_TOTAL.labels(status="failed")


def completed(status: str, started_at: float) -> float:
    if status not in ("priced", "failed"):
        raise ValueError("Only terminal order statuses are observable")
    duration = max(0.0, time.perf_counter() - started_at)
    PRICING_SECONDS.observe(duration)
    ORDERS_TOTAL.labels(status=status).inc()
    return round(duration * 1000, 3)
