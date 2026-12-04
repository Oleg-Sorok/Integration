"""Offline structural checks for Practice 5. Standard library only.

Runtime integration tests require Docker Desktop: see README.md.
"""
from pathlib import Path
import json
import re
import sys

ROOT = Path(__file__).resolve().parent.parent


def check(ok, text):
    if not ok:
        raise AssertionError(text)
    print('PASS:', text)


def main():
    compose = (ROOT / 'docker-compose.yaml').read_text(encoding='utf-8')
    prom = (ROOT / 'monitoring/prometheus.yml').read_text(encoding='utf-8')
    alerts = (ROOT / 'monitoring/alerts.yml').read_text(encoding='utf-8')
    dashboard = json.loads((ROOT / 'monitoring/grafana/dashboards/orders.json').read_text(encoding='utf-8'))
    deps = (ROOT / 'pyproject.toml').read_text(encoding='utf-8')
    worker = (ROOT / 'orders-service/app/worker_entry.py').read_text(encoding='utf-8')
    metrics = (ROOT / 'orders-service/app/metrics.py').read_text(encoding='utf-8')
    gitignore = (ROOT / '.gitignore').read_text(encoding='utf-8')

    for name in ('postgres','mlflow','orders-api','orders-worker','forecast-api','redis','prometheus','grafana'):
        check(bool(re.search(rf'^  {re.escape(name)}:',compose,re.M)), f'Compose service {name}')
    check('prom/prometheus:v3.3.1' in compose and 'grafana/grafana:11.6.0' in compose, 'Pinned monitoring images')
    check('GF_SECURITY_ADMIN_PASSWORD__FILE: /run/secrets/grafana_password' in compose,
          'Grafana password is read from Docker secret')
    check('127.0.0.1:${PROMETHEUS_PORT:-9090}:9090' in compose and
          '127.0.0.1:${GRAFANA_PORT:-3000}:3000' in compose, 'Loopback-only monitoring host ports')
    check('prometheus-client==0.22.1' in deps, 'Prometheus dependency declared in shared workspace')
    check('PROMETHEUS_MULTIPROC_DIR' in worker and 'metrics_server' in worker,
          'Multiprocess RQ worker metrics exporter')
    check('orders_total' in metrics and 'pricing_seconds' in metrics and '5.0' in metrics,
          'Required counter and histogram / 5-second bucket')
    check('scrape_interval: 5s' in prom and 'evaluation_interval: 5s' in prom,
          '5-second scrape and evaluation intervals')
    for target in ['orders-api:8000', 'forecast-api:8001', 'orders-worker:8002']:
        check(target in prom, f'Prometheus scrapes {target}')
    check('alerts.yml' in prom and 'increase(orders_total{status="failed"}[5m]) > 0' in alerts,
          'PricingFailures alert rule')
    check(dashboard.get('refresh') in ('5s','10s') and len(dashboard['panels']) == 3,
          'Provisioned dashboard with exactly three panels and <=10s refresh')
    expressions = [p['targets'][0]['expr'] for p in dashboard['panels']]
    needed = [
        'sum by (status) (rate(orders_total[1m]))',
        'histogram_quantile(0.95, sum by (le) (rate(pricing_seconds_bucket[5m])))',
        'sum(rate(pricing_seconds_bucket{le="5.0"}[5m])) / sum(rate(pricing_seconds_count[5m]))',
    ]
    check(expressions == needed, 'Exact required PromQL expressions')
    check('secrets/grafana_password.txt' in gitignore and 'secrets/*' in gitignore
          and '!secrets/*.example' in gitignore,
          'Grafana password excluded by Git ignore rules (may exist locally after startup)')
    check((ROOT/'secrets/grafana_password.example').exists(), 'Committed placeholder secret example')
    for service in ('orders-service','forecast-service'):
        main = (ROOT/f'{service}/app/main.py').read_text(encoding='utf-8')
        check("@app.get('/metrics'" in main, f'{service} exposes /metrics')
    print('All Practice 5 static structure checks PASSED.')


if __name__ == '__main__':
    main()
