"""PR100 fourth review: full negation, joint objects, signed amounts and subquestions."""
import json
from unittest.mock import AsyncMock

import pytest

from app.contracts import ChatStatus
from app.qa.agent import agent_answer
from app.qa.agent.completeness import rule_checks, missing_limits
from app.qa.citation import Evidence, has_unsupported_numbers
from app.qa.orchestrator import answer
from tests.test_agent_graph import dependencies, document, no_network  # noqa: F401
from tests.test_evidence_completion import source_hit
from tests.test_evidence_completion_references import chunk
from tests.test_pr100_review_safety import ScopeAudit, SCOPE_SOURCE, citation


@pytest.mark.asyncio
@pytest.mark.parametrize("source,response", [
    ("设备不能少于三件。","设备少于3件。[E1]"),
    ("香水不超过一百毫升。","香水和汽油均不得超过100毫升。[E1]"),
    ("设备三件。","设备-3件。[E1]"),
])
async def test_single_rejects_reviewer_counterexamples(source,response):
    result=await answer("中国入境规定？",retrieve_fn=AsyncMock(return_value=[source_hit(chunk(0,source,"第一条"))]),
        get_documents_fn=AsyncMock(return_value={"doc_1":document()}),generate_fn=lambda m:json.dumps({"answer":response,"insufficient_evidence":False}))
    assert result.status==ChatStatus.INSUFFICIENT_EVIDENCE


ITEM_SOURCE="第一条烟具三件，烟弹三件，一天一次。"
ITEM_QUESTION="中国入境烟具和烟弹限量？"
SCOPE_QUERY="对寄递物品的总值条件是否适用于行李物品？"
SCOPE_RESPONSE="寄递物品的总值条件不适用于行李物品。[E2]"


@pytest.mark.asyncio
async def test_scope_subquestion_does_not_turn_off_other_items_limits():
    first=chunk(0,ITEM_SOURCE,"第一条");second=chunk(1,SCOPE_SOURCE,"第六条")
    llm=ScopeAudit(SCOPE_RESPONSE,claim="烟具和烟弹限量。")
    result=await agent_answer(ITEM_QUESTION+SCOPE_QUERY,"mixed",**dependencies(llm,[[source_hit(first),source_hit(second)]]))
    assert result.response.status==ChatStatus.INSUFFICIENT_EVIDENCE
    assert len([c for c in llm.calls if c["task"]=="generate_answer"])==2


@pytest.mark.asyncio
async def test_repeating_the_scope_question_is_not_a_conclusion():
    source=chunk(0,SCOPE_SOURCE,"第六条")
    llm=ScopeAudit("寄递物品的总值条件不适用于行李物品吗？[E1]")
    result=await agent_answer("中国海关："+SCOPE_QUERY,"question-echo",**dependencies(llm,[[source_hit(source)]]))
    assert result.response.status==ChatStatus.INSUFFICIENT_EVIDENCE
    assert len([c for c in llm.calls if c["task"]=="generate_answer"])==2


@pytest.mark.parametrize("modal",["不能","不得","不应","不可","不准","不允许"])
@pytest.mark.parametrize("operator,correct,wrong",[("少于","不少于","少于"),("低于","不低于","低于"),
    ("小于","不小于","小于"),("超过","不超过","超过"),("高于","不高于","高于"),("大于","不大于","大于")])
def test_modal_negation_and_comparator_are_one_operator(modal,operator,correct,wrong):
    source=citation(f"设备{modal}{operator}三件。")
    assert not has_unsupported_numbers(f"设备{correct}3件。[E1]",source)
    assert has_unsupported_numbers(f"设备{wrong}3件。[E1]",source)


@pytest.mark.parametrize("response",["香水和汽油均不得超过100毫升。[E1]","汽油与香水都不超过100毫升。[E1]",
    "香水、烟液各不超过100毫升。[E1]","最多100毫升香水和汽油。[E1]","향수와가솔린최대100밀리리터.[E1]"])
def test_each_coordinated_object_needs_its_own_evidence(response):
    assert has_unsupported_numbers(response,citation("香水不超过一百毫升。"))


@pytest.mark.parametrize("source,response",[
    ("香水和烟液均不超过一百毫升。","香水和烟液均不超过100毫升。[E1]"),
    ("香水最多100毫升和烟液最多2毫升。","香水最多100毫升和烟液最多2毫升。[E1]"),
    ("香水不超过一百毫升。","香水不超过100毫升。[E1]"),
])
def test_supported_coordination_and_independent_measures_still_pass(source,response):
    assert not has_unsupported_numbers(response,citation(source))


@pytest.mark.parametrize("sign",["-","−","－","+","＋","负","正","마이너스"])
def test_signed_amount_is_not_an_unsigned_allowance(sign):
    assert has_unsupported_numbers(f"设备{sign}3件。[E1]",citation("设备三件。"))


@pytest.mark.parametrize("placement",["before","after"])
def test_scope_query_preserves_other_quantity_and_frequency_obligations(placement):
    item=chunk(0,ITEM_SOURCE,"第一条");scope=chunk(1,SCOPE_SOURCE,"第六条")
    evidence=[Evidence("E1",item),Evidence("E2",scope)]
    audit={"core_claim":"烟具和烟弹限量。","core_support":[{"chunk_id":item.chunk_id},{"chunk_id":scope.chunk_id}]}
    question=ITEM_QUESTION+SCOPE_QUERY if placement=="after" else SCOPE_QUERY+ITEM_QUESTION
    checks=rule_checks(question,{},evidence,audit)
    assert {a["kind"] for c in checks for a in c["required_limits"]}=={"scope_relation","measure","frequency"}
    assert missing_limits(SCOPE_RESPONSE,checks,{"E1","E2"})
    assert missing_limits("烟具3件，烟弹3件。[E1]"+SCOPE_RESPONSE,checks,{"E1","E2"})
    assert not missing_limits("烟具3件，烟弹3件，一天一次。[E1]"+SCOPE_RESPONSE,checks,{"E1","E2"})


@pytest.mark.asyncio
@pytest.mark.parametrize("response",["烟具3件，烟弹3件。[E1]"+SCOPE_RESPONSE,
    "烟具3件，烟弹3件，一天一次。[E1]"+SCOPE_RESPONSE])
async def test_multi_question_repairs_or_answers_with_unchanged_budget(response):
    item=chunk(0,ITEM_SOURCE,"第一条");scope=chunk(1,SCOPE_SOURCE,"第六条")
    complete="烟具3件，烟弹3件，一天一次。[E1]"+SCOPE_RESPONSE
    llm=ScopeAudit(response,claim="烟具和烟弹限量。",repair=complete)
    result=await agent_answer(ITEM_QUESTION+SCOPE_QUERY,"complete-mixed",**dependencies(llm,[[source_hit(item),source_hit(scope)]]))
    assert result.response.status==ChatStatus.ANSWERED
    assert result.state.retrieval_count==1 and result.state.clarification_count==0
    assert len([c for c in llm.calls if c["task"]=="generate_answer"])==(1 if response==complete else 2)


@pytest.mark.parametrize("response,missing",[
    ("寄递物品的总值条件不适用于行李物品吗？[E1]",True),
    ("寄递物品的总值条件不适用于行李物品么。[E1]",True),
    ("是否寄递物品的总值条件不适用于行李物品。[E1]",True),
    ("寄递物品的总值条件不适用于行李物品？[E1]",True),
    ("寄递物品的总值条件不适用于行李物品。[E1]",False),
    ("우편물의총액조건은휴대품에적용되지않습니까?[E1]",True),
    ("우편물의총액조건은휴대품에적용되지않습니다.[E1]",False),
])
def test_scope_echo_is_not_an_asserted_conclusion(response,missing):
    scope=chunk(0,SCOPE_SOURCE,"第六条")
    checks=rule_checks(SCOPE_QUERY,{},[Evidence("E1",scope)],{"core_claim":"范围","core_support":[{"chunk_id":scope.chunk_id}]})
    assert bool(missing_limits(response,checks,{"E1"})) is missing


def test_other_items_frequency_does_not_become_a_requested_device_obligation():
    item = chunk(0, "第一条烟具三件香水一天一次。", "第一条")
    checks = rule_checks("烟具限量？", {}, [Evidence("E1", item)], {})
    assert checks
    assert {a["kind"] for c in checks for a in c["required_limits"]} == {"measure"}
    assert not missing_limits("烟具3件。[E1]", checks, {"E1"})
    assert missing_limits("烟具可以携带。[E1]", checks, {"E1"})


@pytest.mark.parametrize("tail", ["를 초과할 수 없습니다", "을 초과할 수 없습니다"])
def test_korean_modal_upper_bound_is_not_equality_or_lower_bound(tail):
    assert not has_unsupported_numbers(f"액상 2ml{tail}.[E1]", citation("烟液不超过2毫升。"))
    assert has_unsupported_numbers(f"액상 2ml{tail}.[E1]", citation("烟液不少于2毫升。"))


@pytest.mark.parametrize("response,invalid", [
    ("카트리지(액상 또는 기기 조합 제품, 일회용 포함) 1개.[E1]", False),
    ("기기(카트리지 포함) 1개.[E1]", True),
    ("카트리지(2개) 1개.[E1]", True),
    ("카트리지(제한없음) 1개.[E1]", True),
])
def test_product_gloss_does_not_change_outer_item_or_hide_quantities(response, invalid):
    assert has_unsupported_numbers(response, citation("烟弹1个。")) is invalid


def test_legacy_measure_state_keeps_comparator_and_input_immutable():
    checks = [{"evidence_id": "E1", "source_unit": "设备三件。", "applicability": {},
               "required_limits": [{"kind": "measure", "value": "3", "unit": "count"}],
               "required_subjects": "device"}]
    assert not missing_limits("设备3件。[E1]", checks, {"E1"})
    assert missing_limits("设备至少3件。[E1]", checks, {"E1"})
    assert "relation" not in checks[0]["required_limits"][0]


@pytest.mark.parametrize("response,invalid", [
    ("设备1日1次。[E1]", False),
    ("장비 1일 1회.[E1]", False),
    ("장비 하루 한 번.[E1]", False),
    ("设备1周1次。[E1]", True),
    ("设备1日2次。[E1]", True),
    ("장비 1일 1회 제한이 없습니다.[E1]", True),
    ("设备-1日1次。[E1]", True),
])
def test_frequency_equivalence_preserves_period_count_and_negation(response, invalid):
    assert has_unsupported_numbers(response, citation("设备一天一次。")) is invalid


@pytest.mark.parametrize("response,invalid", [
    ("寄递物品，总值2000元以内。[E1]", False),
    ("香水，总值2000元以内。[E1]", True),
    ("行李物品，总值2000元以内。[E1]", True),
])
def test_quantity_continuation_cannot_borrow_another_items_allowance(response, invalid):
    assert has_unsupported_numbers(response, citation("寄递物品总值两千元以内。")) is invalid
