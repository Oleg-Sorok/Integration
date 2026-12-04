"""Model is fetched from the MLflow registry on each service start."""
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

import mlflow
from mlflow.tracking import MlflowClient
from fastapi import FastAPI, Request, Response
from app.model import to_dataframe
from app.rag import explain
from app.schemas import PredictRequest, PredictResponse
from app.structured_events import emit
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

logging.basicConfig(level=logging.INFO)
log = logging.getLogger('forecast')
MODEL_NAME = os.getenv('MODEL_NAME', 'house-price')
MODEL_ALIAS = os.getenv('MODEL_ALIAS', 'prod')
mlflow.set_tracking_uri(os.getenv('MLFLOW_TRACKING_URI', 'http://mlflow:5000'))

@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        client = MlflowClient()
        mv = client.get_model_version_by_alias(MODEL_NAME, MODEL_ALIAS)
        model = mlflow.pyfunc.load_model(f'models:/{MODEL_NAME}@{MODEL_ALIAS}')
        stats_run_id = mv.tags.get('stats_run_id') or mv.run_id
        if not stats_run_id:
            raise RuntimeError('Registry model version has no stats_run_id / run_id provenance')
        stats_file = mlflow.artifacts.download_artifacts(run_id=stats_run_id, artifact_path='data_stats.json')
        stats = json.loads(Path(stats_file).read_text(encoding='utf-8'))
    except Exception as exc:
        log.exception('FAIL-FAST: registry alias %s@%s unavailable', MODEL_NAME, MODEL_ALIAS)
        raise RuntimeError(f'Cannot resolve registry alias {MODEL_NAME}@{MODEL_ALIAS}: {exc}') from exc
    app.state.model = model
    app.state.model_version = str(mv.version)
    app.state.data_stats = stats
    log.info('Loaded model %s@%s resolved version=%s', MODEL_NAME, MODEL_ALIAS, mv.version)
    yield

app = FastAPI(title='Forecast API: MLflow registry', lifespan=lifespan)

@app.get('/health')
def health():
    return {'status':'ok', 'model_name':MODEL_NAME, 'model_alias':MODEL_ALIAS,
            'model_version':app.state.model_version}

@app.get('/model/data-stats')
def data_stats():
    return app.state.data_stats

@app.get('/metrics', include_in_schema=False)
def metrics():
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post('/predict', response_model=PredictResponse)
def predict(req: PredictRequest, request: Request):
    t0 = time.perf_counter()
    order_id = request.headers.get('X-Order-Id')
    # O2: a numeric identifier can correlate Forecast events with Orders events.
    if order_id is not None and not order_id.isdecimal():
        order_id = None
    try:
        result = float(app.state.model.predict(to_dataframe(req.model_dump()))[0])
        duration_ms = round((time.perf_counter() - t0) * 1000, 3)
        price = round(result, 2)
        details = {'predicted_price': price, 'latency_ms': duration_ms,
                   'model_version': app.state.model_version}
        if order_id is not None:
            details['order_id'] = int(order_id)
        emit('predict', **details)
        return PredictResponse(predicted_price=price, currency='USD',
                               model_version=app.state.model_version,
                               latency_ms=round(duration_ms, 2))
    except Exception as exc:
        details = {'predicted_price': None,
                   'latency_ms': round((time.perf_counter() - t0) * 1000, 3),
                   'model_version': app.state.model_version,
                   'error': type(exc).__name__}
        if order_id is not None:
            details['order_id'] = int(order_id)
        emit('predict', level='error', **details)
        raise


@app.post('/explain')
def explain_valuation(req: PredictRequest, request: Request):
    """Return a price explanation grounded in passages retrieved from the knowledge base."""
    prediction = predict(req, request)
    result = explain(
        req.model_dump(),
        prediction.predicted_price,
        prediction.model_version,
    )
    order_id = request.headers.get('X-Order-Id')
    details = {
        'status': result['status'],
        'model_version': result['model_version'],
        'generator_model': result['generator_model'],
    }
    if order_id is not None and order_id.isdecimal():
        details['order_id'] = int(order_id)
    emit('rag_explanation', **details)
    return result
