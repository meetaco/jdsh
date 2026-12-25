# Security audit report

**Target:** `meetaco/jdsh`
**Reviewed commit:** `25478ab971a8aa7ac25d79586d59c0fa95a573d9`
**Profile:** quick, source-only
**Status:** incomplete (`sandbox_controls_unavailable`)

The reviewed commit is an ancestor of the PR base `main` at `65a2e42`. This report describes that historical source snapshot; later changes on `main` may alter individual findings or line references. The config filename discrepancy noted in the detailed notes was subsequently addressed on `main`.

Since this review, JDSH refuses non-loopback hosts unless `ALLOW_INSECURE_REMOTE = true` is set, and the README tells remote users to keep the API bound to localhost. The open item below still depends on how JDownloader itself is deployed. No new audit has been run.

## Results

This quick, source-only pass has three blocked coverage units for terminal rendering, response-size handling, and URL input semantics. Those are validation gaps, not confirmed vulnerabilities.

- Confirmed vulnerabilities: 0
- Needs validation: 1
- Rejected candidates: 0
- Quick-profile source review covered the CLI, config, clipboard, output rendering, JDownloader API operations, dependencies, and release workflow.

The unresolved item is whether the unauthenticated JDownloader Local API can be reached by a lower-trust principal under a deployed bind and network policy. JDSH exposes download and queue operations through that endpoint. See [NEEDS-VALIDATION.md](NEEDS-VALIDATION.md).

No target-controlled code was run. The audit skill requires an OS-enforced sandbox with disabled external networking, an allowlisted environment, read-only target/toolchain, scratch-only writes, and resource limits. Those controls were unavailable, so no build or tests were run and this report does not claim complete audit coverage. No live service was contacted.

The worktree had uncommitted edits in `README.md`, `src/jdsh/cli.py`, and `tests/test_cli.py`; they were excluded. This result applies only to the reviewed commit. Coverage and findings passed the Cloudflare skill’s companion validators from the local skill copy; those validator scripts are not included in this repository, so the PASS record is not independently reproducible from this PR alone. See [FINDINGS-DETAIL.md](FINDINGS-DETAIL.md) for source review notes.
