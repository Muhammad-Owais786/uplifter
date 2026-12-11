import argparse
import json
import logging
from pathlib import Path

import uvicorn
from alembic.config import Config

from alembic import command

from .config import get_settings
from .db.models import Base
from .db.session import create_database_engine, create_session_factory
from .services.orchestrator import MigrationOrchestrator
from .services.scanner import assess_source
from .worker.loop import WorkerLoop


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dotnet-migrator")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("init-db", help="Create the local database schema")
    serve = subparsers.add_parser("serve", help="Run the REST API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true")
    worker = subparsers.add_parser("worker", help="Run migration and SQL inspection workers")
    worker.add_argument("--log-level", default="INFO")
    assess = subparsers.add_parser("assess", help="Assess a local source directory")
    assess.add_argument("path", type=Path)
    return parser


def main() -> None:
    arguments = build_parser().parse_args()
    settings = get_settings()
    if arguments.command == "init-db":
        config_path = Path(__file__).parents[2] / "alembic.ini"
        if config_path.is_file():
            command.upgrade(Config(str(config_path)), "head")
        else:
            engine = create_database_engine(settings)
            Base.metadata.create_all(engine)
        print(f"Database initialized: {settings.database_url}")
        return
    if arguments.command == "serve":
        uvicorn.run(
            "dotnet_migrator.api.app:create_app",
            factory=True,
            host=arguments.host,
            port=arguments.port,
            reload=arguments.reload,
        )
        return
    if arguments.command == "assess":
        result = assess_source(arguments.path.resolve())
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
        return
    if arguments.command == "worker":
        logging.basicConfig(
            level=getattr(logging, arguments.log_level.upper(), logging.INFO),
            format="%(asctime)s %(levelname)s %(name)s %(message)s",
        )
        engine = create_database_engine(settings)
        factory = create_session_factory(engine)
        worker_loop = WorkerLoop(settings, factory, MigrationOrchestrator(settings, factory))
        worker_loop.run()
        return
    raise SystemExit("Unknown command")


if __name__ == "__main__":
    main()
