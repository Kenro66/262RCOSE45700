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


@pytest.mark.parametrize("response,missing", [
    ("不适用。[E1]", False),
    ("不适用吗？[E1]", True),
    ("是否不适用。[E1]", True),
    ("适用。[E1]", True),
    ("不适用。[E2]", True),
    ("不适用。[E1]寄递物品的总值条件适用于行李物品。[E1]", True),
])
def test_short_scope_conclusion_keeps_polarity_and_citation(response,missing):
    from tests.test_pr100_review_safety import SCOPE_SOURCE
    from tests.test_agent_graph import hit
    source=hit(text=SCOPE_SOURCE)
    checks=rule_checks("对寄递物品的总值条件是否适用于行李物品？",{},[Evidence("E1",source)],
                       {"core_claim":"不适用。","core_support":[{"chunk_id":source.chunk_id}]})
    assert checks
    assert bool(missing_limits(response,checks,{"E1","E2"})) is missing


@pytest.mark.parametrize("same_document,referenced,required", [(True, True, True), (False, True, False), (True, False, False)])
def test_explicit_reference_obligations_do_not_depend_on_model_annotation(same_document,referenced,required):
    from tests.test_agent_graph import hit
    main=hit(text="第十一条行李物品总值两千元人民币以内免税。")
    purpose=hit(2,text=("第十四条本办法第十一条规定的免税数额以内的进境物品，仅限于个人自用，不得用于商业用途。" if referenced else "第十四条设备仅限于个人自用。"))
    if same_document:
        purpose=purpose.model_copy(update={"document_id":main.document_id})
    checks=rule_checks("行李物品免税总值？",{},[Evidence("E1",main),Evidence("E2",purpose)],
                       {"core_claim":"行李物品2000元以内。","core_support":[{"chunk_id":main.chunk_id}]})
    qualitative=[c for c in checks if any(a["kind"]=="condition" for a in c["required_limits"])]
    assert bool(qualitative) is required
    if required:
        assert missing_limits("行李物品2000元以内。[E1]",checks,{"E1","E2"})
        assert not missing_limits("行李物品2000元以内。[E1]仅限于个人自用，不得用于商业用途。[E2]",checks,{"E1","E2"})
