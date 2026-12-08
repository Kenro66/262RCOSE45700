"""PR105 review regressions; synthetic policy evidence and no provider calls."""
import pytest
from app.contracts import Citation
from app.qa.citation import Evidence,has_unsupported_numbers
from app.qa.numeric_equivalence import literals
from app.qa.agent.completeness import missing_limits,rule_checks
from app.qa.evidence_completion import find_supplemental
from tests.test_evidence_completion_references import chunk,pair
from tests.test_evidence_completion import source_hit
from tests.test_agent_graph import hit


def cites(text):
    return [Citation(evidence_id="E1",filename="development.pdf",page=1,quote=text)]


@pytest.mark.parametrize("unit",["lbs","kgf","mls"])
def test_ascii_unit_prefix_is_not_a_complete_unit(unit):
    source="酒类不超过5000毫升。";answer=f"酒类不超过5{unit}。[E1]"
    assert not literals(f"酒类5{unit}")
    assert has_unsupported_numbers(answer,cites(source))
    checks=rule_checks("酒类限量？",{},[Evidence("E1",hit(text=source))],{})
    assert missing_limits(answer,checks,{"E1"})


@pytest.mark.parametrize("source_word,answer_word",[("合计","各"),("各","合计")])
def test_joint_and_distributed_allowances_cannot_be_exchanged(source_word,answer_word):
    source=f"香烟和雪茄{source_word}不超过400支。"
    answer=f"香烟和雪茄{answer_word}不超过400支。[E1]"
    assert has_unsupported_numbers(answer,cites(source))
    checks=rule_checks("香烟和雪茄限量？",{},[Evidence("E1",hit(text=source))],{})
    assert missing_limits(answer,checks,{"E1"})
    correct=f"香烟和雪茄{source_word}不超过400支。[E1]"
    assert not has_unsupported_numbers(correct,cites(source))
    assert not missing_limits(correct,checks,{"E1"})


@pytest.mark.parametrize("second",["第十五条","第一百条"])
def test_ambiguous_article_cannot_supply_linked_purpose_or_supplement(second):
    source,_=pair()
    ambiguous=chunk(2,"第十四条本办法第十一条规定的物品仅限个人自用。"+second+"设备另行办理。","第十四条")
    assert not find_supplemental([source_hit(source)],[source,ambiguous],question="行李物品免税额度？")
    checks=rule_checks("非居民旅客行李物品免税额度？",{},
                       [Evidence("E1",source_hit(source)),Evidence("E2",source_hit(ambiguous))],
                       {"core_claim":"行李物品免税额度。","core_support":[{"chunk_id":source.chunk_id}]})
    assert not any(a["kind"]=="condition" for c in checks for a in c["required_limits"])


@pytest.mark.parametrize("answer,invalid",[
    ("生效日期是2024年7月1日。[E1]",False),
    ("生效日期不是2024年7月1日。[E1]",True),
    ("生效日期是-2024年7月1日。[E1]",True),
    ("生效日期是2024年7月2日。[E1]",True),
    ("生效日期是2024年1月7日。[E1]",True),
    ("发布日期是2024年7月1日。[E1]",True),
])
def test_effective_date_paraphrase_keeps_date_and_event(answer,invalid):
    assert has_unsupported_numbers(answer,cites("本规定自2024年7月1日起施行。")) is invalid



def test_each_named_item_can_be_answered_separately_without_becoming_a_joint_cap():
    source="烟具和烟弹各不超过1个。"
    assert not has_unsupported_numbers("烟具不超过1个。[E1]",cites(source))
    for question,answer in [("烟具限量？","烟具1个。[E1]"),
                            ("烟具和烟弹限量？","烟具1个，烟弹1个。[E1]")]:
        checks=rule_checks(question,{},[Evidence("E1",hit(text=source))],{})
        assert not missing_limits(answer,checks,{"E1"})


@pytest.mark.parametrize("source,answer",[
    ("本规定自2024年7月1日起施行。","2024年7月1日。[E1]"),
    ("本规定于2024年7月1日公布。","发布日期为2024年7月1日。[E1]"),
    ("이규정은2024년7월1일부터시행한다.","시행일은2024년7월1일입니다.[E1]"),
])
def test_date_paraphrase_keeps_explicit_event_or_bare_date(source,answer):
    assert not has_unsupported_numbers(answer,cites(source))


@pytest.mark.parametrize("answer",["生效日期是2024年2月30日。[E1]","生效日期是2025年7月1日。[E1]",
                                  "生效日期是2024年7月1日。[E2]"])
def test_date_must_be_valid_complete_and_cited(answer):
    assert has_unsupported_numbers(answer,cites("本规定自2024年7月1日起施行。"))



def test_unknown_range_unit_is_not_normalized_into_litres():
    answer="酒类2-5lbs。[E1]"
    assert has_unsupported_numbers(answer,cites("酒类2L以上5L以下。"))
    checks=rule_checks("酒类重量范围？",{},[Evidence("E1",hit(text="酒类2L以上5L以下。"))],{})
    assert missing_limits(answer,checks,{"E1"})



@pytest.mark.asyncio
@pytest.mark.parametrize("question,source,first,good,calls",[
    ("酒类限量？","酒类不超过5000毫升。","酒类不超过5lbs。[E1]","酒类不超过5L。[E1]",2),
    ("香烟和雪茄限量？","香烟和雪茄合计不超过400支。","香烟和雪茄各不超过400支。[E1]",
     "香烟和雪茄合计不超过400支。[E1]",2),
    ("中国入境规定何时生效？","本规定自2024年7月1日起施行。","生效日期是2024年7月1日。[E1]",
     "生效日期是2024年7月1日。[E1]",1),
])
async def test_real_agent_guard_path_with_injected_llm_repairs_only_when_needed(question,source,first,good,calls):
    from tests.test_agent_completeness import LimitLLM,run_rule,generated
    llm=LimitLLM(good,first,good)
    result,_=await run_rule(question,source,llm)
    assert result.response.status=="ANSWERED" and result.response.answer==good
    assert len(generated(llm))==calls
    assert result.state.retrieval_count==1 and result.state.clarification_count==0



def test_a_later_items_each_marker_cannot_change_an_earlier_joint_cap():
    source="香烟和雪茄合计不超过400支且烟具各不超过1个。"
    assert not has_unsupported_numbers(source+"[E1]",cites(source))
    assert has_unsupported_numbers(source.replace("合计","各")+"[E1]",cites(source))
