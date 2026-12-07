import json
from unittest.mock import AsyncMock
import pytest
from app.qa.agent import agent_answer
from app.qa.citation import Evidence, has_unsupported_numbers
from app.contracts import Citation
from app.qa.agent.completeness import rule_checks, missing_limits
from app.qa.evidence_completion import complete_evidence
from tests.test_agent_graph import MockLLM, dependencies, no_network  # noqa: F401
from tests.test_evidence_completion import source_hit
from tests.test_evidence_completion_references import pair, BindingAudit, QUOTA, RESTRICTION, TAX, chunk

class AuditedLLM(BindingAudit):
    def __init__(self,first,repair=None):
        super().__init__(answer=first);self.repair=repair
    def __call__(self,messages):
        data=json.loads(messages[-1]["content"]);response=json.loads(super().__call__(messages))
        if data["task"]=="generate_answer" and data.get("validation_feedback") and self.repair:response["answer"]=self.repair
        return json.dumps(response,ensure_ascii=False)

GOOD="非居民旅客行李物品总值两千元人民币以内免税。[E1]仅限个人自用，不得用于商业用途。[E2]"
@pytest.mark.asyncio
@pytest.mark.parametrize("first,repair,status,calls",[
    ("非居民旅客总值两千元人民币以内免税。[E1]",GOOD,"ANSWERED",2),
    (GOOD,None,"ANSWERED",1),
    ("非居民旅客总值两千元人民币以内免税。[E1]",None,"INSUFFICIENT_EVIDENCE",2),
    ("仅限个人自用，不得用于商业用途。[E99]",None,"INSUFFICIENT_EVIDENCE",2),
    ("비거주여행자의휴대품면세한도는2,000위안이내입니다.[E1]개인자가사용으로제한되며상업적용도로사용할수없습니다.[E2]",None,"ANSWERED",1)])
async def test_linked_conditions_use_same_single_repair(first,repair,status,calls):
    source,target=pair();llm=AuditedLLM(first,repair);deps=dependencies(llm,[[source_hit(source)]])
    async def complete(hits):return await complete_evidence(hits,question="免税总值？",load_chunks_fn=AsyncMock(return_value=[source,target]))
    question="비거주 여행자의 중국 입국 휴대품 면세 총액은?" if first.startswith("비") else "非居民旅客入境中国的行李物品免税总值？"
    result=await agent_answer(question,"integrated",conditions={"destination_country":"CN","direction":"INBOUND"},complete_evidence_fn=complete,**deps)
    assert result.response.status==status
    generations=[c for c in llm.calls if c["task"]=="generate_answer"]
    assert len(generations)==calls and result.state.retrieval_count==1 and result.state.clarification_count==0
    assert any(a.get("kind")=="condition" for c in generations[0]["rule_checks"] for a in c["required_limits"])
    if status=="ANSWERED":assert result.response.citations[-1].quote==RESTRICTION

def audit(core,other=None):
    ids=[{"chunk_id":core}]+([{"chunk_id":other}] if other else [])
    return {"core_claim":"非居民旅客行李物品免税限额。","core_support":[{"chunk_id":core}],"complete_answer":{"status":"supported","affects_core":True,"support":ids}}

def test_unrelated_conditions_abstain_but_explicit_reference_survives_audit_omission():
    source,target=pair();tax=chunk(0,TAX,"第六条")
    for other,a,required in [(tax,audit(source.chunk_id,tax.chunk_id),False),(target,audit(source.chunk_id),True)]:
        checks=rule_checks("行李物品免税总值？",{},[Evidence("E1",source),Evidence("E2",other)],a)
        assert any(v["kind"]=="condition" for c in checks for v in c["required_limits"]) is required

def test_scope_subquestion_requires_source_bound_negative_relation():
    source=chunk(0,TAX.replace("（一）行李物品。", "（一）行李物品；\n（二）总值九百元以内的寄递物品。"),"第六条");a=audit(source.chunk_id)
    a["core_claim"]="征收三种税；对寄递物品的总值条件不适用于行李物品。"
    checks=rule_checks("该条对寄递物品的总值条件也适用于行李物品吗？",{},[Evidence("E1",source)],a)
    assert any(v["kind"]=="scope_relation" for c in checks for v in c["required_limits"])
    assert missing_limits("征收关税、增值税、消费税。[E1]",checks,{"E1"})
    assert not missing_limits("寄递物品的总值条件不适用于行李物品。[E1]",checks,{"E1"})
    for answer in ["寄递物品的总值条件适用于行李物品。[E1]","寄递物品的总值条件不适用于行李物品。[E2]"]:
        assert missing_limits(answer,checks,{"E1","E2"})

@pytest.mark.parametrize("source,answer",[
    ("非居民旅客行李物品总值两千元人民币以内。","비거주여행자의휴대품은2,000위안이내.[E1]"),
    ("不满十八周岁的未成年人。","18세미만의미성년자.[E1]"),
    ("设备不超过三件。","장비최대3개.[E1]"),
    ("设备不超过3件。","장비최대세개.[E1]")])
def test_proven_equivalence(source,answer):
    assert not has_unsupported_numbers(answer,[Citation(evidence_id="E1",filename="law.pdf",page=1,quote=source)])

@pytest.mark.parametrize("answer",[
    "비거주여행자의휴대품은2,001위안이내.[E1]","비거주여행자의휴대품은2,000달러이내.[E1]",
    "비거주여행자의휴대품은2,000위안초과.[E1]","비거주여행자의우편물은2,000위안이내.[E1]",
    "거주여행자의휴대품은2,000위안이내.[E1]","비거주여행자의휴대품은2,000위안이내.[E2]"])
def test_wrong_unit_operator_object_role_value_citation_rejected(answer):
    assert has_unsupported_numbers(answer,[Citation(evidence_id="E1",filename="law.pdf",page=1,quote=QUOTA)])


@pytest.mark.parametrize("answer",["并非仅限个人自用，不得用于商业用途。[E2]", "仅限个人自用，并非不得用于商业用途。[E2]"])
def test_negated_qualification_cannot_satisfy_ledger(answer):
    source,target=pair();checks=rule_checks("免税总值？",{},[Evidence("E1",source),Evidence("E2",target)],audit(source.chunk_id,target.chunk_id))
    assert missing_limits(answer,checks,{"E1","E2"})


def test_korean_scope_subquestion_and_wrong_polarity():
    source=chunk(0,TAX.replace("（一）行李物品。","（一）行李物品；\n（二）总值九百元以内的寄递物品。"),"第六条")
    a=audit(source.chunk_id);a["core_claim"]="우편물에 대한 총액 조건은 휴대품에 적용되지 않습니다."
    checks=rule_checks("우편물에 대한 총액 조건이 휴대품에도 적용되나요?",{},[Evidence("E1",source)],a)
    assert any(v["kind"]=="scope_relation" for c in checks for v in c["required_limits"])
    assert not missing_limits("우편물의총액조건은휴대품에적용되지않습니다.[E1]",checks,{"E1"})
    assert missing_limits("우편물의총액조건은휴대품에적용됩니다.[E1]",checks,{"E1"})


@pytest.mark.parametrize("source,answer",[
    ("设备不超过一百二件。","장비최대102개.[E1]"),
    ("设备不超过三件。","장비최대네개.[E1]"),
    ("设备不超过三件。","장비최소3개.[E1]")])
def test_ambiguous_or_incorrect_number_words_are_not_equivalent(source,answer):
    assert has_unsupported_numbers(answer,[Citation(evidence_id="E1",filename="law.pdf",page=1,quote=source)])


class ScopeLLM(MockLLM):
    def __init__(self,repair):
        super().__init__(answer="征收关税、增值税、消费税。[E1]");self.repair=repair
    def __call__(self,messages):
        data=json.loads(messages[-1]["content"]);response=json.loads(super().__call__(messages))
        if data["task"]=="check_evidence":response["core_claim"]="合并征收关税、增值税、消费税；寄递物品的总值条件不适用于行李物品。"
        if data["task"]=="generate_answer" and data.get("validation_feedback") and self.repair:
            response["answer"]="合并征收关税、增值税、消费税；寄递物品的总值条件不适用于行李物品。[E1]"
        return json.dumps(response,ensure_ascii=False)

@pytest.mark.asyncio
@pytest.mark.parametrize("repair,status",[(True,"ANSWERED"),(False,"INSUFFICIENT_EVIDENCE")])
async def test_scope_subquestion_uses_existing_repair_then_safe_refusal(repair,status):
    source=chunk(0,TAX.replace("（一）行李物品。","（一）行李物品；\n（二）总值九百元以内的寄递物品。"),"第六条")
    llm=ScopeLLM(repair);deps=dependencies(llm,[[source_hit(source)]])
    result=await agent_answer("中国入境行李物品简易征收哪些税？该条对寄递物品的总值条件也适用于行李物品吗？","scope",**deps)
    assert result.response.status==status
    assert result.state.retrieval_count==1 and result.state.clarification_count==0
    generations=[c for c in llm.calls if c["task"]=="generate_answer"]
    assert len(generations)==2 and "omitted_necessary_limit" in generations[1]["validation_feedback"]["issues"]


def test_approved_external_article_does_not_inherit_use_restriction():
    source,target=pair();target=target.model_copy(update={"document_id":"other"})
    checks=rule_checks("免税总值？",{},[Evidence("E1",source),Evidence("E2",target)],audit(source.chunk_id,target.chunk_id))
    assert not any(a["kind"]=="condition" for c in checks for a in c["required_limits"])


@pytest.mark.parametrize("alias,unsupported",[("RMB",False),("USD",True),("unknown",True)])
def test_parenthesized_currency_alias_keeps_comparison_scope(alias,unsupported):
    answer=f"비거주여행자의휴대품은2,000위안({alias})이내입니다.[E1]"
    assert has_unsupported_numbers(answer,[Citation(evidence_id="E1",filename="law.pdf",page=1,quote=QUOTA)]) is unsupported
