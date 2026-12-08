"""Cross-PR development fixtures; injected providers only, never formal questions."""
import pytest
from app.contracts import Citation
from app.qa.citation import Evidence, has_unsupported_numbers
from app.qa.agent.completeness import missing_limits, rule_checks
from tests.test_agent_graph import hit


def citation(text):
    return [Citation(evidence_id="E1", filename="development.pdf", page=1, quote=text)]


@pytest.mark.parametrize("source,answer", [
    ("香水最多100毫升。", "향수 최대0.1L.[E1]"),
    ("茶叶重量范围2kg-3kg。", "茶叶至少2kg，茶叶最多3kg。[E1]"),
    ("茶叶重量范围2–3kg。", "茶叶至少2kg，茶叶最多3kg。[E1]"),
    ("现金最多5万元。", "现金最多50000元。[E1]"),
    ("현금 최대500만 원.", "현금 최대5000000원.[E1]"),
    ("设备最多3个且每天最多2次。", "设备最多3个且每天最多2次。[E1]"),
    ("장비는12주내2회.", "장비는12주내2회.[E1]"),
    ("향수는100mL를초과하면안됩니다.", "향수100mL이하.[E1]"),
])
def test_existing_pr104_valid_quantities_survive_per_occurrence_guard(source,answer):
    assert not has_unsupported_numbers(answer,citation(source))


@pytest.mark.parametrize("origin,qty", [("从香港入境","1"),("从澳门入境","2"),("不是从香港出发","2")])
def test_linked_purpose_and_pr104_regional_frequency_rules_are_both_required(origin,qty):
    source=hit(text="第十一条烟具2个，每周2次。其中，自香港进境烟具1个。")
    purpose=hit(2,text="第十四条本办法第十一条规定的免税数额以内的进境物品，仅限于个人自用，不得用于商业用途。")
    purpose=purpose.model_copy(update={"document_id":source.document_id})
    checks=rule_checks(origin+"，烟具免税限量？",{},[Evidence("E1",source),Evidence("E2",purpose)],
                       {"core_claim":"烟具限量。","core_support":[{"chunk_id":source.chunk_id}]})
    answer=f"烟具{qty}个，每周2次。[E1]仅限个人自用，不得用于商业用途。[E2]"
    assert not missing_limits(answer,checks,{"E1","E2"})
    assert missing_limits(answer.replace("每周2次", ""),checks,{"E1","E2"})
    assert missing_limits(answer.replace("不得用于商业用途", ""),checks,{"E1","E2"})
    assert missing_limits(answer.replace("[E2]","[E1]"),checks,{"E1","E2"})


@pytest.mark.parametrize("answer", ["烟液最多-3个。[E1]", "设备至少3个。[E1]", "烟液最多3毫升。[E1]"])
def test_new_guard_keeps_wrong_object_sign_and_boundary_rejection(answer):
    assert has_unsupported_numbers(answer,citation("设备最多3个。"))



def test_pr104_inline_reference_boundary_cannot_borrow_another_cited_bound():
    sources=[Citation(evidence_id="E1",filename="a.pdf",page=1,quote="设备至少3个。"),
             Citation(evidence_id="E2",filename="b.pdf",page=1,quote="设备最多3个。")]
    assert not has_unsupported_numbers("设备至少3个[E1]，设备最多3个[E2]。",sources)
    assert has_unsupported_numbers("设备最多3个[E1]，设备最多3个[E2]。",sources)
