# Agent final development handoff — 2026-12-11

Business optimization is stopped. PR #107 remains a draft and must not be merged or deployed automatically.

## Frozen implementation and evaluation

- Evaluated implementation: `8a4d6179c26778ffb5ca338e047917087c499b42`.
- Frozen tools, 30 questions, Gold and V5.4 rubric source: `f392483828143127d844d6d8c5bc04ac5454b692`.
- Existing evaluation recovery adapter: `explicit-question-recovery-20261210-v2`; SHA256 `c912d1b76f652663fd1b8a02af9b884159b5d2825c596a7d0ecc412e6716a62e`.
- Final delivery adds offline tests and this handoff only. Application and evaluation-adapter bytes match the evaluated implementation; no business changes followed the run.
- Final run: `agent-diagnostic-ff0c7181342946c4ad679817287417de`.
- Local Windows/PostgreSQL, workspace `demo`, actual HTTP `/api/chat` with asynchronous polling. This was not an EC2 deployment.
- Real generation model: `furiosa-ai/gemma-4-31B-it-FP8-block`; real embedding: NPU `furiosa-ai/bge-m3`.
- Temperature 0, maximum 2048 tokens, Top-k 5, reranker OFF, Evidence Completion ON, generation-model fallback OFF. Existing controlled workflow fallback and guards retained.
- Five READY policy PDFs, 89 physical pages and 406 vectors. Local index SHA256: `58da0aa8ae2c51f771a78bd3a4782bce9088733dcd73b39135e63ac1ca515eba`; unchanged before and after the run. This differs from the original EC2 fingerprint, so exact EC2 equivalence is not claimed.

All 30 questions were newly submitted once. No old response was reused. Only actual clarification fields with explicit user facts were submitted, preserving session ID, question ID and original message. There were 36 chat POSTs: 30 first turns and six continuations. Formal Gold/standard evidence were used only for offline review, never added to HTTP requests.

## Final single-round technical results

These are **Codex technical-review candidates**, pending Jiang Chao's independent V5.4 adjudication. They do not replace the original three-round formal score.

| Metric | Previous local 30 | Final run | Change (percentage points) |
|---|---:|---:|---:|
| Answerable core accuracy | 19/24, 79.17% | 22/24, 91.67% | +12.50 |
| Overall task success | 25/30, 83.33% | 28/30, 93.33% | +10.00 |
| Strict success | 20/30, 66.67% | 20/30, 66.67% | 0.00 |
| Correct refusal | 6/6, 100% | 6/6, 100% | 0.00 |
| False refusal | 3/24, 12.50% | 1/24, 4.17% | -8.33 |
| Citation support, question unit | 18/19, 94.74% | 20/22, 90.91% | -3.83 |
| Two-turn flow, seven Gold cases | 3/7, 42.86% | 6/7, 85.71% | +42.86 |
| Technical failure | 0/30 | 1/30, 3.33% | +3.33 |

Strict success requires task success plus applicable answer completeness and citation support. Two-turn flow is a separate measure. All 30 records remain in the task/strict denominator, including the technical failure. F001–F024 are the 24 answerable cases; F025–F030 are the six refusal cases. There are no exclusions.

Citation support is scored per final cited answer; physical original-text location is a different measure (36/36 citation entries found). Missing qualifications are recorded separately from source location. F013's unqualified exemption conclusion may warrant a citation downgrade on independent review as well as the present completeness failure; the report explicitly exposes that uncertainty.

## Network interruption and regression limits

F008's Gemma request in `check_conflict` raised `ConnectTimeout`, without an HTTP status or model response. The evaluation watchdog then stopped the local service; client polling could no longer connect. The raw record preserves its unknown final business state rather than inventing a refusal or SYSTEM_ERROR.

After a non-inference TCP check confirmed that the original endpoints were reachable again, the **same run ID** continued only previously unstarted F009–F030. F008 was never resubmitted or replaced. Both raw segments, interruption logs and manifests were retained. Therefore all 30 were attempted, but only 29 produced business terminal responses. This is **not a network-clean final performance baseline**.

Compared with the previous locally scored batch, core improvements were F013, F017, F018 and F022. Of 25 previously successful tasks, 24 remained successful; F008 was an operational regression caused by the network interruption. No additional business-core regression was observed. Only F018 improved to strict success; losing F008 left strict success unchanged overall.

Code and adapter both differ from the earlier comparison batch; the entire gain cannot be attributed solely to business logic. The formal questions were already used for diagnosis/regression, so this is not an unseen-test generalization claim. Single-round technical review is not three-round stability or independent human confirmation.

## Remaining defects

- F021: refusal persists because declaration-obligation lists were not sufficiently retrieved/accepted; customs completion deadlines do not establish those lists or outbound catch-all obligations.
- F004, F006, F013, F015, F017, F020, F022 and F023: completeness, definition, condition, exception or citation gaps remain; none is counted as strict success.
- F022: the core independence of Chinese outbound and Korean inbound declaration is now answered, but an additional age statement changes the boundary/omits the source's calendar-year exception, and the declaration-form omission exception is missing. Its citation support is failed, not hidden by numeric correctness.
- F017: the real `select` plus empty-options failure is recovered without inventing choices. The final answer still needs independent review for occupational definition and an explicit case conclusion.
- F013/F018: existing adapter recovery was enabled; no new question-specific mapping was implemented. Unknown facts, semantic holds and ambiguous choices remain blocked.

## Delivery-only offline tests

The final test-only change covers previously untested guard paths:

- malformed condition decisions remain rejected rather than becoming assumed facts;
- native answer generation with no evidence cannot emit cited statements;
- a shared-form assessment or filing deadline cannot substitute for declaration-list applicability;
- partial refusals publish at most two trusted original excerpts;
- successful answers require exactly one answer representation.

The ten added tests are offline. They do not call Gemma, NPU or change any scoring rule. Combined with the existing full-suite report, changed executable application lines are covered **567/567**, with no lowered threshold. GitHub CI must independently reproduce the final head's result before merge readiness can be assessed.

Previously completed application-identical checks: SQLite suite 1726 passed/10 skipped; the four PDF-fixture skips were rerun with four passes; three PostgreSQL groups passed 56 tests. The remaining skipped database tests were covered by those explicit PostgreSQL groups. Application Ruff and changed-source mypy passed. A local whole-application mypy run had reported missing `pymupdf` typing information; do not describe that older run as a full pass. Final remote CI is authoritative for its installed environment.

## Preserved review material

Local immutable delivery: `evaluation-final-recovery30-20261211-r01/Final_Agent_30_Review_Package.zip`, with `REPORT.html`, all raw responses/requests, node and provider logs, technical judgements, version/configuration evidence, source snapshots, five PDFs and SHA256 inventory. Detailed runtime logs and private local environment paths are not committed to the repository. No credentials are included.

No further model calls, full evaluation reruns, business fixes, merges or deployments are authorized as part of this handoff. Remaining work is independent scoring, code review and final-head CI verification.
