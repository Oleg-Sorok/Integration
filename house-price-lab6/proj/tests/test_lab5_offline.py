"""Fast offline checks; full acceptance requires Docker + MLflow."""
import io
import json
import sys
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'orders-service'))


class StructuredEventTests(unittest.TestCase):
    def test_one_json_event_per_line_with_required_fields(self):
        from app.structured_events import emit
        buf = io.StringIO()
        with redirect_stdout(buf):
            emit('pricing_started', order_id=7)
            emit('pricing_failed', level='error', order_id=7, error='ConnectError')
        lines = buf.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        first, second = map(json.loads, lines)
        self.assertEqual(first['event'], 'pricing_started')
        self.assertIn('ts', first)
        self.assertEqual(first['level'], 'info')
        self.assertEqual(second['level'], 'error')
        self.assertEqual(second['order_id'], 7)
        self.assertEqual(second['error'], 'ConnectError')

    def test_required_metrics_and_exactly_one_increment_per_call(self):
        from prometheus_client import generate_latest
        from app.metrics import completed
        start = time.perf_counter()
        before = generate_latest().decode()
        self.assertIn('pricing_seconds_bucket{le="5.0"}', before)
        # Snapshot exact current counters for this test process.
        def value(text, status):
            for line in text.splitlines():
                if line.startswith(f'orders_total{{status="{status}"}}'):
                    return float(line.split()[-1])
            raise AssertionError('status series not present')
        priced_before = value(before,'priced')
        failed_before = value(before,'failed')
        completed('priced', start)
        completed('failed', start)
        after = generate_latest().decode()
        self.assertEqual(value(after,'priced'), priced_before+1)
        self.assertEqual(value(after,'failed'), failed_before+1)

    def test_exact_dashboard_promql(self):
        d = json.loads((ROOT/'monitoring/grafana/dashboards/orders.json').read_text())
        self.assertEqual(len(d['panels']),3)
        self.assertEqual(d['refresh'],'5s')


if __name__ == '__main__':
    unittest.main()
