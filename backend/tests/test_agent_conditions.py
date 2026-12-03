"""Deterministic condition regressions; injected dependencies only, no providers."""

import json

import pytest

from app.contracts import ChatStatus
from app.qa.agent import AgentState, agent_answer
from app.qa.agent.conditions import ConditionConflict, confirmed_conditions
from test_agent_graph import MockLLM, condition_question, dependencies, document, no_network  # noqa: F401


@pytest.mark.parametrize("question,expected", [
    ("한국 여행자의 일반 휴대품 기본면세범위는 미화 얼마까지인가요?", {}),
    ("한국 세관이 유치한 여행자 휴대품의 기본 장치기간은 얼마나 되나요?", {"destination_country": "KR"}),
    ("한국 세관에 예치한 휴대품의 장치기간은 어떤 기간을 기준으로 정해지나요?", {"destination_country": "KR"}),
    ("按照入库的中国税收办法，居民旅客带入的境外购买行李物品，一般免税总值上限是多少人民币？",
     {"destination_country": "CN", "traveler_status": "居民旅客"}),
    ("成年经常出入境人员进入中国内地，电子烟烟具和烟液免税限量分别是多少？",
     {"destination_country": "CN", "direction": "INBOUND", "traveler_status": "经常出入境人员"}),
    ("成年经常出入境人员能否免税携带12度以上的酒精饮料进入中国内地？",
     {"destination_country": "CN", "direction": "INBOUND", "traveler_status": "经常出入境人员"}),
    ("请解释韩国海关的寄存期限。", {"destination_country": "KR"}),
    ("중국의 세관 정책에서 비거주자 여행자의 면세 규정은?",
     {"destination_country": "CN", "traveler_status": "非居民旅客"}),
    ("성인 중 자주 출입국하는 여행자가 한국에 입국할 때 주류 규정은?",
     {"destination_country": "KR", "direction": "INBOUND", "traveler_status": "经常出入境人员"}),
    ("中国公民从韩国出发去日本，免税额是多少？", {}),
    ("한국 국적 여행자가 중국으로 갑니다. 면세 한도는?", {}),
    ("不是经常出入境人员，可能进入中国内地，规定如何？", {}),
    ("한국 세관 정책과 중국 세관 정책을 비교해 주세요.", {}),
    ("中国出境和韩国入境，携带规定是什么？", {}),
    ("我未进入中国内地，携带规定是什么？", {}),
    ("不咨询韩国海关的规定。", {}),
    ("携带物品入境中国大陆后有什么规定？", {"destination_country": "CN", "direction": "INBOUND"}),
    ("经常出入境人员进入中国内地后有哪些申报规定？",
     {"destination_country": "CN", "direction": "INBOUND", "traveler_status": "经常出入境人员"}),
    ("我是不是经常出入境人员？", {}),
    ("我是否经常出入境人员？", {}),
    ("韩国海关的出境规定是什么？", {"destination_country": "KR", "direction": "OUTBOUND"}),
    ("중국 세관의 입국 정책은 무엇인가요?", {"destination_country": "CN", "direction": "INBOUND"}),
    ("韩国海关工作人员到中国旅游，携带物品有什么规定？", {}),
    ("한국 세관 직원이 중국으로 여행합니다. 면세 규정은?", {}),
    ("북한국 세관 규정은?", {}),
    # Multiple policy targets and a policy/entry mismatch must abstain; neither
    # may be collapsed into a single country merely to eliminate a question.
    ("中国政策和韩国政策是什么？", {}),
    ("韩国海关规定：进入中国内地时应该申报吗？", {}),
])
def test_partial_facts_and_ambiguity(question, expected):
    raw = {}
    assert confirmed_conditions(question, raw) == expected
    assert raw == {}
    assert "age" not in expected


@pytest.mark.parametrize("question,raw,field", [
    ("韩国海关规定是什么？", {"destination_country": "CN"}, "destination_country"),
    ("进入中国内地，免税规定是什么？", {"direction": "OUTBOUND"}, "direction"),
    ("经常出入境人员进入中国内地，限量多少？", {"traveler_status": "普通旅客"}, "traveler_status"),
])
def test_question_and_supplement_conflict(question, raw, field):
    original = dict(raw)
    with pytest.raises(ConditionConflict) as caught:
        confirmed_conditions(question, raw)
    assert caught.value.field == field
    assert raw == original


def test_category_alias_is_a_view_and_never_overwrites_user_text():
    raw = {"traveler_status": "普通旅客"}
    assert confirmed_conditions("一般旅客进入中国内地，规定如何？", raw) == {
        "traveler_status": "一般旅客", "destination_country": "CN", "direction": "INBOUND"}
    assert raw == {"traveler_status": "普通旅客"}


HISTORICAL = [
    ("P001", "한국 여행자의 일반 휴대품 기본면세범위는 미화 얼마까지인가요?", "KR", ["direction"], {"direction", "destination_country"}),
    ("P013", "한국 세관이 유치한 여행자 휴대품의 기본 장치기간은 얼마나 되나요?", "KR", ["direction"], {"direction"}),
    ("P014", "한국 세관에 예치한 휴대품의 장치기간은 어떤 기간을 기준으로 정해지나요?", "KR", ["direction"], {"direction"}),
    ("P019", "按照入库的中国税收办法，居民旅客带入的境外购买行李物品，一般免税总值上限是多少人民币？", "CN", ["direction"], {"direction"}),
    ("P027", "成年经常出入境人员进入中国内地，电子烟烟具和烟液免税限量分别是多少？", "CN", ["destination_country", "direction", "traveler_status"], set()),
    ("P030", "成年经常出入境人员能否免税携带12度以上的酒精饮料进入中国内地？", "CN", ["direction", "destination_country"], set()),
]


def repeated(fields):
    options = {"direction": ["INBOUND", "OUTBOUND"], "destination_country": ["CN", "KR"]}
    return json.dumps({"missing_conditions": [condition_question(f, options=options.get(f)) for f in fields]})


@pytest.mark.parametrize("qid,question,country,fields,missing", HISTORICAL)
@pytest.mark.asyncio
async def test_historical_gate_paths(qid, question, country, fields, missing):
    answer = "물품은 신고해야 합니다.[E1]" if country == "KR" else None
    llm = MockLLM(answer=answer, overrides={"check_conditions": repeated(fields)})
    deps = dependencies(llm, docs={"doc_1": document(country=country)})
    first = await agent_answer(question, qid, question_id=qid, **deps)
    if missing:
        assert first.response.status == ChatStatus.NEEDS_CLARIFICATION
        assert {q.field for q in first.response.clarification.questions} == missing
        assert first.state.retrieval_count == 0
        # Simulate process restart: only the serialized service snapshot survives.
        saved = json.loads(first.state.model_dump_json())
        supplements = {f: "INBOUND" if f == "direction" else country for f in missing}
        # Reproduce the second-round hallucinated country/category requests.
        llm = MockLLM(answer=answer, overrides={"check_conditions": repeated(["destination_country", "direction", "traveler_status"])
                               if qid == "P019" else repeated(["destination_country", "direction"])})
        deps = dependencies(llm, docs={"doc_1": document(country=country)})
        final = await agent_answer(question, qid, question_id=qid, agent_state=saved, conditions=supplements, **deps)
        assert saved["conditions"] == {}
        assert final.state.clarification_count == 1
    else:
        final = first
        assert final.state.clarification_count == 0
    assert final.response.status == ChatStatus.ANSWERED
    assert final.state.retrieval_count == 1
    assert final.state.question == question
    assert final.response.citations


@pytest.mark.asyncio
async def test_real_missing_individual_condition_survives_exhausted_budget():
    question = "我进入中国内地，这个年龄是否能免税携带烟草？"
    llm = MockLLM(overrides={"check_conditions": repeated(["age"])})
    deps = dependencies(llm)
    result = await agent_answer(question, "individual", agent_state=AgentState(clarification_count=1), **deps)
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert result.state.retrieval_count == 0
    deps["retrieve_fn"].assert_not_awaited()


@pytest.mark.parametrize("question,category", [
    ("一般旅客进入中国大陆后，通关政策如何？", "一般旅客"),
    ("非居民旅客进入中国内地，免税规则是什么？", "非居民旅客"),
    ("거주자 여행자가 중국에 입국할 때 세관 규정은?", "居民旅客"),
])
@pytest.mark.asyncio
async def test_general_category_needs_no_personal_proof_before_or_after_retrieval(question, category):
    llm = MockLLM(answer="물품은 신고해야 합니다.[E1]" if "세관" in question else None,
                  overrides={task: repeated(["traveler_status"]) for task in ("check_conditions", "check_applicability")})
    result = await agent_answer(question, "general-rule", **dependencies(llm))
    assert result.response.status == ChatStatus.ANSWERED
    assert result.state.clarification_count == 0
    checks = [c for c in llm.calls if c["task"] in ("check_conditions", "check_applicability")]
    assert len(checks) == 2
    assert all(c["confirmed_conditions"]["traveler_status"] == category for c in checks)


@pytest.mark.asyncio
async def test_known_filter_precedes_budget_and_fourth_retrieval_is_blocked():
    question = "成年经常出入境人员进入中国内地，规定是什么？"
    llm = MockLLM(overrides={"check_conditions": repeated(["direction", "destination_country", "traveler_status"])})
    deps = dependencies(llm)
    result = await agent_answer(question, "budget", agent_state=AgentState(clarification_count=1, retrieval_count=3), **deps)
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert result.state.retrieval_count == 3 and result.state.clarification_count == 1
    deps["retrieve_fn"].assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_citation_is_still_rejected_after_condition_fix():
    llm = MockLLM(answer="测试规定。[E99]")
    result = await agent_answer("中国海关规定是什么？", "bad-citation", **dependencies(llm))
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert result.response.answer is None and result.response.citations == []
    assert sum(c["task"] == "generate_answer" for c in llm.calls) == 2
