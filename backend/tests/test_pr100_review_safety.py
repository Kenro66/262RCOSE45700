"""PR #100 review regressions: synthetic evidence/providers, unchanged guards."""
import json
from unittest.mock import AsyncMock

import pytest

from app.contracts import Citation, ChatStatus
from app.qa.agent import agent_answer
from app.qa.agent.completeness import rule_checks, missing_limits
from app.qa.citation import Evidence, has_unsupported_numbers
from app.qa.evidence_completion import find_supplemental
from app.qa.numeric_equivalence import literals, integer
from app.qa.orchestrator import answer
from tests.test_agent_graph import MockLLM, dependencies, document, no_network  # noqa: F401
from tests.test_evidence_completion import source_hit
from tests.test_evidence_completion_references import chunk, pair, RESTRICTION, TAX


def citation(source):
    return [Citation(evidence_id="E1", filename="policy.pdf", page=1, quote=source)]


@pytest.mark.parametrize("source,response,rejected", [
    ("设备不得超过三件。", "设备超过3件。[E1]", True),
    ("设备不得超过三件。", "设备不超过3件。[E1]", False),
    ("设备不得超过三件。", "장비최대3개.[E1]", False),
    ("设备不能超过三件。", "设备不超过3件。[E1]", False),
    ("设备不应超过三件。", "设备超过3件。[E1]", True),
    ("设备最多3件。", "设备必须为3件。[E1]", True),
    ("设备最多3件。", "设备最多3件。[E1]", False),
    ("二千元以内。", "一万二千元以内。[E1]", True),
    ("一万二千元以内。", "12000元以内。[E1]", False),
    ("一万二千元以内。", "2000元以内。[E1]", True),
    ("一兆元以内。", "一兆元以内。[E1]", True),
    ("香水不超过一百毫升。", "酒精饮料不超过100毫升。[E1]", True),
    ("香水不超过一百毫升。", "茶叶不超过100毫升。[E1]", True),
    ("茶叶不超过一百克。", "咖啡不超过100克。[E1]", True),
    ("香水不超过一百毫升。", "不超过100毫升。[E1]", False),
])
def test_complete_numeric_rule_is_preserved(source, response, rejected):
    assert has_unsupported_numbers(response, citation(source)) is rejected


@pytest.mark.parametrize("token,value", [("一万二千",12000),("一亿二万三千",100023000),
    ("一万零二",10002),("一万二",None),("一万万",None),("万",None),("一万二万",None),("一兆",None)])
def test_full_chinese_number_or_explicit_unknown(token, value):
    assert integer(token) == value
    atom, = literals(token + "元以内")
    assert atom["value"] == value


@pytest.mark.asyncio
@pytest.mark.parametrize("source,response,status", [
    ("设备不得超过三件。","设备超过3件。[E1]",ChatStatus.INSUFFICIENT_EVIDENCE),
    ("设备不得超过三件。","设备不超过3件。[E1]",ChatStatus.ANSWERED),
    ("二千元以内。","一万二千元以内。[E1]",ChatStatus.INSUFFICIENT_EVIDENCE),
    ("设备最多3件。","设备必须为3件。[E1]",ChatStatus.INSUFFICIENT_EVIDENCE),
    ("香水不超过一百毫升。","酒精饮料不超过100毫升。[E1]",ChatStatus.INSUFFICIENT_EVIDENCE),
])
async def test_single_rag_does_not_bypass_numeric_guard(source, response, status):
    result = await answer("中国入境规定？", retrieve_fn=AsyncMock(return_value=[source_hit(chunk(0, source, "第一条"))]),
        get_documents_fn=AsyncMock(return_value={"doc_1":document()}),
        generate_fn=lambda messages:json.dumps({"answer":response,"insufficient_evidence":False}))
    assert result.status == status


class ScopeAudit(MockLLM):
    def __init__(self, response, claim="征收关税、增值税、消费税。", repair=None):
        super().__init__(answer=response);self.claim=claim;self.repair=repair
    def __call__(self, messages):
        data=json.loads(messages[-1]["content"])
        result=json.loads(super().__call__(messages))
        if data["task"]=="check_evidence":
            result["core_claim"]=self.claim
            support=[{"chunk_id":e["source"]["chunk_id"]} for e in data["evidence"]]
            for field in ("applicability","complete_answer"):
                result[field].update(status="supported", affects_core=True, support=support)
        if data["task"]=="generate_answer" and data.get("validation_feedback") and self.repair:
            result["answer"]=self.repair
        return json.dumps(result,ensure_ascii=False)


SCOPE_SOURCE = TAX.replace("（一）行李物品。", "（一）行李物品；\n（二）总值九百元以内的寄递物品。")
SCOPE_QUESTION = "中国入境行李物品简易征收哪些税？该条对寄递物品的总值条件也适用于行李物品吗？"
SCOPE_GOOD = "合并征收关税、增值税、消费税。[E1]寄递物品的总值条件不适用于行李物品。[E1]"


@pytest.mark.parametrize("response,missing", [
    ("寄递物品的总值条件不适用于行李物品。[E1]",False),
    ("行李物品的总值条件不适用于寄递物品。[E1]",True),
    ("寄递物品的总值条件适用于行李物品。[E1]",True),
    ("行李物品不适用其他条件，寄递物品总值条件适用于行李物品。[E1]",True),
    ("寄递物品的总值条件不适用于行李物品。[E1]寄递物品的总值条件适用于行李物品。[E1]",True),
    ("征收关税、增值税、消费税。[E1]",True),
])
def test_scope_relation_keeps_owner_target_and_subquestion(response, missing):
    source=chunk(0,SCOPE_SOURCE,"第六条")
    audit={"core_claim":"征收三种税。", "core_support":[{"chunk_id":source.chunk_id}],
           "complete_answer":{"status":"supported","affects_core":True,"support":[{"chunk_id":source.chunk_id}]}}
    checks=rule_checks(SCOPE_QUESTION,{},[Evidence("E1",source)],audit)
    assert any(a["kind"]=="scope_relation" for c in checks for a in c["required_limits"])
    assert bool(missing_limits(response,checks,{"E1"})) is missing


@pytest.mark.asyncio
@pytest.mark.parametrize("response,repair,status", [
    ("行李物品的总值条件不适用于寄递物品。[E1]",None,ChatStatus.INSUFFICIENT_EVIDENCE),
    ("征收关税、增值税、消费税。[E1]",None,ChatStatus.INSUFFICIENT_EVIDENCE),
    ("征收关税、增值税、消费税。[E1]",SCOPE_GOOD,ChatStatus.ANSWERED),
])
async def test_agent_repairs_or_refuses_scope_error_even_when_core_claim_omits_it(response,repair,status):
    source=chunk(0,SCOPE_SOURCE,"第六条");llm=ScopeAudit(response,repair=repair)
    result=await agent_answer(SCOPE_QUESTION,"scope-review",**dependencies(llm,[[source_hit(source)]]))
    assert result.response.status==status
    assert result.state.retrieval_count==1 and result.state.clarification_count==0
    assert len([c for c in llm.calls if c["task"]=="generate_answer"])==2


@pytest.mark.parametrize("text,conditions", [
    ("第十四条本办法第十一条规定的物品：\n（一）行李物品仅限个人自用；\n（二）设备不得用于商业用途。",{"personal_use"}),
    ("第十四条本办法第十一条规定的物品：\n（一）行李物品须办理手续；\n（二）设备仅限个人自用，不得用于商业用途。",set()),
    ("第十四条本办法第十一条规定的设备仅限个人自用，不得用于商业用途。",set()),
])
def test_linked_purpose_restrictions_keep_item_scope(text,conditions):
    source,_=pair();target=chunk(2,text,"第十四条")
    audit={"core_claim":"非居民旅客行李物品免税总值。","core_support":[{"chunk_id":source.chunk_id}],
        "complete_answer":{"status":"supported","affects_core":True,"support":[{"chunk_id":target.chunk_id}]}}
    checks=rule_checks("非居民旅客行李物品免税总值？",{},[Evidence("E1",source),Evidence("E2",target)],audit)
    assert {a["name"] for c in checks for a in c["required_limits"] if a["kind"]=="condition"}==conditions


@pytest.mark.asyncio
async def test_agent_does_not_require_other_items_purpose():
    source,_=pair();target=chunk(2,"第十四条本办法第十一条规定的物品：\n（一）行李物品须办理手续；\n（二）设备仅限个人自用，不得用于商业用途。","第十四条")
    llm=ScopeAudit("非居民旅客行李物品总值两千元人民币以内免税。[E1]",claim="非居民旅客行李物品免税总值。")
    async def complete(hits):
        return find_supplemental(hits,[source,target],question="免税总值的条件？")
    result=await agent_answer("非居民旅客入境中国的行李物品免税总值？","purpose-review",complete_evidence_fn=complete,
        **dependencies(llm,[[source_hit(source)]]))
    assert result.response.status==ChatStatus.ANSWERED
    assert len([c for c in llm.calls if c["task"]=="generate_answer"])==1


@pytest.mark.parametrize("text", [RESTRICTION,RESTRICTION.replace("本办法第十一条","本办法\n第十一条"),
    RESTRICTION.replace("第十一条","第十\n一条"),RESTRICTION.replace("规定的","规\n定的")])
def test_pdf_wrapping_does_not_change_explicit_reference(text):
    source,_=pair();target=chunk(2,text,"第十四条")
    result=find_supplemental([source_hit(source)],[source,target],question="免税总值的条件？")
    assert len(result)==1 and result[0].chunk.text==text and result[0].related_chunk_id==source.chunk_id


@pytest.mark.parametrize("separation", ["\n", "。", ""])
def test_real_second_article_is_still_rejected(separation):
    source,_=pair();target=chunk(2,RESTRICTION+separation+"第十五条其他物品办理手续。","第十四条")
    assert find_supplemental([source_hit(source)],[source,target],question="免税总值的条件？")==[]


def test_scope_is_checked_even_when_audit_omits_subquestion_support():
    source=chunk(0,SCOPE_SOURCE,"第六条")
    audit={"core_claim":"征收三种税。", "core_support":[{"chunk_id":source.chunk_id}],
           "complete_answer":{"status":"not_required","affects_core":False,"support":[]}}
    checks=rule_checks(SCOPE_QUESTION,{},[Evidence("E1",source)],audit)
    assert missing_limits("征收关税、增值税、消费税。[E1]",checks,{"E1"})


@pytest.mark.parametrize("response,missing", [
    ("우편물의총액조건은휴대품에적용되지않습니다.[E1]",False),
    ("휴대품의총액조건은우편물에적용되지않습니다.[E1]",True),
    ("우편물의총액조건은휴대품에적용됩니다.[E1]",True),
])
def test_korean_scope_direction_is_preserved(response,missing):
    source=chunk(0,SCOPE_SOURCE,"第六条")
    audit={"core_claim":"세금 종류.", "core_support":[{"chunk_id":source.chunk_id}]}
    checks=rule_checks("우편물에 대한 총액 조건이 휴대품에도 적용되나요?",{},[Evidence("E1",source)],audit)
    assert bool(missing_limits(response,checks,{"E1"})) is missing


@pytest.mark.parametrize("source,response,rejected", [
    ("数值1.5。","数值1.50。[E1]",False),
    ("数值1.5。","数值1.51。[E1]",True),
    ("数值1.5。","其他值1.50。[E1]",True),
    ("示例数量1,000。","示例数量1000。[E1]",False),
])
def test_non_measure_formatting_preserves_whole_source_span(source,response,rejected):
    assert has_unsupported_numbers(response,citation(source)) is rejected
