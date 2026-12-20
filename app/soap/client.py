import asyncio

import httpx

from app.db.models import Direction, SoapAuditLog
from app.soap import xml
from app.soap.errors import PermanentError, RetryableError

_RETRY_STATUS = {500, 502, 503, 504}


class SoapClient:
    """HTTP-клиент к SOAP-сервису. Каждую попытку пишет в аудит-лог.

    Аудит пишется отдельной сессией и коммитится сразу, чтобы лог сохранился,
    даже если бизнес-транзакция откатится.
    """

    def __init__(self, base_url, session_factory, timeout=10.0, max_attempts=3, transport=None, backoff_seconds=1.0):
        self._http = httpx.AsyncClient(timeout=timeout, transport=transport)
        self._base_url = base_url
        self._sessions = session_factory
        self._max_attempts = max_attempts
        self._backoff_seconds = backoff_seconds

    async def aclose(self) -> None:
        await self._http.aclose()

    async def send_message(self, user_id: int, method_name: str, business_xml: str, related_message_id: str | None = None) -> dict:
        """Отправляет бизнес-запрос внутри SendMessageRequest. Возвращает MessageId.

        method_name — логическое имя операции для аудита и лимитов
        ("SendMessageRequest" для привязки, "GetBindPartnerStatusRequest" для статуса).
        """
        payload = xml.build_send_message(business_xml)
        return await self._call_with_retry(
            method_name, user_id, related_message_id, payload, xml.parse_send_message_response
        )

    async def get_message(self, user_id: int, message_id: str) -> dict:
        payload = xml.build_get_message(message_id)
        return await self._call_with_retry(
            "GetMessageRequest", user_id, message_id, payload, xml.parse_get_message_response
        )

    async def _call_with_retry(self, method_name, user_id, message_id, payload, parser) -> dict:
        last: Exception | None = None
        for attempt in range(1, self._max_attempts + 1):
            try:
                return await self._single_call(method_name, user_id, message_id, payload, parser)
            except RetryableError as exc:
                last = exc
                if attempt < self._max_attempts:
                    await asyncio.sleep(self._backoff_seconds * (2 ** (attempt - 1)))
        raise PermanentError(f"{method_name}: не удалось после {self._max_attempts} попыток: {last}")

    async def _single_call(self, method_name, user_id, message_id, payload, parser) -> dict:
        await self._log(user_id, message_id, method_name, Direction.OUTGOING, payload)
        try:
            resp = await self._http.post(
                self._base_url,
                content=payload,
                headers={"Content-Type": "text/xml; charset=utf-8"},
            )
        except httpx.HTTPError as exc:
            await self._log(
                user_id, message_id, method_name, Direction.INCOMING, None, error_text=repr(exc)
            )
            raise RetryableError(f"сетевая ошибка: {exc}") from exc

        body = resp.text
        if resp.status_code in _RETRY_STATUS:
            await self._log(
                user_id, message_id, method_name, Direction.INCOMING, body, http_status=resp.status_code
            )
            raise RetryableError(f"HTTP {resp.status_code}")
        if resp.status_code >= 400:
            await self._log(
                user_id, message_id, method_name, Direction.INCOMING, body, http_status=resp.status_code
            )
            raise PermanentError(f"HTTP {resp.status_code}")

        try:
            result = parser(body)
        except PermanentError as exc:
            await self._log(
                user_id, message_id, method_name, Direction.INCOMING, body,
                http_status=resp.status_code, error_text=str(exc),
            )
            raise

        await self._log(
            user_id, message_id, method_name, Direction.INCOMING, body,
            http_status=resp.status_code, soap_status=result.get("soap_status"),
        )
        return result

    async def _log(self, user_id, message_id, method_name, direction, payload, http_status=None, soap_status=None, error_text=None):
        async with self._sessions() as session:
            session.add(
                SoapAuditLog(
                    direction=direction,
                    method_name=method_name,
                    payload=payload,
                    related_user_id=user_id,
                    related_message_id=message_id,
                    http_status=http_status,
                    soap_status=soap_status,
                    error_text=error_text,
                )
            )
            await session.commit()
