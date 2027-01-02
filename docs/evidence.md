# Read release evidence

Use an authenticated Hub origin you trust. Search preserves server extensions. Decode the observation when displaying it so an old result cannot keep a current badge.

```python
from matrix_sdk.evidence import decode_evidence

results = client.search("weather")
items = results["items"] if isinstance(results, dict) else results.items
for item in items:
    observed = decode_evidence(item)
    uid = item["id"] if isinstance(item, dict) else item.id
    if observed.release:
        current = client.get_evidence(uid, expected=observed.release)
        if current.status == "verified":
            print(current.release.key, current.runtime, current.proof_ref)
```

The optional clock returns an aware datetime. An observation is current from its check time up to, but excluding, its expiry. The exact release includes publisher, product, version, transport and artifact digest. An out-of-window observation becomes stale. Missing, unsupported or contradictory evidence yields unknown. The Hub can also explicitly report failed, uncertain, untested or unavailable. Omit a verification badge unless the typed status is verified. Public proof references are opaque identifiers. The Hub does not provide a resolvable public proof URL in this profile.

A detail check uses the client's existing GET path, token and timeout. A transport failure raises MatrixError. A successful empty search still has an empty list. No installer is consulted. Cache-Control no-store and evidence-bearing responses are excluded from search cache writes. Previously cached evidence is stripped when the cache is read. An observation cannot authorize execution.

The synthetic fixture in `tests/fixtures/hub-evidence.json` captures the LM-014 test Hub at `88e7dd27eef3549c62f934c024024d4eb09bfd11` with the projection enabled. For the optional CLI serialization check, use the CLI checkout at `df181b516d86c2681e4787c53683fa23b1decee6` on PYTHONPATH with its dependencies and run `MATRIX_CLI_REPLAY=1 python -m pytest -q tests/test_sdk_evidence.py`. No live service is needed. The existing search and detail methods remain usable without calling the decoder.
