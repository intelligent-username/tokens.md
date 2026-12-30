# PR #39: Security checks and merge readiness

**Hold the merge.** GitHub can combine the branches without conflicts (`mergeable: true`), but reports `mergeable_state: unstable`. The Python dependency audit and the combined test job failed. Two additional security checks never ran. This report distinguishes GitHub’s ability to create a merge commit from evidence that the result is safe to ship.

## Scope and evidence

Reviewed on 2026-12-28: [Dev → main](https://github.com/intelligent-username/tokens.md/pull/39), 18 commits, 62 changed files, 4,495 additions and 214 deletions.

- Base: `142542d7f301bd027dfbe722cefb59b74c7117e0`
- Head: `21785d661feee5871b923f6918199013339f6f57`
- Inventory: 18 core source files, 4 backend, 13 frontend application, 19 tests/fixtures/test configuration, 6 dependency files and 2 documentation files. This is an inventory, not a claim of line-by-line review of every file.
- Sources: [PR status](https://api.github.com/repos/intelligent-username/tokens.md/pulls/39), [Check run 52335364230, attempt 1](https://github.com/intelligent-username/tokens.md/actions/runs/52335364230), supplied CI excerpts, upstream advisory, selected implementation and test files, and focused local checks. No PR comments, reviews or review threads were returned at review time. Branch protection requirements were not established.

This review covers existing safeguards, regression assertions and reported CI failures. It does not certify a deployment or include penetration testing. The supplied logs are excerpts, not full logs. No private logs are reproduced here.

## Check results

| Check | Result | What it establishes |
| --- | --- | --- |
| [Security & Dependency Audit](https://github.com/intelligent-username/tokens.md/actions/runs/52335364230/job/161864686603) | Failed | `pip-audit` reported one advisory for Pillow 13.0.0. Node setup, frontend dependency audit and Gitleaks were skipped. |
| [Test Suite (Backend & Frontend)](https://github.com/intelligent-username/tokens.md/actions/runs/52335364230/job/161864686920) | Failed | Backend: 477 passed, 0 failed. Frontend: 283 passed, 4 failed. Only the last failure trace is in the supplied excerpt. |
| [CodeQL: Python](https://github.com/intelligent-username/tokens.md/runs/161864686976) | Passed | Analysis job succeeded. |
| [CodeQL: JavaScript and TypeScript](https://github.com/intelligent-username/tokens.md/runs/161864687308) | Passed | Analysis job succeeded. |
| [CodeQL](https://github.com/intelligent-username/tokens.md/runs/161865291534) | Passed | GitHub reported a successful check, not a guarantee of zero alerts. |
| [Verify & Align Version](https://github.com/intelligent-username/tokens.md/runs/161864686949) | Passed | Version check succeeded. |

The [December 6 push on the base commit](https://github.com/intelligent-username/tokens.md/actions/runs/47610777328) passed both jobs. The [December 28 scheduled run](https://github.com/intelligent-username/tokens.md/actions/runs/52327964384) skipped them by design. There is no same-day passing baseline for these two jobs. The earlier pass does not establish that the PR introduced the advisory or all four test failures.

## Blocker 1: Python dependency audit

**CVE-2026-137940 · Medium · [GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9).** The vendor describes a hardware exception in Pillow ImageMath operations. The public affected range includes every version through 13.0.0. The audit log lists no fix version. [Pillow’s own advisory](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9) names 13.1.0 as patched. [Upstream merged the correction](https://github.com/python-pillow/Pillow/pull/10641), but [13.0.0](https://github.com/python-pillow/Pillow/releases/tag/13.0.0) was still the latest published GitHub release at review time. The January 2, 2027 milestone is a target, not release evidence.

- **Why the versions differ:** The [audit workflow](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/.github/workflows/check.yml#L39-L75) installs the project on Python 3.11 using `pip install -e .`, not the uv lock. [Project metadata](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/pyproject.toml#L24-L39) and `requirements.txt:7` add Pillow directly with a floor of 12.3.0. Both base and head [lock 12.3.0](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/uv.lock#L1767-L1769). CI resolved 13.0.0. Neither version clears this advisory.
- **Application relevance:** [Image combination](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/src/combine.py#L488-L490) loads `PIL.Image` and `PIL.ImageOps`. The advisory alone does not prove the affected ImageMath behavior occurs in this application. Nor does this observation justify excluding the advisory.
- **Resolution:** Verify the patched release is published, then update the applicable requirements and lock together. The [13.0.0 metadata](https://github.com/python-pillow/Pillow/blob/13.0.0/pyproject.toml) already requires Python 3.11+, while this project supports 3.10. Establish a supported patched path for 3.10 or make an explicit compatibility decision before raising the minimum globally. Confirm the installed versions on each supported interpreter, rerun image tests and require a clean audit. No advisory exception, speculative dependency pin or interpreter support change was applied.

### Skipped controls and dependency verification

The PR adds `katex` 0.16.47, `rehype-katex` 7.0.1, `rehype-raw` 7.0.0 and `remark-math` 6.0.0. The npm lock and pnpm importer agree on those versions, not necessarily their entire dependency trees. Require **both** `npm audit --audit-level=high` and Gitleaks to complete on the final head. Neither ran here. Consider separate check jobs so one failure cannot hide the remaining outcomes.

## Blocker 2: Frontend test failures

The [test action](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/.github/actions/test/action.yml#L7-L34) selects Python 3.13 and Node 22, installs with `npm ci`, generates test fixtures and invokes the coverage runner. The [runner](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/scripts/test.py#L110-L169) executes frontend unit and E2E phases. Its `.test.ts` progress counter does not control [Vitest discovery](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/frontend/vitest.config.ts#L4-L13), which includes `.test.tsx`. The Node 20 action-runtime warning is separate from the recorded test failures.

1. **Observed failure:** The excerpt points to [pageSeparators.test.tsx:75](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/frontend/lib/ui/__tests__/pageSeparators.test.tsx#L48-L76), waiting for `Page text.`. The test mocks conversion and exercises four combinations of convert/merge and separators off/on. The other three traces are absent. Four permutations and four failures do not prove all four failed here.
2. **Plausible explanation:** The [outline excerpt](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/frontend/components/convert/MarkdownStructureExplorer.tsx#L275-L302) and [reading document](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/frontend/components/convert/MarkdownStructureExplorer.tsx#L339-L343) remain mounted. A document-wide text query can match both, including the hidden view. The excerpt omits the message needed to distinguish missing text from multiple matches.
3. **Confirmed independent assertion defect:** At line 76 the enabled case compares a DOM result to a newly created `expect.anything()` matcher using `toBe`. Vitest uses `Object.is` for `toBe`; an element cannot be the matcher object. A second reviewer confirmed this distinction. The excerpt does not establish that CI reached line 76. No legitimate change to the rendered product can satisfy that identity comparison.
4. **Required decision:** Keep the product behavior and preserve all four permutations. The test must eventually assert visible reading content and the exact presence or absence of a marker rather than object identity with a matcher. Tests were restored unchanged as requested. Obtain all four original failure traces, address any independently demonstrated application failures and rerun the original CI phases. Do not remove excerpts, skip tests or relax thresholds to manufacture a pass.

### Local verification and limits

| Evidence | Outcome |
| --- | --- |
| Windows, repository root, isolated `TEMP`/`TMP`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`: `.venv\Scripts\python.exe -B -m pytest -q -x -p no:cacheprovider tests/unit/test_combine_images.py tests/integration/test_lazy_fetch_route.py` | **22 passed** on the restored files, with Pillow 12.3.0. Not the full backend suite. |
| Same pytest invocation including `tests/integration/test_document_safety.py` | Original run stopped after 21 passes, one failure and a teardown error. The offline guard recorded a loopback call during Windows event-loop initialization. The upload returned 500 rather than 201. A temporary portal fixture produced 38 passes, but was reverted. That result does **not** apply to the final tree. |
| From `frontend/`, `node node_modules/vitest/vitest.mjs run --no-cache --maxWorkers=2 lib/ui/__tests__/pageSeparators.test.tsx lib/ui/__tests__/explorerMarkdown.test.tsx lib/ui/__tests__/markdownStructureExplorer.test.ts lib/ui/__tests__/settings.test.ts` | Four suites failed during collection at `lib/api/__tests__/setup.ts:8`. Zero tests executed. This is different from the four executed CI failures. |
| From `frontend/` using consistent Windows path casing, `.\node_modules\.bin\vitest.CMD run --no-cache --maxWorkers=2 lib/ui/__tests__/settings.test.ts` | **3 passed**. No coverage enabled. The casing and entry point changed; neither is proven to be the sole cause. This smoke test did not exercise page separators. |

The npm lock resolves Vitest and its coverage provider to 5.1.2. The pnpm lock pairs Vitest 5.1.0 with coverage 5.1.2 despite the exact peer requirement. Local Node 22.19.0 falls below jsdom 31.0.1’s Node 22 minimum of 22.22.2; CI reported Node 22.24.0. Reproduce with the CI runtime and npm dependency set before attributing a CI failure to the local tooling. No full local build, dependency installation, regenerated fixtures, full coverage run or deployment probes were performed.

## Security-related regression evidence

The following table links controls to the assertions that describe their intended behavior. A test’s presence does not establish a passing result on the final head.

| Boundary | Expected behavior | Evidence |
| --- | --- | --- |
| Preview integrity | [Sanitize before math rendering](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/frontend/lib/utils/explorerMarkdown.ts#L204-L214); retain descriptions rather than loading images. | [DOM and mocked request checks](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/frontend/lib/ui/__tests__/explorerMarkdown.test.tsx#L161-L208) are not browser-wide network certification. |
| Resource bounds | [KaTeX trust disabled and expansion bounded](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/frontend/lib/utils/explorerMarkdown.ts#L110-L120). | [Fallback and limit assertions](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/frontend/lib/ui/__tests__/explorerMarkdown.test.tsx#L70-L89). |
| Option fidelity | [Forward page separators only when enabled](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/backend/api_routes/common.py#L29-L41). | [CLI/API parity and gating](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/tests/integration/test_page_separators.py#L68-L93). |
| Session separation | [Resolve registered outputs inside the session workspace](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/backend/workspace.py#L117-L131). | [Own output succeeds, other session’s ID returns 404](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/tests/integration/test_document_safety.py#L145-L160). This is not proof of user authentication. |
| Local document handling | [DOCX reader](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/src/readers/docx.py#L49-L60) opens the local path. [PDF error handling](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/src/handlers/pymupdf.py#L196-L238) distinguishes PDF from text fallback. | [Offline guard](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/tests/integration/test_document_safety.py#L68-L115) and [malformed input assertions](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/tests/integration/test_document_safety.py#L163-L218) cover selected calls and synthetic content, not an OS sandbox. |
| Destination integrity | [API rejects duplicate names before conversion](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/backend/api_routes/convert_routes.py#L28-L44). | [CLI and API require zero conversion calls on collision](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/tests/integration/test_document_safety.py#L221-L251). |
| PDF/image combination | [Publish without overwriting](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/src/combine.py#L320-L330); [limit image size and verify encoded pixels](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/src/combine.py#L503-L566). | [PDF fidelity](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/tests/integration/test_cli_combine.py#L30-L49), [collision and encoder cleanup](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/tests/unit/test_combine_images.py#L47-L115). |
| URL conversion | [Handle failures before output registration](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/backend/api_routes/convert_routes.py#L127-L142). | [Mocked failure returns 422 without counting or registering](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/tests/integration/test_lazy_fetch_route.py#L85-L97). No live URL was fetched in this test. |

## Deployment and threat model

The assets are private source documents, rendered output, session identifiers, processing capacity and release integrity. The relevant boundaries are browser to API, session to workspace, file to parser and generated content to preview. The following STRIDE goals are acceptance criteria, not new vulnerability findings.

| Goal | Local CLI and browser | Hosted multi-user service |
| --- | --- | --- |
| Spoofing and privilege separation | Keep loopback defaults and local paths off unless intended. | Verify user identity and session ownership separately from origin policy. |
| Tampering | Preserve originals, reject duplicate outputs and verify encoded content. | Apply the same integrity checks inside each isolated workspace. |
| Repudiation | Retain test results, version and error category. | Associate actions with an authorized identity without logging raw documents or tokens. |
| Information disclosure | Keep previews inert and errors free of document content. | Verify access to downloads and origin policy on success and error responses. |
| Denial of service | Check image and math limits with synthetic fixtures. | Confirm quotas, concurrent job limits and resource isolation under the actual service configuration. |

**CORS baseline, unchanged by this PR:** [Configuration](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/backend/config.py#L13-L18) defaults to loopback with two local origins. [Environment settings](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/backend/config.py#L72-L85) can override them. [Middleware and exception handlers](https://github.com/intelligent-username/tokens.md/blob/21785d661feee5871b923f6918199013339f6f57/backend/app.py#L48-L84) set headers separately: middleware receives configured origins and wildcard methods/headers, while handlers construct wildcard headers. No deployed response was observed. For hosted use, establish one explicit origin policy and verify allowed and denied origins, preflight, success and error responses through the deployment proxy. CORS is not authentication.

## Merge checklist

- [x] Identify the reported advisory, the available frontend trace and the skipped checks.
- [ ] Resolve the Pillow advisory on supported Python versions without suppressing it.
- [ ] Resolve the assertion contract, account for all four frontend failures and confirm Windows test isolation without relaxing the offline guard.
- [ ] Confirm Python audit, frontend audit and secret detection all completed successfully.
- [ ] Confirm both test suites ran successfully, including the safety cases above.
- [ ] Verify all required checks and review decisions against the final PR head after any new commits.
