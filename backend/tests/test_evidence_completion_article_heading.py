"""Independent same-article continuation cases; no formal questions or values."""
from unittest.mock import AsyncMock

import pytest

from app.contracts import Chunk
from app.qa.evidence_completion import complete_evidence, find_supplemental
from test_evidence_completion import source_hit


def sample():
    title = '제27조(신고의무)'
    def chunk(index, page, text):
        return Chunk(chunk_id=f'dev_{index}', document_id='dev', chunk_index=index,
                     page_index=page-1, page_number=page, text=text, section_title=title,
                     language='ko', token_count=0, char_count=len(text), content_hash=None)
    head = chunk(3, 8, title+' ① 다음 각 호의 물품은 신고해야 한다.\n1. 검사용 장비')
    tail = chunk(5, 9, '9. 그 밖의 물품\n② 제1항의 물품을 신고하지 않은 경우에는 별도 절차를 따른다.')
    return head, tail


@pytest.mark.asyncio
async def test_retrieved_tail_recovers_unique_same_article_heading_without_new_retrieval():
    head, tail = sample();load=AsyncMock(return_value=[head, tail])
    result=await complete_evidence([source_hit(tail)],question='한국 입국 신고 의무는?',load_chunks_fn=load)
    assert len(result)==1 and result[0].chunk==head
    assert result[0].related_chunk_id==tail.chunk_id
    load.assert_awaited_once_with(['dev'])


@pytest.mark.parametrize('change', [
    {'document_id':'other'}, {'section_title':'제28조(신고의무)'}, {'language':'zh'},
    {'chunk_index':6}, {'page_number':10,'page_index':9},
    {'text':'제28조(신고의무) ① 다른 조항입니다.'},
])
def test_heading_never_crosses_document_article_language_or_order(change):
    head,tail=sample()
    assert find_supplemental([source_hit(tail)],[head.model_copy(update=change),tail],question='신고 의무는?')==[]


def test_source_snapshot_mismatch_and_duplicate_headings_abstain():
    head,tail=sample()
    assert find_supplemental([source_hit(tail)],[head,tail.model_copy(update={'text':tail.text+'변경'})],question='신고 의무는?')==[]
    duplicate=head.model_copy(update={'chunk_id':'duplicate','chunk_index':2})
    assert find_supplemental([source_hit(tail)],[head,duplicate,tail],question='신고 의무는?')==[]


def test_unrelated_question_absent_reference_and_existing_heading_do_not_expand():
    head,tail=sample()
    assert find_supplemental([source_hit(tail)],[head,tail],question='면세 금액은?')==[]
    no_ref=tail.model_copy(update={'text':'9. 그 밖의 물품'})
    assert find_supplemental([source_hit(no_ref)],[head,no_ref],question='신고 의무는?')==[]
    assert find_supplemental([source_hit(head),source_hit(tail)],[head,tail],question='신고 의무는?')==[]
