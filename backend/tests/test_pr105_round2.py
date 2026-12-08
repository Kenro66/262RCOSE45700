"""Frozen developer regressions for the three PR105 second-review root causes."""
import pytest
from app.contracts import Citation
from app.qa.citation import Evidence,has_unsupported_numbers
from app.qa.agent.completeness import rule_checks,missing_limits
from tests.test_agent_graph import hit


def cites(source):
    return [Citation(evidence_id="E1",filename="development.pdf",page=1,quote=source)]


@pytest.mark.parametrize("total",["总计","合计","总共","一共"])
@pytest.mark.parametrize("each",["分别","各自"])
def test_total_cannot_be_distributed_with_common_synonyms(total,each):
    source=f"香烟和雪茄{total}不超过400支。";bad=f"香烟和雪茄{each}不超过400支。[E1]"
    assert has_unsupported_numbers(bad,cites(source))
    checks=rule_checks("香烟和雪茄限量？",{},[Evidence("E1",hit(text=source))],{})
    assert missing_limits(bad,checks,{"E1"})
    good="香烟和雪茄合计不超过400支。[E1]"
    assert not has_unsupported_numbers(good,cites(source))
    assert not missing_limits(good,checks,{"E1"})


@pytest.mark.parametrize("answer",["现金不超过5000元港币。[E1]","现金不超过5000港元。[E1]",
                                  "现金不超过港币5000元。[E1]","现金不超过5000元欧币。[E1]"])
def test_explicit_foreign_currency_cannot_borrow_yuan_limit(answer):
    source="现金不超过0.5万元。"
    assert has_unsupported_numbers(answer,cites(source))
    checks=rule_checks("现金限额？",{},[Evidence("E1",hit(text=source))],{})
    assert missing_limits(answer,checks,{"E1"})


@pytest.mark.parametrize("source,answer",[
    ("现金不超过5000元港币。","现金不超过5000港元。[E1]"),
    ("现金不超过港币5000元。","现金不超过5000元港币。[E1]"),
    ("现金不超过0.5万元。","现金不超过5000元人民币。[E1]"),
])
def test_same_currency_aliases_keep_amount_and_guard(source,answer):
    assert not has_unsupported_numbers(answer,cites(source))
    checks=rule_checks("现金限额？",{},[Evidence("E1",hit(text=source))],{})
    assert not missing_limits(answer,checks,{"E1"})


@pytest.mark.parametrize("source,answer,invalid",[
    ("截至2024年7月1日尚未生效。","生效日期是2024年7月1日。[E1]",True),
    ("截至2024年7月1日尚未生效。","截至2024年7月1日未生效。[E1]",False),
    ("本规定自2024年7月1日起施行。","废止日期是2024年7月1日。[E1]",True),
    ("本规定自2024年7月1日起废止。","生效日期是2024年7月1日。[E1]",True),
    ("本规定自2024年7月1日起废止。","废止日期是2024年7月1日。[E1]",False),
    ("本规定于2024年6月1日公布并于2024年7月1日起施行。","施行日期是2024年7月1日。[E1]",False),
    ("本规定于2024年6月1日公布并于2024年7月1日起施行。","公布日期是2024年6月1日。[E1]",False),
    ("本规定于2024年6月1日公布并于2024年7月1日起施行。","生效日期是2024年6月1日。[E1]",True),
])
def test_date_is_bound_to_local_event_relation_and_polarity(source,answer,invalid):
    assert has_unsupported_numbers(answer,cites(source)) is invalid



@pytest.mark.parametrize("answer",["港币5000元人民币。[E1]","港币5000元美元。[E1]",
                                  "现金5000元HKDfoo。[E1]"])
def test_conflicting_or_partial_currency_labels_are_not_proven_equivalents(answer):
    assert has_unsupported_numbers(answer,cites("现金5000元人民币。"))


def test_each_date_keeps_its_own_label_without_a_comma():
    source="公布日为2024年6月1日施行日为2024年7月1日。"
    assert not has_unsupported_numbers("生效日期是2024年7月1日。[E1]",cites(source))
    assert has_unsupported_numbers("生效日期是2024年6月1日。[E1]",cites(source))


@pytest.mark.asyncio
@pytest.mark.parametrize("question,source,first,good,calls",[
    ("现金限额？","现金不超过0.5万元。","现金不超过5000元港币。[E1]","现金不超过5000元人民币。[E1]",2),
    ("香烟和雪茄限量？","香烟和雪茄总计不超过400支。","香烟和雪茄分别不超过400支。[E1]",
     "香烟和雪茄合计不超过400支。[E1]",2),
    ("本规定何时施行？","本规定于2024年6月1日公布并于2024年7月1日起施行。",
     "施行日期是2024年7月1日。[E1]","施行日期是2024年7月1日。[E1]",1),
    ("本规定是否已经生效？","截至2024年7月1日尚未生效。","生效日期是2024年7月1日。[E1]",
     "截至2024年7月1日尚未生效。[E1]",2),
])
async def test_agent_reuses_existing_guard_and_one_repair(question,source,first,good,calls):
    from tests.test_agent_completeness import LimitLLM,run_rule,generated
    llm=LimitLLM(good,first,good)
    result,_=await run_rule(question,source,llm)
    assert result.response.status=="ANSWERED" and result.response.answer==good
    assert len(generated(llm))==calls
    assert result.state.retrieval_count==1 and result.state.clarification_count==0



@pytest.mark.parametrize("source",["登记日期为2024年7月1日。","施行日期是2024年7月1日废止。"])
def test_unknown_or_contradictory_event_is_not_an_effective_date(source):
    assert has_unsupported_numbers("生效日期是2024年7月1日。[E1]",cites(source))



def test_unrecognized_distribution_phrases_do_not_default_to_equivalent():
    source="香烟和雪茄共同不超过400支。";bad="香烟和雪茄独立不超过400支。[E1]"
    assert has_unsupported_numbers(bad,cites(source))
    checks=rule_checks("香烟和雪茄限量？",{},[Evidence("E1",hit(text=source))],{})
    assert missing_limits(bad,checks,{"E1"})
    assert not has_unsupported_numbers(source+"[E1]",cites(source))
    assert not missing_limits(source+"[E1]",checks,{"E1"})
