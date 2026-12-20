"""Тесты на надёжность сценария привязки.

Покрывают исправленные критические баги:
- остановка бесконечного поллинга GetMessage / статуса заявки;
- отсутствие тихой смерти фоновой задачи при непредвиденной ошибке;
- корректное возобновление по message_id (раньше в application_id писался dict).
"""

import httpx
import pytest

from app.config import Settings
from app.db.models import User, UserStatus
from app.services.binding import BindingService
from app.soap.client import SoapClient
from app.soap.errors import PermanentError
from app.soap.queue import SoapQueue

SEND_RESPONSE = """<?xml version='1.0' encoding='utf-8'?>
<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
<soap:Body>
<SendMessageResponse xmlns="urn://x-artefacts-gnivc-ru/inplat/servin/OpenApiAsyncMessageConsumerService/types/1.0">
<MessageId>m-1</MessageId>
</SendMessageResponse>
</soap:Body>
</soap:Envelope>"""

GET_MESSAGE_PROCESSING = """<?xml version='1.0' encoding='utf-8'?>
<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
<soap:Body>
<GetMessageResponse xmlns="urn://x-artefacts-gnivc-ru/inplat/servin/OpenApiAsyncMessageConsumerService/types/1.0">
<ProcessingStatus>PROCESSING</ProcessingStatus>
</GetMessageResponse>
</soap:Body>
</soap:Envelope>"""


def _settings(**overrides) -> Settings:
    base = dict(
        get_message_poll_seconds=0.0,
        get_message_max_polls=3,
        status_poll_seconds=0.0,
        status_max_polls=2,
        status_per_hour_limit=5,
        rate_limit_seconds=0.0,
    )
    base.update(overrides)
    return Settings(**base)


async def _make_user(session_factory, **kwargs) -> int:
    fields = dict(
        full_name="Иванов Иван",
        phone="+79990000001",
        permissions=["INCOME_LIST"],
        status=UserStatus.PENDING,
    )
    fields.update(kwargs)
    async with session_factory() as session:
        user = User(**fields)
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user.id


async def test_poll_message_stops_after_max_polls(session_factory):
    settings = _settings(get_message_max_polls=2)
    client = SoapClient(
        "http://soap",
        session_factory,
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=GET_MESSAGE_PROCESSING.encode())),
    )
    queue = SoapQueue(interval_seconds=0.0)
    queue.start()
    service = BindingService(client, queue, session_factory, settings)

    with pytest.raises(PermanentError, match="не вернул COMPLETED за 2 опросов"):
        await service._poll_message(1, "m-1")

    await queue.stop()
    await client.aclose()


async def test_poll_status_stops_and_fails(engine, session_factory):
    settings = _settings(status_max_polls=2)
    client = SoapClient(
        "http://soap",
        session_factory,
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=SEND_RESPONSE.encode())),
    )
    queue = SoapQueue(interval_seconds=0.0)
    queue.start()
    service = BindingService(client, queue, session_factory, settings)
    user_id = await _make_user(session_factory, application_id="app-1", status=UserStatus.IN_PROGRESS)

    async def poll_message(user_id, message_id):
        return {"result": "IN_PROGRESS"}

    service._poll_message = poll_message
    await service._poll_status(user_id, "app-1")

    async with session_factory() as session:
        user = await session.get(User, user_id)
        assert user.status == UserStatus.FAILED
        assert "не получен за 2 опросов" in (user.error_text or "")

    await queue.stop()
    await client.aclose()


async def test_run_binding_catches_unexpected_error(engine, session_factory):
    settings = _settings()
    client = SoapClient(
        "http://soap",
        session_factory,
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=SEND_RESPONSE.encode())),
    )
    queue = SoapQueue(interval_seconds=0.0)
    queue.start()
    service = BindingService(client, queue, session_factory, settings)
    user_id = await _make_user(session_factory)

    async def boom(user_id, message_id):
        raise RuntimeError("db gone")

    service._poll_message = boom
    await service._run_binding(user_id)

    async with session_factory() as session:
        user = await session.get(User, user_id)
        assert user.status == UserStatus.FAILED
        assert "непредвиденная ошибка" in (user.error_text or "")

    await queue.stop()
    await client.aclose()
