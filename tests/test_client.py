import httpx
import pytest
from sqlalchemy import select

from app.db.models import SoapAuditLog
from app.soap import xml
from app.soap.client import SoapClient
from app.soap.errors import PermanentError

SEND_RESPONSE = """<?xml version='1.0' encoding='utf-8'?>
<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
<soap:Body>
<SendMessageResponse xmlns="urn://x-artefacts-gnivc-ru/inplat/servin/OpenApiAsyncMessageConsumerService/types/1.0">
<MessageId>1ac3163d-d884-4875-8254-5de214196a15</MessageId>
</SendMessageResponse>
</soap:Body>
</soap:Envelope>"""

FAULT = """<?xml version='1.0'?>
<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
<soap:Body>
<soap:Fault><faultcode>soap:Server</faultcode><faultstring>Ошибка обработки</faultstring></soap:Fault>
</soap:Body>
</soap:Envelope>"""


def _response(xml_text: str, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=xml_text.encode("utf-8"))


async def test_send_message_logs_and_returns(session_factory):
    def handler(request):
        return _response(SEND_RESPONSE)

    client = SoapClient("http://soap", session_factory, transport=httpx.MockTransport(handler))
    business = xml.build_post_bind_partner("+79990000001", ["INCOME_LIST"])
    result = await client.send_message(1, "SendMessageRequest", business)
    assert result["message_id"] == "1ac3163d-d884-4875-8254-5de214196a15"
    await client.aclose()

    async with session_factory() as session:
        rows = (await session.execute(select(SoapAuditLog).order_by(SoapAuditLog.id))).scalars().all()
    assert len(rows) == 2
    assert [r.direction.value for r in rows] == ["OUTGOING", "INCOMING"]
    assert rows[0].method_name == "SendMessageRequest"


async def test_retries_on_500(session_factory):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] < 3:
            return _response("<error/>", status=500)
        return _response(SEND_RESPONSE)

    client = SoapClient(
        "http://soap", session_factory,
        transport=httpx.MockTransport(handler), max_attempts=3, backoff_seconds=0.0,
    )
    business = xml.build_post_bind_partner("+79990000001", ["INCOME_LIST"])
    result = await client.send_message(1, "SendMessageRequest", business)
    assert calls["n"] == 3
    assert result["message_id"] == "1ac3163d-d884-4875-8254-5de214196a15"
    await client.aclose()


async def test_fault_is_permanent_no_retry(session_factory):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return _response(FAULT)

    client = SoapClient(
        "http://soap", session_factory,
        transport=httpx.MockTransport(handler), max_attempts=3, backoff_seconds=0.0,
    )
    business = xml.build_post_bind_partner("+79990000001", ["INCOME_LIST"])
    with pytest.raises(PermanentError):
        await client.send_message(1, "SendMessageRequest", business)
    assert calls["n"] == 1
    await client.aclose()
