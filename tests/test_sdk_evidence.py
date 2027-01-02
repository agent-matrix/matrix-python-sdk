"""Replay the two synthetic Hub releases without using any install APIs."""

import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from matrix_sdk import MatrixClient, MatrixError, catalog
from matrix_sdk.evidence import ReleaseIdentity, decode_evidence
from matrix_sdk.schemas import EntityDetail, SearchResponse

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def hub():
    return json.loads(
        (Path(__file__).parent / "fixtures/hub-evidence.json").read_text()
    )


@pytest.fixture(autouse=True)
def no_install(monkeypatch):
    spy = Mock(side_effect=AssertionError("not a read"))
    for obj, name in [
        (subprocess, "Popen"),
        (os, "system"),
        (MatrixClient, "install"),
        (catalog, "install_entry"),
    ]:
        monkeypatch.setattr(obj, name, spy)
    yield
    spy.assert_not_called()


def client_for(monkeypatch, reader, cache=None):
    original = httpx.Client

    def transport(**options):
        assert options["timeout"] == 1.25
        return original(
            **options, transport=httpx.MockTransport(reader), trust_env=False
        )

    monkeypatch.setattr(httpx, "Client", transport)
    return MatrixClient(
        "https://hub.invalid", token="fixture", timeout=1.25, cache=cache
    )


def test_pinned_search_and_detail(hub, monkeypatch):
    seen = []

    def read(request):
        assert (
            request.method == "GET"
            and request.headers["authorization"] == "Bearer fixture"
        )
        path = request.url.path
        seen.append(path)
        data = (
            hub["search"]
            if path == "/catalog/search"
            else hub["detail"][path.split("/")[-1]]
        )
        return httpx.Response(200, json=data, headers={"Cache-Control": "no-store"})

    client = client_for(monkeypatch, read)
    results = client.search("weather")
    assert isinstance(results, SearchResponse) and results.total == 2
    for hit, status in zip(results.items, ("verified", "untested"), strict=True):
        item = client.get_entity(hit.id)
        assert isinstance(item, EntityDetail)
        evidence = decode_evidence(hit, clock=lambda: NOW)
        assert evidence.status == status and evidence.release.version == hit.version
        assert evidence == decode_evidence(item, clock=lambda: NOW)
        assert evidence == client.get_evidence(
            hit.id, expected=evidence.release, clock=lambda: NOW
        )
        if os.getenv("MATRIX_CLI_REPLAY") == "1":
            from matrix_cli.commands.search import _to_items
            from matrix_cli.commands.show import _to_pretty_json

            row = next(i for i in _to_items(results) if i["id"] == hit.id)
            shown = json.loads(_to_pretty_json(item))
            assert row["version"] == shown["version"] == hit.version
            assert row["evidence"]["status"] == shown["evidence"]["status"] == status
            assert decode_evidence(shown, clock=lambda: NOW) == evidence
    assert seen == [
        "/catalog/search",
        "/catalog/entities/alias",
        "/catalog/entities/alias",
        "/catalog/entities/new",
        "/catalog/entities/new",
    ]


@pytest.mark.parametrize(
    "old", [{}, None, SimpleNamespace(version="1.0.0"), {"evidence": 42}]
)
def test_absent(old):
    assert decode_evidence(old).status == "unknown"


def test_forward_extensions_and_legacy_dictionary(hub, monkeypatch):
    row = hub["search"]["items"][0]
    row["future"] = {"extra": 1}
    row["evidence"]["next_field"] = "opaque"
    item = SearchResponse.model_validate(hub["search"]).items[0]
    assert item.model_dump()["future"] == row["future"]
    assert (
        decode_evidence(item, clock=lambda: NOW).model_dump()["next_field"] == "opaque"
    )
    assert (
        decode_evidence(SimpleNamespace(**row), clock=lambda: NOW).status == "verified"
    )
    monkeypatch.setattr("matrix_sdk.client._HAS_TYPES", False)
    client = client_for(monkeypatch, lambda req: httpx.Response(200, json=row))
    assert client.get_entity("alias") == row
    assert client.get_evidence("alias", clock=lambda: NOW).status == "verified"
    assert client.get_evidence("new", clock=lambda: NOW).status == "unknown"


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("status", "future-value", "unknown"),
        ("expires_at", NOW.isoformat(), "stale"),
        ("expires_at", "2000-01-01T00:00:00Z", "unknown"),
        ("checked_at", "not-a-date", "unknown"),
        ("checked_at", "2025-01-01T00:00:00", "unknown"),
        ("proof_ref", None, "unknown"),
        ("checked_at", "2035-01-01T00:00:00Z", "stale"),
        ("runtime", "", "unknown"),
        ("proof_ref", "https://untrusted.invalid/", "unknown"),
        ("release", None, "unknown"),
        ("status", "stale", "stale"),
        ("status", "failed", "failed"),
        ("status", "uncertain", "uncertain"),
        ("status", "untested", "unknown"),
        ("expires_at", 4102444800, "unknown"),
    ],
)
def test_observation(field, value, expected, hub):
    row = hub["detail"]["alias"]
    row["evidence"][field] = value
    assert decode_evidence(row, clock=lambda: NOW).status == expected


def test_transport_and_release_binding(hub):
    row = hub["detail"]["alias"]
    original = decode_evidence(row, clock=lambda: NOW).release
    assert original.transport == "stdio"
    for field in ("version", "artifact_digest", "publisher", "product_id", "transport"):
        assert (
            decode_evidence({**row, field: "different"}, clock=lambda: NOW).status
            == "unknown"
        )
    row["evidence"]["release"]["transport"] = "streamable-http"
    assert (
        decode_evidence(row, clock=lambda: NOW, expected=original).status == "unknown"
    )
    other = decode_evidence(row, clock=lambda: NOW)
    assert other.release == ReleaseIdentity.model_validate(row["evidence"]["release"])
    assert other.status == "verified"
    row["mcp_registration"] = {"server": {"transport": "STDIO"}}
    assert decode_evidence(row, clock=lambda: NOW).status == "unknown"


def test_backend_failure_empty_and_missing(monkeypatch):
    responses = iter(
        [
            httpx.Response(200, json={"items": [], "total": 0}),
            httpx.Response(200, json={"id": "old"}),
            httpx.Response(
                503,
                json={"detail": {"error": "SearchFailed", "reason": "QueryTimeout"}},
            ),
        ]
    )

    def read(request):
        response = next(responses, None)
        if response is None:
            raise httpx.ReadTimeout("no response", request=request)
        return response

    client = client_for(monkeypatch, read)
    assert client.search("none").items == []
    assert client.get_evidence("old").status == "unknown"
    with pytest.raises(MatrixError, match="QueryTimeout") as failure:
        client.search("timeout")
    assert failure.value.status == 503
    with pytest.raises(MatrixError) as timeout:
        client.get_evidence("timeout")
    assert timeout.value.status == 0 and isinstance(
        timeout.value.__cause__, httpx.ReadTimeout
    )


def test_evidence_not_cached_or_restored(hub, monkeypatch):
    responses = iter(
        [
            httpx.Response(
                200, json=hub["search"], headers={"cache-control": "private, NO-STORE"}
            ),
            httpx.Response(200, json=hub["search"]),
            httpx.Response(304),
        ]
    )
    cache = Mock()
    cache.get.return_value = SimpleNamespace(payload=hub["search"], etag="old")
    client = client_for(monkeypatch, lambda req: next(responses), cache)
    for _ in range(2):
        hit = client.search("weather").items[0]
        assert decode_evidence(hit, clock=lambda: NOW).status == "verified"
    cache.set.assert_not_called()
    hit = client.search("weather").items[0]
    assert decode_evidence(hit, clock=lambda: NOW).status == "unknown"
    assert "evidence" in hub["search"]["items"][0]
