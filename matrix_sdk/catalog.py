# SPDX-License-Identifier: MIT
"""Install entries of the public MatrixHub catalog from their own manifest.

The Hub returns ids such as
``mcp.io-github-owner-server.stdio.2f31fb334a@0.20.2``. The manifest behind an
id lives in the agent-matrix/catalog repository at a path derived from the id,
so no Hub endpoint, token or server-side install is involved. Installing
writes ``manifest.json`` and ``runner.json`` and never runs the entry's
command.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

import httpx

from .ssl_compat import configure_ssl_trust

__all__ = [
    "CatalogError",
    "is_catalog_id",
    "manifest_paths",
    "fetch_manifest",
    "runner_from_manifest",
    "install_entry",
]

DEFAULT_CATALOG_BASE = (
    "https://raw.githubusercontent.com/agent-matrix/catalog/main/"
)
_NATIVE = re.compile(r"^(mcp|tool|agent)\.([A-Za-z0-9][A-Za-z0-9._-]*)@([^@\s/]+)$")
_COMMUNITY = re.compile(r"^([a-z0-9][a-z0-9-]*)@([0-9][^@\s/]*)$")
_DIRS = {"mcp": "servers", "tool": "tools", "agent": "agents"}
_IBM_DIR = "servers/ibm-context-forge"


class CatalogError(RuntimeError):
    """The entry can't be installed from the catalog."""


def is_catalog_id(uid: str) -> bool:
    uid = (uid or "").strip()
    return bool(_NATIVE.match(uid) or _COMMUNITY.match(uid))


def _split(uid: str) -> Tuple[str, str]:
    if not is_catalog_id(uid):
        raise CatalogError(f"not a catalog id: {uid!r}")
    entry, _, version = uid.strip().rpartition("@")
    return entry, version


def manifest_paths(uid: str) -> List[str]:
    """Catalog paths that can hold *uid*, most likely first.

    Registry entries live in ``<type>/<namespace>/<slug of the id>/``. The id
    doesn't mark where the namespace ends, so each prefix is a candidate; the
    last folder contains the id's hash and exists only once.
    """
    entry, _ = _split(uid)
    match = _NATIVE.match(uid.strip())
    if not match:
        return [f"{d}/{entry}/manifest.json" for d in _DIRS.values()]
    if match.group(2).startswith("ibm-cf."):
        return [f"{_IBM_DIR}/{entry}/manifest.json"]
    leaf = re.sub(r"[^a-z0-9]+", "-", entry.lower()).strip("-")
    parts = leaf.split("-")[1:]
    sizes = [n for n in (3, 2, 4, 5, 1) if n <= len(parts)]
    sizes += list(range(6, len(parts) + 1))
    root = _DIRS[match.group(1)]
    return [f"{root}/{'-'.join(parts[:n])}/{leaf}/manifest.json" for n in sizes]


def fetch_manifest(
    uid: str,
    *,
    base: Optional[str] = None,
    client: Optional[httpx.Client] = None,
    timeout: float = 20.0,
) -> Dict[str, Any]:
    """Download the manifest of *uid* and check that it describes that entry."""
    entry, version = _split(uid)
    base = (base or os.getenv("MATRIX_CATALOG_BASE") or DEFAULT_CATALOG_BASE).rstrip("/")
    own = client is None
    if own:
        configure_ssl_trust()
        client = httpx.Client(timeout=timeout)
    try:
        for path in manifest_paths(uid):
            try:
                resp = client.get(f"{base}/{quote(path)}")
            except httpx.HTTPError as exc:
                raise CatalogError(f"could not reach the catalog: {exc}") from exc
            if resp.status_code == 404:
                continue
            if resp.status_code != 200:
                raise CatalogError(f"the catalog answered HTTP {resp.status_code}")
            try:
                manifest = resp.json()
            except ValueError as exc:
                raise CatalogError(f"invalid manifest at {path}") from exc
            if not isinstance(manifest, dict) or manifest.get("id") != entry:
                raise CatalogError(f"the manifest at {path} is for another entry")
            if str(manifest.get("version")) != version:
                raise CatalogError(
                    f"version {version} is no longer in the catalog "
                    f"(it has {manifest.get('version')})"
                )
            return manifest
    finally:
        if own:
            client.close()
    raise CatalogError(f"no manifest in the catalog for {uid}")


def _dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _dicts(value: Any) -> List[Dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _registrations(manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Server blocks, the original one first (tools and agents wrap a server)."""
    out = []
    for key in ("mcp_registration_source", "mcp_registration"):
        block = _dict(manifest.get(key))
        out += [_dict(block.get("server")), _dict(block.get("tool"))]
    return [b for b in out if b]


def _package_arguments(manifest: Dict[str, Any], command: List[str]) -> Tuple[List[str], List[str]]:
    """Fixed package arguments the command lacks, and names the user must fill in."""
    fixed: List[str] = []
    needed: List[str] = []
    for package in _dicts(manifest.get("packages")):
        ident = package.get("identifier")
        if not ident or not any(str(ident) in part for part in command):
            continue
        for arg in _dicts(package.get("packageArguments")):
            value, name = arg.get("value"), arg.get("name")
            if value and "{" not in str(value):
                tokens = (
                    [str(name), str(value)] if arg.get("type") == "named" and name else [str(value)]
                )
                if not all(t in command for t in tokens):
                    fixed += tokens
            elif arg.get("isRequired"):
                needed.append(
                    str(name or arg.get("valueHint") or arg.get("description") or "argument")
                )
        break
    return fixed, needed


def _required_names(items: Any) -> List[str]:
    return [str(i["name"]) for i in _dicts(items) if i.get("name") and i.get("isRequired")]


def runner_from_manifest(manifest: Dict[str, Any]) -> Dict[str, Any]:
    """The ``runner.json`` for a catalog manifest.

    Remote servers become a connector with the URL exactly as published. Local
    ones keep the published command with ``type: stdio``: an MCP client starts
    them and talks over stdin/stdout, so there is no process to run here.
    """
    blocks = _registrations(manifest)
    remotes = _dicts(manifest.get("remotes"))
    for block in blocks:
        command = _dict(block.get("exec")).get("cmd")
        if isinstance(command, list) and command and all(isinstance(c, str) for c in command):
            fixed, needed = _package_arguments(manifest, command)
            env = _dict(_dict(block.get("exec")).get("env"))
            required = [
                n
                for p in _dicts(manifest.get("packages"))
                for n in _required_names(p.get("environmentVariables"))
            ]
            runner: Dict[str, Any] = {
                "type": "stdio",
                "transport": "stdio",
                "process": {
                    "command": command + fixed,
                    "env": {str(k): str(v) for k, v in env.items() if v is not None},
                },
            }
            if required:
                runner["required_env"] = sorted(set(required))
            if needed:
                runner["required_args"] = needed
            return runner
    for block in remotes + blocks:
        url = str(block.get("url") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            declared = str(block.get("type") or "").lower() if block in remotes else ""
            if declared not in ("sse", "streamable-http"):
                # The catalog's own label says SSE for most remotes; the path is reliable.
                declared = "sse" if parsed.path.rstrip("/").endswith("/sse") else "streamable-http"
            runner = {
                "type": "connector", "url": url, "transport": declared, "integration_type": "MCP"
            }
            headers = _required_names(block.get("headers"))
            if headers:
                runner["required_headers"] = headers
            return runner
    raise CatalogError("the manifest names neither a command nor a remote URL")


def _write_json(path: Path, data: Dict[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def install_entry(
    uid: str,
    target: str | os.PathLike[str],
    *,
    base: Optional[str] = None,
    client: Optional[httpx.Client] = None,
) -> Dict[str, Any]:
    """Install *uid* into *target* and return its runner. Runs no third-party code."""
    manifest = fetch_manifest(uid, base=base, client=client)
    runner = runner_from_manifest(manifest)
    root = Path(target).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    _write_json(root / "manifest.json", manifest)
    _write_json(root / "runner.json", runner)
    return runner
