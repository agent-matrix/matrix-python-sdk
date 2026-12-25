# SPDX-License-Identifier: MIT
from __future__ import annotations

import re
from typing import Tuple

# Accept:
#  - "mcp_server:hello-sse-server@0.1.0"
#  - "tool:hello@0.1.0"
#  - "io.matrix/hello-sse-server@0.1.0" (legacy)
#  - "mcp.io-github-owner-server.stdio.2f31fb334a@0.20.2" (catalog entries)
#  - "olkot@0.1.1" (community catalog entries)
_RX_COLON = re.compile(
    r"^(?P<ns>[a-z0-9_]+):(?P<name>[a-z0-9._\-]+)@(?P<ver>[0-9][^@\s]*)$"
)
_RX_SLASH = re.compile(
    r"^(?P<ns>[a-z0-9_.-]+)/(?P<name>[a-z0-9._\-]+)@(?P<ver>[0-9][^@\s]*)$"
)
_RX_CATALOG = re.compile(
    r"^(?P<ns>mcp|tool|agent)\.(?P<name>[A-Za-z0-9][A-Za-z0-9._\-]*)@(?P<ver>[^@\s/]+)$"
)
_RX_COMMUNITY = re.compile(r"^(?P<name>[a-z0-9][a-z0-9\-]*)@(?P<ver>[0-9][^@\s/]*)$")
# ".stdio.2f31fb334a" / ".b9539aa853": transport and hash, noise in a name
_RX_CATALOG_SUFFIX = re.compile(r"(\.[a-z][a-z-]*)?\.[0-9a-f]{8,}$")


def parse_id(s: str) -> Tuple[str, str, str]:
    s = s.strip()
    m = _RX_COLON.match(s)
    if m:
        return m.group("ns"), m.group("name"), m.group("ver")
    m = _RX_SLASH.match(s)
    if m:
        return m.group("ns").replace(".", "_"), m.group("name"), m.group("ver")
    m = _RX_CATALOG.match(s)
    if m:
        ns = {"mcp": "mcp_server"}.get(m.group("ns"), m.group("ns"))
        return ns, m.group("name"), m.group("ver")
    m = _RX_COMMUNITY.match(s)
    if m:
        return "mcp_server", m.group("name"), m.group("ver")
    raise ValueError(f"invalid id: {s!r}")


def normalize_id(s: str) -> str:
    ns, name, ver = parse_id(s)
    return f"{ns}:{name}@{ver}"


def suggest_alias(s: str) -> str:
    """Generate a friendly alias from an id (name portion)."""
    try:
        _, name, _ = parse_id(s)
        if _RX_CATALOG.match(s.strip()):
            name = _RX_CATALOG_SUFFIX.sub("", name) or name
    except Exception:
        name = s
    alias = "".join(ch if (ch.isalnum() or ch in "-._") else "-" for ch in name).strip(
        "-._"
    )
    return alias or "matrix-entity"


def encode_id_for_path(s: str) -> str:
    """A filesystem-friendly token used when no alias is provided."""
    return normalize_id(s).replace(":", "_").replace("@", "_")
