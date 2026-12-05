import asyncio
from itertools import pairwise

import httpx2
import pytest
from fake_clock import FakeClock
from http_mock import HTTPMock

from rucourse.client import DEFAULT_USER_AGENT, CourseClient, filter_headers
from rucourse.clock import ServerClock
from rucourse.outcome import Outcome
from rucourse.settings import CourseSettings


@pytest.mark.asyncio
async def test_course_client_maps_success(httpx_mock: HTTPMock) -> None:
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


async def test_a_capture_without_a_user_agent_sends_the_default(
    httpx_mock: HTTPMock,
) -> None:
    httpx_mock.add_response(method="POST", json={"errorCode": "success"})
    async with CourseClient(
        cookies={"SESSION": "session", "token": "token"},
        headers={"app": "PCWEB"},
    ) as client:
        await client.select("Test Course", {"ktmc_name": "Test Course"})
    request = httpx_mock.get_request()
    assert request is not None
    assert request.headers["User-Agent"] == DEFAULT_USER_AGENT


async def test_a_timed_out_request_is_not_sent_again(httpx_mock: HTTPMock) -> None:
    """A retry could leave after the Window has closed; the next Round asks."""
    httpx_mock.add_exception(httpx2.ReadTimeout("boom"))
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        result = await client.select("Test Course", {"ktmc_name": "Test Course"})
    assert result.selected is False
    assert result.unanswered is True
    assert result.error_code.startswith("transport_error:")
    assert len(httpx_mock.get_requests()) == 1


async def test_the_clock_is_read_on_an_open_connection(httpx_mock: HTTPMock) -> None:
    """The first request pays for the handshake, which would bias the estimate."""
    httpx_mock.add_response(headers={"Date": "Mon, 27 Jul 2026 08:00:00 GMT"})
    httpx_mock.add_response(headers={"Date": "Mon, 27 Jul 2026 08:00:00 GMT"})
    server_clock = ServerClock()
    async with CourseClient(
        cookies={}, headers={}, server_clock=server_clock
    ) as client:
        await client.read_clock()
    assert server_clock.samples == 1


async def test_responses_feed_the_server_clock(httpx_mock: HTTPMock) -> None:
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


async def test_a_connect_timeout_is_not_retried(httpx_mock: HTTPMock) -> None:
    """Retrying from inside the slot only lengthens the queue that caused it."""
    httpx_mock.add_exception(httpx2.ConnectTimeout("slow"), is_reusable=True)
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        result = await client.select("Test Course", {"ktmc_name": "Test Course"})

    assert len(httpx_mock.get_requests()) == 1
    assert result.outcome is Outcome.UNDELIVERED
    assert result.status == "网络：ConnectTimeout"


async def test_an_http_error_is_reported_as_the_server_refusing(
    httpx_mock: HTTPMock,
) -> None:
    """A 503 came from the server; calling it a transport failure blames the wifi."""
    httpx_mock.add_response(method="POST", status_code=503, is_reusable=True)
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        result = await client.select("Test Course", {"ktmc_name": "Test Course"})

    assert result.outcome is not Outcome.UNDELIVERED
    assert result.status == "HTTP 503"


async def test_an_unreadable_body_is_not_a_transport_failure(
    httpx_mock: HTTPMock,
) -> None:
    httpx_mock.add_response(method="POST", text="<html>maintenance</html>")
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        result = await client.select("Test Course", {"ktmc_name": "Test Course"})

    assert result.outcome is not Outcome.UNDELIVERED
    assert result.error_code == "invalid_json"


async def test_update_cookies_replaces_the_session(httpx_mock: HTTPMock) -> None:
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


def test_filter_headers_keeps_lower_case_names_as_captured_by_playwright() -> None:
    headers = {
        "user-agent": "ua",
        "referer": "https://jw.ruc.edu.cn/",
        "userrolecode": "student",
        "token": "secret",
        "cookie": "secret",
    }
    assert filter_headers(headers) == {
        "User-Agent": "ua",
        "Referer": "https://jw.ruc.edu.cn/",
        "userRoleCode": "student",
    }


async def test_an_unauthorised_reply_is_a_lost_session_not_a_refusal(
    httpx_mock: HTTPMock,
) -> None:
    """HTTP 401 is a lost Session, not "the university declined", which
    would send the user tuning the wrong setting. See ADR-0005."""
    httpx_mock.add_response(method="POST", status_code=401, is_reusable=True)
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        result = await client.select("Test Course", {"ktmc_name": "Test Course"})

    assert result.session_lost is True
    assert result.resolved is False
    # Proof is not retried: every attempt would say the same.
    assert len(httpx_mock.get_requests()) == 1


async def test_a_redirect_to_the_sign_on_is_a_lost_session(
    httpx_mock: HTTPMock,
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
    assert "登录页" in result.message


@pytest.mark.parametrize("failure", ["status", "timeout"])
async def test_nothing_exceeds_the_hard_limit(
    failure: str, httpx_mock: HTTPMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Retries are requests too: a server answering 503 was asked 22 times a second."""
    monkeypatch.setattr(CourseSettings, "HARD_LIMIT", 10.0)
    clock = FakeClock()
    sent: list[float] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        sent.append(clock.elapsed)
        if failure == "timeout" and request.method == "POST":
            raise httpx2.ReadTimeout("slow")
        return httpx2.Response(503)

    httpx_mock.add_callback(answer, is_reusable=True)

    async def peak() -> None:
        async with CourseClient(
            cookies={"SESSION": "s", "token": "t"},
            headers={"User-Agent": "ua"},
            clock=clock,
        ) as client:
            await client.read_clock()
            requests: list[asyncio.Task[object]] = []
            for _ in range(60):
                requests.append(asyncio.create_task(client.select("x", {})))
                await clock.sleep(0.1)
            await asyncio.gather(*requests)

    await clock.run(peak())

    gaps = [after - before for before, after in pairwise(sent)]
    assert min(gaps) > 0.099
    if failure == "status":
        # Two to read the clock, 60 asked once each.
        assert len(sent) == 62


@pytest.mark.parametrize(
    ("error", "unanswered"),
    [(httpx2.ReadTimeout("slow"), True), (httpx2.ConnectError("down"), False)],
)
async def test_a_reply_says_whether_the_request_may_have_arrived(
    error: httpx2.TransportError, unanswered: bool, httpx_mock: HTTPMock
) -> None:
    httpx_mock.add_exception(error)
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
    ) as client:
        reply = await client.select("x", {})

    assert reply.unanswered is unanswered
