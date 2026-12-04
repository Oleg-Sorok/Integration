"""Start metrics exporter + fork-based RQ worker in one Docker container."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from redis import Redis
from rq import Queue, Worker


def main():
    # An old metric directory must not count previous container runs again.
    metric_dir = Path(os.environ.get("PROMETHEUS_MULTIPROC_DIR", "/tmp/rq-prometheus"))
    shutil.rmtree(metric_dir, ignore_errors=True)
    metric_dir.mkdir(parents=True)
    os.environ["PROMETHEUS_MULTIPROC_DIR"] = str(metric_dir)
    exporter = subprocess.Popen([sys.executable, "-m", "app.metrics_server"], env=os.environ.copy())
    try:
        redis = Redis.from_url(os.environ.get("REDIS_URL", "redis://redis:6379/0"))
        queue = Queue("pricing", connection=redis)
        worker = Worker([queue], connection=redis)
        worker.work()
    finally:
        exporter.terminate()
        try:
            exporter.wait(timeout=5)
        except subprocess.TimeoutExpired:
            exporter.kill()


if __name__ == "__main__":
    main()
