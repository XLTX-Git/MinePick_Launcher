# SPDX-FileCopyrightText: 2026 WDNDXLTX
# SPDX-License-Identifier: GPL-3.0-only
#
# This file is part of MinePick Launcher.
#
# MinePick Launcher is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.
#
# MinePick Launcher is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with MinePick Launcher. If not, see <https://www.gnu.org/licenses/>.

"""Unit tests for launcher/mods/curseforge.py: search parsing, key priority, file filtering."""

import httpx
import pytest

from launcher.mods import curseforge as cf
from launcher.mods.loaders import ModsError
from launcher.mods.models import ModSearchHit


@pytest.fixture(autouse=True)
def _isolated_key_state(monkeypatch):
    """No test may inherit an exported key or the previous test's 401/403 latch."""
    monkeypatch.delenv(cf.CF_KEY_ENV, raising=False)
    cf.reset_session_state()
    yield
    cf.reset_session_state()


def test_credentials_are_scoped_to_api_requests_in_the_shared_pool(monkeypatch, ws_tmp):
    from launcher.meta import manifest
    from launcher.modpack import curseforge_source
    from launcher.modpack.model import PackFile
    from launcher.mods import modrinth

    monkeypatch.setattr(cf, "effective_api_key", lambda: "test-key")
    seen = []

    def respond(request):
        # An overlapping service can borrow this pool even while the API call is in flight.
        assert "x-api-key" not in pool.headers
        seen.append((request.url.host, request.headers.get("x-api-key")))
        if request.url.host == "files.example.invalid":
            return httpx.Response(302, headers={"Location": "https://cdn.example.invalid/a.jar"})
        if request.url.host == "cdn.example.invalid":
            return httpx.Response(200, content=b"file")
        if request.url.path == "/v1/mods/7/files/9":
            return httpx.Response(200, json={"data": {
                "fileName": "a.jar", "downloadUrl": "https://files.example.invalid/a.jar",
            }})
        if request.url.path == "/v1/fingerprints":
            return httpx.Response(200, json={"data": {"exactMatches": []}})
        return httpx.Response(200, json={"data": []})

    pool = manifest._SharedHttpClient(transport=httpx.MockTransport(respond), follow_redirects=True)
    monkeypatch.setattr(manifest, "_shared_client", pool)
    try:
        cf.search_projects("test")
        cf.list_files(7)
        cf.fetch_mod(7)
        cf.match_fingerprint(42)
        file = curseforge_source.resolve_file(PackFile(project_id=7, file_id=9))
        assert cf.download_file(file, ws_tmp).read_bytes() == b"file"
        assert modrinth._client() is pool
        modrinth._client().get("https://api.modrinth.com/v2/project/test")
        assert seen == [("api.curseforge.com", "test-key")] * 5 + [
            ("files.example.invalid", None),
            ("cdn.example.invalid", None),
            ("api.modrinth.com", None),
        ]
        assert "x-api-key" not in pool.headers
        assert not pool.is_closed
    finally:
        manifest.reset_http_client()
    assert pool.is_closed


def test_authenticated_redirect_never_forwards_the_key(monkeypatch):
    monkeypatch.setattr(cf, "effective_api_key", lambda: "test-key")
    seen = []

    def respond(request):
        seen.append((request.url.host, request.headers.get("x-api-key")))
        if request.url.host == "api.curseforge.com":
            return httpx.Response(302, headers={"Location": "https://other.example.invalid/"})
        return httpx.Response(200, json={"data": []})

    client = httpx.Client(transport=httpx.MockTransport(respond), follow_redirects=True)
    monkeypatch.setattr(cf, "_new_client", lambda: client)
    with pytest.raises(ModsError):
        cf.search_projects("test")
    assert seen == [("api.curseforge.com", "test-key")]
    assert "x-api-key" not in client.headers
    assert client.is_closed


def test_file_transfer_drops_even_a_borrowed_clients_default_key(ws_tmp):
    seen = []

    def respond(request):
        seen.append(request.headers.get("x-api-key"))
        return httpx.Response(200, content=b"file")

    with httpx.Client(
        transport=httpx.MockTransport(respond), headers={"x-api-key": "borrowed"}
    ) as client:
        file = cf.CfFile(id=7, name="a.jar", url="https://cdn.example.invalid/a.jar", size=4)
        cf.download_file(file, ws_tmp, client=client)
        assert seen == [None]
        assert client.headers["x-api-key"] == "borrowed"
        assert not client.is_closed


def test_cdn_denial_does_not_reject_the_api_key(monkeypatch, ws_tmp):
    monkeypatch.setattr(cf, "effective_api_key", lambda: "test-key")
    file = cf.CfFile(id=7, name="a.jar", url="https://cdn.example.invalid/a.jar", size=4)
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(403))) as client:
        with pytest.raises(ModsError):
            cf.download_file(file, ws_tmp, client=client)
        assert cf.available()
        assert not client.is_closed


def test_loader_ids_include_quilt() -> None:
    assert cf.LOADER_IDS["quilt"] == 5
    assert cf.LOADER_IDS["fabric"] == 4
    assert cf.LOADER_IDS["forge"] == 1
    assert cf.LOADER_IDS["neoforge"] == 6


def _client(payload: dict) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_search_parses_hits() -> None:
    payload = {
        "data": [
            {
                "id": 394468,
                "name": "Sodium",
                "summary": "A modern rendering engine",
                "downloadCount": 142812847,
                "logo": {"thumbnailUrl": "https://x/thumb.png"},
                "dateModified": "2026-10-01T12:00:00Z",
                "latestFilesIndexes": [
                    {"modLoader": 4},  # Fabric
                    {"modLoader": 6},  # NeoForge
                    {"modLoader": 4},  # duplicate: the row lists each loader once
                ],
            }
        ]
    }
    hits = cf.search_projects("sodium", limit=10, client=_client(payload))
    assert len(hits) == 1
    h = hits[0]
    assert isinstance(h, ModSearchHit)
    assert h.slug == "394468"
    assert h.title == "Sodium"
    assert h.downloads == 142812847
    assert h.icon_url == "https://x/thumb.png"
    # The card's "when was it updated" + "which loaders" segments come from these two fields.
    assert h.updated == "2026-10-01T12:00:00Z"
    assert h.loaders == ["fabric", "neoforge"]
    assert h.source == "curseforge"


def test_search_params_include_filters() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.url.params))
        return httpx.Response(200, json={"data": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cf.search_projects(
        "x",
        limit=5,
        sort="downloads",
        kind="resourcepack",
        game_version="1.20.1",
        client=client,
    )
    assert seen["classId"] == "12"
    assert seen["gameVersion"] == "1.20.1"
    assert seen["sortField"] == "TotalDownloads"
    assert seen["sortOrder"] == "desc"


@pytest.mark.parametrize(
    ("sort", "sort_field"),
    [
        # CurseForge has no relevance field. Leaving it out made the API answer in *name* order
        # (mods starting with "#" or "(" first, a few hundred downloads); Popularity is the closest
        # proxy and every key must map to a field.
        ("relevance", "Popularity"),
        ("downloads", "TotalDownloads"),
        ("updated", "LastUpdated"),
        ("newest", "ReleasedDate"),
    ],
)
def test_search_sort_mapping_and_offset(sort: str, sort_field: str) -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.url.params))
        return httpx.Response(200, json={"data": [], "pagination": {"totalCount": 0}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cf.search_projects("x", limit=15, offset=30, sort=sort, client=client)
    assert seen["index"] == "30"
    assert seen["pageSize"] == "15"
    assert seen["sortField"] == sort_field
    assert seen["sortOrder"] == "desc", "no sort direction is allowed to be omitted"


def test_search_reads_total_count_and_source() -> None:
    payload = {
        "data": [{"id": 1, "name": "A", "summary": "", "downloadCount": 1}],
        "pagination": {"index": 15, "pageSize": 15, "resultCount": 1, "totalCount": 61},
    }
    hits = cf.search_projects("x", limit=15, offset=15, client=_client(payload))
    assert hits.total == 61
    assert len(hits) == 1
    assert hits[0].source == "curseforge"


@pytest.mark.parametrize(
    ("status", "needle"),
    [(429, "API Key"), (403, "API Key"), (401, "API Key")],
)
def test_search_auth_and_rate_limit_point_at_the_key_setting(
    status: int, needle: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(ModsError) as excinfo:
        cf.search_projects("x", client=client)
    message = str(excinfo.value)
    # The message must name the fix, not just the status code: a user with a revoked or exhausted
    # key needs to know to enter their own key in Settings.
    assert needle in message
    assert "设置" in message or "Settings" in message


def test_list_files_keeps_release_only() -> None:
    payload = {
        "data": [
            {"id": 1, "releaseType": 1, "displayName": "A", "downloadUrl": "https://x/a.jar", "fileLength": 100},
            {"id": 2, "releaseType": 2, "displayName": "B", "downloadUrl": "https://x/b.jar", "fileLength": 100},
            {"id": 3, "releaseType": 1, "displayName": "C", "downloadUrl": None, "fileLength": 100},
            {"id": 4, "releaseType": 1, "displayName": "D", "downloadUrl": "https://x/d.jar", "fileLength": 200},
        ]
    }
    files = cf.list_files(1, client=_client(payload))
    assert [f.name for f in files] == ["D", "A"]  # newest files first


def test_effective_key_prefers_config(monkeypatch, ws_tmp):
    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp))
    monkeypatch.setattr(cf, "_bundled_key", lambda: "bundled-key")
    from launcher import config

    cfg, cfg_path = config.load()
    cfg.curseforge_api_key = "user-key"
    config.save(cfg, cfg_path)
    assert cf.effective_api_key() == "user-key"
    cfg.curseforge_api_key = ""
    config.save(cfg, cfg_path)
    assert cf.effective_api_key() == "bundled-key"


def test_environment_key_overrides_config_and_bundled_key(monkeypatch, ws_tmp):
    """MCLAUNCHER_CF_KEY wins over both stored and bundled values; blank means unset."""
    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp))
    monkeypatch.setattr(cf, "_bundled_key", lambda: "bundled-key")
    from launcher import config

    cfg, cfg_path = config.load()
    cfg.curseforge_api_key = "user-key"
    config.save(cfg, cfg_path)

    monkeypatch.setenv(cf.CF_KEY_ENV, "env-key")
    assert cf.effective_api_key() == "env-key"
    # An exported-but-empty variable must not shadow a working key.
    monkeypatch.setenv(cf.CF_KEY_ENV, "   ")
    assert cf.effective_api_key() == "user-key"


def test_missing_key_is_unavailable_and_makes_no_request(monkeypatch) -> None:
    """The no-key state is a capability answer, not an error the user discovers by searching."""
    monkeypatch.setattr(cf, "effective_api_key", lambda: "")
    opened = []
    monkeypatch.setattr(cf, "_new_client", lambda: opened.append("client"))

    assert cf.key_status() == cf.KEY_STATUS_MISSING
    assert not cf.has_key()
    assert not cf.available()
    with pytest.raises(ModsError) as excinfo:
        cf.search_projects("sodium")
    assert "MCLAUNCHER_CF_KEY" in str(excinfo.value)
    assert opened == []  # refused before the shared client (and therefore any request)


def test_403_latches_the_source_off_for_the_rest_of_the_session(monkeypatch) -> None:
    monkeypatch.setattr(cf, "effective_api_key", lambda: "session-key")
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(403, json={})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert cf.available()
    with pytest.raises(ModsError):
        cf.search_projects("x", client=client)
    assert len(calls) == 1
    assert cf.key_status() == cf.KEY_STATUS_REJECTED
    assert not cf.available()

    # From now on the normal (page) path refuses before creating a request at all.
    monkeypatch.setattr(cf, "_new_client", lambda: calls.append("client"))
    with pytest.raises(ModsError):
        cf.search_projects("x")
    assert len(calls) == 1  # the one 403 request; the latch stopped the next call


def test_clean_checkout_without_a_bundled_key_is_unavailable(monkeypatch, ws_tmp) -> None:
    """The release build may have no build/cf_key.txt at all; that is a workload, not a crash."""
    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp / "data"))
    monkeypatch.setattr(cf.paths, "resource_path", lambda relative: ws_tmp / relative)
    assert cf._bundled_key() == ""
    assert cf.effective_api_key() == ""
    assert not cf.available()


def test_key_status_reports_missing_set_and_rejected(monkeypatch) -> None:
    """The three states the settings page renders, including the session-wide rejection."""
    monkeypatch.setattr(cf, "effective_api_key", lambda: "")
    assert cf.key_status() == cf.KEY_STATUS_MISSING
    monkeypatch.setattr(cf, "effective_api_key", lambda: "key")
    assert cf.key_status() == cf.KEY_STATUS_SET
    cf._mark_key_rejected()
    assert cf.key_status() == cf.KEY_STATUS_REJECTED
    assert not cf.available()


@pytest.mark.parametrize("status", [403, 404])
def test_client_errors_are_not_retried(monkeypatch, status: int) -> None:
    """403 (key) and 404 (missing project) will answer the same way on a second attempt."""
    monkeypatch.setattr(cf, "RETRY_DELAY_SECONDS", 0.0)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, json={})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(ModsError):
        cf.search_projects("x", client=client)
    assert len(calls) == 1


def test_5xx_is_retried_at_most_three_times(monkeypatch) -> None:
    monkeypatch.setattr(cf, "RETRY_DELAY_SECONDS", 0.0)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(503, json={})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(ModsError) as excinfo:
        cf.search_projects("x", client=client)
    assert len(calls) == cf.MAX_ATTEMPTS == 3
    assert "503" in str(excinfo.value)


def test_5xx_that_recovers_stops_after_the_second_attempt(monkeypatch) -> None:
    monkeypatch.setattr(cf, "RETRY_DELAY_SECONDS", 0.0)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(500, json={})
        return httpx.Response(200, json={"data": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert len(cf.search_projects("x", client=client)) == 0
    assert len(calls) == 2


def test_connection_errors_are_retried_then_reported(monkeypatch) -> None:
    monkeypatch.setattr(cf, "RETRY_DELAY_SECONDS", 0.0)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ConnectError("refused", request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(ModsError):
        cf.search_projects("x", client=client)
    assert len(calls) == 3


def test_every_request_takes_a_concurrency_slot(monkeypatch) -> None:
    """The bound is what keeps a burst from opening the shared pool by itself."""
    assert cf.MAX_CONCURRENT_REQUESTS == 16
    entered = []

    class _Slot:
        def __enter__(self) -> None:
            entered.append(1)

        def __exit__(self, *_exc) -> None:
            return None

    monkeypatch.setattr(cf, "_request_slots", _Slot())
    monkeypatch.setattr(cf, "RETRY_DELAY_SECONDS", 0.0)
    client = _client({"data": []})
    cf.search_projects("x", client=client)
    assert entered == [1]


def test_download_retries_a_5xx_then_writes_the_file(monkeypatch, ws_tmp) -> None:
    monkeypatch.setattr(cf, "RETRY_DELAY_SECONDS", 0.0)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(503)
        return httpx.Response(200, content=b"jar-bytes")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cf_file = cf.CfFile(id=7, name="a.jar", url="https://x/a.jar", size=9)
    path = cf.download_file(cf_file, ws_tmp, client=client)
    assert path.read_bytes() == b"jar-bytes"
    assert len(calls) == 2


def test_download_reports_progress_while_it_runs(ws_tmp) -> None:
    """A CurseForge transfer reports bytes as they arrive, not once at the end.

    The resource page shows every install as a task in the download list; without these callbacks a
    CurseForge one sat at "0 B / …" for the whole transfer while Modrinth's moved.
    """
    body = b"x" * 5000

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body, headers={"content-length": str(len(body))})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    seen: list[tuple[int, int]] = []
    cf_file = cf.CfFile(id=7, name="a.jar", url="https://x/a.jar", size=len(body))

    path = cf.download_file(
        cf_file,
        ws_tmp,
        client=client,
        progress=lambda p: seen.append((p.done_bytes, p.total_bytes)),
    )

    assert path.read_bytes() == body
    assert seen, "no progress was reported at all"
    assert seen[0] == (0, len(body)), "the size must be announced before the first chunk"
    assert seen[-1][0] == len(body), "the last report must carry the whole file"
    assert all(total == len(body) for _done, total in seen)


def test_download_can_write_one_exact_save_as_path(ws_tmp) -> None:
    """The resources page's save-as choice is honoured byte for byte, name and folder included."""
    client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b"jar-bytes"))
    )
    cf_file = cf.CfFile(
        id=7,
        name="Sodium 1.0",
        url="https://x/a.jar",
        size=9,
        filename="sodium.jar",
    )
    destination = ws_tmp / "elsewhere" / "picked" / "my-sodium.jar"
    path = cf.download_file(cf_file, ws_tmp / "ignored", dest=destination, client=client)
    assert path == destination
    assert destination.read_bytes() == b"jar-bytes"
    assert not (ws_tmp / "ignored").exists()

