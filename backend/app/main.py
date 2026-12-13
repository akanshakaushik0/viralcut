from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import router
from app.core.config import get_settings
from app.core.exceptions import ViralCutError
from app.models.schemas import ProcessingStage
from app.services.storage_service import StorageService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)


def create_app() -> FastAPI:
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        storage = StorageService(settings)
        storage.cleanup_temp_files()
        # Recover any orphaned in-progress projects after a server restart
        active_stages = {
            ProcessingStage.EXTRACTING_AUDIO,
            ProcessingStage.TRANSCRIBING,
            ProcessingStage.ANALYZING_HIGHLIGHTS,
            ProcessingStage.GENERATING_CLIPS,
        }
        for proj in storage.list_projects():
            if proj.stage in active_stages:
                proj.stage = ProcessingStage.FAILED
                proj.status_message = "Interrupted by server restart"
                proj.error_message = (
                    "Processing was interrupted when the backend restarted. "
                    "Click Retry Processing to resume (any saved transcript will be reused)."
                )
                storage.save_project(proj)
        yield

    app = FastAPI(
        title="ViralCut AI API",
        description="AI-powered long-form video to YouTube Shorts generator",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(ViralCutError)
    async def viralcut_exception_handler(_request: Request, exc: ViralCutError):
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error_code": exc.error_code,
                "message": exc.message,
                "detail": exc.detail,
            },
        )

    app.include_router(router)
    return app


app = create_app()
