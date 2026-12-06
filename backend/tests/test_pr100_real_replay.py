"""Exact failed real outputs stay reproducible without another provider call."""
import json
from pathlib import Path
import pytest
from app.contracts import SearchHit
from app.qa.agent.completeness import rule_checks, missing_limits
from app.qa.citation import Evidence, resolve_citations, has_unsupported_numbers

CASES = json.loads((Path(__file__).parent / "fixtures/pr100_real_20261206.json").read_text(encoding="utf-8"))["cases"]

@pytest.mark.parametrize("case", CASES, ids=[c["qid"] + str(i) for i,c in enumerate(CASES)])
def test_exact_real_output_numeric_scope_and_completeness(case):
    state=case["state"]
    evidence=[Evidence(e["evidence_id"], SearchHit.model_validate({"score": 0.0, **e["hit"]})) for e in state["evidence"]]
    answer=case["generated"]["answer"]
    clean,citations=resolve_citations(answer,evidence,state["documents"])
    assert not has_unsupported_numbers(clean,citations)
    checks=rule_checks(case["question"],state["conditions"],evidence,state["evidence_check_result"],state["documents"])
    missing=missing_limits(clean,checks,{c.evidence_id for c in citations})
    if case["qid"]=="P020" and "仅限于个人自用" not in answer:
        assert missing
    else:
        assert not missing
