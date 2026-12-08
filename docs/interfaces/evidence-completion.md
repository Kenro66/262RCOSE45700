# Optional structural Evidence Completion

Status (2026-11-03): implemented behind a disabled-by-default flag. The frozen
candidate Smoke result is 9 PASS / 1 FAIL, not a full acceptance or stability claim.
Q004 remains a Generation / over-answering / condition completeness risk.
See [Issue #13 final technical results](issue13-final-results.md).

## Boundary

`EVIDENCE_COMPLETION_ENABLED=false` preserves the existing Initial retrieval path.
Only the literal value `true` (case insensitive, whitespace ignored) enables completion.
Changing the flag does not change `RETRIEVAL_TOP_K`, the Prompt, the model, stored
chunks, vectors, schema, or HTTP/C5 contracts. No extra chunk lookup runs when disabled.

When enabled, `answer()` keeps `initial_hits` and `supplemental` separate, then
assigns Evidence IDs with Initial hits first. At most one original C2 Chunk can be
appended; it has no fabricated similarity score. File metadata/READY checks and
source citation mapping still run before generation. This is supplemental context,
not a replacement Top-5 or another vector retrieval.

## Supported subset

The Korean rule supports only `man N se` age limits with an unqualified person-import
provision. Its candidate must have the same normalized age bound, a directly
adjacent parenthesis containing both exclusion and forward-same markers, an earlier
document position, and a product overlap in the age-bearing unit. The small product
vocabulary is limited to alcohol, tobacco and perfume. Qualified identities, known
local-scope language and unsupported subject prefixes cause abstention. Different
documents, missing/non-READY sources, changed source snapshots, duplicate input
records and ambiguous definitions are not supplemented.

These checks are conservative syntax heuristics, not a complete legal identity,
scope or entailment resolver. An unseen qualification can still require additional
review; matching product names alone does not establish legal applicability.
Missing linkage returns no supplemental evidence. Read/validation failures log a
warning and retain Initial evidence; cancellation propagates normally.

The Chinese continuation rule requires all of the following, using the original
question supplied by `chat/runtime.py` without changing its text:

- A source beginning with an article heading that agrees with its `section_title`.
- An explicit enumeration introduction, consecutive parenthesized item numbers
  starting at one, and a trailing semicolon rather than a closed sentence.
- The same document and exact section title; the next chunk index and next physical
  page/page index must all agree. Same-page or multi-hop completion is not supported.
- A continuation starting directly with the next item number, internally consecutive
  numbering, and no new article heading.
- One continuation item must contain the same non-negated comparison operator as
  the question and at least two overlapping Chinese bigrams from its condition
  subject. No whole-question similarity, answer terms or question IDs are used.

This is conservative lexical matching, not general semantic inference. Short,
numeric, synonymous or unrecognized conditions abstain. Adjacent prose, unrelated
conditions, reset numbering, changed snapshots and ambiguous candidates abstain.
Korean definitions and Chinese continuations share one supplemental-source cap;
competing candidates from either rule return no supplemental evidence. No raw
chunks are merged or rewritten, including when a clause crosses physical pages.

## Data access and tests

`get_ready_chunk_sources()` selects original C2 columns only, joins READY documents,
and never loads embedding columns or writes data. Its input and output are internal;
no public contract is extended. The fixture contains all 111 original C2 records of
the Korean policy in the existing MVP database snapshot, without vectors or secrets.
The Chinese fixture preserves the recorded question, Initial evidence and three
source excerpts/metadata from the read-only diagnosis. Its unit-test C2 statistics
are placeholders, not a new chunking/token-count acceptance result.

Run from `backend`, in the project's virtual environment:

```text
python -m pytest -q -p no:cacheprovider tests/test_evidence_completion.py tests/test_evidence_completion_crosspage.py tests/test_evidence_completion_repo.py tests/test_retriever.py tests/test_orchestrator.py tests/test_citation.py tests/test_prompts.py tests/test_chat.py tests/test_chat_regressions.py tests/test_storage_repo.py
```

Repository tests use the shared isolated SQLite fixture. Do not opt tests into a
shared PostgreSQL database or authorize reset of existing MVP data.

The recorded final Smoke used the enabled flag, real models and the existing corpus.
It preserves the original first Q004 failure; later fixed-context A/B outputs do not
replace that result. Earlier paraphrase experiments are diagnostics, not proof that
all paraphrases pass with the final implementation. Page/UI acceptance, the data
owner's CSV verification and PR merge remain separate checks. Initial and Supplemental
records are kept separate in the local evidence archive. Unit tests and single-run
real passes do not establish repeated-run stability. Rollback first by setting the
flag to `false`; no data migration is needed.


## PR #100 / #104 integration candidate

Base: main `f392483828143127d844d6d8c5bc04ac5454b692`.
Port source: PR #100 head `0b006be3b6c87cdfaaa7f0651bc21bf58b1862b0`;
its original target was a feature branch, not main. Only missing increments
are ported; PR #104's existing numeric, region, age and frequency guards remain.

### Explicit article association

An original Chinese/Korean question about an exemption amount, scope or
conditions may load one explicitly referenced local article, or a later
article explicitly referring back to the retrieved article. Topic words only
gate the lookup. Associations require matching document, Chunk ID, original
text and page snapshot; article headings/language and available content hashes
are checked. Ambiguous owners, multiple candidates, external laws, unsupported
paragraph references and stale snapshots abstain. All supplementation rules
share the existing one-original-Chunk cap. No recursive search or model call
is added. Association supplies evidence for the existing audit, never automatic
inheritance of legal effect. The existing Single feature flag and Agent hook
are unchanged.

### Source-bound qualitative obligations

The existing rule ledger separately requires personal-use and noncommercial
restrictions when supported by the core or a recognized same-document article
association. Neither implies the other. Finite Chinese/Korean vocabulary,
polarity, jurisdiction/direction, applicability and article lifecycle are
checked. An explicitly asked, supported negative applicability relation between
enumerated items is checked independently of numeric allowances. A postal
allowance cannot satisfy a baggage allowance. Unknown relations remain with
the existing evidence audit; no new policy rule is inferred.

Qualitative checks reuse the existing missing-limit feedback, at most one
answer repair and safe insufficient-evidence outcome. They do not participate
in numeric evidence equivalence/deduplication. The graph, prompts, retrieval
budget (3), clarification budget (1), HTTP and persisted state are unchanged.

### Per-occurrence numeric citation guard

Validation copies normalize bounded Chinese/Korean numeral equivalents and
currency aliases. Each occurrence must match one intact cited rule's amount,
unit/currency, comparator, item and traveler category. Attributes cannot be
composed across rules. PR #104's exact metric conversion remains; currencies
are never exchanged. Comparison-only range and mixed 万/만 normalization keep
existing accepted quantities compatible with the new guard without modifying
answers, source text or stored citations. This is a bounded validator, not
universal legal entailment. Offline fixture replay is not a new real-model
validation and does not replace frozen r02 or formal evaluation.


### PR #105 review safeguards

ASCII unit tokens must end at a unit boundary, including range normalization;
unsupported suffixes such as lbs cannot acquire litre conversion. Joint totals
and per-item allowances keep distinct distribution semantics. Explicit per-item
rules may still be answered for individual named items.

Completion and linked-purpose checks share the same unambiguous article-owner
parser. Detection of additional Chinese article headings includes hundreds even
when their ordinals are outside the supported association range; uncertainty
never authorizes inheritance. Full source metadata/hash validation remains in
the completion path; retrieved SearchHit text shares ownership validation.

Calendar-date paraphrases compare a complete valid date and its explicit event
(effective/publication), on the existing per-citation boundary. They do not allow
invented dates, exchanged month/day, negative dates or event negation. Other
non-measure numbers retain the conservative source-span check.


### PR #105 second-review closure

The shared distribution matcher normalizes verified joint-total and per-item
wording, including 总计/一共 and 分别/各自. Currency units and adjacent currency
qualifiers are resolved by one grammar shared with completeness; explicit HKD
cannot be silently interpreted as CNY, conflicting/unknown labels abstain, and
no exchange-rate conversion is performed.

Calendar assertions bind each date to its neighbouring explicit event and
polarity, distinguishing publication, effect, repeal and expiry. A cut-off claim
such as 截至…尚未生效 does not establish an effective date. A bare date cannot
borrow a negative or cut-off event. Multiple dates in one sentence retain their
own predicates. Unproven event wording falls back to the original source-span
check; these bounded rules do not promise universal paraphrase recognition.
