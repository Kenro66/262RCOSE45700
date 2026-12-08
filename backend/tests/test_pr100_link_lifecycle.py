"""Linked legal obligations use the same lifecycle and policy scope filters."""
from datetime import date

import pytest

from app.contracts import ChatStatus
from app.qa.agent import agent_answer
from app.qa.agent.completeness import applicable_units, missing_limits, rule_checks
from app.qa.citation import Evidence
from tests.test_agent_graph import dependencies, document, no_network  # noqa: F401
from tests.test_evidence_completion import source_hit
from tests.test_evidence_completion_references import RESTRICTION, pair
from tests.test_pr100_linked_obligations import AuditOmissionLLM, COMPLETE, INCOMPLETE, ZH


def checks_for(text, question=ZH, *, metadata=None):
    source, restriction = pair()
    restriction = restriction.model_copy(update={"text": text})
    evidence = [Evidence("E1", source_hit(source)), Evidence("E2", source_hit(restriction))]
    audit = {"core_claim": "非居民旅客行李物品2000元以内免税。",
             "core_support": [{"chunk_id": source.chunk_id}]}
    checks = rule_checks(question, {"destination_country": "CN", "direction": "INBOUND"},
                         evidence, audit, {source.document_id: metadata or document()})
    qualitative = [c for c in checks if any(a["kind"] == "condition" for a in c["required_limits"])]
    return checks, qualitative


@pytest.mark.parametrize("annotation", [
    "本条已废止。", "本条已失效。", "本条于2024年1月1日起废止。",
    "该条已经废止。", "此条现已失效。",
])
def test_repealed_link_is_not_a_required_answer_condition(annotation):
    checks, qualitative = checks_for(RESTRICTION + annotation)
    assert not qualitative
    assert not missing_limits(INCOMPLETE, checks, {"E1"})


@pytest.mark.parametrize("text", [
    "第十四条本办法第十一条规定的物品，仅限于个人自用。不得用于商业用途。本条已废止。",
    RESTRICTION.rstrip("。") + "；本条已废止。",
])
def test_article_repeal_covers_all_condition_sentences(text):
    assert not checks_for(text)[1]


@pytest.mark.parametrize("annotation", ["", "本条未废止。", "本条将于2099年1月1日起废止。", "旧办法已废止。"])
def test_active_future_or_other_act_note_keeps_both_use_conditions(annotation):
    checks, qualitative = checks_for(RESTRICTION + annotation)
    assert {a["name"] for c in qualitative for a in c["required_limits"]} == {"personal_use", "noncommercial"}
    assert missing_limits(INCOMPLETE, checks, {"E1", "E2"})
    assert not missing_limits(COMPLETE, checks, {"E1", "E2"})
    assert qualitative[0]["source_unit"] == RESTRICTION + annotation


def test_repeal_is_evaluated_at_the_reference_date():
    text = RESTRICTION + "本条于2099年12月31日起废止。"
    assert applicable_units(text, ZH, as_of=date(2099, 12, 30))
    assert not applicable_units(text, ZH, as_of=date(2099, 12, 31))


@pytest.mark.parametrize("age,required", [("成年", False), ("未成年", True)])
def test_linked_purpose_respects_the_existing_age_scope(age, required):
    text = RESTRICTION + "适用于未成年旅客。"
    _, qualitative = checks_for(text, age + "非居民旅客入境中国，行李物品免税总值？")
    assert bool(qualitative) is required


@pytest.mark.parametrize("country,direction,required", [
    ("KR", "INBOUND", False), ("CN", "OUTBOUND", False),
    ("CN", "INBOUND", True), (None, None, True),
])
def test_linked_purpose_respects_country_and_direction(country, direction, required):
    _, qualitative = checks_for(RESTRICTION, metadata=document(country=country, direction=direction))
    assert bool(qualitative) is required


@pytest.mark.asyncio
async def test_repealed_link_does_not_spend_answer_repair_or_refuse():
    source, restriction = pair()
    restriction = restriction.model_copy(update={"text": RESTRICTION + "本条已废止。"})
    llm = AuditOmissionLLM(INCOMPLETE, INCOMPLETE)
    deps = dependencies(llm, [[source_hit(source), source_hit(restriction)]])
    result = await agent_answer(ZH, "repealed-link",
                                conditions={"destination_country": "CN", "direction": "INBOUND"}, **deps)
    assert result.response.status == ChatStatus.ANSWERED
    assert result.response.answer == INCOMPLETE
    assert len([c for c in llm.calls if c["task"] == "generate_answer"]) == 1
    assert result.state.retrieval_count == 1 and result.state.clarification_count == 0
    assert len(result.response.citations) == 1 and result.response.citations[0].quote == source.text
    deps["retrieve_fn"].assert_awaited_once()
