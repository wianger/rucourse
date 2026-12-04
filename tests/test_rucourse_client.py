import asyncio
from itertools import pairwise

import httpx
import pytest
from fake_clock import FakeClock  # type: ignore[import-untyped]
from pytest_httpx import HTTPXMock
from rucourse.client import WARM_CONNECTIONS, CourseClient, filter_headers
from rucourse.clock import ServerClock
from rucourse.settings import CourseSettings


@pytest.mark.asyncio
async def test_course_client_maps_success(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        method="POST",
        json={"errorCode": "success"},
    )
    async with CourseClient(
        cookies={"SESSION": "session", "token": "token"},
        headers={"User-Agent": "ua"},
    ) as client:
        result = await client.select("Test Course", {"ktmc_name": "Test Course"})
    assert result.selected is True
    assert result.resolved is True


async def test_course_client_retries_then_succeeds(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_exception(httpx.ReadTimeout("boom"))
    httpx_mock.add_response(method="POST", json={"errorCode": "success"})
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        result = await client.select("Test Course", {"ktmc_name": "Test Course"})
    assert result.selected is True


async def test_course_client_reports_transport_failure_after_retries(
    httpx_mock: HTTPXMock,
) -> None:
    httpx_mock.add_exception(httpx.ReadTimeout("boom"), is_reusable=True)
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        result = await client.select("Test Course", {"ktmc_name": "Test Course"})
    assert result.selected is False
    assert result.unproductive is True
    assert result.error_code.startswith("transport_error:")


async def test_warm_up_opens_connections(httpx_mock: HTTPXMock) -> None:
    """Handshakes belong in the idle window, not in the first requests of a round."""
    httpx_mock.add_response(method="GET", is_reusable=True)
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        opened = await client.warm_up()

    assert opened == WARM_CONNECTIONS
    # Plus one on an open connection, which alone is timed: the others pay for a
    # handshake first and would bias the server clock.
    assert len(httpx_mock.get_requests(method="GET")) == WARM_CONNECTIONS + 1


async def test_warm_up_survives_a_server_that_will_not_answer(
    httpx_mock: HTTPXMock,
) -> None:
    httpx_mock.add_exception(httpx.ConnectError("down"), is_reusable=True)
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        assert await client.warm_up() == 0


async def test_responses_feed_the_server_clock(httpx_mock: HTTPXMock) -> None:
    """Every response carries Date; the window is aimed with it."""
    httpx_mock.add_response(
        method="POST",
        json={"errorCode": "success"},
        headers={"Date": "Mon, 27 Jul 2026 08:00:00 GMT"},
    )
    server_clock = ServerClock()
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
        server_clock=server_clock,
    ) as client:
        await client.select("Test Course", {"ktmc_name": "Test Course"})

    assert server_clock.samples == 1


async def test_a_connect_timeout_is_not_retried(httpx_mock: HTTPXMock) -> None:
    """Retrying from inside the slot only lengthens the queue that caused it."""
    httpx_mock.add_exception(httpx.ConnectTimeout("slow"), is_reusable=True)
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        result = await client.select("Test Course", {"ktmc_name": "Test Course"})

    assert len(httpx_mock.get_requests()) == 1
    assert result.undelivered is True
    assert result.status == "network: ConnectTimeout"


async def test_an_http_error_is_reported_as_the_server_refusing(
    httpx_mock: HTTPXMock,
) -> None:
    """A 503 came from the server; calling it a transport failure blames the wifi."""
    httpx_mock.add_response(method="POST", status_code=503, is_reusable=True)
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        result = await client.select("Test Course", {"ktmc_name": "Test Course"})

    assert result.undelivered is False
    assert result.status == "HTTP 503"


async def test_an_unreadable_body_is_not_a_transport_failure(
    httpx_mock: HTTPXMock,
) -> None:
    httpx_mock.add_response(method="POST", text="<html>maintenance</html>")
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        result = await client.select("Test Course", {"ktmc_name": "Test Course"})

    assert result.undelivered is False
    assert result.error_code == "invalid_json"


async def test_a_read_timeout_is_still_retried(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_exception(httpx.ReadTimeout("slow"))
    httpx_mock.add_response(method="POST", json={"errorCode": "success"})
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        assert (
            await client.select("Test Course", {"ktmc_name": "Test Course"})
        ).selected is True


async def test_update_cookies_replaces_the_session(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(method="POST", json={"errorCode": "success"})
    async with CourseClient(
        cookies={"SESSION": "old", "token": "old"},
        headers={"User-Agent": "ua"},
    ) as client:
        client.update_cookies({"SESSION": "new", "token": "new"})
        await client.select("Test Course", {"ktmc_name": "Test Course"})
    request = httpx_mock.get_request()
    assert request is not None
    assert request.headers["TOKEN"] == "new"
    assert "SESSION=new" in request.headers["cookie"]


def test_filter_headers_removes_sensitive_values() -> None:
    headers = {
        "User-Agent": "ua",
        "TOKEN": "secret",
        "Cookie": "secret",
        "X-Requested-With": "XMLHttpRequest",
    }
    assert filter_headers(headers) == {
        "User-Agent": "ua",
        "X-Requested-With": "XMLHttpRequest",
    }


async def test_an_unauthorised_reply_is_a_lost_session_not_a_refusal(
    httpx_mock: HTTPXMock,
) -> None:
    """HTTP 401 used to read as "the university declined", which is the one
    reading that sends the user tuning the wrong setting. See ADR-0005."""
    httpx_mock.add_response(method="POST", status_code=401, is_reusable=True)
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        result = await client.select("Test Course", {"ktmc_name": "Test Course"})

    assert result.session_lost is True
    assert result.unproductive is True
    assert result.resolved is False
    # Proof is not retried: every attempt would say the same.
    assert len(httpx_mock.get_requests()) == 1


async def test_a_redirect_to_the_sign_on_is_a_lost_session(
    httpx_mock: HTTPXMock,
) -> None:
    httpx_mock.add_response(
        method="POST",
        status_code=302,
        headers={"Location": "https://v.ruc.edu.cn/auth/login?next=jw"},
    )
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        result = await client.select("Test Course", {"ktmc_name": "Test Course"})

    assert result.session_lost is True
    assert "sign-on" in result.message


@pytest.mark.parametrize("failure", ["status", "timeout"])
async def test_nothing_exceeds_the_hard_limit(
    failure: str, httpx_mock: HTTPXMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Warm-ups and retries are requests too: 60 connections used to open at
    once, and a server answering 503 was asked 22 times a second."""
    monkeypatch.setattr(CourseSettings, "HARD_LIMIT", 10.0)
    clock = FakeClock()
    sent: list[float] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(clock.elapsed)
        if failure == "timeout" and request.method == "POST":
            raise httpx.ReadTimeout("slow")
        return httpx.Response(503)

    httpx_mock.add_callback(answer, is_reusable=True)

    async def peak() -> None:
        async with CourseClient(
            cookies={"SESSION": "s", "token": "t"},
            headers={"User-Agent": "ua"},
            clock=clock,
        ) as client:
            await client.warm_up()
            requests: list[asyncio.Task[object]] = []
            for _ in range(60):
                requests.append(asyncio.create_task(client.select("x", {})))
                await clock.sleep(0.1)
            await asyncio.gather(*requests)

    await clock.run(peak())

    gaps = [after - before for before, after in pairwise(sent)]
    assert min(gaps) > 0.099
    if failure == "status":
        # 3 to warm up, one to read the clock, 60 asked once each.
        assert len(sent) == 64


@pytest.mark.parametrize(
    ("error", "unanswered"),
    [(httpx.ReadTimeout("slow"), True), (httpx.ConnectError("down"), False)],
)
async def test_a_reply_says_whether_an_earlier_answer_was_lost(
    error: httpx.TransportError, unanswered: bool, httpx_mock: HTTPXMock
) -> None:
    httpx_mock.add_exception(error)
    httpx_mock.add_response(json={"errorCode": "eywxt.save.cantXkByCopy.error"})
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        reply = await client.select("x", {})

    assert reply.unanswered is unanswered
