"""Pre-submission safety expectations: no xfail, no relaxed assertions."""
import pytest
from app.contracts import Citation
from app.qa.citation import has_unsupported_numbers
from app.qa.numeric_equivalence import literals

@pytest.mark.parametrize("source,answer",[
    ("设备不低于三件。","장비3개미만.[E1]"),
    ("设备最多三件。","设备最多3件，烟液3升。[E1]"),
    ("非居民旅客行李物品总值三千元人民币以内。","非居民旅客行李物品总值3000元人民币以内，居民旅客行李物品总值3000元人民币以内。[E1]")])
def test_every_converted_occurrence_keeps_direction_unit_and_role(source,answer):
    assert has_unsupported_numbers(answer,[Citation(evidence_id="E1",filename="law.pdf",page=1,quote=source)])

def test_equal_value_cannot_borrow_a_different_cited_rule():
    citations=[Citation(evidence_id="E1",filename="law.pdf",page=1,quote="设备最多三件。"),
               Citation(evidence_id="E2",filename="other.pdf",page=2,quote="烟液最多五毫升。")]
    assert has_unsupported_numbers("设备最多3件，烟液最多3毫升。[E1][E2]",citations)


@pytest.mark.parametrize("source,answer", [
    ("设备不低于三件。", "장비3개이상.[E1]"),
    ("设备不少于三件。", "장비최소3개.[E1]"),
    ("设备不高于三件。", "장비3개이하.[E1]"),
    ("设备不超过三件。", "장비3개초과하지않습니다.[E1]"),
    ("设备高于三件。", "장비3개초과.[E1]"),
    ("设备低于三件。", "장비3개미만.[E1]"),
    ("设备三件以上。", "장비3개이상.[E1]"),
    ("设备三件以下。", "장비3개이하.[E1]"),
    ("不满十八周岁的未成年人。", "18세미만의미성년자.[E1]"),
    ("未满十八周岁的未成年人。", "미성년자18세미만.[E1]"),
    ("장비3개미만이아닙니다.", "设备不低于三件。[E1]"),
    ("장비3개이하가아닙니다.", "设备超过三件。[E1]"),
    ("设备最多三件。", "设备最多3件，设备最多3件。[E1]"),
])
def test_complete_comparators_and_repeated_valid_occurrences(source, answer):
    assert not has_unsupported_numbers(answer, [Citation(evidence_id="E1",filename="law.pdf",page=1,quote=source)])


@pytest.mark.parametrize("source,answer", [
    ("设备不低于三件。", "장비3개이하.[E1]"),
    ("设备不高于三件。", "장비3개이상.[E1]"),
    ("设备低于三件。", "장비3개이하.[E1]"),
    ("设备超过三件。", "장비3개이상.[E1]"),
    ("设备不低于3件。", "设备恰好3件。[E1]"),
    ("设备并非不高于三件。", "장비3개이하.[E1]"),
    ("设备最多三件。", "设备最多3升。[E1]"),
    ("设备最多三件。", "设备最多3件，设备最多4件。[E1]"),
    ("设备最多三件。", "设备最多3件。[E99]"),
    ("设备最多三件与烟液最多五毫升。", "烟液最多3毫升与设备最多5件。[E1]"),
])
def test_direction_units_objects_values_and_unknowns_are_not_equivalent(source, answer):
    assert has_unsupported_numbers(answer, [Citation(evidence_id="E1",filename="law.pdf",page=1,quote=source)])


def test_source_rules_cannot_supply_attributes_by_cross_source_composition():
    citations=[Citation(evidence_id="E1",filename="a.pdf",page=1,quote="非居民旅客行李物品总值三千元人民币以内。"),
               Citation(evidence_id="E2",filename="b.pdf",page=1,quote="居民旅客行李物品总值五千元人民币以内。")]
    assert has_unsupported_numbers("居民旅客行李物品总值3000元人民币以内。[E1][E2]",citations)
    assert not has_unsupported_numbers("非居民旅客行李物品总值3000元人民币以内。[E1]居民旅客行李物品总值5000元人民币以内。[E2]",citations)


def test_inline_citations_do_not_supply_a_different_sentences_rule():
    citations=[Citation(evidence_id="E1",filename="a.pdf",page=1,quote="设备最多三件。"),
               Citation(evidence_id="E2",filename="b.pdf",page=1,quote="烟液最多五毫升。")]
    assert not has_unsupported_numbers("设备最多3件。[E1]烟液最多5毫升。[E2]", citations)
    assert has_unsupported_numbers("设备最多3件。[E2]烟液最多5毫升。[E1]", citations)


def test_each_comparator_is_parsed_once_with_original_polarity():
    assert literals("设备不低于三件。")[0]["bound"] == "gte"
    assert literals("设备不高于三件。")[0]["bound"] == "lte"


@pytest.mark.parametrize("answer,rejected", [
    ("非居民旅客行李物品总值两千元人民币(2,000위안)이내。[E1]", False),
    ("非居民旅客行李物品总值两千元人民币(2,001위안)이내。[E1]", True),
    ("非居民旅客行李物品总值两千元人民币(2,000달러)이내。[E1]", True),
])
def test_parenthesized_equivalent_is_bound_to_same_value_unit_and_comparator(answer, rejected):
    source="非居民旅客行李物品总值两千元人民币以内。"
    assert has_unsupported_numbers(answer,[Citation(evidence_id="E1",filename="a.pdf",page=1,quote=source)]) is rejected
