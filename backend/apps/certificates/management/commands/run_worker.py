"""Dedicated background worker OS service for UniCertPortal (PDF generation & Excel imports)."""

from __future__ import annotations

import logging
import os
import signal
import socket
import time
import uuid

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from apps.certificates.jobs import claim_next_job, execute_job, recover_stale_jobs, touch_worker_heartbeat

logger = logging.getLogger("unicert.worker")


class Command(BaseCommand):
    help = "Run the persistent U-CERT background job worker."

    def add_arguments(self, parser):
        parser.add_argument("--poll-interval", type=float, default=1.5, help="Seconds between queue polls.")
        parser.add_argument("--once", action="store_true", help="Process due jobs once and exit (useful for tests/cron).")

    def handle(self, *args, **options):
        poll_interval = float(options["poll_interval"])
        run_once = bool(options["once"])
        worker_id = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        stopping = False

        def _handle_sig(signum, _frame):
            nonlocal stopping
            logger.info("Worker %s received signal %s; shutting down gracefully...", worker_id, signum)
            stopping = True

        signal.signal(signal.SIGINT, _handle_sig)
        if hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, _handle_sig)

        logger.info("Starting U-CERT worker %s", worker_id)
        last_recovery = 0.0
        while not stopping:
            close_old_connections()
            now_mono = time.monotonic()
            if now_mono - last_recovery >= 15.0:
                recovered = recover_stale_jobs()
                if recovered:
                    logger.warning("Recovered %d stale background job(s)", recovered)
                last_recovery = now_mono

            touch_worker_heartbeat(worker_id)
            job = claim_next_job(worker_id)
            if job is not None:
                touch_worker_heartbeat(worker_id, current_job_id=str(job.id))
                execute_job(str(job.id), worker_id=worker_id, manage_connections=True)
                touch_worker_heartbeat(worker_id, current_job_id="", processed_delta=1)
                if run_once:
                    continue
            else:
                if run_once:
                    break
                time.sleep(poll_interval)

        logger.info("U-CERT worker %s stopped cleanly.", worker_id)
