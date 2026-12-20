import re

import httpx
from sqlalchemy import select

from app.db.models import SoapAuditLog, User, UserStatus
from app.services.binding import BindingService
from app.soap.client import SoapClient
from app.soap.queue import SoapQueue

NS = "urn://x-artefacts-gnivc-ru/inplat/servin/OpenApiAsyncMessageConsumerService/types/1.0"
SMZ = "urn://x-artefacts-gnivc-ru/ais3/SMZ/SmzPartnersIntegrationService/types/1.0"


def _send_response(message_id: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>'
        f'<SendMessageResponse xmlns="{NS}"><MessageId>{message_id}</MessageId></SendMessageResponse>'
        "</soap:Body></soap:Envelope>"
    )


def _get_message_response(processing_status: str, business: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>'
        f'<GetMessageResponse xmlns="{NS}"><ProcessingStatus>{processing_status}</ProcessingStatus>'
        f"<Message>{business}</Message></GetMessageResponse>"
        "</soap:Body></soap:Envelope>"
    )


def _bind_response() -> str:
    return f'<PostBindPartnerWithPhoneResponse xmlns="{SMZ}"><Id>app-1</Id></PostBindPartnerWithPhoneResponse>'


def _status_response(result: str, inn: str | None = None, permissions: tuple = ()) -> str:
    perms = "".join(f"<Permissions>{p}</Permissions>" for p in permissions)
    inn_xml = f"<Inn>{inn}</Inn>" if inn else ""
    return f'<GetBindPartnerStatusResponse xmlns="{SMZ}"><Result>{result}</Result>{inn_xml}{perms}</GetBindPartnerStatusResponse>'


def _router():
    state = {"bind_polls": 0, "status_sends": 0}

    def handler(request):
        body = request.content.decode("utf-8")
        if "PostBindPartnerWithPhoneRequest" in body:
            return httpx.Response(200, content=_send_response("msg-bind-1").encode())
        if "GetBindPartnerStatusRequest" in body:
            state["status_sends"] += 1
            msg_id = f"msg-status-{state['status_sends']}"
            return httpx.Response(200, content=_send_response(msg_id).encode())
        if "GetMessageRequest" in body:
            if "msg-bind-1" in body:
                state["bind_polls"] += 1
                if state["bind_polls"] == 1:
                    return httpx.Response(200, content=_get_message_response("PROCESSING", "").encode())
                return httpx.Response(200, content=_get_message_response("COMPLETED", _bind_response()).encode())
            m = re.search(r"msg-status-(\d+)", body)
            if m:
                n = int(m.group(1))
                if n == 1:
                    return httpx.Response(200, content=_get_message_response("COMPLETED", _status_response("IN_PROGRESS")).encode())
                return httpx.Response(
                    200,
                    content=_get_message_response(
                        "COMPLETED", _status_response("COMPLETED", inn="123456789012", permissions=("INCOME_LIST",))
                    ).encode(),
                )
        return httpx.Response(500, content=b"<unknown/>")

    return handler


async def test_full_binding_flow(engine, session_factory, settings):
    client = SoapClient(
        "http://soap", session_factory,
        transport=httpx.MockTransport(_router()), backoff_seconds=0.0,
    )
    queue = SoapQueue(interval_seconds=0.0)
    queue.start()
    service = BindingService(client, queue, session_factory, settings)

    async with session_factory() as session:
        user = User(
            full_name="Иванов Иван",
            phone="+79990000001",
            permissions=["INCOME_LIST"],
            status=UserStatus.PENDING,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        user_id = user.id

    await service._run_binding(user_id)

    async with session_factory() as session:
        user = await session.get(User, user_id)
        assert user.status == UserStatus.COMPLETED
        assert user.inn == "123456789012"
        assert user.confirmed_permissions == ["INCOME_LIST"]

        rows = (await session.execute(select(SoapAuditLog).order_by(SoapAuditLog.id))).scalars().all()

    assert len(rows) >= 8
    methods = {r.method_name for r in rows}
    assert "GetBindPartnerStatusRequest" in methods
    assert "GetMessageRequest" in methods

    await queue.stop()
    await client.aclose()
