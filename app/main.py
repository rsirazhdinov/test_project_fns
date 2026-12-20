from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import users
from app.config import get_settings
from app.db.session import build_engine, build_session_factory, init_db
from app.services.binding import BindingService
from app.soap.client import SoapClient
from app.soap.queue import SoapQueue


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()

    engine = build_engine(settings)
    await init_db(engine)
    session_factory = build_session_factory(engine)

    client = SoapClient(
        settings.soap_url,
        session_factory,
        timeout=settings.soap_timeout_seconds,
        max_attempts=settings.soap_max_attempts,
    )
    queue = SoapQueue(interval_seconds=settings.rate_limit_seconds)
    queue.start()
    service = BindingService(client, queue, session_factory, settings)

    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.client = client
    app.state.queue = queue
    app.state.binding_service = service

    await service.resume_pending()

    yield

    await queue.stop()
    await client.aclose()
    await engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(title="ФНС integration adapter", lifespan=lifespan)
    app.include_router(users.router)
    return app


app = create_app()
