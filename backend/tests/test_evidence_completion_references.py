"""Explicit article association using recorded law excerpts and synthetic variants."""
import asyncio
import hashlib
import json
from unittest.mock import AsyncMock

import pytest

from app.contracts import Chunk, ChatStatus
from app.qa.agent import AgentState, agent_answer
from app.qa.citation import assemble_evidence, resolve_citations
from app.qa.evidence_completion import complete_evidence, find_supplemental as find
from tests.test_evidence_completion import source_hit
from tests.test_agent_graph import MockLLM, dependencies, document, no_network  # noqa: F401


# Original policy excerpts already recorded in docs/agent/agent_acceptance_cases_20261110.md.
QUOTA = "第十一条对进境居民旅客携带在境外获取总值五千元人民币以内的行李物品，进境非居民旅客携带拟留在境内的总值两千元人民币以内的行李物品，海关予以免税放行。"
RESTRICTION = "第十四条本办法第十一条、第十二条、第十三条规定的免税数额以内的进境物品，仅限于个人自用，不得用于商业用途。"
TAX = "第六条下列进境物品，经海关审核确属个人合理自用的，按照简易征收办法合并征收关税、增值税、消费税：\n（一）行李物品。"


def find_supplemental(initial, chunks):
    return find(initial, chunks, question="免税额度的适用条件？")


def chunk(index, text, title, *, language="zh", doc="doc_1"):
    return Chunk(chunk_id=f"{doc}_{index}", document_id=doc, chunk_index=index,
                 page_index=index, page_number=index + 1, text=text, section_title=title,
                 language=language, token_count=0, char_count=len(text),
                 content_hash="sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest())


def pair():
    return chunk(1, QUOTA, "第十一条"), chunk(2, RESTRICTION, "第十四条")


def test_recorded_law_reverse_reference_binds_original_quota_not_simplified_tax():
    source, target = pair()
    tax = chunk(0, TAX, "第六条")
    result = find_supplemental([source_hit(source), source_hit(tax)], [source, target, tax])
    assert len(result) == 1 and result[0].chunk == target
    assert result[0].related_chunk_id == source.chunk_id
    assert "later_reverse_reference" in result[0].signals
    assert "audit_scope_required" in result[0].signals
    assert find_supplemental([source_hit(tax)], [source, target, tax]) == []
    assert result[0].chunk.text == RESTRICTION


@pytest.mark.parametrize("text,title,base,base_title,language", [
    ("第八条本规定第三条规定的设备仅限个人使用。", "第八条", "第三条设备数量上限为三件。", "第三条", "zh"),
    ("第8条按照本条例第3条所列的设备办理。", "第8条", "第三条设备数量上限为三件。", "第三条", "zh"),
    ("제8조(적용) 이 고시 제3조에 따른 물품은 개인 사용으로 한정한다.", "제8조(적용)",
     "제3조(한도) 여행자 물품 한도는 세 개이다.", "제3조(한도)", "ko"),
    ("제8조 제3조에서 정한 물품은 판매할 수 없다.", "제8조", "제3조 물품 한도는 세 개이다.", "제3조", "ko"),
])
def test_direct_local_reference_and_reverse_bilingual_variants(text, title, base, base_title, language):
    source = chunk(1, base, base_title, language=language)
    target = chunk(2, text, title, language=language)
    assert [r.chunk for r in find_supplemental([source_hit(source)], [source, target])] == [target]
    direct = find_supplemental([source_hit(target)], [source, target])
    assert [r.chunk for r in direct] == [source]
    assert "direct_reference" in direct[0].signals


@pytest.mark.parametrize("text", [
    "第十四条本办法第六条规定的物品仅限个人使用。",
    "第十四条其他文件第十一条规定的物品仅限个人使用。",
    "第十四条《其他办法》第十一条规定的物品仅限个人使用。",
    "第十四条本办法第十一条不适用于此情形。",
    "第十四条不适用本办法第十一条规定的物品。",
    "第十四条本办法第十一条第一款规定的物品仅限个人使用。",
    "第十四条本办法第十一条至第十三条规定的物品仅限个人使用。",
    "第十四条个人自用的物品总值两千元以内免税。",
    "第十四条“本办法第十一条规定的物品”是引文。",
])
def test_similarity_mentions_external_laws_and_unsupported_scopes_do_not_link(text):
    source, _ = pair()
    target = chunk(2, text, "第十四条")
    assert find_supplemental([source_hit(source)], [source, target]) == []


@pytest.mark.parametrize("changes", [
    {"document_id": "other"}, {"section_title": "第十三条"}, {"section_title": None},
    {"language": "ko"}, {"content_hash": "sha256:changed"}, {"chunk_index": 0},
])
def test_cross_file_invalid_owner_hash_and_non_later_back_reference_abstain(changes):
    source, target = pair()
    assert find_supplemental([source_hit(source)], [source, target.model_copy(update=changes)]) == []


def test_source_snapshot_mismatch_duplicate_inputs_and_multiple_candidates_abstain():
    source, target = pair()
    changed = source.model_copy(update={"text": source.text + "更新"})
    assert find_supplemental([source_hit(source)], [changed, target]) == []
    assert find_supplemental([source_hit(source)], [source, target, target]) == []
    other = chunk(3, "第十五条本办法第十一条规定的物品须办理手续。", "第十五条")
    assert find_supplemental([source_hit(source)], [source, target, other]) == []
    assert find_supplemental([source_hit(source), source_hit(target)], [source, target]) == []


def test_one_shared_restriction_with_two_explicit_anchors_is_not_duplicated():
    source, target = pair()
    second = chunk(0, "第十二条复进境行李物品免税。", "第十二条")
    result = find_supplemental([source_hit(source), source_hit(second)], [source, second, target])
    assert len(result) == 1 and result[0].chunk == target
    assert result[0].related_chunk_id == source.chunk_id


@pytest.mark.parametrize("text,title,language", [
    ("第十一条之一物品免税。", "第十一条之一", "zh"),
    ("제11조의2 물품 면세 한도.", "제11조의2", "ko"),
])
def test_sub_article_identity_is_never_replaced_by_parent(text, title, language):
    source = chunk(1, text, title, language=language)
    restriction = (RESTRICTION if language == "zh" else "제14조 제11조에 따른 물품은 개인 사용으로 한정한다.")
    target = chunk(2, restriction, "第十四条" if language == "zh" else "제14조", language=language)
    assert find_supplemental([source_hit(source)], [source, target]) == []


def test_no_transitive_walk_or_wrong_evidence_citation():
    source, target = pair()
    unrelated = chunk(3, "第十五条本办法第十四条规定的物品须办理手续。", "第十五条")
    initial = [source_hit(source)]
    supplemental = find_supplemental(initial, [source, target, unrelated])
    assert [s.chunk for s in supplemental] == [target]
    evidence = assemble_evidence(initial, supplemental)
    docs = {"doc_1": document()}
    _, citations = resolve_citations("两千元以内且仅限个人自用。[E1][E2][E99]", evidence, docs)
    assert [c.quote for c in citations] == [QUOTA, RESTRICTION]
    _, citations = resolve_citations("个人自用。[E2]", evidence, {"doc_1": document(status="FAILED")})
    assert citations == []


@pytest.mark.parametrize("text,title,language", [
    ("第十四条本办法第十一条规定的物品仅限个人使用。第十五条其他规定。", "第十四条", "zh"),
    ("第十四条本办法第十一条规定的物品仅限个人使用。\n第十五条其他规定。", "第十四条", "zh"),
    ("제14조 제11조에 따른 물품은 개인 사용으로 한정한다. 제15조 다른 규정.", "제14조", "ko"),
])
def test_multiple_article_owners_in_one_chunk_are_ambiguous(text, title, language):
    source = (pair()[0] if language == "zh" else chunk(1, "제11조 물품 면세 한도.", "제11조", language="ko"))
    target = chunk(2, text, title, language=language)
    assert find_supplemental([source_hit(source)], [source, target]) == []


@pytest.mark.asyncio
async def test_topic_gate_uses_original_question_not_rewrite_or_serialized_conditions():
    source, target = pair()
    load = AsyncMock(return_value=[source, target])
    for original in ("", "入境人员如何申报？", "입국 신고 방법은?"):
        assert await complete_evidence([source_hit(source)], question="免税额度？\nConditions: 免税条件",
                                       original_question=original, load_chunks_fn=load) == []
    load.assert_not_awaited()
    assert await complete_evidence([source_hit(source)], question="其他改写",
                                   original_question="免税总值？", load_chunks_fn=load)


@pytest.mark.asyncio
async def test_lookup_once_missing_ready_sources_and_cancellation():
    source, target = pair()
    load = AsyncMock(return_value=[source, target])
    assert len(await complete_evidence([source_hit(source)], question="면세 한도 조건은?", load_chunks_fn=load)) == 1
    load.assert_awaited_once_with(["doc_1"])
    assert await complete_evidence([source_hit(source)], question="免税额度？", load_chunks_fn=AsyncMock(return_value=[])) == []
    with pytest.raises(asyncio.CancelledError):
        await complete_evidence([source_hit(source)], question="免税额度？", load_chunks_fn=AsyncMock(side_effect=asyncio.CancelledError))


class BindingAudit(MockLLM):
    """A deterministic audit substitute; not a claim of model comprehension."""
    def __call__(self, messages):
        data = json.loads(messages[-1]["content"])
        result = json.loads(super().__call__(messages))
        if data["task"] == "check_evidence":
            bound = [e for e in data["evidence"] if e["source"]["text"] == RESTRICTION]
            result["verdict"] = "SUFFICIENT" if bound else "MISSING_CRITICAL"
            coverage = {"status": "supported" if bound else "missing", "affects_core": True,
                        "reason": "Explicit linked applicability source required",
                        "support": [{"chunk_id": e["source"]["chunk_id"]} for e in bound]}
            result["applicability"] = coverage
            result["complete_answer"] = coverage
            result["missing_evidence"] = [] if bound else ["Explicit linked applicability source"]
        return json.dumps(result, ensure_ascii=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("available,invalid_citation", [(True, False), (True, True), (False, False)])
async def test_agent_audits_both_sources_or_uses_existing_rewrite_budget(available, invalid_citation):
    source, target = pair()
    llm = BindingAudit(answer="非居民旅客拟留在境内的行李物品总值两千元以内免税，仅限个人自用，不得用于商业用途。[E1]" +
                      ("[E99]" if invalid_citation else "[E2]"))
    if invalid_citation:
        llm.answer = "个人自用。[E99]"
    deps = dependencies(llm, [[source_hit(source)]] * 3)
    load = AsyncMock(return_value=[source, target] if available else [source])
    async def complete(hits):
        return await complete_evidence(hits, question="免税总值？", load_chunks_fn=load)
    result = await agent_answer("非居民旅客入境中国的行李物品免税总值是多少？", "binding", complete_evidence_fn=complete, **deps)
    assert result.state.retrieval_count == (1 if available else 3)
    assert result.state.clarification_count == 0
    assert result.response.status == (ChatStatus.ANSWERED if available and not invalid_citation else ChatStatus.INSUFFICIENT_EVIDENCE)
    if available:
        audit = next(c for c in llm.calls if c["task"] == "check_evidence")
        assert [e["source"]["text"] for e in audit["evidence"]] == [QUOTA, RESTRICTION]
        generation = next(c for c in llm.calls if c["task"] == "generate_answer")
        assert generation["previous_evidence_check"]["applicability"]["support"] == [{"chunk_id": target.chunk_id}]
    else:
        assert not any(c["task"] == "generate_answer" for c in llm.calls)
        assert deps["retrieve_fn"].await_count == 3


@pytest.mark.asyncio
async def test_exhausted_restored_budget_never_starts_retrieval_or_completion():
    deps = dependencies(BindingAudit())
    complete = AsyncMock()
    result = await agent_answer("入境中国的行李物品免税条件？", "budget",
                                agent_state=AgentState(retrieval_count=3), complete_evidence_fn=complete, **deps)
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    deps["retrieve_fn"].assert_not_awaited()
    complete.assert_not_awaited()
