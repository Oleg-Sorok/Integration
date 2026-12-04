"""HTTP exporter for the RQ worker, reading workhorse multiprocess files."""
import os
from prometheus_client import CollectorRegistry, multiprocess, start_http_server


def main():
    if not os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        raise RuntimeError("PROMETHEUS_MULTIPROC_DIR must be configured")
    registry = CollectorRegistry()
    multiprocess.MultiProcessCollector(registry)
    # The exporter runs as a separate process, so the fork-based RQ worker
    # remains single-threaded before forking a job workhorse.
    start_http_server(8002, addr="0.0.0.0", registry=registry)
    import time
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
