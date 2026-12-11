from __future__ import annotations

import logging
import signal
import threading
import time
from datetime import UTC, datetime

from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings
from ..db.models import SqlInspection
from ..services.orchestrator import MigrationOrchestrator
from ..services.repository import (
    claim_next_inspection,
    claim_next_run,
    new_worker_id,
)
from ..services.sql_inspector import inspect_sql_server
from ..services.worker_status import WorkerHeartbeatStore

logger = logging.getLogger(__name__)


class WorkerLoop:
    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        orchestrator: MigrationOrchestrator,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.orchestrator = orchestrator
        self.worker_id = new_worker_id()
        self.stopping = False
        self.heartbeats = WorkerHeartbeatStore(settings)
        self._status_lock = threading.Lock()
        self._heartbeat_stop = threading.Event()
        self._active_run_id: str | None = None

    def stop(self, _signum: int, _frame: object) -> None:
        self.stopping = True

    def run(self) -> None:
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        logger.info("Migration worker %s started", self.worker_id)
        self._write_heartbeat("starting")
        heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop,
            name=f"heartbeat-{self.worker_id}",
            daemon=True,
        )
        heartbeat_thread.start()
        try:
            while not self.stopping:
                worked = self._run_one_migration()
                worked = self._run_one_inspection() or worked
                if not worked:
                    time.sleep(self.settings.worker_poll_seconds)
        finally:
            self._heartbeat_stop.set()
            heartbeat_thread.join(timeout=2)
            self._write_heartbeat("stopped")

    def _write_heartbeat(self, status: str) -> None:
        with self._status_lock:
            active_run_id = self._active_run_id
        try:
            self.heartbeats.write(
                worker_id=self.worker_id,
                hostname=self.worker_id.split("@", 1)[-1],
                status=status,
                active_run_id=active_run_id,
            )
        except OSError:
            logger.warning("Unable to write worker heartbeat", exc_info=True)

    def _heartbeat_loop(self) -> None:
        while not self._heartbeat_stop.wait(self.settings.worker_heartbeat_seconds):
            self._write_heartbeat("running" if self._active_run_id else "idle")

    def _run_one_migration(self) -> bool:
        with self.session_factory() as session:
            run = claim_next_run(session, self.worker_id)
            if run is None:
                return False
            run_id = run.id
        try:
            with self._status_lock:
                self._active_run_id = run_id
            self._write_heartbeat("running")
            self.orchestrator.execute(run_id, worker_id=self.worker_id)
        except Exception:
            logger.exception("Unhandled migration worker error for run %s", run_id)
        finally:
            with self._status_lock:
                self._active_run_id = None
        return True

    def _run_one_inspection(self) -> bool:
        with self.session_factory() as session:
            inspection = claim_next_inspection(session, self.worker_id)
            if inspection is None:
                return False
            inspection_id = inspection.id
        with self.session_factory() as session:
            inspection = session.get(SqlInspection, inspection_id)
            if inspection is None:
                return True
            try:
                summary = inspect_sql_server(
                    server=inspection.server,
                    database=inspection.database,
                    connection_env_var=inspection.connection_env_var,
                    driver=self.settings.sqlserver_driver,
                )
                inspection.summary = summary
                inspection.status = "completed"
            except Exception as exc:
                inspection.status = "failed"
                inspection.error = f"{type(exc).__name__}: {exc}"
                logger.exception("SQL inspection %s failed", inspection_id)
            inspection.completed_at = datetime.now(UTC)
            inspection.lease_owner = None
            inspection.lease_expires_at = None
            session.commit()
        return True
