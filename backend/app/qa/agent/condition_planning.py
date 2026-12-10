"""Source-grounded prerequisites for the single personal clarification round.

No legal threshold is inferred here. Literal branches in candidate sources tell
us which user facts can change a tobacco/alcohol eligibility answer. The normal
evidence/applicability decisions still decide the governing rule and answer.
"""

import re

from .conditions import border_classification_question, has_value, personal_policy_question
from .state import ClarificationQuestion


def source_condition_questions(question: str, known: dict, evidence) -> list[ClarificationQuestion]:
    if not personal_policy_question(question):
        return []
    all_text = '\n'.join(e.hit.text for e in evidence)
    if border_classification_question(question) and re.search(r'(?:海关批准|获准)[^。]{0,25}离开海关监管区', all_text):
        field = 'authorized_to_leave_customs_control_area'
        return [] if has_value(known.get(field)) else [ClarificationQuestion(
            field=field, question='海关是否已经批准您在转机期间离开海关监管区？', type='text', options=[])]
    topic = re.search(r'香烟|雪茄|烟丝|烟草|电子烟|담배|시가|주류|술|酒精饮料|酒类', question)
    if topic is None:
        return []
    tobacco = bool(re.search(r'香烟|雪茄|烟丝|烟草|电子烟|담배|시가', question))
    group = r'香烟|雪茄|烟丝|烟草|电子烟|담배|시가' if tobacco else r'酒精饮料|酒类|주류|술'
    text = '\n'.join(e.hit.text for e in evidence if re.search(group, e.hit.text))
    ko = bool(re.search(r'[가-힣]', question))
    requirements = (
        ('age', r'不满[^。\n]{0,20}(?:周岁|岁)|만\s*\d+\s*세\s*미만',
         '实际年龄是多少？' if not ko else '실제 나이를 알려 주세요.'),
        ('frequent_traveler', r'经常出入境人员|빈번한\s*출입국|자주\s*출입국',
         '您是否属于经常出入境人员？' if not ko else '빈번하게 출입국하는 여행자에 해당하시나요?'),
        ('departure_region', r'其中[^。]{0,60}(?:香港|澳门)',
         '请说明出发的国家或地区，以判断是否适用地区例外。' if not ko else '지역별 예외 확인을 위해 출발 국가 또는 지역을 알려 주세요.'),
        ('is_professional_crew', r'승무원[^。]{0,100}면세|면세[^。]{0,100}승무원|乘务员[^。]{0,80}免税',
         '您是否为交通工具乘务员？' if not ko else '항공기 또는 선박의 승무원이신가요?'),
    )
    return [ClarificationQuestion(field=field, question=prompt, type='text', options=[])
            for field, pattern, prompt in requirements
            if not has_value(known.get(field)) and re.search(pattern, text)]


def same_prerequisite(left: ClarificationQuestion, right: ClarificationQuestion) -> bool:
    groups = ({'departure_region', 'origin_region'}, {'crew', 'is_professional_crew'},
              {'frequent_traveler', 'is_frequent_traveler'})
    if left.field == right.field or any({left.field, right.field} <= group for group in groups):
        return True
    if left.field == 'frequent_traveler' and right.field == 'traveler_status':
        return any(re.search(r'FREQUENT|经常|빈번', option, re.I) for option in right.options)
    return False
