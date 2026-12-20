from app.soap.queue import SoapQueue


class FakeClock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


async def _noop():
    return None


async def test_limited_job_blocked_until_interval():
    clock = FakeClock(0.0)
    q = SoapQueue(interval_seconds=5.0, clock=clock)
    q._last_send = 0.0
    q.submit("GetMessageRequest", "m1", _noop, not_before=0.0)

    job, wait = q._pop_ready()
    assert job is None
    assert wait == 5.0

    clock.t = 5.0
    job, wait = q._pop_ready()
    assert job is not None
    assert job.key == "m1"


async def test_unlimited_method_not_gated():
    clock = FakeClock(0.0)
    q = SoapQueue(interval_seconds=5.0, clock=clock)
    q._last_send = 0.0
    q.submit("SendMessageRequest", "bind:1", _noop, not_before=0.0)

    job, wait = q._pop_ready()
    assert job is not None
    assert job.method == "SendMessageRequest"


async def test_duplicate_returns_same_future():
    q = SoapQueue(interval_seconds=5.0, clock=FakeClock(0.0))
    f1 = q.submit("GetMessageRequest", "m1", _noop, not_before=0.0)
    f2 = q.submit("GetMessageRequest", "m1", _noop, not_before=0.0)
    assert f1 is f2


async def test_worker_processes_and_resolves():
    q = SoapQueue(interval_seconds=0.0)
    q.start()

    async def call():
        return "ok"

    future = q.submit("SendMessageRequest", "1", call)
    assert await future == "ok"
    await q.stop()
