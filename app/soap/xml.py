"""Сборка исходящих SOAP-запросов и разбор ответов.

Транспорт ФНС асинхронный: любой бизнес-запрос (PostBindPartnerWithPhoneRequest,
GetBindPartnerStatusRequest) заворачивается в SendMessageRequest, а ответ приходит
через GetMessageRequest. Поэтому здесь два транспортных билдера + билдеры
бизнес-вложений, а разбор ответов идёт по локальным именам тегов из XSD.
"""

from xml.etree import ElementTree as ET

from app.soap.errors import PermanentError
from app.soap.namespaces import ASYNC_TYPES, SMZ_TYPES, SOAP_ENV


def _escape(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def _envelope(body_xml: str) -> str:
    return (
        f'<s:Envelope xmlns:s="{SOAP_ENV}" xmlns:a="{ASYNC_TYPES}" xmlns:f="{SMZ_TYPES}">'
        f"<s:Body>{body_xml}</s:Body></s:Envelope>"
    )


def build_send_message(business_xml: str) -> str:
    """Оборачивает бизнес-запрос в SendMessageRequest."""
    return _envelope(
        f"<a:SendMessageRequest><a:Message>{business_xml}</a:Message></a:SendMessageRequest>"
    )


def build_get_message(message_id: str) -> str:
    return _envelope(
        f"<a:GetMessageRequest><a:MessageId>{_escape(message_id)}</a:MessageId></a:GetMessageRequest>"
    )


def build_post_bind_partner(phone: str, permissions: list[str]) -> str:
    perms = "".join(f"<f:Permissions>{_escape(p)}</f:Permissions>" for p in permissions)
    return (
        "<f:PostBindPartnerWithPhoneRequest>"
        f"<f:Phone>{_escape(phone)}</f:Phone>{perms}"
        "</f:PostBindPartnerWithPhoneRequest>"
    )


def build_get_bind_status(application_id: str) -> str:
    return (
        "<f:GetBindPartnerStatusRequest>"
        f"<f:Id>{_escape(application_id)}</f:Id>"
        "</f:GetBindPartnerStatusRequest>"
    )


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_envelope(xml_text: str) -> ET.Element:
    try:
        return ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise PermanentError(f"не удалось разобрать XML-ответ: {exc}") from exc


def _check_fault(root: ET.Element) -> None:
    for elem in root.iter():
        if _local(elem.tag) == "Fault":
            code = _first_text(elem, "faultcode") or ""
            text = _first_text(elem, "faultstring") or ""
            raise PermanentError(f"SOAP Fault {code}: {text}".strip())


def _first_text(root: ET.Element, local_name: str) -> str | None:
    for elem in root.iter():
        if _local(elem.tag) == local_name and elem.text and elem.text.strip():
            return elem.text.strip()
    return None


def _all_text(root: ET.Element, local_name: str) -> list[str]:
    out: list[str] = []
    for elem in root.iter():
        if _local(elem.tag) == local_name and elem.text and elem.text.strip():
            out.append(elem.text.strip())
    return out


def parse_send_message_response(xml_text: str) -> dict:
    root = _parse_envelope(xml_text)
    _check_fault(root)
    message_id = _first_text(root, "MessageId")
    if not message_id:
        raise PermanentError("в ответе SendMessageResponse нет MessageId")
    return {"message_id": message_id, "soap_status": None}


def parse_get_message_response(xml_text: str) -> dict:
    """Разбирает GetMessageResponse и бизнес-ответ внутри него.

    Поля бизнес-ответа извлекаем по локальным именам: Id (заявка), Result/Inn/
    Permissions (статус заявки). Какой из наборов заполнен, зависит от того, что
    спрашивали. Несуществующие поля будут None / [].
    """
    root = _parse_envelope(xml_text)
    _check_fault(root)
    status = _first_text(root, "ProcessingStatus")
    if not status:
        raise PermanentError("в ответе GetMessageResponse нет ProcessingStatus")
    return {
        "processing_status": status,
        "soap_status": status,
        "application_id": _first_text(root, "Id"),
        "result": _first_text(root, "Result"),
        "inn": _first_text(root, "Inn"),
        "permissions": _all_text(root, "Permissions"),
    }
