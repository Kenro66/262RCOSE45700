"""Finite purpose vocabulary, independent polarity and source-bound obligations."""
import pytest

from app.qa.agent.completeness import _purpose_names, missing_limits


@pytest.mark.parametrize("text", [
    "仅限于个人自用", "只限本人使用", "限于个人使用",
    "개인 자용으로 제한되며", "개인 자가 사용으로 한정됩니다",
    "자가 사용 목적으로만 허용됩니다", "본인이 직접 사용하는 용도로만 한정됩니다",
    "개인용으로만 사용해야 합니다", "개인의 소비 용도로 제한된다",
])
def test_personal_use_forms_remain_separate_from_noncommercial(text):
    assert set(_purpose_names(text.replace(" ", ""))) == {"personal_use"}


@pytest.mark.parametrize("text", [
    "不得用于商业用途", "禁止商业用途", "仅限非商业用途",
    "상업적 용도로 사용할 수 없습니다", "상업 목적으로 사용해서는 안 됩니다",
    "상업용 사용 금지", "비상업적 용도로만 허용됩니다",
])
def test_noncommercial_does_not_imply_personal_use(text):
    assert set(_purpose_names(text.replace(" ", ""))) == {"noncommercial"}


@pytest.mark.parametrize("text", [
    "个人使用", "可以用于商业用途", "不限于个人自用", "并非仅限个人自用",
    "无需仅限个人自用", "不是不得用于商业用途",
    "개인 자용으로 제한되지 않습니다", "자가 사용으로 한정하지 않는다",
    "개인용으로 제한할 필요가 없습니다", "상업적 용도로 사용할 수 있습니다",
    "상업적 용도로 사용할 수 없는 것은 아닙니다",
])
def test_negated_or_unrestricted_use_never_satisfies_an_obligation(text):
    assert _purpose_names(text.replace(" ", "")) == []


def ledger():
    return [{"chunk_id": "source", "evidence_id": "E6", "required_limits": [
        {"kind": "condition", "name": "personal_use"},
        {"kind": "condition", "name": "noncommercial"}]}]


@pytest.mark.parametrize("answer", [
    "개인 자용으로 제한되며 상업적 용도로 사용할 수 없습니다.[E6]",
    "仅限本人使用，상업 목적으로 사용해서는 안 됩니다.[E6]",
    "개인용으로만 사용해야 합니다，不得用于商业用途。[E6]",
])
def test_bilingual_and_mixed_complete_conditions_pass(answer):
    assert not missing_limits(answer, ledger(), {"E6"})


@pytest.mark.parametrize("answer", [
    "개인 자용으로 제한됩니다.[E6]", "不得用于商业用途。[E6]",
    "개인 자용으로 제한되며 상업적 용도로 사용할 수 있습니다.[E6]",
    "개인 자용으로 제한되며 상업적 용도로 사용할 수 없습니다.[E99]",
    "仅限个人自用，不得用于商业用途。[E6]可以用于商业用途。[E6]",
])
def test_missing_opposite_or_invalid_source_never_passes(answer):
    assert missing_limits(answer, ledger(), {"E6"})
