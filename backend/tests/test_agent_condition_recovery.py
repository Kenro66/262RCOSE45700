"""Independent variants of observed scope/recovery failures; no gold injection."""

import json

import pytest

from app.contracts import ChatStatus
from app.qa.agent import AgentState, agent_answer
from app.qa.agent.conditions import confirmed_conditions
from app.qa.agent.condition_planning import source_condition_questions
from app.qa.agent.nodes import age_definition_gap
from app.qa.agent.state import EvidenceDecision
from app.qa.agent.completeness import bound_atoms, missing_limits, rule_checks
from app.qa.citation import Evidence
from test_agent_evidence_quality import assessment, evidence
from test_agent_graph import MockLLM, dependencies, document, hit, no_network  # noqa: F401


@pytest.mark.parametrize("question,country,direction", [
    ("한국에 선물용 찻잔을 가지고 입국할 때 신고 절차는 무엇인가요?", "KR", "INBOUND"),
    ("중국으로 배를 타고 입국할 때 휴대품을 어떻게 신고하나요?", "CN", "INBOUND"),
    ("我准备入境中国，携带自己使用的杯子，不是烟酒，申报规定是什么？", "CN", "INBOUND"),
    ("中国进境旅客物品用外币计价，折算程序是什么？", "CN", "INBOUND"),
])
def test_local_border_relation_survives_intervening_goods_and_unrelated_negation(question, country, direction):
    view = confirmed_conditions(question, {})
    assert view["destination_country"] == country
    assert view["direction"] == direction


@pytest.mark.parametrize("question", [
    "我不是入境中国，可能去韩国，海关规定是什么？",
    "한국에 입국하지 않습니다. 세관 규정은?",
    "한국 국적 여행자가 중국으로 갑니다. 면세 한도는?",
    "从韩国出发去中国，适用哪国政策？",
])
def test_local_parser_never_invents_policy_direction(question):
    assert "direction" not in confirmed_conditions(question, {})


@pytest.mark.parametrize("question", [
    "我32岁，入境携带个人物品适用哪个额度？",
    "저는 32세입니다. 입국할 때 개인 물품의 면세 범위는?",
])
def test_factual_age_does_not_require_a_source_definition_of_that_birthday(question):
    assert not age_definition_gap(question, EvidenceDecision(**assessment()), evidence())


@pytest.mark.parametrize('prefix', ['其免税容量上限为', '免税容量上限为'])
def test_item_topic_and_explicit_anaphor_keep_the_quantity_bound(prefix):
    atoms = bound_atoms(f"香水可免税携带，{prefix}70毫升。")
    assert ({'kind': 'measure', 'value': '70', 'unit': 'ml', 'relation': 'max'}, ['perfume']) in atoms
    assert all('perfume' not in names for _, names in bound_atoms("香水和设备，其上限为70毫升。"))


def test_unaccepted_shop_rule_cannot_override_accepted_passenger_allowance():
    sources = [Evidence('E1', hit(text='香水最多70毫升。')),
               Evidence('E2', hit(2, text='普通旅客香水最多20毫升。乘务员香水最多10毫升。'))]
    audit = {'core_claim': '香水最多70毫升。', 'core_support': [{'chunk_id': 'chunk_1'}],
             'accepted_sufficient': True}
    checks = rule_checks('入境韩国，香水最多多少？', {'destination_country': 'KR'}, sources, audit)
    assert checks and all(c['chunk_id'] == 'chunk_1' for c in checks)
    assert not missing_limits('香水最多70毫升。[E1]', checks, {'E1'})
    assert missing_limits('香水最多7毫升。[E1]', checks, {'E1'})


def test_all_requested_quantities_in_an_accepted_chunk_stay_required():
    source = Evidence('E1', hit(text='设备最多2个，现金最多700美元。'))
    audit = {'core_claim': '设备最多2个。', 'core_support': [{'chunk_id': 'chunk_1'}],
             'accepted_sufficient': True}
    checks = rule_checks('设备和现金限量分别是多少？', {}, [source], audit)
    assert missing_limits('设备最多2个。[E1]', checks, {'E1'})


def test_residency_and_ordinary_traveler_are_independent_axes():
    source = Evidence('E1', hit(text='居民旅客设备限量3个，非居民旅客设备限量1个。'))
    known = {'traveler_status': '居民旅客'}
    checks = rule_checks('普通旅客的设备限量是多少？', known, [source], {})
    assert checks and not any(c.get('binding_error') for c in checks)
    assert not missing_limits('设备限量3个。[E1]', checks, {'E1'})
    assert missing_limits('设备限量1个。[E1]', checks, {'E1'})


def test_negative_crew_eligibility_does_not_require_unasked_allowance_numbers():
    source = Evidence('E1', hit(text='승무원 면세 한도는 장비 3개입니다.'))
    known = {'is_professional_crew': 'false'}
    assert rule_checks('출장자가 승무원 면세 한도를 적용받을 수 있나요?', known, [source], {}) == []
    assert rule_checks('승무원 장비 한도는 몇 개인가요?', known, [source], {})


def test_source_branches_plan_missing_user_facts_without_inventing_threshold_values():
    source = Evidence('E1', hit(text='香烟限量依身份区分，经常出入境人员适用另一档。'
                                    '其中自香港、澳门进境另有限量。不满二十二周岁的旅客不适用。'))
    questions = source_condition_questions('我带香烟，可以免税吗？', {}, [source])
    assert {q.field for q in questions} == {'age', 'frequent_traveler', 'departure_region'}
    assert all(q.type == 'text' and not q.options for q in questions)
    known = {'age': '32', 'frequent_traveler': 'false', 'departure_region': 'JP'}
    assert source_condition_questions('我带香烟，可以免税吗？', known, [source]) == []


def test_transit_classification_asks_permission_not_the_requested_legal_conclusion():
    source = Evidence('E1', hit(text='过境人员经海关批准离开海关监管区的，按进境人员监管。'))
    questions = source_condition_questions('我在某国机场转机，会被当作进境人员吗？', {}, [source])
    assert [q.field for q in questions] == ['authorized_to_leave_customs_control_area']


def questions(*fields):
    return json.dumps({"missing_conditions": [
        {"field": field, "question": "Independent scope question", "type": "select",
         "options": ["CN", "KR"] if field == "destination_country" else ["INBOUND", "OUTBOUND"]}
        for field in fields]})


@pytest.mark.asyncio
@pytest.mark.parametrize("question,country", [
    ("한국 세관 고시에서 ‘여행자’는 어떤 사람을 말하나요?", "KR"),
    ("中国海关对进境和出境的申报清单有什么区别？", "CN"),
])
async def test_definition_and_scope_comparison_do_not_require_one_trip_direction(question, country):
    llm = MockLLM(answer="물품은 신고해야 합니다.[E1]" if country == "KR" else None,
                  overrides={task: questions("destination_country", "direction")
                             for task in ("check_conditions", "check_applicability")})
    deps = dependencies(llm, batches=[[hit(text="以下物品需要申报：测试物品。")]], docs={"doc_1": document(country=country, direction="BOTH")})
    result = await agent_answer(question, "explanation", **deps)
    assert result.response.status != ChatStatus.NEEDS_CLARIFICATION
    assert result.state.clarification_count == 0
    assert "direction" not in result.state.conditions
    deps["retrieve_fn"].assert_awaited_once()


@pytest.mark.asyncio
async def test_resumed_turn_reads_evidence_before_reassessing_unasked_facts():
    question = "我携带自己的物品，应该如何申报？"
    saved = AgentState(clarification_count=1)
    llm = MockLLM(overrides={"check_conditions": questions("direction")})
    deps = dependencies(llm)
    result = await agent_answer(question, "resume", agent_state=saved,
                                conditions={"destination_country": "CN"}, **deps)
    assert result.response.status == ChatStatus.ANSWERED
    assert result.state.clarification_count == 1
    assert result.state.conditions == {"destination_country": "CN"}
    assert "check_conditions" not in [c["task"] for c in llm.calls]
    assert "check_applicability" in [c["task"] for c in llm.calls]
    deps["retrieve_fn"].assert_awaited_once()


@pytest.mark.asyncio
async def test_recovery_still_refuses_an_unresolved_material_condition_after_reading_sources():
    llm = MockLLM(overrides={"check_applicability": json.dumps({"missing_conditions": [
        {"field": "age", "question": "实际年龄？", "type": "text", "options": []}]})})
    deps = dependencies(llm)
    result = await agent_answer("我携带自己的物品，符合年龄条件吗？", "resume-age",
                                agent_state=AgentState(clarification_count=1),
                                conditions={"destination_country": "CN"}, **deps)
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert result.response.answer is None
    assert result.state.retrieval_count == 1
    assert result.state.clarification_count == 1
    assert not any(c["task"] == "generate_answer" for c in llm.calls)


@pytest.mark.asyncio
async def test_personal_clarification_is_planned_with_sources_and_resume_reuses_them():
    question = '我携带个人物品，是否满足免税年龄要求？'
    base = MockLLM()

    def generate(messages):
        data = json.loads(messages[-1]['content'])
        if data['task'] == 'check_conditions':
            assert data['evidence'] and data['evidence'][0]['document']['status'] == 'READY'
            return json.dumps({'missing_conditions': [
                {'field': 'destination_country', 'question': '政策国家？', 'type': 'select', 'options': ['CN', 'KR']},
                {'field': 'age', 'question': '实际年龄？', 'type': 'text', 'options': []}]})
        return base(messages)

    first = await agent_answer(question, 'plan-once', question_id='plan-question', **dependencies(generate))
    assert first.response.status == ChatStatus.NEEDS_CLARIFICATION
    assert first.state.retrieval_count == 1 and first.state.clarification_count == 1
    assert first.trace[:3] == ['check_conditions', 'retrieve', 'check_conditions']
    deps = dependencies(base)
    second = await agent_answer(question, 'plan-once', question_id='plan-question',
                                agent_state=json.loads(first.state.model_dump_json()),
                                conditions={'destination_country': 'CN', 'age': '32'}, **deps)
    assert second.response.status == ChatStatus.ANSWERED
    assert second.state.retrieval_count == 1
    deps['retrieve_fn'].assert_not_awaited()
    assert second.state.conditions == {'destination_country': 'CN', 'age': '32'}


@pytest.mark.parametrize("question,direction", [
    ("中国进境设备在检查前还是检查后缴税？", "INBOUND"),
    ("中国海关出境旅客携带现金的申报要求是什么？", "OUTBOUND"),
])
def test_unrelated_alternative_does_not_erase_explicit_border(question, direction):
    assert confirmed_conditions(question, {})["direction"] == direction


def test_web_host_dots_do_not_split_a_cited_policy_sentence():
    from app.qa.citation import has_cited_conclusions
    assert has_cited_conclusions("通过网站npc.chinaport.gov.cn填写数据。[E1]")
    assert not has_cited_conclusions("通过网站npc.chinaport.gov.cn填写数据。然后可以免税。[E1]")
    assert not has_cited_conclusions("Use example.gov. Then skip declaration.[E1]")


def test_korean_months_are_not_item_counts_and_branch_amounts_keep_their_bounds():
    from app.qa.agent.completeness import limits, constraint_relation
    assert not limits("항해기간 2개월 미만")
    text = "항해기간2개월미만:장비170달러이하"
    assert constraint_relation(text, text.index('170'), text.index('170') + 3) == 'max'



def test_transport_heading_and_duration_branches_do_not_borrow_sibling_limits():
    text = ('① 일반 물품\n가. 국제무역기 승무원: 장비 170달러 이하\n'
            '나. 국제무역선 승무원\n1. 항해기간 2개월 미만: 장비 80달러 이하\n'
            '2. 항해기간 2개월 이상: 장비 160달러 이하\n② 술 및 담배\n장비 9개 이하')
    source = [Evidence('E1', hit(text=text))]
    air = rule_checks('국제무역기 승무원 일반 물품 장비 한도는?', {}, source, {})
    assert air and not missing_limits('장비 170달러 이하.[E1]', air, {'E1'})
    assert missing_limits('장비 80달러 이하.[E1]', air, {'E1'})
    sea = rule_checks('국제무역선 승무원 일반 물품 장비 한도는 항해기간에 따라 각각 얼마인가요?', {}, source, {})
    assert len(sea) == 2
    assert not missing_limits('항해기간 2개월 미만: 장비 80달러 이하.[E1] 항해기간 2개월 이상: 장비 160달러 이하.[E1]', sea, {'E1'})
    assert missing_limits('항해기간 2개월 미만: 장비 160달러 이하.[E1] 항해기간 2개월 이상: 장비 80달러 이하.[E1]', sea, {'E1'})



@pytest.mark.asyncio
async def test_missing_supported_country_definition_uses_existing_bounded_rewrite():
    raw = assessment()
    raw.update(verdict='UNSUPPORTED', core_support=[], missing_evidence=['Missing term definition'])
    for key in ('definitions', 'exceptions', 'applicability', 'complete_answer'):
        raw[key]['support'] = []
    llm = MockLLM(overrides={'check_evidence': json.dumps(raw)})
    result = await agent_answer('한국 세관의 “개발용 용어”는 무엇을 뜻하나요?', 'definition-recall', **dependencies(llm, batches=[[hit()]] * 3))
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert 1 < result.state.retrieval_count <= 3
    assert any(c['task'] == 'rewrite_query' for c in llm.calls)
    assert not any(c['task'] == 'generate_answer' for c in llm.calls)



@pytest.mark.parametrize('question', [
    '中国入境还是出境规定？', '中国《出境物品管理办法》如何规定？',
    '한국에서 입국할 때 장비 한도는?', '한국에 출국할 때 장비 한도는?',
    '한국에서 일본으로 출국할 때 장비 한도는?', '한국에 입국하지 마세요',
])
def test_border_parsing_does_not_invent_a_destination_for_alternatives_or_wrong_particles(question):
    from app.qa.agent.conditions import local_question_scope
    result = local_question_scope(question)
    if '《出境' in question:
        assert result == {'destination_country': 'CN', 'direction': 'OUTBOUND'}
    else:
        assert not result


def test_read_only_explicit_qualifiers_and_user_age_do_not_change_residency():
    from app.qa.agent.conditions import explicit_user_qualifiers
    from app.qa.agent.completeness import source_role_view, role_scoped_units
    assert explicit_user_qualifiers('非经常出入境人员，非乘务员') == {
        'frequent_traveler': 'false', 'crew': 'false', 'is_professional_crew': 'false'}
    assert confirmed_conditions('我今年32岁，携带香水', {'item_name':'향수'})['age'] == '32'
    assert 'crew' not in source_role_view('乘务员规则是否适用？', {'is_professional_crew':'false'})
    ordinary = source_role_view('普通旅客', {'direction':'INBOUND', 'frequent_traveler':'false', 'crew':'false'})
    assert ordinary == {'general_traveler'}
    assert source_role_view('普通旅客', {'frequent_traveler':'true'}) == {'general_traveler','frequent_traveler'}
    text = '居民旅客和非居民旅客设备各限量3个。'
    assert role_scoped_units([text]) == [text]


def test_prerequisite_aliases_are_semantic_and_boolean_occupation_is_not_a_role():
    from app.qa.agent.condition_planning import same_prerequisite
    from app.qa.agent.state import ClarificationQuestion
    def q(field, options=None):
        return ClarificationQuestion(field=field, question='事实？', type='select' if options else 'text', options=options or [])
    assert same_prerequisite(q('departure_region'), q('origin_region'))
    assert same_prerequisite(q('frequent_traveler'), q('traveler_status',['GENERAL','FREQUENT_TRAVELER']))
    assert not same_prerequisite(q('age'), q('traveler_status'))
    assert not same_prerequisite(q('frequent_traveler'), q('traveler_status',['RESIDENT','NON_RESIDENT']))
    assert source_condition_questions('普通旅客香烟限量是多少？', {}, []) == []


@pytest.mark.asyncio
async def test_transit_planning_asks_source_permission_instead_of_legal_conclusion():
    llm = MockLLM(overrides={'check_conditions':questions('direction')})
    deps = dependencies(llm, batches=[[hit(text='过境人员获准离开海关监管区的，海关按照进境人员监管。')]])
    result = await agent_answer('我从中国机场过境转机，会被当作进境人员吗？', 'transit-permission', **deps)
    assert result.response.status == ChatStatus.NEEDS_CLARIFICATION
    assert [q.field for q in result.response.clarification.questions] == ['authorized_to_leave_customs_control_area']
    assert result.state.retrieval_count == 1



@pytest.mark.parametrize('question', [
    '中国出境时的申报规定能否直接套用到韩国入境？',
    '中国出境已办理通关，是否因此到韩国入境就不必再判断申报义务？',
    '韩国规定的乘务员额度能否用作中国入境免税额度？',
])
def test_cross_border_policy_transfer_preserves_both_explanatory_scopes(question):
    from app.qa.agent.conditions import comparison_policy_countries
    assert comparison_policy_countries(question) == ('CN', 'KR')


def test_a_mere_itinerary_remains_distinct_from_cross_border_policy_transfer():
    from app.qa.agent.conditions import comparison_policy_countries
    assert comparison_policy_countries('从中国飞往韩国，携带一瓶香水。') == ()


def test_partial_refusal_publishes_only_trusted_ready_source_text_not_failed_answer():
    from app.qa.agent.service import insufficiency_message
    source = Evidence('E1', hit(text='设备应申报；本条未规定金额。'))
    state = {'question':'申报金额具体是多少？', 'answer':'虚构金额9999元', 'evidence':[source],
             'documents':{'doc_1':{'filename':'独立开发资料.pdf','status':'READY'}},
             'evidence_check_result':{'missing_evidence':['具体法定金额依据'],
                  'core_support':[{'chunk_id':'chunk_1'}],
                  'trusted_support':{'chunk_1':{'quote':source.hit.text}}}}
    message = insufficiency_message(state)
    assert source.hit.text in message and '具体法定金额依据' in message and '独立开发资料.pdf' in message
    assert '9999' not in message
    state['documents']['doc_1']['status']='FAILED'
    assert source.hit.text not in insufficiency_message(state)
    state['documents']['doc_1']['status']='READY'
    state['evidence_check_result']['trusted_support']['chunk_1']['quote']='模型改写文字'
    assert source.hit.text not in insufficiency_message(state)
    state['question']='검역 비용은 얼마인가요?'
    assert '확인할 수 없습니다' in insufficiency_message(state)



@pytest.mark.asyncio
async def test_explicit_cross_border_transfer_does_not_force_one_policy_country():
    llm = MockLLM(overrides={'check_conditions':questions('destination_country')})
    # Only inspect the first decision: comparison evidence itself must still be
    # audited for both countries, so a generic single-country mock must fail.
    result = await agent_answer('中国出境的规则能否直接套用到韩国入境？', 'explicit-two-sides', **dependencies(llm, batches=[[hit()]] * 3))
    assert result.response.status != ChatStatus.NEEDS_CLARIFICATION
    assert result.state.clarification_count == 0


def test_personal_words_do_not_turn_a_policy_transfer_question_into_eligibility():
    from app.qa.agent.conditions import general_policy_question
    assert general_policy_question('我已按中国出境规定通关，是否因此在韩国入境就无需另行申报？')
    assert not general_policy_question('我从中国去韩国，携带酒类可以免税吗？')



def test_declaration_scope_cannot_be_established_by_a_completion_deadline():
    from app.qa.agent.nodes import missing_declaration_list
    q = '进境物品的书面申报清单能否直接套用到出境？'
    a = {'complete_answer':{'support':[{'chunk_id':'chunk_1'}]}}
    timing = [Evidence('E1',hit(text='分离运输行李应在进境时申报，六个月内办结手续。'))]
    assert missing_declaration_list(q,a,timing)
    listed = [Evidence('E1',hit(text='出境人员有下列情形之一的，应当向海关书面申报：（一）携带限制出境物品的。'))]
    assert not missing_declaration_list(q,a,listed)
    assert not missing_declaration_list('分离运输行李应在何时办结手续？',a,timing)
    assert missing_declaration_list(q,a,[Evidence('E2',hit(text=listed[0].hit.text).model_copy(update={'chunk_id':'not_selected'}))])



@pytest.mark.asyncio
async def test_model_assigned_statement_sources_are_rendered_then_checked_normally():
    raw = json.dumps({'statements':[{'text':'设备最多3个。', 'evidence_ids':['E1']}], 'insufficient_evidence':False})
    llm = MockLLM(overrides={'generate_answer':raw})
    result = await agent_answer('普通旅客设备最多能带几个？', 'statement-good', **dependencies(llm, batches=[[hit(text='设备最多3个。')]]))
    assert result.response.status == ChatStatus.ANSWERED
    assert '3个' in result.response.answer and '[E1]' in result.response.answer
    assert result.response.citations[0].quote == '设备最多3个。'


@pytest.mark.asyncio
@pytest.mark.parametrize('text,ids', [('设备最多999个。',['E1']),('设备最多3个。',['E999'])])
async def test_structured_statements_cannot_bypass_numbers_or_unknown_source_guards(text,ids):
    raw=json.dumps({'statements':[{'text':text,'evidence_ids':ids}], 'insufficient_evidence':False})
    llm=MockLLM(overrides={'generate_answer':raw})
    result=await agent_answer('普通旅客设备最多能带几个？', 'statement-bad', **dependencies(llm, batches=[[hit(text='设备最多3个。')]]))
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert result.response.answer is None and result.response.citations == []
    assert len([c for c in llm.calls if c['task']=='generate_answer']) == 2


@pytest.mark.parametrize('statement', [
    {'text':'测试原文','evidence_ids':['E1','E1']},
    {'text':'测试原文','evidence_ids':['[E1]']},
    {'text':'测试原文[E2]','evidence_ids':['E1']},
])
def test_statement_citation_ownership_is_explicit_and_unambiguous(statement):
    from pydantic import ValidationError
    from app.qa.agent.state import AnswerDecision
    with pytest.raises(ValidationError):AnswerDecision(statements=[statement],insufficient_evidence=False)



def test_answer_cannot_substitute_a_shared_form_or_deadline_for_obligation_comparison():
    from app.qa.agent.nodes import missing_declaration_comparison
    q='中国进境与出境的书面申报清单有什么区别？'
    assert missing_declaration_comparison(q,'进出境人员使用同一个申报单。[E1]')
    assert missing_declaration_comparison(q,'进境六个月办结，出境前办结。[E1]')
    assert not missing_declaration_comparison(q,'进境书面申报情形包含分离运输行李；出境书面申报情形应按另一清单判断。[E1][E2]')
    assert not missing_declaration_comparison('进出境申报使用什么表单？','进出境人员使用统一申报单。[E1]')
