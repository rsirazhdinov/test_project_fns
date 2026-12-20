import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.soap.namespaces import LIMITED_METHODS


@dataclass
class _Job:
    method: str
    key: str
    not_before: float
    call: Callable[[], Awaitable[Any]]
    future: asyncio.Future = field(default_factory=asyncio.Future)


class SoapQueue:
    """FIFO-очередь SOAP-запросов.

    В ФНС ходит только воркер очереди. Запросы не отклоняются при превышении
    лимита, а ждут своей очереди. Между лимитированными методами держится
    интервал interval_seconds; дубликаты (method, key) схлопываются в один запрос.
    """

    def __init__(self, interval_seconds: float = 5.0, clock: Callable[[], float] = time.monotonic):
        self._interval = interval_seconds
        self._clock = clock
        self._jobs: list[_Job] = []
        self._inflight: dict[tuple[str, str], asyncio.Future] = {}
        self._wakeup = asyncio.Event()
        self._worker: asyncio.Task | None = None
        self._last_send: float | None = None
        self._stopped = False

    def start(self) -> None:
        self._worker = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._stopped = True
        if self._worker is not None:
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass

    def submit(self, method: str, key: str, call: Callable[[], Awaitable[Any]], not_before: float | None = None) -> asyncio.Future:
        if not_before is None:
            not_before = self._clock()
        dedup_key = (method, key)
        existing = self._inflight.get(dedup_key)
        if existing is not None:
            return existing

        future = asyncio.get_running_loop().create_future()
        self._inflight[dedup_key] = future
        self._jobs.append(_Job(method, key, not_before, call, future))
        self._wakeup.set()
        return future

    def _job_ready_at(self, job: _Job) -> float:
        ready_at = job.not_before
        if job.method in LIMITED_METHODS and self._last_send is not None:
            ready_at = max(ready_at, self._last_send + self._interval)
        return ready_at

    def _pop_ready(self) -> tuple[_Job | None, float | None]:
        now = self._clock()
        for i, job in enumerate(self._jobs):
            if self._job_ready_at(job) <= now:
                return self._jobs.pop(i), None

        ready_times = [self._job_ready_at(j) for j in self._jobs]
        earliest = min(ready_times) if ready_times else None
        if earliest is None:
            return None, None
        return None, max(0.0, earliest - now)

    async def _run(self) -> None:
        while not self._stopped:
            job, _ = self._pop_ready()
            if job is not None:
                await self._process(job)
                continue

            # Ничего готового нет: ждём нового job или ближайшего окна лимита.
            self._wakeup.clear()
            job, wait = self._pop_ready()
            if job is not None:
                await self._process(job)
                continue
            try:
                if wait is None:
                    await self._wakeup.wait()
                else:
                    await asyncio.wait_for(self._wakeup.wait(), timeout=wait)
            except asyncio.TimeoutError:
                pass

    async def _process(self, job: _Job) -> None:
        try:
            result = await job.call()
            job.future.set_result(result)
        except Exception as exc:  # noqa: BLE001 — пробрасываем любую ошибку вызвавшему
            if not job.future.done():
                job.future.set_exception(exc)
        finally:
            self._inflight.pop((job.method, job.key), None)
            if job.method in LIMITED_METHODS:
                self._last_send = self._clock()
