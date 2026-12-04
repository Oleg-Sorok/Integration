"""RQ workhorse: structured events and exactly-once metrics on committed terminal transition."""
import time
import httpx
from sqlalchemy import update
from app.database import SessionLocal
from app.forecast_client import FORECAST_TIMEOUT, FORECAST_URL
from app.metrics import completed
from app.models import Order
from app.schemas import FEATURE_FIELDS
from app.structured_events import emit


def run_prediction(order_id: int, revision: int):
    with SessionLocal() as db:
        order = db.get(Order, order_id)
        if order is None or order.prediction_revision != revision or order.status != "pending":
            emit("pricing_skipped", order_id=order_id, revision=revision, reason="stale_or_missing")
            return
        features = {key: getattr(order, key) for key in FEATURE_FIELDS}

    started_at = time.perf_counter()
    emit("pricing_started", order_id=order_id, revision=revision, source="rq_worker")
    price = None
    version = None
    error_text = None
    terminal_status = "failed"
    for attempt in (1, 2):
        try:
            with httpx.Client(timeout=FORECAST_TIMEOUT) as client:
                response = client.post(
                    f"{FORECAST_URL}/predict",
                    json=features,
                    headers={"X-Order-Id": str(order_id)},  # optional O2: order correlation
                )
                response.raise_for_status()
                payload = response.json()
                price = float(payload["predicted_price"])
                version = str(payload["model_version"])
                terminal_status = "priced"
                break
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            error_text = f"{type(exc).__name__}: {str(exc)[:150]}"
            emit("pricing_retry", level="warning", order_id=order_id, attempt=attempt, error=error_text)
            if attempt == 1:
                time.sleep(0.4)

    # Update only if still pending and at the same revision. This prevents both
    # double counting and overwrites from stale/retried RQ jobs.
    with SessionLocal.begin() as db:
        result = db.execute(
            update(Order)
            .where(Order.id == order_id, Order.prediction_revision == revision, Order.status == "pending")
            .values(status=terminal_status, predicted_price=price, model_version=version)
        )
        updated = result.rowcount

    if updated == 1:
        duration_ms = completed(terminal_status, started_at)
        if terminal_status == "priced":
            emit("pricing_succeeded", order_id=order_id, duration_ms=duration_ms,
                 model_version=version, source="rq_worker")
        else:
            emit("pricing_failed", level="error", order_id=order_id,
                 duration_ms=duration_ms, error=error_text or "ForecastUnavailable", source="rq_worker")
    else:
        emit("pricing_discarded", order_id=order_id, revision=revision, reason="outdated_revision")
