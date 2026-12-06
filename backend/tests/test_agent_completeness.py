"""Source-bound completeness regressions, injected services and no network."""
import json
from pathlib import Path

import pytest

from app.contracts import ChatStatus, Chunk
from app.qa.agent import agent_answer
from app.qa.agent.completeness import limits, missing_limits, rule_checks
from app.qa.citation import Evidence
from app.contracts import SearchHit
from test_agent_graph import MockLLM, dependencies, document, hit, no_network  # noqa: F401


QUESTION = "成年经常出入境人员进入中国内地，电子烟烟具和烟液免税限量分别是多少？"
ALL_ITEMS_QUESTION = "成年经常出入境人员进入中国内地，电子烟烟具、烟弹和烟液免税限量分别是多少？"
CLAIM = "经常出入境人员电子烟烟具1个，烟液容量不超过2毫升。"
SOURCE = """附表：免税限量
（1）普通旅客，电子烟烟具2个，烟液12毫升；每月三次。
（2）经常出入境人员，香烟40支，或者雪茄2支；电子烟烟具1个，合计烟液容量不超过2毫升；限一天一次。
（3）其他人员，电子烟烟具3个；每周四次。
"""


class LimitLLM(MockLLM):
    def __init__(self, claim, first, repaired=None, *, sufficient=True):
        super().__init__()
        self.claim, self.first, self.repaired = claim, first, repaired
        self.sufficient = sufficient

    def __call__(self, messages):
        data = json.loads(messages[-1]["content"])
        response = json.loads(super().__call__(messages))
        if data["task"] == "check_evidence":
            response["core_claim"] = self.claim
            if not self.sufficient:
                response["verdict"] = "UNSUPPORTED"
        if data["task"] == "generate_answer":
            response["answer"] = self.repaired if data.get("validation_feedback") and self.repaired else self.first
        return json.dumps(response, ensure_ascii=False)


def generated(llm):
    return [c for c in llm.calls if c["task"] == "generate_answer"]


async def run_rule(question, source, llm, *, country="CN", conditions=None):
    deps = dependencies(llm, [[hit(text=source)]], {"doc_1": document(country=country)})
    result = await agent_answer(question, "completeness", conditions=conditions, **deps)
    return result, deps


@pytest.mark.asyncio
async def test_p027_class_omitted_frequency_uses_existing_one_repair():
    bad = "经常出入境人员电子烟烟具1个，烟液不超过2毫升。[E1]"
    good = "经常出入境人员电子烟烟具1个，烟液不超过2毫升，每天限一次。[E1]"
    llm = LimitLLM(CLAIM, bad, good)
    result, deps = await run_rule(QUESTION, SOURCE, llm)
    assert result.response.status == ChatStatus.ANSWERED and result.response.answer == good
    assert result.state.retrieval_count == 1 and result.state.clarification_count == 0
    assert len(generated(llm)) == 2 and len(llm.calls) == 6
    feedback = generated(llm)[1]["validation_feedback"]
    assert "omitted_necessary_limit" in feedback["issues"]
    assert all(c["chunk_id"] == "chunk_1" for c in feedback["completeness_feedback"])
    assert any(a["kind"] == "frequency" for c in feedback["completeness_feedback"] for a in c["missing_limits"])
    assert generated(llm)[0]["previous_evidence_check"]["core_claim_missing_limits"]
    assert generated(llm)[0]["confirmed_conditions"]["traveler_status"] == "经常出入境人员"
    assert result.response.citations[0].quote == SOURCE
    deps["retrieve_fn"].assert_awaited_once()


@pytest.mark.asyncio
async def test_complete_answer_does_not_add_any_model_call():
    answer = "烟具1个，烟液不超过2毫升，一天一次。[E1]"
    llm = LimitLLM(CLAIM, answer)
    result, _ = await run_rule(QUESTION, SOURCE, llm)
    assert result.response.status == ChatStatus.ANSWERED
    assert len(generated(llm)) == 1 and len(llm.calls) == 5


@pytest.mark.asyncio
async def test_still_missing_after_repair_is_business_refusal_not_workflow_error():
    llm = LimitLLM(CLAIM, "烟具1个，烟液2毫升。[E1]")
    result, _ = await run_rule(QUESTION, SOURCE, llm)
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert result.response.answer is None and result.response.citations == []
    assert len(generated(llm)) == 2 and result.state.retrieval_count == 1


@pytest.mark.parametrize("question,source,claim,bad,good,country", [
    ("中国入境设备限量是多少？", "设备限量为3个；每两周不超过五次。", "设备限量3个。",
     "设备限量3个。[E1]", "设备限量3个，每两周最多五次。[E1]", "CN"),
    ("韩国入境现金限额是什么？", "现金限额为1000美元；每月限二次。", "现金限额1000美元。",
     "现金限额1000美元。[E1]", "现金限额1000美元，每月二次。[E1]", "KR"),
    ("한국 입국 장비 한도는?", "장비 한도는 3개; 매주 최대 두 번만 허용한다.", "장비 한도는 3개.",
     "장비 한도는 3개입니다.[E1]", "장비 한도는 3개이며 매주 두 회입니다.[E1]", "KR"),
    ("한국 입국 현금 한도는?", "현금 한도는 500달러; 한달에 세 번만 가능하다.", "현금 한도는 500달러.",
     "현금 한도는 500달러입니다.[E1]", "현금 한도는 500달러이며 매월 세 회입니다.[E1]", "KR"),
])
@pytest.mark.asyncio
async def test_other_limits_and_bilingual_paraphrases(question, source, claim, bad, good, country):
    llm = LimitLLM(claim, bad, good)
    result, _ = await run_rule(question, source, llm, country=country)
    assert result.response.status == ChatStatus.ANSWERED and result.response.answer == good
    assert len(generated(llm)) == 2


@pytest.mark.asyncio
async def test_omitted_amount_from_grounded_core_claim_is_repaired():
    source = "设备限量2个，现金限额500美元。"
    llm = LimitLLM("设备限量2个，现金限额500美元。", "设备限量2个。[E1]",
                   "设备限量2个，现金限额500美元。[E1]")
    result, _ = await run_rule("中国入境设备和现金限额是什么？", source, llm)
    assert result.response.status == ChatStatus.ANSWERED and len(generated(llm)) == 2


@pytest.mark.asyncio
async def test_unrelated_subject_frequency_does_not_become_required():
    source = "设备限量3个；货运人员每月五次。"
    llm = LimitLLM("设备限量3个。", "设备限量3个。[E1]")
    result, _ = await run_rule("中国入境设备限量是什么？", source, llm)
    assert result.response.status == ChatStatus.ANSWERED and len(generated(llm)) == 1
    assert not any(a["kind"] == "frequency" for c in generated(llm)[0]["rule_checks"] for a in c["required_limits"])


@pytest.mark.asyncio
async def test_absent_restriction_is_never_invented():
    llm = LimitLLM("设备限量3个。", "设备限量3个。[E1]")
    result, _ = await run_rule("中国入境设备限量是什么？", "设备限量3个。", llm)
    assert result.response.status == ChatStatus.ANSWERED and len(generated(llm)) == 1
    assert all(a["kind"] != "frequency" for c in generated(llm)[0]["rule_checks"] for a in c["required_limits"])


@pytest.mark.asyncio
async def test_insufficient_evidence_is_not_overridden_by_recognized_limits():
    llm = LimitLLM(CLAIM, "烟具1个。[E1]", sufficient=False)
    result, _ = await run_rule(QUESTION, SOURCE, llm)
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert generated(llm) == []


@pytest.mark.asyncio
async def test_invalid_citation_cannot_satisfy_completeness():
    llm = LimitLLM(CLAIM, "烟具1个，烟液2毫升，每天一次。[E99]")
    result, _ = await run_rule(QUESTION, SOURCE, llm)
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert not result.response.citations and len(generated(llm)) == 2


def test_ambiguous_rows_do_not_force_a_category_or_unrelated_exception():
    e = [Evidence("E1", hit(text=SOURCE))]
    unresolved = rule_checks("电子烟限量？", {}, e, {"core_claim": CLAIM, "core_support": [{"chunk_id": "chunk_1"}]})
    assert unresolved and all(c.get("binding_error") for c in unresolved)
    assert all(not c["required_limits"] for c in unresolved)
    assert missing_limits("电子烟限量1个。[E1]", unresolved, {"E1"})
    checks = rule_checks(QUESTION, {"traveler_status": "经常出入境人员"}, e,
                         {"core_claim": CLAIM, "core_support": [{"chunk_id": "chunk_1"}]})
    assert not missing_limits("烟具1个，烟液2毫升，每天一次。[E1]", checks, {"E1"})
    assert missing_limits("烟具1个，烟液2毫升，每月3次。[E1]", checks, {"E1"})


@pytest.mark.parametrize("source,answer", [
    ("每两周限五次", "每2星期5次"), ("限一天一次", "每天1次"),
    ("매주 두 번", "1주에2회"), ("하루 한 번", "매일1회"),
    ("一千美元", "1000USD"), ("3毫升", "3밀리리터"),
])
def test_literal_limit_normalization_is_not_tied_to_a_case(source, answer):
    assert limits(source) == limits(answer)


@pytest.mark.parametrize("source,claim", [
    ("设备限量3个；但货运人员设备每月五次；每周二次。", "设备限量3个。"),
    ("장비 한도는 3개; 다만 운송인 장비는 매월 두 번; 매주 세 번.", "장비 한도는 3개."),
])
def test_exception_branch_is_reviewed_without_inheriting_its_limits(source, claim):
    checks = rule_checks(claim, {}, [Evidence("E1", hit(text=source))],
                         {"core_claim": claim, "core_support": [{"chunk_id": "chunk_1"}]})
    assert checks and checks[0]["exceptions_for_scope_review"]
    assert checks[0]["source_unit"] == source
    assert all(a["kind"] != "frequency" for c in checks for a in c["required_limits"])


def test_other_evidence_citation_cannot_cover_the_selected_source_limit():
    checks = rule_checks("设备限量3个？", {}, [Evidence("E1", hit(text="设备限量3个；每周二次。"))],
                         {"core_claim": "设备限量3个。", "core_support": [{"chunk_id": "chunk_1"}]})
    assert missing_limits("设备限量3个。[E1] 每周二次。[E2]", checks, {"E1", "E2"})


REAL_TABLE = json.loads((Path(__file__).parent / "fixtures/agent_limit_table.json").read_text(encoding="utf-8"))
KO_QUESTION = "성인인 빈번한 출입국자가 중국 본토에 입국할 때 전자담배 기기와 액상의 면세 한도는 각각 얼마인가요?"
KO_CLAIM = "빈번한 출입국자의 전자담배 기기 1개, 팟 1개, 총 액상 2ml 이하입니다."


@pytest.mark.parametrize('question,known,claim', [
    (QUESTION, {"traveler_status": "经常出入境人员"}, CLAIM),
    (QUESTION, {"traveler_status": "FREQUENT_TRAVELER"}, CLAIM),
    (KO_QUESTION, {}, KO_CLAIM),
    (KO_QUESTION.replace("빈번한 출입국자", "자주 출입국하는 여행자"), {}, KO_CLAIM),
])
def test_real_multi_topic_table_binds_item_role_and_original_source(question, known, claim):
    source = SearchHit.model_validate(REAL_TABLE['hit'])
    original = source.model_dump()
    before = dict(known)
    checks = rule_checks(question, known, [Evidence('E7', source)],
                         {'core_claim': claim, 'core_support': [{'chunk_id': source.chunk_id}]})
    assert checks and not any(c.get('binding_error') for c in checks)
    assert any(a['kind'] == 'frequency' for c in checks for a in c['required_limits'])
    assert all(c['evidence_id'] == 'E7' and c['chunk_id'] == source.chunk_id for c in checks)
    assert all(c['source_unit'] in source.text and '不准免税带进' not in c['source_unit'] for c in checks)
    assert source.model_dump() == original and known == before
    assert missing_limits('烟具1个，烟弹1个，烟液2毫升。[E7]', checks, {'E7'})
    assert not missing_limits('烟具1个，烟弹1个，烟液2毫升，限一天一次。[E7]', checks, {'E7'})


def test_real_ordinary_traveler_does_not_inherit_other_role_frequency():
    source = SearchHit.model_validate(REAL_TABLE['hit'])
    checks = rule_checks('一般成年旅客从韩国入境中国，烟丝免税限量是多少？', {}, [Evidence('E1', source)],
                         {'core_claim': '一般旅客烟丝500克。', 'core_support': [{'chunk_id': source.chunk_id}]})
    assert checks and not any(c.get('binding_error') for c in checks)
    assert all(a['kind'] != 'frequency' for c in checks for a in c['required_limits'])
    assert not missing_limits('一般旅客烟丝500克。[E1]', checks, {'E1'})


@pytest.mark.parametrize('question,claim,bad,good', [
    (QUESTION, CLAIM, '烟具1个，烟弹1个，烟液2毫升。[E1]', '烟具1个，烟弹1个，烟液2毫升，一天一次。[E1]'),
    (KO_QUESTION, KO_CLAIM, '기기 1개, 팟 1개, 액상 2ml 이하입니다.[E1]',
     '기기 1개, 팟 1개, 액상 2ml 이하이며 하루 한 번입니다.[E1]'),
])
@pytest.mark.asyncio
async def test_real_table_omission_repairs_once_and_preserves_evidence(question, claim, bad, good):
    llm = LimitLLM(claim, bad, good)
    result, deps = await run_rule(question, REAL_TABLE['hit']['text'], llm)
    assert result.response.status == ChatStatus.ANSWERED and result.response.answer == good
    assert len(llm.calls) == 6 and len(generated(llm)) == 2
    assert generated(llm)[0]['rule_checks']
    feedback = generated(llm)[1]['validation_feedback']
    assert 'omitted_necessary_limit' in feedback['issues']
    assert any(a['kind'] == 'frequency' for c in feedback['completeness_feedback'] for a in c['missing_limits'])
    assert result.response.citations[0].quote == REAL_TABLE['hit']['text']
    assert result.state.retrieval_count == 1 and result.state.clarification_count == 0
    deps['retrieve_fn'].assert_awaited_once()


@pytest.mark.parametrize('answer', ['烟具1个，烟弹1个，烟液2毫升。[E1]',
                                  '烟具1个，烟弹1个，烟液2毫升，一天一次。[E1]'])
@pytest.mark.asyncio
async def test_real_table_complete_answer_cost_and_failed_repair_refusal(answer):
    llm = LimitLLM(CLAIM, answer)
    result, _ = await run_rule(QUESTION, REAL_TABLE['hit']['text'], llm)
    complete = '一天一次' in answer
    assert result.response.status == (ChatStatus.ANSWERED if complete else ChatStatus.INSUFFICIENT_EVIDENCE)
    assert len(generated(llm)) == (1 if complete else 2)
    assert len(llm.calls) == (5 if complete else 6)
    if not complete:
        assert result.response.answer is None and result.response.citations == []


def test_multiple_different_items_keep_their_own_source_bound_limits():
    text = '（1）经常出入境人员，设备3个；每周二次。\n（2）经常出入境人员，现金500美元；每月三次。'
    claim = '设备3个，现金500美元。'
    checks = rule_checks('经常出入境人员的设备与现金限额？', {}, [Evidence('E1', hit(text=text))],
                         {'core_claim': claim, 'core_support': [{'chunk_id': 'chunk_1'}]})
    assert checks and not any(c.get('binding_error') for c in checks)
    assert {a['unit'] for c in checks for a in c['required_limits'] if a['kind'] == 'frequency'} == {'week', 'month'}
    assert not missing_limits('设备3个，每周二次，现金500美元，每月三次。[E1]', checks, {'E1'})


@pytest.mark.parametrize('question,known', [
    ('不是经常出入境人员，设备限量？', {}),
    ('普通旅客还是经常出入境人员的设备限量？', {}),
    ('经常出入境人员的设备限量？', {'traveler_status': 'GENERAL_TRAVELER'}),
])
def test_uncertain_or_conflicting_roles_produce_scope_feedback_not_invented_limits(question, known):
    text = '（1）一般旅客，设备3个。\n（2）经常出入境人员，设备2个；每周二次。'
    checks = rule_checks(question, known, [Evidence('E1', hit(text=text))], {})
    assert any(c.get('binding_error') for c in checks)
    assert all(not c['required_limits'] for c in checks)


def test_overlapping_item_rows_need_a_disambiguating_premise():
    text = '（1）经常出入境人员，设备3个；每周二次。\n（2）经常出入境人员，设备5个；每月三次。'
    checks = rule_checks('经常出入境人员设备限量？', {}, [Evidence('E1', hit(text=text))], {})
    assert checks and all(c.get('binding_error') for c in checks)
    assert all(not c['required_limits'] for c in checks)
    assert missing_limits('设备3个，每周二次。[E1]', checks, {'E1'})


def test_unselected_chunk_cannot_supply_a_limit_or_resolve_another_source():
    checks = rule_checks(QUESTION, {}, [Evidence('E1', hit(text=REAL_TABLE['hit']['text']))],
                         {'core_claim': CLAIM, 'core_support': [{'chunk_id': 'other'}]})
    assert checks == []


@pytest.mark.asyncio
async def test_unresolved_role_scope_refuses_after_one_repair_without_selecting_a_row():
    source = '（1）一般旅客，设备3个。\n（2）经常出入境人员，设备2个；每周二次。'
    llm = LimitLLM('设备3个。', '设备3个。[E1]')
    result, deps = await run_rule('中国入境设备的限量是什么？', source, llm)
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert result.response.answer is None and result.response.citations == []
    assert len(generated(llm)) == 2 and len(llm.calls) == 6
    feedback = generated(llm)[1]['validation_feedback']['completeness_feedback']
    assert feedback and all(c.get('binding_error') and not c['missing_limits'] for c in feedback)
    assert result.state.retrieval_count == 1 and result.state.clarification_count == 0
    deps['retrieve_fn'].assert_awaited_once()


def test_role_description_without_a_measure_is_not_a_missing_policy_limit():
    checks = rule_checks('旅客携带物品有什么规定？', {}, [Evidence('E1', hit(text='适用于普通旅客。'))],
                         {'core_claim': '适用规则', 'core_support': [{'chunk_id': 'chunk_1'}]})
    assert checks == []


def test_real_table_equal_device_number_cannot_cover_omitted_cartridge():
    source = SearchHit.model_validate(REAL_TABLE['hit'])
    checks = rule_checks(ALL_ITEMS_QUESTION, {}, [Evidence('E1', source)],
                         {'core_claim': CLAIM, 'core_support': [{'chunk_id': source.chunk_id}]})
    feedback = missing_limits('烟具1个，烟液2毫升，一天一次。[E1]', checks, {'E1'})
    assert any('烟弹' in c['comparison_clause'] for c in feedback)
    assert not missing_limits('烟具1个，烟弹1个，烟液2毫升，一天一次。[E1]', checks, {'E1'})


@pytest.mark.parametrize('split_sources', [False, True])
@pytest.mark.asyncio
async def test_upstream_omitted_cash_is_independently_detected(split_sources):
    question = '中国入境设备和现金限额是什么？'
    source = '设备限量2个，现金限额500美元。'
    if split_sources:
        evidence = [Evidence('E1', hit(text='设备限量2个。')),
                    Evidence('E2', hit(text='现金限额500美元。').model_copy(update={'chunk_id': 'cash_chunk'}))]
        checks = rule_checks(question, {}, evidence,
                             {'core_claim': '设备限量2个。', 'core_support': [{'chunk_id': 'chunk_1'}]})
        assert any(c['evidence_id'] == 'E2' for c in checks)
        assert missing_limits('设备限量2个。[E1]', checks, {'E1'})
    else:
        llm = LimitLLM('设备限量2个。', '设备限量2个。[E1]',
                       '设备限量2个，现金限额500美元。[E1]')
        result, _ = await run_rule(question, source, llm)
        assert result.response.status == ChatStatus.ANSWERED
        assert len(generated(llm)) == 2
        assert generated(llm)[0]['previous_evidence_check']['core_claim_missing_limits']


@pytest.mark.parametrize('answer', [
    '烟弹1个，烟具2个。[E1]',  # Swapping equal units must not cover each item's value.
    '烟具1个，烟弹2毫升。[E1]',
    '烟具1个。[E1] 烟弹2个。[E2]',
    '烟具1个[E1]，烟弹2个[E2]。',
    '烟具1个，2个。[E1]',
])
def test_item_value_unit_and_source_must_match_together(answer):
    checks = rule_checks('烟具和烟弹限量是多少？', {},
                         [Evidence('E1', hit(text='烟具1个，烟弹2个。'))], {})
    assert missing_limits(answer, checks, {'E1', 'E2'})
    assert not missing_limits('烟具1个，烟弹2个。[E1]', checks, {'E1'})


def test_question_not_core_claim_selects_required_subjects_only():
    checks = rule_checks('设备限量是多少？', {},
                         [Evidence('E1', hit(text='设备2个，现金500美元。'))],
                         {'core_claim': '设备2个，现金500美元。', 'core_support': [{'chunk_id': 'chunk_1'}]})
    assert not missing_limits('设备2个。[E1]', checks, {'E1'})
    assert all(a['unit'] != 'usd' for c in checks for a in c['required_limits'])


@pytest.mark.asyncio
async def test_real_table_missing_cartridge_uses_one_repair_then_refuses():
    llm = LimitLLM(CLAIM, '烟具1个，烟液2毫升，一天一次。[E1]')
    result, _ = await run_rule(ALL_ITEMS_QUESTION, REAL_TABLE['hit']['text'], llm)
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert len(generated(llm)) == 2
    assert not result.response.citations


@pytest.mark.parametrize('answer', ['烟具和烟弹各1个。[E1]', '기기와 팟 각각 1개입니다.[E1]'])
def test_explicit_each_can_cover_both_named_items(answer):
    checks = rule_checks('烟具和烟弹限量是多少？', {},
                         [Evidence('E1', hit(text='烟具1个，烟弹1个。'))], {})
    assert not missing_limits(answer, checks, {'E1'})


@pytest.mark.asyncio
async def test_complete_answer_with_incomplete_core_claim_adds_no_generation():
    answer = '设备2个，现金500美元。[E1]'
    llm = LimitLLM('设备2个。', answer)
    result, _ = await run_rule('中国入境设备和现金限额？', '设备2个，现金500美元。', llm)
    assert result.response.status == ChatStatus.ANSWERED
    assert len(generated(llm)) == 1


@pytest.mark.asyncio
async def test_real_table_missing_cartridge_is_repaired_without_extra_retrieval():
    good = '烟具1个，烟弹1个，烟液2毫升，一天一次。[E1]'
    llm = LimitLLM(CLAIM, '烟具1个，烟液2毫升，一天一次。[E1]', good)
    result, deps = await run_rule(ALL_ITEMS_QUESTION, REAL_TABLE['hit']['text'], llm)
    assert result.response.status == ChatStatus.ANSWERED and result.response.answer == good
    assert len(generated(llm)) == 2 and result.state.retrieval_count == 1
    feedback = generated(llm)[1]['validation_feedback']['completeness_feedback']
    assert any('cartridge' in c['required_subjects'] for c in feedback)
    assert result.response.citations[0].quote == REAL_TABLE['hit']['text']
    deps['retrieve_fn'].assert_awaited_once()


@pytest.mark.parametrize('region', ['香港', '澳门'])
def test_real_regional_exception_replaces_general_amount(region):
    checks = rule_checks(f'一般成年旅客从{region}入境中国，烟丝限量？', {},
                         [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    assert not any(c.get('binding_error') for c in checks)
    assert not missing_limits('烟丝250克。[E1]', checks, {'E1'})
    assert missing_limits('烟丝500克。[E1]', checks, {'E1'})


def test_device_only_does_not_require_other_electronic_items():
    checks = rule_checks('成年经常出入境人员入境中国，电子烟烟具限量？', {},
                         [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    assert not missing_limits('烟具1个，一天一次。[E1]', checks, {'E1'})
    assert missing_limits('烟具1个。[E1]', checks, {'E1'})


def test_row_frequency_also_applies_to_earlier_tobacco_item():
    checks = rule_checks('成年经常出入境人员入境中国，烟丝限量？', {},
                         [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    assert missing_limits('烟丝40克。[E1]', checks, {'E1'})
    assert not missing_limits('烟丝40克，一天一次。[E1]', checks, {'E1'})


@pytest.mark.parametrize('citation', ['E1', 'E2'])
def test_frequency_sentence_inherits_only_its_cited_rule(citation):
    checks = rule_checks('烟具和烟弹限量？', {},
                         [Evidence('E1', hit(text='烟具1个，烟弹1个，烟液2毫升；限一天一次。'))], {})
    answer = f'烟具1个，烟弹1个，烟液2毫升。[E1] 一天一次。[{citation}]'
    assert bool(missing_limits(answer, checks, {'E1', 'E2'})) == (citation != 'E1')


def test_duplicate_support_can_be_satisfied_by_either_citation():
    evidence = [Evidence('E1', hit(text='设备限量2个。')),
                Evidence('E2', hit(text='设备限量2个。').model_copy(update={'chunk_id': 'duplicate'}))]
    checks = rule_checks('设备限量？', {}, evidence,
                         {'core_claim': '设备2个。', 'core_support': [{'chunk_id': 'chunk_1'}]})
    for eid in ['E1', 'E2']:
        assert not missing_limits(f'设备2个。[{eid}]', checks, {eid})
    assert missing_limits('设备2个。[E3]', checks, {'E3'})


def test_region_unknown_is_not_silently_assigned_general_amount():
    checks = rule_checks('一般成年旅客入境中国，烟丝限量？', {},
                         [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    assert any(c.get('binding_error') for c in checks)
    assert missing_limits('烟丝500克。[E1]', checks, {'E1'})


def test_same_number_in_different_role_is_not_equivalent_support():
    evidence = [Evidence('E1', hit(text='（1）经常出入境人员，设备2个。')),
                Evidence('E2', hit(text='（1）一般旅客，设备2个。').model_copy(update={'chunk_id': 'other_role'}))]
    checks = rule_checks('经常出入境人员设备限量？', {}, evidence, {})
    assert missing_limits('设备2个。[E2]', checks, {'E2'})
    assert not missing_limits('设备2个。[E1]', checks, {'E1'})


def test_unrelated_same_reference_sentence_does_not_bridge_frequency():
    checks = rule_checks('设备限量？', {}, [Evidence('E1', hit(text='设备2个；每周二次。'))], {})
    assert missing_limits('设备2个。[E1] 现金500美元。[E1] 每周二次。[E1]', checks, {'E1'})


@pytest.mark.asyncio
async def test_complete_device_only_answer_adds_no_repair():
    answer = '烟具1个。[E1] 一天一次。[E1]'
    llm = LimitLLM('烟具1个。', answer)
    result, _ = await run_rule('成年经常出入境人员进入中国内地，电子烟烟具限量？',
                               REAL_TABLE['hit']['text'], llm)
    assert result.response.status == ChatStatus.ANSWERED and result.response.answer == answer
    assert len(generated(llm)) == 1


@pytest.mark.parametrize('question,amount', [
    ('韩国籍一般成年旅客从香港入境中国，烟丝限量？', 250),
    ('一般成年旅客从日本入境中国，烟丝限量？', 500),
])
def test_origin_is_explicit_departure_not_nationality(question, amount):
    checks = rule_checks(question, {}, [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    assert checks and not any(c.get('binding_error') for c in checks)
    assert not missing_limits(f'烟丝{amount}克。[E1]', checks, {'E1'})


def test_frequency_must_cover_every_requested_item_not_just_one():
    checks = rule_checks('经常出入境人员电子烟烟具、烟弹和烟液限量？', {},
                         [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    bad = '烟具1个，烟弹1个，烟液2毫升。[E1] 只有烟具每天一次。[E1]'
    assert missing_limits(bad, checks, {'E1'})
    assert not missing_limits('烟具1个，烟弹1个，烟液2毫升，一天一次。[E1]', checks, {'E1'})


def test_punctuation_and_copula_do_not_create_duplicate_obligations():
    checks = rule_checks('设备限量？', {}, [
        Evidence('E1', hit(text='设备限量2个。')),
        Evidence('E2', hit(text='设备限量为2个！').model_copy(update={'chunk_id': 'rephrased'}))], {})
    for eid in ['E1', 'E2']:
        assert not missing_limits(f'设备2个。[{eid}]', checks, {eid})


def test_cartridge_omission_regression_explicitly_requests_cartridge():
    question = ALL_ITEMS_QUESTION
    assert '烟弹' in question
    checks = rule_checks(question, {}, [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    assert missing_limits('烟具1个，烟液2毫升，一天一次。[E1]', checks, {'E1'})


@pytest.mark.parametrize('question,known', [
    ('韩国籍一般成年旅客入境中国，烟丝限量？', {}),
    ('一般成年旅客从香港入境中国，烟丝限量？', {'departure_region': 'JP'}),
])
def test_nationality_alone_or_conflicting_origins_remain_unresolved(question, known):
    checks = rule_checks(question, known, [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    assert any(c.get('binding_error') for c in checks)


@pytest.mark.parametrize('frequency', ['只有烟具每天一次', '烟具和烟弹每天一次'])
def test_partial_frequency_scope_triggers_existing_repair(frequency):
    checks = rule_checks(ALL_ITEMS_QUESTION, {}, [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    feedback = missing_limits(f'烟具1个，烟弹1个，烟液2毫升。[E1] {frequency}。[E1]', checks, {'E1'})
    assert any(a['kind'] == 'frequency' for c in feedback for a in c['missing_limits'])


@pytest.mark.asyncio
async def test_scope_incomplete_frequency_repairs_without_extra_retrieval():
    bad = '烟具1个，烟弹1个，烟液2毫升。[E1] 只有烟具每天一次。[E1]'
    good = '烟具1个，烟弹1个，烟液2毫升。[E1] 一天一次。[E1]'
    llm = LimitLLM(CLAIM, bad, good)
    result, deps = await run_rule(ALL_ITEMS_QUESTION, REAL_TABLE['hit']['text'], llm)
    assert result.response.status == ChatStatus.ANSWERED and result.response.answer == good
    assert len(generated(llm)) == 2 and result.state.retrieval_count == 1
    deps['retrieve_fn'].assert_awaited_once()


def test_shared_measure_is_projected_to_requested_item():
    checks = rule_checks('烟具限量？', {}, [Evidence('E1', hit(text='烟具和烟弹各1个，一天一次。'))], {})
    assert checks
    assert all(c['required_subjects'] == ['device'] for c in checks)
    assert not missing_limits('烟具1个，一天一次。[E1]', checks, {'E1'})
    assert missing_limits('烟具1个。[E1]', checks, {'E1'})


@pytest.mark.parametrize('origin,amount', [('英国', 500), ('香港乘飞机', 250)])
def test_open_origin_phrase_with_transport_modifier(origin, amount):
    checks = rule_checks(f'一般成年旅客从{origin}入境中国，烟丝限量？', {},
                         [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    assert checks and not any(c.get('binding_error') for c in checks)
    assert not missing_limits(f'烟丝{amount}克。[E1]', checks, {'E1'})


def test_category_only_question_requires_electronic_subitems():
    checks = rule_checks('经常出入境人员入境中国，电子烟免税限量？', {},
                         [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    assert checks and not any(c.get('binding_error') for c in checks)
    assert {'device', 'cartridge', 'liquid'} <= {s for c in checks for s in c['required_subjects']}
    assert missing_limits('电子烟可以免税带入。[E1]', checks, {'E1'})
    assert not missing_limits('烟具1个，烟弹1个，烟液2毫升，一天一次。[E1]', checks, {'E1'})


def test_duplicate_clause_with_unrelated_chunk_tail_needs_one_citation():
    checks = rule_checks('设备限量？', {}, [Evidence('E1', hit(text='设备限量2个。')),
        Evidence('E2', hit(text='设备限量2个。请遵守海关检查安排。').model_copy(update={'chunk_id': 'longer'}))], {})
    for eid in ['E1', 'E2']:
        assert not missing_limits(f'设备2个。[{eid}]', checks, {eid})


@pytest.mark.asyncio
async def test_category_only_answer_omission_repairs_then_refuses():
    llm = LimitLLM('电子烟可以免税带入。', '电子烟可以免税带入。[E1]')
    result, _ = await run_rule('成年经常出入境人员入境中国，电子烟免税限量？',
                               REAL_TABLE['hit']['text'], llm)
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert len(generated(llm)) == 2 and result.state.retrieval_count == 1


def test_duplicate_clause_does_not_erase_personal_use_scope():
    checks = rule_checks('设备限量？', {}, [Evidence('E1', hit(text='设备限量2个。')),
        Evidence('E2', hit(text='设备限量2个，仅限个人自用。').model_copy(update={'chunk_id': 'restricted'}))], {})
    assert missing_limits('设备2个。[E1]', checks, {'E1'})


@pytest.mark.parametrize('text', ['从那里入境中国', '韩国籍旅客入境中国', '从香港或英国入境中国'])
def test_vague_or_alternative_origins_are_not_invented(text):
    checks = rule_checks(f'一般成年旅客{text}，烟丝限量？', {},
                         [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    assert any(c.get('binding_error') for c in checks)


def test_electronic_category_expands_independently_of_cash():
    source = SearchHit.model_validate(REAL_TABLE['hit'])
    checks = rule_checks('经常出入境人员电子烟和现金限量分别是多少？', {}, [Evidence('E1', source),
        Evidence('E2', hit(text='现金限量500美元。').model_copy(update={'chunk_id': 'cash'}))], {})
    assert missing_limits('现金500美元。[E2]', checks, {'E2'})
    assert not missing_limits('烟具1个，烟弹1个，烟液2毫升，一天一次。[E1] 现金500美元。[E2]', checks, {'E1', 'E2'})


def test_hong_kong_airport_is_an_explicit_origin():
    checks = rule_checks('一般成年旅客从香港国际机场乘飞机入境中国，烟丝限量？', {},
                         [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    assert not any(c.get('binding_error') for c in checks)
    assert not missing_limits('烟丝250克。[E1]', checks, {'E1'})


def test_age_scope_cannot_be_borrowed_from_duplicate_amount():
    checks = rule_checks('成年旅客设备限量？', {}, [Evidence('E1', hit(text='设备限量2个。适用于成年旅客。')),
        Evidence('E2', hit(text='设备限量2个。适用于未成年旅客。').model_copy(update={'chunk_id': 'minor'}))], {})
    assert not missing_limits('设备2个。[E1]', checks, {'E1'})
    assert missing_limits('设备2个。[E2]', checks, {'E2'})


@pytest.mark.parametrize('answer', ['设备至少3个。[E1]', '设备超过3个。[E1]', '设备不受3个限制。[E1]'])
def test_quantity_relation_and_negation_are_not_interchangeable(answer):
    checks = rule_checks('设备限量？', {}, [Evidence('E1', hit(text='设备不得超过3个。'))], {})
    assert missing_limits(answer, checks, {'E1'})
    assert not missing_limits('设备最多3个。[E1]', checks, {'E1'})


def test_frequency_denial_does_not_satisfy_frequency_limit():
    checks = rule_checks('经常出入境人员电子烟烟具限量？', {},
                         [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    assert missing_limits('烟具1个。[E1] 烟具不受每天一次限制。[E1]', checks, {'E1'})


@pytest.mark.parametrize('origin', ['', '从香港入境中国'])
def test_cash_region_exception_does_not_override_device(origin):
    source = '普通旅客，设备限量2个，现金500美元。其中自香港入境的旅客，现金200美元。'
    checks = rule_checks(f'普通旅客{origin}，设备限量？', {}, [Evidence('E1', hit(text=source))], {})
    assert checks and not any(c.get('binding_error') for c in checks)
    assert not missing_limits('设备2个。[E1]', checks, {'E1'})
    assert missing_limits('设备可以免税。[E1]', checks, {'E1'})


def test_unselected_explicitly_repealed_source_is_not_required():
    checks = rule_checks('设备限量？', {}, [Evidence('E1', hit(text='现行规定：设备限量2个。')),
        Evidence('E2', hit(text='已废止条款：设备限量3个。').model_copy(update={'chunk_id': 'old'}))],
        {'core_claim': '设备2个。', 'core_support': [{'chunk_id': 'chunk_1'}]})
    assert not missing_limits('设备2个。[E1]', checks, {'E1'})
    assert missing_limits('设备3个。[E2]', checks, {'E2'})


def test_item_alternative_does_not_clear_explicit_role():
    checks = rule_checks('普通旅客从韩国入境，可以携带烟丝或者电子烟烟具各多少？', {},
                         [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    assert checks and not any(c.get('binding_error') for c in checks)
    assert not missing_limits('烟丝500克，烟具2个。[E1]', checks, {'E1'})


@pytest.mark.parametrize('good', ['设备不得超过3个。[E1]', '设备最多3个。[E1]'])
@pytest.mark.asyncio
async def test_reversed_limit_is_repaired_once(good):
    llm = LimitLLM('设备限量3个。', '设备至少3个。[E1]', good)
    result, _ = await run_rule('中国入境设备限量？', '设备不得超过3个。', llm)
    assert result.response.status == ChatStatus.ANSWERED and result.response.answer == good
    assert len(generated(llm)) == 2 and result.state.retrieval_count == 1


@pytest.mark.asyncio
async def test_reversed_limit_still_wrong_after_repair_is_refused():
    llm = LimitLLM('设备限量3个。', '设备至少3个。[E1]')
    result, _ = await run_rule('中国入境设备限量？', '设备不得超过3个。', llm)
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert len(generated(llm)) == 2


def test_lower_and_upper_limits_remain_distinct():
    checks = rule_checks('设备最低数量？', {}, [Evidence('E1', hit(text='设备至少3个。'))], {})
    assert not missing_limits('设备不少于3个。[E1]', checks, {'E1'})
    assert missing_limits('设备最多3个。[E1]', checks, {'E1'})


def test_region_exception_retains_other_items_when_both_are_requested():
    checks = rule_checks('普通旅客从香港入境，设备和现金限量？', {},
        [Evidence('E1', hit(text='普通旅客，设备2个，现金500美元。其中自香港入境的旅客，现金200美元。'))], {})
    assert not missing_limits('设备2个，现金200美元。[E1]', checks, {'E1'})
    assert missing_limits('现金200美元。[E1]', checks, {'E1'})
    assert missing_limits('设备2个，现金500美元。[E1]', checks, {'E1'})


def test_korean_post_quantity_upper_bound_and_reverse():
    checks = rule_checks('한국 입국 장비 한도는?', {},
                         [Evidence('E1', hit(text='장비는 3개를 초과할 수 없습니다.'))], {})
    assert checks
    assert not missing_limits('장비 3개 이하입니다.[E1]', checks, {'E1'})
    assert missing_limits('장비 3개 초과 반입이 가능합니다.[E1]', checks, {'E1'})


def test_regional_override_does_not_delete_sibling_shared_measure():
    source = '普通旅客，烟具和烟弹各2个。其中自香港入境的旅客，烟弹1个。'
    checks = rule_checks('普通旅客从香港入境，烟具和烟弹限量？', {}, [Evidence('E1', hit(text=source))], {})
    assert missing_limits('烟弹1个。[E1]', checks, {'E1'})
    assert not missing_limits('烟具2个，烟弹1个。[E1]', checks, {'E1'})


def test_age_scopes_in_same_chunk_keep_applicable_rule():
    source = '成年旅客，设备限量2个。未成年旅客，设备限量3个。'
    checks = rule_checks('成年旅客设备限量？', {}, [Evidence('E1', hit(text=source))], {})
    assert checks and not any(c.get('binding_error') for c in checks)
    assert not missing_limits('设备2个。[E1]', checks, {'E1'})
    assert missing_limits('设备3个。[E1]', checks, {'E1'})


def test_current_rule_survives_old_rule_repeal_note():
    checks = rule_checks('设备限量？', {}, [Evidence('E1', hit(text='现行条款：设备限量2个。旧办法已废止。')),
        Evidence('E2', hit(text='设备限量3个，2024年废止。').model_copy(update={'chunk_id': 'old'}))],
        {'core_claim': '设备2个。', 'core_support': [{'chunk_id': 'chunk_1'}]})
    assert checks and not any(c.get('binding_error') for c in checks)
    assert not missing_limits('设备2个。[E1]', checks, {'E1'})
    assert missing_limits('设备3个。[E2]', checks, {'E2'})


@pytest.mark.parametrize('question,good,bad', [
    ('成年旅客设备限量？', '设备2个。[E1]', '设备3个。[E1]'),
    ('未成年旅客设备限量？', '设备3个。[E1]', '设备2个。[E1]'),
])
def test_trailing_age_qualifier_selects_specific_clause(question, good, bad):
    text = '设备限量2个。适用于成年旅客。设备限量3个。适用于未成年旅客。'
    checks = rule_checks(question, {}, [Evidence('E1', hit(text=text))], {})
    assert checks and not any(c.get('binding_error') for c in checks)
    assert not missing_limits(good, checks, {'E1'})
    assert missing_limits(bad, checks, {'E1'})


def test_age_clause_keeps_its_separate_frequency_sentence():
    text = '成年旅客，设备2个。一天一次。未成年旅客，设备3个。'
    checks = rule_checks('成年旅客设备限量？', {}, [Evidence('E1', hit(text=text))], {})
    assert missing_limits('设备2个。[E1]', checks, {'E1'})
    assert not missing_limits('设备2个，一天一次。[E1]', checks, {'E1'})


@pytest.mark.parametrize('source', ['设备3个，2024年废止。', '设备3个。2024年废止。'])
def test_dated_repeal_never_becomes_a_required_limit(source):
    checks = rule_checks('设备限量？', {}, [Evidence('E1', hit(text='设备2个。')),
        Evidence('E2', hit(text=source).model_copy(update={'chunk_id': 'historical'}))], {})
    assert checks and not missing_limits('设备2个。[E1]', checks, {'E1'})
    assert all(c['evidence_id'] != 'E2' for c in checks)


@pytest.mark.asyncio
async def test_korean_reverse_repairs_once_to_valid_upper_bound():
    bad = '장비 3개 초과 반입이 가능합니다.[E1]'
    good = '장비는 3개를 초과할 수 없습니다.[E1]'
    llm = LimitLLM('장비 3개 이하입니다.', bad, good)
    result, _ = await run_rule('한국 입국 장비 한도는?', '장비는 3개를 초과할 수 없습니다.', llm, country='KR')
    assert result.response.status == ChatStatus.ANSWERED and result.response.answer == good
    assert len(generated(llm)) == 2


def test_korean_conditional_prohibition_is_an_upper_bound():
    checks = rule_checks('한국 입국 장비 한도는?', {},
                         [Evidence('E1', hit(text='장비는 3개를 초과하면 안 됩니다.'))], {})
    assert checks
    assert not missing_limits('장비 3개 이하입니다.[E1]', checks, {'E1'})
    assert missing_limits('장비 3개 초과 반입이 가능합니다.[E1]', checks, {'E1'})


@pytest.mark.parametrize('prefix1,prefix2', [('（1）', '（2）'), ('1. ', '2. '), ('①', '②')])
def test_numbered_age_rules_select_adult_clause(prefix1, prefix2):
    source = f'{prefix1}成年旅客，设备2个。\n{prefix2}未成年旅客，设备3个。'
    checks = rule_checks('成年旅客设备限量？', {}, [Evidence('E1', hit(text=source))], {})
    assert checks and not any(c.get('binding_error') for c in checks)
    assert not missing_limits('设备2个。[E1]', checks, {'E1'})
    assert missing_limits('设备3个。[E1]', checks, {'E1'})


@pytest.mark.parametrize('source', [
    '设备限量2个，2099年起废止。',
    '设备限量2个，旧办法同时废止。',
])
def test_future_repeal_or_other_act_note_does_not_clear_current_limit(source):
    checks = rule_checks('设备限量？', {}, [Evidence('E1', hit(text=source))], {})
    assert checks and not any(c.get('binding_error') for c in checks)
    assert not missing_limits('设备2个。[E1]', checks, {'E1'})
    assert missing_limits('设备可携带。[E1]', checks, {'E1'})


@pytest.mark.parametrize('answer', [
    '设备最多3个。[E1] 设备也可以超过3个。[E1]',
    '设备也可以超过3个。[E1] 设备最多3个。[E1]',
    '设备最多3个，但设备至少3个。[E1]',
])
def test_correct_sentence_does_not_mask_conflicting_claim(answer):
    checks = rule_checks('设备限量？', {}, [Evidence('E1', hit(text='设备不得超过3个。'))], {})
    assert missing_limits(answer, checks, {'E1'})
    assert not missing_limits('设备最多3个。[E1] 设备不得超过3个。[E1]', checks, {'E1'})


def test_compatible_lower_and_upper_bounds_are_not_contradictions():
    checks = rule_checks('设备数量范围？', {}, [Evidence('E1', hit(text='设备至少1个，设备最多3个。'))], {})
    assert checks and not missing_limits('设备至少1个，设备最多3个。[E1]', checks, {'E1'})


def test_repeal_effective_date_is_evaluated_at_explicit_reference_date():
    from datetime import date
    from app.qa.agent.completeness import applicable_units
    source = '设备2个，2099年12月31日起废止。'
    assert applicable_units(source, '设备限量？', as_of=date(2099, 12, 30))
    assert not applicable_units(source, '设备限量？', as_of=date(2099, 12, 31))
    assert applicable_units('设备2个，旧办法同时废止。', '设备限量？', as_of=date(2100, 1, 1))


@pytest.mark.parametrize('repair', [True, False])
@pytest.mark.asyncio
async def test_contradictory_answer_repairs_once_or_safely_refuses(repair):
    bad = '设备最多3个。[E1] 设备也可以超过3个。[E1]'
    good = '设备最多3个。[E1]'
    llm = LimitLLM('设备最多3个。', bad, good if repair else None)
    result, _ = await run_rule('中国入境设备限量？', '设备不得超过3个。', llm)
    assert result.response.status == (ChatStatus.ANSWERED if repair else ChatStatus.INSUFFICIENT_EVIDENCE)
    assert len(generated(llm)) == 2
    feedback = generated(llm)[1]['validation_feedback']['completeness_feedback']
    assert any(c.get('conflicting_limits') for c in feedback)
    assert result.state.retrieval_count == 1


REAL_FREQUENCY_ANSWERS = json.loads((Path(__file__).parent / 'fixtures/pr99_real_frequency_answers.json').read_text(encoding='utf8'))


@pytest.mark.parametrize('answer', REAL_FREQUENCY_ANSWERS['answers'])
@pytest.mark.asyncio
async def test_exact_real_segmented_references_and_frequency_anaphora(answer):
    checks = rule_checks(REAL_FREQUENCY_ANSWERS['question'], {},
                         [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    assert not missing_limits(answer, checks, {'E1'})
    llm = LimitLLM(CLAIM, answer)
    result, _ = await run_rule(REAL_FREQUENCY_ANSWERS['question'], REAL_TABLE['hit']['text'], llm)
    assert result.response.status == ChatStatus.ANSWERED and result.response.answer == answer
    assert len(generated(llm)) == 1 and result.state.retrieval_count == 1


@pytest.mark.parametrize('tail', [
    '且该免税限量限一天一次。[E2]',
    '只有烟具每天一次。[E1]',
    '且该免税限量不受一天一次限制。[E1]',
])
def test_frequency_anaphora_cannot_borrow_reference_or_expand_narrow_scope(tail):
    checks = rule_checks(ALL_ITEMS_QUESTION, {}, [Evidence('E1', SearchHit.model_validate(REAL_TABLE['hit']))], {})
    answer = '烟具1个[E1]，烟弹1个[E1]，烟液2毫升[E1]。' + tail
    assert missing_limits(answer, checks, {'E1', 'E2'})


def test_same_reference_unrelated_rule_breaks_frequency_anaphora():
    checks = rule_checks('设备限量？', {}, [Evidence('E1', hit(text='设备2个；一天一次。'))], {})
    assert missing_limits('设备2个[E1]。现金500美元[E1]。该限量一天一次[E1]。', checks, {'E1'})


@pytest.mark.parametrize('tail,valid', [
    ('해당 한도는 하루 한 번[E1].', True),
    ('위 면세 한도는 하루 한 번[E1].', True),
    ('상기 한도는 하루 한 번[E1].', True),
    ('해당 한도는 하루 한 번[E2].', False),
    ('해당 한도는 하루 한 번 제한이 없습니다[E1].', False),
    ('장비만 하루 한 번[E1].', False),
])
def test_korean_cited_frequency_anaphora_preserves_scope_and_reference(tail, valid):
    checks = rule_checks('장비와 카트리지 한도는?', {},
                         [Evidence('E1', hit(text='장비와 카트리지 각각 1개; 하루 한 번.'))], {})
    assert checks
    answer = '장비 1개[E1], 카트리지 1개[E1]. ' + tail
    assert (not missing_limits(answer, checks, {'E1', 'E2'})) == valid


REAL_KOREAN = json.loads((Path(__file__).parent / 'fixtures/pr99_real_korean_answers.json').read_text(encoding='utf8'))


@pytest.mark.parametrize('answer', REAL_KOREAN['answers'])
def test_real_korean_outputs_preserve_item_frequency_and_policy_scope(answer):
    evidence = [Evidence(e['evidence_id'], (SearchHit if 'score' in e['hit'] else Chunk).model_validate(e['hit']))
                for e in REAL_KOREAN['evidence']]
    checks = rule_checks(REAL_KOREAN['question'], REAL_KOREAN['known'], evidence,
                         REAL_KOREAN['audit'], REAL_KOREAN['documents'])
    assert checks and {c['chunk_id'] for c in checks} == {'CN01_C000028'}
    assert not missing_limits(answer, checks, {'E1'})


@pytest.mark.parametrize('tail', [
    '해당 한도는 하루에 한 번만 이용 가능합니다',
    '해당 한도는 하루에 한 번으로 제한됩니다',
])
def test_real_korean_frequency_suffix_does_not_accept_negation_or_wrong_citation(tail):
    checks = rule_checks('장비 한도는?', {}, [Evidence('E1', hit(text='장비 1개; 하루 한 번.'))], {})
    assert not missing_limits('장비 1개[E1]. ' + tail + '[E1].', checks, {'E1'})
    assert missing_limits('장비 1개[E1]. ' + tail + '[E2].', checks, {'E1', 'E2'})
    assert missing_limits('장비 1개[E1]. ' + tail + '라는 제한은 없습니다[E1].', checks, {'E1'})


def test_parenthetical_product_definition_does_not_discharge_missing_cartridge():
    checks = rule_checks('카트리지 한도는?', {}, [Evidence('E1', hit(text='카트리지 1개.'))], {})
    assert not missing_limits('카트리지(액상 또는 기기 조합 제품, 일회용 포함) 1개[E1].', checks, {'E1'})
    assert missing_limits('기기(카트리지 포함) 1개[E1].', checks, {'E1'})


@pytest.mark.parametrize('answer', ['장비(제한없음) 3개[E1].', '장비(최대 4개)[E1].'])
def test_parenthetical_negation_and_quantities_are_not_erased(answer):
    checks = rule_checks('장비 한도는?', {}, [Evidence('E1', hit(text='장비 3개.'))], {})
    assert missing_limits(answer, checks, {'E1'})


@pytest.mark.parametrize('country,direction,question,expected', [
    ('KR', 'BOTH', '中国入境设备限量？', {'chunk_1'}),
    ('CN', 'OUTBOUND', '中国入境设备限量？', {'chunk_1'}),
    (None, None, '中国入境设备限量？', {'chunk_1', 'chunk_2'}),
    ('KR', 'BOTH', '比较中国和韩国的免税政策，设备限量？', {'chunk_1', 'chunk_2'}),
])
def test_rule_check_metadata_scope_retains_unknown_and_bilateral_evidence(country, direction, question, expected):
    evidence = [Evidence('E1', hit(text='设备2个。')), Evidence('E2', hit(2, text='设备3个。'))]
    docs = {'doc_1': document(), 'doc_2': document(2, country=country, direction=direction)}
    checks = rule_checks(question, {'destination_country': 'CN', 'direction': 'INBOUND'}, evidence, {}, docs)
    assert {c['chunk_id'] for c in checks} == expected


@pytest.mark.asyncio
async def test_real_korean_output_through_agent_with_unrelated_retrieved_country():
    answer = REAL_KOREAN['answers'][0]
    source = REAL_KOREAN['evidence'][0]['hit']['text']
    llm = LimitLLM(CLAIM, answer)
    deps = dependencies(llm, [[hit(text=source), hit(2, text='장비 3개, 현금 60달러.')]],
                        {'doc_1': document(), 'doc_2': document(2, country='KR')})
    result = await agent_answer(REAL_KOREAN['question'], 'korean-regression',
                               conditions={'destination_country': 'CN', 'direction': 'INBOUND'}, **deps)
    assert result.response.status == ChatStatus.ANSWERED
    assert len(generated(llm)) == 1
    assert all(c['chunk_id'] == 'chunk_1' for c in generated(llm)[0]['rule_checks'])
