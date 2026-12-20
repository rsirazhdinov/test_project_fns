from app.soap import xml
from app.soap.errors import PermanentError

SEND_RESPONSE = """<?xml version='1.0' encoding='utf-8'?>
<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
<soap:Body>
<SendMessageResponse xmlns="urn://x-artefacts-gnivc-ru/inplat/servin/OpenApiAsyncMessageConsumerService/types/1.0">
<MessageId>1ac3163d-d884-4875-8254-5de214196a15</MessageId>
</SendMessageResponse>
</soap:Body>
</soap:Envelope>"""

GET_MESSAGE_BIND = """<?xml version='1.0' encoding='utf-8'?>
<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
<soap:Body>
<GetMessageResponse xmlns="urn://x-artefacts-gnivc-ru/inplat/servin/OpenApiAsyncMessageConsumerService/types/1.0">
<ProcessingStatus>COMPLETED</ProcessingStatus>
<Message>
<PostBindPartnerWithPhoneResponse xmlns="urn://x-artefacts-gnivc-ru/ais3/SMZ/SmzPartnersIntegrationService/types/1.0">
<Id>728169d5-8865-4c07-bc74-37a9d8e1013e</Id>
</PostBindPartnerWithPhoneResponse>
</Message>
</GetMessageResponse>
</soap:Body>
</soap:Envelope>"""

GET_MESSAGE_STATUS = """<?xml version='1.0' encoding='utf-8'?>
<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
<soap:Body>
<GetMessageResponse xmlns="urn://x-artefacts-gnivc-ru/inplat/servin/OpenApiAsyncMessageConsumerService/types/1.0">
<ProcessingStatus>COMPLETED</ProcessingStatus>
<Message>
<GetBindPartnerStatusResponse xmlns="urn://x-artefacts-gnivc-ru/ais3/SMZ/SmzPartnersIntegrationService/types/1.0">
<Result>IN_PROGRESS</Result>
</GetBindPartnerStatusResponse>
</Message>
</GetMessageResponse>
</soap:Body>
</soap:Envelope>"""

FAULT = """<?xml version='1.0'?>
<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
<soap:Body>
<soap:Fault><faultcode>soap:Server</faultcode><faultstring>Ошибка обработки</faultstring></soap:Fault>
</soap:Body>
</soap:Envelope>"""


def test_build_post_bind_partner_wrapped_in_send_message():
    business = xml.build_post_bind_partner("+79990000001", ["INCOME_LIST", "TAX_PAYMENT"])
    payload = xml.build_send_message(business)
    assert "<a:SendMessageRequest>" in payload
    assert "<a:Message>" in payload
    assert "<f:PostBindPartnerWithPhoneRequest>" in payload
    assert "<f:Phone>+79990000001</f:Phone>" in payload
    assert "<f:Permissions>INCOME_LIST</f:Permissions>" in payload
    assert "<f:Permissions>TAX_PAYMENT</f:Permissions>" in payload


def test_build_get_bind_status_wrapped_in_send_message():
    business = xml.build_get_bind_status("app-1")
    payload = xml.build_send_message(business)
    assert "<f:GetBindPartnerStatusRequest>" in payload
    assert "<f:Id>app-1</f:Id>" in payload


def test_build_escapes_xml_specials():
    payload = xml.build_get_message("a<b>&c")
    assert "a&lt;b&gt;&amp;c" in payload


def test_parse_send_message_response():
    result = xml.parse_send_message_response(SEND_RESPONSE)
    assert result["message_id"] == "1ac3163d-d884-4875-8254-5de214196a15"


def test_parse_get_message_response_bind():
    result = xml.parse_get_message_response(GET_MESSAGE_BIND)
    assert result["processing_status"] == "COMPLETED"
    assert result["application_id"] == "728169d5-8865-4c07-bc74-37a9d8e1013e"
    assert result["result"] is None


def test_parse_get_message_response_status():
    result = xml.parse_get_message_response(GET_MESSAGE_STATUS)
    assert result["result"] == "IN_PROGRESS"


def test_parse_fault_raises_permanent():
    try:
        xml.parse_get_message_response(FAULT)
    except PermanentError as exc:
        assert "Ошибка обработки" in str(exc)
    else:
        raise AssertionError("ожидался PermanentError")
