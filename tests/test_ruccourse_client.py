import httpx
import pytest
from pytest_httpx import HTTPXMock
from ruccourse.client import CourseClient
from ruccourse.settings import CourseSettings


@pytest.mark.asyncio
async def test_course_client_maps_success(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        method="POST",
        json={"errorCode": "success"},
    )
    async with CourseClient(
        cookies={"SESSION": "session", "token": "token"},
        headers={"User-Agent": "ua"},
        settings=CourseSettings(),
    ) as client:
        result = await client.select({"ktmc_name": "Test Course"})
    assert result.selected is True
    assert result.terminal is True


async def test_course_client_retries_then_succeeds(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_exception(httpx.ReadTimeout("boom"))
    httpx_mock.add_response(method="POST", json={"errorCode": "success"})
    settings = CourseSettings(max_request_retries=1)
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
        settings=settings,
    ) as client:
        result = await client.select({"ktmc_name": "Test Course"})
    assert result.selected is True


async def test_course_client_reports_transport_failure_after_retries(
    httpx_mock: HTTPXMock,
) -> None:
    httpx_mock.add_exception(httpx.ReadTimeout("boom"), is_reusable=True)
    settings = CourseSettings(max_request_retries=1)
    async with CourseClient(
        cookies={"SESSION": "s", "token": "t"},
        headers={"User-Agent": "ua"},
        settings=settings,
    ) as client:
        result = await client.select({"ktmc_name": "Test Course"})
    assert result.selected is False
    assert result.rejected is True
    assert result.error_code.startswith("transport_error:")


async def test_update_cookies_replaces_the_session(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(method="POST", json={"errorCode": "success"})
    async with CourseClient(
        cookies={"SESSION": "old", "token": "old"},
        headers={"User-Agent": "ua"},
        settings=CourseSettings(),
    ) as client:
        client.update_cookies({"SESSION": "new", "token": "new"})
        await client.select({"ktmc_name": "Test Course"})
    request = httpx_mock.get_request()
    assert request is not None
    assert request.headers["TOKEN"] == "new"
    assert "SESSION=new" in request.headers["cookie"]
