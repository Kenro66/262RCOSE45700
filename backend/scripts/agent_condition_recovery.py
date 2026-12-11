"""Diagnostic adapter extension: recover only explicit original-question facts.

Frozen V5 mapping, holds, dataset and scores are unchanged. Use this same adapter
for both sides of a new paired experiment; do not relabel it as the old run.
"""

from copy import deepcopy
import re

from app.qa.agent.conditions import confirmed_conditions

VERSION = "explicit-question-recovery-20261210-v2"
ROLE_OPTIONS = {
    'RESIDENT_TRAVELER': {'resident', 'resident_traveler', '居民旅客', '进境居民旅客', '거주자여행자'},
    'NON_RESIDENT_TRAVELER': {'non_resident', 'non_resident_traveler', '非居民旅客', '进境非居民旅客', '비거주자여행자'},
    'GENERAL_TRAVELER': {'general_traveler', '普通旅客', '一般旅客', '일반여행자'},
    'FREQUENT_TRAVELER': {'frequent_traveler', '经常出入境人员', '자주출입국하는여행자'},
}


def exact_role_option(field, value, options):
    if field not in {'resident_status', 'traveler_status'}:
        return None
    canonical = [key for key, aliases in ROLE_OPTIONS.items()
                 if value == key or re.sub(r'\s+', '', value).casefold() in aliases]
    if len(canonical) != 1:
        return None
    matches = [option for option in options if re.sub(r'\s+', '', option).casefold() in ROLE_OPTIONS[canonical[0]]]
    return matches[0] if len(matches) == 1 else None


def exact_region_option(field, value, options):
    if field not in {'departure_region', 'origin_region'}:
        return None
    region = {'HK': 'HK_MO', 'MO': 'HK_MO', 'KR': 'OTHER', 'JP': 'OTHER', 'US': 'OTHER',
              'GB': 'OTHER', 'FR': 'OTHER', 'CA': 'OTHER', 'AU': 'OTHER'}.get(value)
    return region if region is not None and options.count(region) == 1 else None


def literal_reply_fact(field, prompt, sources):
    """Return a verbatim answer span, never infer legal identity from occupation."""
    patterns = []
    if field == 'traveler_status':
        if re.search(r'乘务员|机组|승무원', prompt):
            patterns = [r'不是(?:航空器|船舶|飞机|船上)?(?:乘务员|机组人员)', r'非乘务员',
                        r'(?:항공기나\s*선박의\s*)?승무원(?:이|은)?\s*아닙니다']
        elif re.search(r'居民|거주', prompt):
            patterns = [r'非居民旅客|(?<!非)居民旅客|비거주자\s*여행자|(?<!비)거주자\s*여행자']
        else:
            patterns = [r'(?<!非)(?<!不是)(?:经常出入境人员|一般旅客|普通旅客|일반\s*여행자)']
    if field == 'item_name':
        patterns = [r'普通香烟|雪茄|细切烟丝|烟丝|향수|香水|일반\s*담배|시가|각련']
    found = []
    for origin, text in sources:
        if field == 'traveler_status' and (origin != 'turn2.user_reply' or re.search(r'是否|是不是|吗|인가|인지|[？?]', text)):
            continue
        for pattern in patterns:
            for match in re.finditer(pattern, text):
                found.append((match[0], origin, text))
    if len({item[0] for item in found}) != 1:
        return None
    return found[0] if found else None


def recover_mapping(case, clarification, original_map, *, fact_reader=confirmed_conditions):
    mapped, audit = original_map(case, clarification)
    audit = deepcopy(audit)
    audit['recovery_adapter_version'] = VERSION
    if mapped is not None:
        return mapped, audit
    questions = clarification.get('questions') if isinstance(clarification, dict) else None
    if not isinstance(questions, list) or not questions:
        return None, audit
    # Validate the complete request with the frozen mapper before recovering any
    # field. Semantic holds, malformed fields/options and ambiguity stay blocked.
    blocked = audit.get('unmapped', [])
    recoverable = {'NO_UNIQUE_REVIEWED_FACT', 'ALIAS_TEXT_SEMANTICS_UNCONFIRMED', 'NO_UNIQUE_EXACT_OPTION'}
    if not blocked or any(b.get('reason') not in recoverable for b in blocked):
        return None, audit
    original = fact_reader(case['question'], {})
    facts = dict(original)
    # The original mapper already validates provenance for these supplemental
    # facts. Do not inspect gold answers, evidence or expected outcomes.
    import issue48_formal_preflight as pre
    reviewed = pre.candidate_facts(case)
    texts = [('question', case['question'])]
    reply = case.get('two_turn_gold', {}).get('turn2', {}).get('user_reply')
    if isinstance(reply, str) and reply.strip():
        texts.append(('turn2.user_reply', reply))
    fact_sources = {key: ('question', case['question']) for key in original}
    for q in questions:
        field = q['field']
        if field in facts:
            continue
        keys = [k for k in (field,) + pre.ALIASES.get(field, ()) if k in reviewed]
        extra_aliases = {'origin_region': 'departure_region', 'is_frequent_traveler': 'frequent_traveler',
                         'is_crew': 'crew', 'is_professional_crew': 'crew'}
        if not keys and extra_aliases.get(field) in reviewed:
            key = extra_aliases[field]
            if field != 'is_professional_crew' or reviewed[key]['value'] == 'false':
                keys = [key]
        if len(keys) == 1:
            facts[field] = reviewed[keys[0]]['value']
            fact_sources[field] = (reviewed[keys[0]]['source'], reviewed[keys[0]]['source_text'])
    values = {}
    decisions = []
    for q in questions:
        field = q['field']
        value = facts.get(field)
        own_block = next((b for b in blocked if b.get('field') == field), None)
        literal_recovery = False
        if own_block and own_block['reason'] == 'NO_UNIQUE_REVIEWED_FACT' and value is None:
            literal = literal_reply_fact(field, q['question'], texts)
            if literal is not None:
                value, origin, source_text = literal
                fact_sources[field] = (origin, source_text)
                literal_recovery = True
        if own_block and own_block['reason'] == 'ALIAS_TEXT_SEMANTICS_UNCONFIRMED':
            literal = literal_reply_fact(field, q['question'], texts)
            if literal is None:
                return None, audit
            value, origin, source_text = literal
            fact_sources[field] = (origin, source_text)
        if not isinstance(value, str) or not value.strip():
            return None, audit
        if q['type'] == 'select' and q['options'].count(value) != 1:
            option = exact_role_option(field, value, q['options']) or exact_region_option(field, value, q['options'])
            if option is None:
                return None, audit
            value = option
        if own_block and field not in original and field not in fact_sources and not literal_recovery:
            return None, audit
        values[field] = value
        decisions.append({'field': field, 'value': value,
                          'source': fact_sources[field][0], 'source_text': fact_sources[field][1]})
    audit.update(status='MAPPED', mapped_conditions=values, decisions=decisions,
                 unmapped=[], reason=None, source='explicit_question_and_reviewed_user_facts')
    return values, audit
