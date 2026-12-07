"""Issue #96 stage 2: explicit jurisdiction, ambiguity and bounded refusal."""

import pytest

from app.contracts import ChatStatus
from app.qa.agent import AgentState, agent_answer
from app.qa.agent.policy_scope import policy_scope_action, question_policy_countries
from test_agent_graph import MockLLM, dependencies, document, no_network  # noqa: F401


@pytest.mark.parametrize("question", [
    "일본으로 입국할 때 여행자의 향수 면세 한도는 몇 mL인가요?",  # P037
    "태국 입국 시 주류 면세 한도는 몇 리터인가요?",  # P038
    "越南入境的旅客可以免税携带多少升酒类？",  # P040
    "新加坡海关对香烟免税有何规定？",
    "进入新加坡，香烟免税限量是多少？",
    "英国海关免税政策是什么？", "프랑스에 입국할 때 면세 규정은?",
    "中国旅客进入日本，酒类免税额度？",
    "한국인이 베트남으로 입국할 때 세관 규정은?",
    "比较日本海关和韩国海关的免税政策。",
])
@pytest.mark.asyncio
async def test_outside_policy_never_forces_cn_kr_or_borrows_sources(question):
    deps = dependencies()
    result = await agent_answer(question, "outside", **deps)
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert result.response.answer is None and result.response.citations == []
    assert result.response.clarification is None
    assert result.state.retrieval_count == result.state.clarification_count == 0
    assert result.state.question == question and result.state.conditions == {}
    assert not deps["generate_fn"].calls
    deps["retrieve_fn"].assert_not_awaited()


@pytest.mark.parametrize("question", [
    "新加坡旅客入境时可以免税携带多少支香烟？",  # P039: nationality alone is ambiguous
    "日本人携带香水入境，免税多少？",
    "베트남 국적 여행자의 주류 면세 한도는?",
    "日本到韩国，香水有什么规定？",
    "从日本出境到韩国，有哪些免税规定？",
    "从日本入境，香烟有什么规定？",
    "可能入境日本或韩国，免税政策是什么？",
    "不入境日本，香水的免税规定是什么？",
    '文中的“日本海关政策”是什么意思？',
])
@pytest.mark.asyncio
async def test_ambiguous_third_country_reference_asks_text_country_only(question):
    deps = dependencies()
    first = await agent_answer(question, "ambiguous", question_id="ambiguous-q", **deps)
    assert first.response.status == ChatStatus.NEEDS_CLARIFICATION
    q, = first.response.clarification.questions
    assert q.field == "destination_country" and q.type == "text" and q.options == []
    assert first.state.clarification_count == 1 and first.state.retrieval_count == 0
    assert len(deps["generate_fn"].calls) == 1
    deps["retrieve_fn"].assert_not_awaited()


@pytest.mark.parametrize("question", [
    "日本人入境韩国，免税规定是什么？",
    "从日本入境中国，香烟免税多少？",
    "日本出境去韩国，咨询韩国入境政策。",
    "日本人咨询中国海关的政策。",
    "在越南购买香水，入境韩国时有什么规定？",
    "일본에서 한국에 입국할 때 면세 규정은?",
    "싱가포르 국적이지만 한국 세관 정책을 문의합니다.",
    "不是日本海关，只问韩国海关规定。",
    "日本海关政策不是我问的，韩国海关规定是什么？",
    "일본 세관이 아니라 한국 세관 규정은?",
    "日本海关工作人员进入韩国，有何规定？",
    "일본에 입국하지 않고 한국에 입국할 때 규정은?",
    "比较中国与韩国的海关政策。",
])
def test_supported_policy_not_confused_with_origin_nationality_or_negated_target(question):
    assert policy_scope_action(question, {}) == "continue"


@pytest.mark.parametrize("country,expected", [("SG", ChatStatus.INSUFFICIENT_EVIDENCE), ("KR", ChatStatus.ANSWERED)])
@pytest.mark.asyncio
async def test_p039_serialized_resume_uses_actual_country_without_guessing_nationality(country, expected):
    question = "新加坡旅客入境时可以免税携带多少支香烟？"
    first = await agent_answer(question, "P039", question_id="P039-q", **dependencies())
    saved = first.state.model_dump(mode="json")
    deps = dependencies(docs={"doc_1": document(country=country)})
    final = await agent_answer(question, "P039", question_id="P039-q", agent_state=saved,
                               conditions={"destination_country": country}, **deps)
    assert final.response.status == expected
    assert final.state.clarification_count == 1
    assert final.state.conditions == {"destination_country": country}
    assert saved["conditions"] == {}
    if country == "SG":
        assert final.state.retrieval_count == 0 and not deps["generate_fn"].calls
        deps["retrieve_fn"].assert_not_awaited()
    else:
        assert final.state.retrieval_count == 1 and final.response.citations


@pytest.mark.asyncio
async def test_ambiguous_scope_cannot_reset_used_clarification_budget():
    deps = dependencies()
    result = await agent_answer("日本旅客入境，免税规定是什么？", "budget",
                                agent_state=AgentState(clarification_count=1, retrieval_count=2), **deps)
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert result.state.clarification_count == 1 and result.state.retrieval_count == 2
    assert not deps["generate_fn"].calls
    deps["retrieve_fn"].assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_third_country_cannot_be_overridden_by_supported_supplement():
    deps = dependencies()
    result = await agent_answer("日本海关的香水免税政策是什么？", "conflict",
                                conditions={"destination_country": "KR"}, **deps)
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert result.state.conditions == {"destination_country": "KR"}
    assert not deps["generate_fn"].calls


def test_policy_target_priority_over_route_and_no_nationality_scope():
    assert question_policy_countries("日本人去韩国，咨询中国海关政策。")[0] == {"CN"}
    assert question_policy_countries("新加坡旅客入境时可以免税携带多少支香烟？")[0] == set()


@pytest.mark.parametrize("question,targets,mentioned", [
    ("북한국 세관 규정은?", set(), set()),
    ("中国香港海关规定是什么？", set(), set()),
    ("일본이 아닌 한국 세관 규정은?", {"KR"}, {"JP", "KR"}),
])
def test_country_boundaries_regions_and_negated_names_do_not_invent_scope(question, targets, mentioned):
    assert question_policy_countries(question) == (targets, mentioned)


@pytest.mark.parametrize("question,country,answer", [
    ("日本人携带物品入境韩国，有什么规定？", "KR", "物品需要申报。[E1]"),
    ("从越南携带物品入境中国，有什么规定？", "CN", "物品需要申报。[E1]"),
    ("일본에서 한국에 입국할 때 규정은?", "KR", "물품은 신고해야 합니다.[E1]"),
])
@pytest.mark.asyncio
async def test_supported_trip_still_reaches_guarded_answer(question, country, answer):
    deps = dependencies(MockLLM(answer=answer), docs={"doc_1": document(country=country)})
    result = await agent_answer(question, "supported-trip", **deps)
    assert result.response.status == ChatStatus.ANSWERED
    assert result.state.retrieval_count == 1 and result.state.clarification_count == 0
    assert result.response.citations


@pytest.mark.parametrize("negation", ["无需", "无须", "不必"])
@pytest.mark.parametrize("border", ["进入", "入境", "出境", "离境"])
def test_negated_border_does_not_select_outside_policy(negation, border):
    question = f"{negation}{border}日本，携带香水须申报吗？"
    assert question_policy_countries(question) == (set(), {"JP"})
    assert policy_scope_action(question, {}) == "clarify"


@pytest.mark.parametrize("border", ["进入", "入境", "出境", "离境"])
def test_affirmative_border_still_selects_outside_policy(border):
    assert policy_scope_action(f"{border}日本，携带香水须申报吗？", {}) == "refuse"
