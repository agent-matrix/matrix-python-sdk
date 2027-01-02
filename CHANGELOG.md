# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Read and validate optional Hub release evidence with `matrix_sdk.evidence.decode_evidence`
  and `MatrixClient.get_evidence`. Search preserves additional response fields and
  skips caching verification observations.

## [0.1.13] - 2026-12-25

### Added

- `matrix_sdk.catalog`: installs entries of the public catalog from their own
  manifest. It finds the manifest from the id, checks id and version, and
  writes `manifest.json` and `runner.json` without running third-party code.
  Remote URLs are kept exactly as published (no `/sse` is appended).

### Fixed

- `parse_id`, `suggest_alias` and `default_install_target` accept the ids the
  Hub returns, such as `mcp.io-github-owner-server.stdio.2f31fb334a@0.20.2`;
  they raised `ValueError`, which broke every `matrix install`.
- `runtime.start` explains that a stdio server is started by the MCP client.

### Added

- Standardized repository governance files (SECURITY.md, CODE_OF_CONDUCT.md,
  CODEOWNERS, .editorconfig, .gitattributes) as part of the Agent-Matrix
  alive-system synchronization.
