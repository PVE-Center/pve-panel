"""Jellyseerr request titles and update version comparison."""

from __future__ import annotations

from pathlib import Path
import sys
from types import SimpleNamespace

import httpx
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.routers import operations  # noqa: E402
from app.services.update_manager import _is_newer_version, _parse_version_tuple  # noqa: E402


# --- Versions ---------------------------------------------------------------


def test_commit_hash_is_not_read_as_version_parts() -> None:
    assert _parse_version_tuple("1.0.0 (5bc90cd)") == (1, 0, 0)
    assert _parse_version_tuple("v2.3") == (2, 3)
    assert _parse_version_tuple("main") == ()


@pytest.mark.parametrize(
    ("current", "latest", "expected"),
    [
        ("1.0.0", "1.0.0 (5bc90cd)", False),
        ("v1.0.0", "1.0.0 (2da015c)", False),
        ("1.0.0", "v1.0.1", True),
        ("1.2.0", "1.10.0", True),
        ("1.2.0", "1.1.9", False),
        ("1.0.0", "", False),
    ],
)
def test_is_newer_version(current: str, latest: str, expected: bool) -> None:
    assert _is_newer_version(current, latest) is expected


# --- Jellyseerr titles ------------------------------------------------------


def _request(rid: int, media_type: str, tmdb_id: int, slug: str | None) -> dict:
    return {
        "id": rid,
        "status": 2,
        "type": media_type,
        "createdAt": "2026-11-30T10:00:00.000Z",
        "requestedBy": {"displayName": "TAKO"},
        "media": {"tmdbId": tmdb_id, "status": 5, "mediaType": media_type, "externalServiceSlug": slug},
    }


@pytest.mark.asyncio
async def test_seerr_titles_are_resolved_when_slug_is_an_id(monkeypatch: pytest.MonkeyPatch) -> None:
    operations._SEERR_TITLE_CACHE.clear()
    monkeypatch.setattr(
        operations,
        "get_settings",
        lambda: SimpleNamespace(jellyseerr_url="http://seerr.test/", jellyseerr_api_key="k"),
    )
    detail_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/request":
            return httpx.Response(
                200,
                json={
                    "results": [
                        _request(1, "tv", 2190, "jackie-chan-adventures"),
                        _request(2, "movie", 114, "114"),
                        _request(3, "tv", 8844, None),
                        _request(4, "movie", 999, "999"),
                    ]
                },
            )
        detail_calls.append(path)
        if path == "/api/v1/movie/114":
            return httpx.Response(200, json={"title": "Pretty Woman"})
        if path == "/api/v1/tv/8844":
            return httpx.Response(200, json={"name": "Ma Famille d'abord"})
        return httpx.Response(404, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        items = await operations._fetch_seerr_requests(client)
        titles = [item["title"] for item in items]
        assert titles == ["Jackie Chan Adventures", "Pretty Woman", "Ma Famille d'abord", "Film #999"]
        assert sorted(detail_calls) == ["/api/v1/movie/114", "/api/v1/movie/999", "/api/v1/tv/8844"]

        # Resolved titles are cached: a second refresh only retries the unresolved one.
        detail_calls.clear()
        await operations._fetch_seerr_requests(client)
        assert detail_calls == ["/api/v1/movie/999"]
