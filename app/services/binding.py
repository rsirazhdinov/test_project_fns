import asyncio
import datetime as dt
import logging

from sqlalchemy import select

from app.db.models import Direction, SoapAuditLog, User, UserStatus
from app.soap import xml
from app.soap.errors import PermanentError
from app.utils import utcnow

logger = logging.getLogger(__name__)


class BindingService:
    """Оркестрация полного сценария привязки.

    Шаги из ТЗ: SendMessage(PostBindPartnerWithPhone) -> GetMessage (до Id заявки)
    -> SendMessage(GetBindPartnerStatus) -> GetMessage (до COMPLETED/FAILED).
    """

    def __init__(self, client, queue, session_factory, settings):
        self._client = client
        self._queue = queue
        self._sessions = session_factory
        self._settings = settings
        self._tasks: set[asyncio.Task] = set()

    def start_bind(self, user_id: int) -> None:
        self._spawn(self._run_binding(user_id))

    def _spawn(self, coro) -> None:
        """Запускает фоновую задачу, сохраняя ссылку и не глотая ошибки молча."""
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        task.add_done_callback(self._on_task_done)

    def _on_task_done(self, task: asyncio.Task) -> None:
        # Обработка ошибок — внутри самих задач (см. _run_binding/_resume).
        # Сюда попадают только исключения, прорвавшиеся наружу (например, сбой в _fail).
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error("фоновая задача привязки завершилась с ошибкой", exc_info=exc)

    async def resume_pending(self) -> None:
        """Подхват незавершённых заявок после рестарта."""
        async with self._sessions() as session:
            rows = await session.execute(
                select(User).where(User.status.in_([UserStatus.PENDING, UserStatus.IN_PROGRESS]))
            )
            users = rows.scalars().all()
        for user in users:
            self._spawn(self._resume(user.id))

    async def _resume(self, user_id: int) -> None:
        try:
            user = await self._get(user_id)
            if user is None:
                return
            if user.application_id:
                await self._poll_status(user_id, user.application_id)
            elif user.message_id:
                bind_result = await self._poll_message(user_id, user.message_id)
                app_id = bind_result.get("application_id")
                if not app_id:
                    raise PermanentError("COMPLETED, но Id заявки в ответе нет")
                await self._set_application_id(user_id, app_id)
                await self._poll_status(user_id, app_id)
            else:
                await self._fail_safely(user_id, "заявка прервана до получения MessageId, возобновление невозможно")
        except PermanentError as exc:
            await self._fail_safely(user_id, str(exc))
        except Exception as exc:  # noqa: BLE001
            logger.exception("непредвиденная ошибка возобновления заявки user_id=%s", user_id)
            await self._fail_safely(user_id, f"непредвиденная ошибка: {exc}")

    async def _run_binding(self, user_id: int) -> None:
        try:
            user = await self._get(user_id)
            if user is None:
                return
            business = xml.build_post_bind_partner(user.phone, user.permissions)
            send_result = await self._queue.submit(
                "SendMessageRequest",
                f"bind:{user_id}",
                lambda: self._client.send_message(user_id, "SendMessageRequest", business),
            )
            message_id = send_result["message_id"]
            await self._set_message_id(user_id, message_id)

            bind_result = await self._poll_message(user_id, message_id)
            app_id = bind_result.get("application_id")
            if not app_id:
                raise PermanentError("COMPLETED, но Id заявки в ответе нет")
            await self._set_application_id(user_id, app_id)
            await self._poll_status(user_id, app_id)
        except PermanentError as exc:
            await self._fail_safely(user_id, str(exc))
        except Exception as exc:  # noqa: BLE001
            logger.exception("непредвиденная ошибка привязки user_id=%s", user_id)
            await self._fail_safely(user_id, f"непредвиденная ошибка: {exc}")

    async def _poll_message(self, user_id: int, message_id: str) -> dict:
        """Опрашивает GetMessage до COMPLETED. Возвращает словарь бизнес-полей."""
        max_polls = self._settings.get_message_max_polls
        for _ in range(max_polls):
            result = await self._queue.submit(
                "GetMessageRequest",
                message_id,
                lambda: self._client.get_message(user_id, message_id),
            )
            status = result["processing_status"]
            if status == "COMPLETED":
                return result
            if status == "FAILED":
                raise PermanentError("ФНС не обработала сообщение (ProcessingStatus=FAILED)")
            await asyncio.sleep(self._settings.get_message_poll_seconds)
        raise PermanentError(
            f"GetMessage не вернул COMPLETED за {max_polls} опросов (message_id={message_id})"
        )

    async def _poll_status(self, user_id: int, application_id: str) -> None:
        max_polls = self._settings.status_max_polls
        for _ in range(max_polls):
            await self._wait_status_window(application_id)
            business = xml.build_get_bind_status(application_id)
            send_result = await self._queue.submit(
                "GetBindPartnerStatusRequest",
                application_id,
                lambda: self._client.send_message(
                    user_id, "GetBindPartnerStatusRequest", business, application_id
                ),
            )
            status_result = await self._poll_message(user_id, send_result["message_id"])
            status = status_result.get("result")
            if status == "COMPLETED":
                await self._complete(user_id, status_result.get("inn"), status_result.get("permissions") or [])
                return
            if status == "FAILED":
                await self._fail_safely(user_id, "ФНС отклонила заявку")
                return
            if not status:
                raise PermanentError("в ответе GetBindPartnerStatusResponse нет результата заявки")
            await asyncio.sleep(self._settings.status_poll_seconds)
        await self._fail_safely(user_id, f"статус заявки не получен за {max_polls} опросов")

    async def _wait_status_window(self, application_id: str) -> None:
        """Лимит 5 запросов статуса в час по одной заявке (скользящее окно)."""
        limit = self._settings.status_per_hour_limit
        times = await self._recent_status_times(application_id)
        if len(times) < limit:
            return
        wait = (times[0] + dt.timedelta(hours=1) - utcnow()).total_seconds()
        if wait > 0:
            await asyncio.sleep(wait)

    async def _recent_status_times(self, application_id: str) -> list[dt.datetime]:
        since = utcnow() - dt.timedelta(hours=1)
        async with self._sessions() as session:
            rows = await session.execute(
                select(SoapAuditLog.created_at)
                .where(SoapAuditLog.method_name == "GetBindPartnerStatusRequest")
                .where(SoapAuditLog.related_message_id == application_id)
                .where(SoapAuditLog.direction == Direction.OUTGOING)
                .where(SoapAuditLog.created_at >= since)
                .order_by(SoapAuditLog.created_at)
            )
            return [row[0] for row in rows.all()]

    async def _get(self, user_id: int) -> User | None:
        async with self._sessions() as session:
            return await session.get(User, user_id)

    async def _set_message_id(self, user_id: int, message_id: str) -> None:
        async with self._sessions() as session:
            user = await session.get(User, user_id)
            if user is None:
                return
            user.message_id = message_id
            await session.commit()

    async def _set_application_id(self, user_id: int, application_id: str) -> None:
        async with self._sessions() as session:
            user = await session.get(User, user_id)
            if user is None:
                return
            user.application_id = application_id
            user.status = UserStatus.IN_PROGRESS
            await session.commit()

    async def _complete(self, user_id: int, inn: str | None, permissions: list[str]) -> None:
        async with self._sessions() as session:
            user = await session.get(User, user_id)
            if user is None:
                return
            user.status = UserStatus.COMPLETED
            if inn:
                user.inn = inn
            user.confirmed_permissions = permissions
            await session.commit()

    async def _fail(self, user_id: int, message: str) -> None:
        async with self._sessions() as session:
            user = await session.get(User, user_id)
            if user is None:
                return
            user.status = UserStatus.FAILED
            user.error_text = message
            await session.commit()

    async def _fail_safely(self, user_id: int, message: str) -> None:
        """Помечает заявку FAILED; собственный сбой логируется и не роняет задачу."""
        try:
            await self._fail(user_id, message)
        except Exception:  # noqa: BLE001
            logger.exception("не удалось пометить заявку %s как FAILED", user_id)

