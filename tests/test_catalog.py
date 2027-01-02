"""Catalog entries: ids, manifest lookup and runners (no network)."""
import json

import httpx
import pytest

from matrix_sdk import catalog, runtime
from matrix_sdk.ids import parse_id, suggest_alias
from matrix_sdk.policy import default_install_target

STDIO = "mcp.dev-cotlet-pirate-ship.stdio.7054e7e5c1@1.0.4"


def _client(files, seen=None):
    def handler(req):
        if seen is not None:
            seen.append(req.url.path)
        body = files.get(req.url.path.lstrip("/"))
        return httpx.Response(200, json=body) if body else httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def _manifest(uid, **extra):
    entry, _, ver = uid.rpartition("@")
    return {"id": entry, "version": ver, **extra}


@pytest.mark.parametrize("uid,ns,alias", [
    (STDIO, "mcp_server", "dev-cotlet-pirate-ship"),
    ("mcp.io-github-Sidd27-infrawise.stdio.3fcbb1c975@0.12.3", "mcp_server",
     "io-github-Sidd27-infrawise"),
    ("tool.com-vericto-vericto-proxy.b9539aa853@5.0.0", "tool", "com-vericto-vericto-proxy"),
    ("agent.com-frequencytalk-agent.f3b8cd4e74@v0.2.5", "agent", "com-frequencytalk-agent"),
    ("mcp.ibm-cf.gitmcp.sse.0b2d5d8e89@1.0.0", "mcp_server", "ibm-cf.gitmcp"),
    ("olkot@0.1.1", "mcp_server", "olkot"),
])
def test_ids_the_hub_returns(uid, ns, alias, tmp_path):
    assert catalog.is_catalog_id(uid)
    assert parse_id(uid)[0] == ns and parse_id(uid)[2] == uid.rpartition("@")[2]
    assert suggest_alias(uid) == alias
    assert default_install_target(uid, base=tmp_path).startswith(
        str((tmp_path / "runners" / alias).resolve())
    )


def test_legacy_ids_are_not_catalog_ids():
    for uid in ("mcp_server:hello@1.0.0", "io.matrix/hello@0.1.0", "mcp.x", "../x@1", "a b@1"):
        assert not catalog.is_catalog_id(uid)
    assert parse_id("mcp_server:hello@1.0.0") == ("mcp_server", "hello", "1.0.0")


@pytest.mark.parametrize("uid,path", [
    (STDIO, "servers/dev-cotlet/mcp-dev-cotlet-pirate-ship-stdio-7054e7e5c1/manifest.json"),
    ("mcp.com-git--a-git-a.sse.e9b5a66713@0.4.0",
     "servers/com-git-a/mcp-com-git-a-git-a-sse-e9b5a66713/manifest.json"),
    ("mcp.co-civai-nova-mcp-saas_studio.sse.355c6c752f@1.0.0",
     "servers/co-civai-nova/mcp-co-civai-nova-mcp-saas-studio-sse-355c6c752f/manifest.json"),
    ("mcp.ibm-cf.gitmcp.sse.0b2d5d8e89@1.0.0",
     "servers/ibm-context-forge/mcp.ibm-cf.gitmcp.sse.0b2d5d8e89/manifest.json"),
    ("agent.app-railway-up-agent-ladder-production-agent-ladder.a19ed53ad0@1.0.0",
     "agents/app-railway-up-agent-ladder-production/agent-app-railway-up-agent-ladder-production-agent-ladder-a19ed53ad0/manifest.json"),
    ("olkot@0.1.1", "servers/olkot/manifest.json"),
])
def test_manifest_is_found(uid, path):
    assert path in catalog.manifest_paths(uid)
    got = catalog.fetch_manifest(uid, base="https://c.test", client=_client({path: _manifest(uid)}))
    assert got["id"] == uid.rpartition("@")[0]


def test_wrong_or_missing_manifests_are_refused():
    path = catalog.manifest_paths(STDIO)[1]
    for body, message in ((_manifest("mcp.other@1.0.4"), "another entry"),
                          ({"id": STDIO.rpartition("@")[0], "version": "2.0.0"},
                           "no longer in the catalog")):
        with pytest.raises(catalog.CatalogError, match=message):
            catalog.fetch_manifest(STDIO, base="https://c.test", client=_client({path: body}))
    with pytest.raises(catalog.CatalogError, match="no manifest"):
        catalog.fetch_manifest(STDIO, base="https://c.test", client=_client({}))
    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    with pytest.raises(catalog.CatalogError, match="HTTP 503"):
        catalog.fetch_manifest(STDIO, base="https://c.test", client=down)


def test_stdio_runner_keeps_the_command_and_adds_fixed_arguments():
    m = {"mcp_registration": {"server": {"transport": "STDIO",
                                         "exec": {"cmd": ["uvx", "ship==1.0.3"], "env": {}}}},
         "packages": [{"identifier": "ship",
                       "packageArguments": [{"type": "positional", "value": "mcp"},
                                            {"type": "named", "name": "--mode", "value": "ro"},
                                            {"type": "named", "name": "--root",
                                             "isRequired": True}],
                       "environmentVariables": [{"name": "SHIP_KEY", "isRequired": True},
                                                {"name": "OPT"}]}]}
    r = catalog.runner_from_manifest(m)
    assert r["type"] == "stdio"
    assert r["process"]["command"] == ["uvx", "ship==1.0.3", "mcp", "--mode", "ro"]
    assert r["required_env"] == ["SHIP_KEY"] and r["required_args"] == ["--root"]


@pytest.mark.parametrize("m,url,transport", [
    ({"mcp_registration": {"server": {"transport": "SSE", "url": "https://x.test/mcp"}},
      "remotes": [{"type": "streamable-http", "url": "https://x.test/mcp"}]},
     "https://x.test/mcp", "streamable-http"),
    ({"mcp_registration": {"tool": {"url": "https://x.test/mcp"}},
      "mcp_registration_source": {"server": {"transport": "SSE", "url": "https://x.test/mcp"}}},
     "https://x.test/mcp", "streamable-http"),
    ({"mcp_registration": {"server": {"transport": "SSE", "url": "https://x.test/a/sse"}}},
     "https://x.test/a/sse", "sse"),
])
def test_remote_url_is_kept_as_published(m, url, transport):
    r = catalog.runner_from_manifest(m)
    assert (r["type"], r["url"], r["transport"]) == ("connector", url, transport)


def test_unusable_manifests_fail():
    for url in ("mcp+stdio://npm/x@1", "file:///etc/passwd", ""):
        with pytest.raises(catalog.CatalogError):
            catalog.runner_from_manifest({"mcp_registration": {"server": {"url": url}}})


def test_install_writes_files_and_stdio_is_not_startable(tmp_path, monkeypatch):
    m = _manifest(STDIO, mcp_registration={"server": {"exec": {"cmd": ["uvx", "x"]}}})
    path = catalog.manifest_paths(STDIO)[1]
    catalog.install_entry(STDIO, tmp_path / "t", base="https://c.test", client=_client({path: m}))
    assert json.loads((tmp_path / "t" / "runner.json").read_text())["process"]["command"] == [
        "uvx", "x"
    ]
    assert json.loads((tmp_path / "t" / "manifest.json").read_text()) == m
    with pytest.raises(RuntimeError, match="MCP client"):
        runtime.start(str(tmp_path / "t"), alias="t-catalog-test")
