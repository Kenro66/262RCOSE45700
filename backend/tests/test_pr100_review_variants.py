"""Additional PR100 reviewer variants on the integrated PR99 baseline."""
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
from tests.test_evidence_completion_references import chunk, pair
from tests.test_pr100_review_safety import citation, ScopeAudit, SCOPE_SOURCE, SCOPE_GOOD


@pytest.mark.parametrize("prefix,good,bad", [
    ("不得低于","不低于","低于"),("不得高于","不高于","高于"),
    ("不能低于","不少于","低于"),("不应高于","最多","高于"),
    ("不得少于","不少于","少于"),("不得大于","不超过","大于"),
])
def test_complete_negated_comparator_variants(prefix,good,bad):
    sources=citation(f"设备{prefix}三件。")
    assert not has_unsupported_numbers(f"设备{good}3件。[E1]",sources)
    assert has_unsupported_numbers(f"设备{bad}3件。[E1]",sources)


@pytest.mark.parametrize("item",["汽油","茶水","蜂蜜","가솔린"])
def test_unknown_postnumeric_goods_cannot_borrow_perfume(item):
    assert has_unsupported_numbers(f"最多100毫升{item}。[E1]",citation("香水不超过一百毫升。"))


@pytest.mark.asyncio
@pytest.mark.parametrize("source,response", [
    ("设备不得低于三件。","设备低于3件。[E1]"),
    ("设备不得高于三件。","设备高于3件。[E1]"),
    ("香水不超过一百毫升。","最多100毫升汽油。[E1]"),
])
async def test_single_refuses_new_unsafe_variants(source,response):
    result=await answer("中国入境规定？",retrieve_fn=AsyncMock(return_value=[source_hit(chunk(0,source,"第一条"))]),
        get_documents_fn=AsyncMock(return_value={"doc_1":document()}),generate_fn=lambda m:json.dumps({"answer":response,"insufficient_evidence":False}))
    assert result.status==ChatStatus.INSUFFICIENT_EVIDENCE


@pytest.mark.parametrize("ending", ["吗？","么？","？","?",""])
def test_whether_scope_question_without_final_particle_is_not_ignored(ending):
    source=chunk(0,SCOPE_SOURCE,"第六条")
    audit={"core_claim":"税种", "core_support":[{"chunk_id":source.chunk_id}]}
    checks=rule_checks("该条对寄递物品的总值条件是否适用于行李物品"+ending,{},[Evidence("E1",source)],audit)
    assert any(a["kind"]=="scope_relation" for c in checks for a in c["required_limits"])
    assert missing_limits("征收关税、增值税、消费税。[E1]",checks,{"E1"})
    assert not missing_limits(SCOPE_GOOD,checks,{"E1"})


@pytest.mark.parametrize("prefix", [
    "第六条下列各项进境物品总值不得超过九百元：",
    "第六条行李物品和寄递物品均受总值九百元以内限制：",
])
def test_article_wide_shared_limit_prevents_forced_nonapplicability(prefix):
    source=chunk(0,prefix+"（一）行李物品；（二）总值九百元以内的寄递物品。","第六条")
    audit={"core_claim":"税种", "core_support":[{"chunk_id":source.chunk_id}]}
    checks=rule_checks("对寄递物品的总值条件是否适用于行李物品？",{},[Evidence("E1",source)],audit)
    assert not any(a["kind"]=="scope_relation" for c in checks for a in c["required_limits"])


@pytest.mark.asyncio
async def test_agent_accepts_shared_applicability_and_does_not_force_negative():
    source=chunk(0,"第六条下列各项进境物品均受同一总值条件约束：（一）行李物品；（二）总值九百元以内的寄递物品。","第六条")
    llm=ScopeAudit("寄递物品的总值条件也适用于行李物品。[E1]",claim="适用范围。")
    result=await agent_answer("中国海关：对寄递物品的总值条件是否适用于行李物品？","shared",**dependencies(llm,[[source_hit(source)]]))
    assert result.response.status==ChatStatus.ANSWERED


@pytest.mark.parametrize("role,expected",[("非居民旅客",False),("居民旅客",True)])
def test_leading_purpose_restriction_keeps_traveler_role(role,expected):
    source,_=pair();target=chunk(2,"第十四条本办法第十一条规定的居民旅客行李物品仅限个人自用：（一）行李物品须办理手续。","第十四条")
    audit={"core_claim":"免税总值", "core_support":[{"chunk_id":source.chunk_id}],
        "complete_answer":{"status":"supported","affects_core":True,"support":[{"chunk_id":target.chunk_id}]}}
    checks=rule_checks(role+"行李物品免税总值？",{},[Evidence("E1",source),Evidence("E2",target)],audit)
    assert any(a["kind"]=="condition" for c in checks for a in c["required_limits"]) is expected


@pytest.mark.asyncio
async def test_nonresident_agent_does_not_inherit_resident_purpose():
    source,_=pair();target=chunk(2,"第十四条本办法第十一条规定的居民旅客行李物品仅限个人自用：（一）行李物品须办理手续。","第十四条")
    llm=ScopeAudit("非居民旅客行李物品总值两千元人民币以内免税。[E1]",claim="非居民旅客行李物品免税总值。")
    from app.qa.evidence_completion import find_supplemental
    async def complete(hits):return find_supplemental(hits,[source,target],question="免税总值条件？")
    result=await agent_answer("非居民旅客入境中国的行李物品免税总值？","role",complete_evidence_fn=complete,
        **dependencies(llm,[[source_hit(source)]]))
    assert result.response.status==ChatStatus.ANSWERED

@pytest.mark.parametrize("source,response,rejected", [
    ("设备不少于三件。","设备至少3件以下。[E1]",True),
    ("设备三件。","设备不允许3件。[E1]",True),
    ("设备一百零二件。","设备102件。[E1]",False),
    ("设备一二件。","设备12件。[E1]",True),
    ("设备十百件。","设备110件。[E1]",True),
    ("设备3件。","3。[E1]",True),
    ("设备3件。","장비3개한도입니다.[E1]",False),
])
def test_numeric_ambiguity_and_predicates_keep_fail_closed(source,response,rejected):
    assert has_unsupported_numbers(response,citation(source)) is rejected


def test_malformed_article_number_cannot_open_supplemental_link():
    from app.qa.evidence_completion import find_supplemental
    source,_=pair();target=chunk(2,"第0条本办法第十一条规定的物品仅限个人自用。","第0条")
    assert find_supplemental([source_hit(source)],[source,target],question="免税总值条件？")==[]


def test_legacy_string_subject_check_still_works_after_upstream_merge():
    check={"evidence_id":"E1","source_unit":"设备三件。","applicability":{},
           "required_limits":[{"kind":"measure","value":"3","unit":"count"}],"required_subjects":"device"}
    assert not missing_limits("设备3件。[E1]",[check],{"E1"})
    assert missing_limits("烟液3毫升。[E1]",[check],{"E1"})


def test_scope_question_with_numeric_subquestion_does_not_borrow_excluded_owner():
    source=chunk(0,"第六条：（1）行李物品；（2）总值九百元以内的寄递物品。","第六条")
    checks=rule_checks("对寄递物品的总值条件是否适用于行李物品？行李物品额度多少？",{},[Evidence("E1",source)],
        {"core_claim":"行李规则","core_support":[{"chunk_id":source.chunk_id}]})
    assert not any(a["kind"]=="measure" for c in checks for a in c["required_limits"])
    assert any(a["kind"]=="scope_relation" for c in checks for a in c["required_limits"])


@pytest.mark.parametrize("rows", [
    "（一）行李物品；（二）寄递物品。",
    "（一）总值九百元以内的行李物品；（二）总值九百元以内的寄递物品。",
])
def test_scope_does_not_invent_negative_relation_when_source_cannot_distinguish(rows):
    source=chunk(0,"第六条："+rows,"第六条")
    checks=rule_checks("对寄递物品的总值条件是否适用于行李物品？",{},[Evidence("E1",source)],
        {"core_claim":"范围","core_support":[{"chunk_id":source.chunk_id}]})
    assert not any(a["kind"]=="scope_relation" for c in checks for a in c["required_limits"])


def test_unknown_qualitative_obligation_is_not_declared_satisfied():
    from app.qa.agent.completeness import _qualitative_present
    assert not _qualitative_present({"kind":"unknown_obligation"},["仅限个人自用。[E1]"])

@pytest.mark.parametrize("question,known,expected,amount", [
    ("入境规则？",{"departure_region":"HK"},"HK_MO","3000"),
    ("入境规则？",{"departure_region":"non_hk_mo"},"NON_HK_MO","5000"),
    ("한국에서 중국에 입국할 때 규정은?",{},"NON_HK_MO","5000"),
])
def test_synced_origin_scope_reads_persisted_and_korean_departure(question,known,expected,amount):
    from app.qa.agent.completeness import applicable_branch
    selected,scope,unresolved=applicable_branch("普通旅客烟丝限额5000克，其中，自香港入境旅客烟丝限额3000克。",question + "烟丝限额？",known)
    assert scope==expected and not unresolved
    assert amount in selected
    # HK overrides are now projected per subject in rule_checks; this helper
    # retains the main clause so unrelated sibling limits cannot be lost.
    if expected == "NON_HK_MO":
        assert "3000" not in selected
