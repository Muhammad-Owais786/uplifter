from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .. import __version__
from ..config import Settings, get_settings
from ..db.models import Base
from ..db.session import create_database_engine, create_session_factory
from ..domain.errors import MigratorError
from ..services.artifacts import ArtifactStore
from ..services.orchestrator import MigrationOrchestrator
from .routes import audit, catalog, health, inspections, projects, runs, system, targets


def _asset_responder(path: Path, media_type: str, headers: dict[str, str]):
    def respond() -> FileResponse:
        return FileResponse(path, media_type=media_type, headers=headers)

    return respond


def create_app(
    settings: Settings | None = None,
    *,
    session_factory: sessionmaker[Session] | None = None,
    engine: Engine | None = None,
    initialize_schema: bool = False,
) -> FastAPI:
    settings = settings or get_settings()
    if engine is None and session_factory is None:
        engine = create_database_engine(settings)
    if session_factory is None:
        if engine is None:
            raise ValueError("Either engine or session_factory must be available")
        session_factory = create_session_factory(engine)
    if initialize_schema:
        if engine is None:
            raise ValueError("engine is required to initialize the schema")
        Base.metadata.create_all(engine)

    application = FastAPI(
        title=".NET UPLIFTER API",
        version=__version__,
        summary="Verification-first legacy .NET migration orchestration",
    )
    application.state.settings = settings
    application.state.engine = engine
    application.state.session_factory = session_factory
    application.state.artifact_store = ArtifactStore(settings)
    orchestrator = MigrationOrchestrator(
        settings,
        session_factory,
    )
    application.state.orchestrator = orchestrator
    application.state.catalog = orchestrator.catalog
    if settings.cors_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
            allow_headers=["X-API-Key", "X-Actor", "Content-Type"],
        )

    for router in (
        health.router,
        targets.router,
        catalog.router,
        projects.router,
        runs.router,
        inspections.router,
        audit.router,
        system.router,
    ):
        application.include_router(router)

    static_directory = Path(__file__).parents[1] / "static"
    index_file = static_directory / "index.html"
    if index_file.is_file():
        if (static_directory / "assets").is_dir():
            application.mount(
                "/assets", StaticFiles(directory=static_directory / "assets"), name="assets"
            )

        no_cache = {"Cache-Control": "no-store"}

        @application.get("/", include_in_schema=False)
        def frontend() -> FileResponse:
            return FileResponse(index_file, headers=no_cache)

        for asset_name, media_type in (
            ("app.js", "text/javascript"),
            ("styles.css", "text/css"),
        ):
            asset_file = static_directory / asset_name
            if asset_file.is_file():
                application.add_api_route(
                    f"/{asset_name}",
                    _asset_responder(asset_file, media_type, no_cache),
                    methods=["GET"],
                    include_in_schema=False,
                )

    @application.exception_handler(MigratorError)
    async def handle_migrator_error(_request, exc: MigratorError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @application.exception_handler(Exception)
    async def handle_unexpected_error(_request, _exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})

    return application


app = create_app()
