"""Issue #48 comment 6966737991: new fields and read-only legacy access.

Only explicit country/border relations are read from questions. Persisted values
are never rewritten; ambiguous travel plans are left to the existing decision.
"""

import re
from typing import Any

from .state import ClarificationQuestion
from .policy_scope import normalize_korean_border_regions

CORE_FIELDS = ("destination_country", "direction", "item_name", "quantity", "age", "traveler_status")
NEW_FIELD_PATTERN = r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$"
# Reject these *new* synonyms. country/jurisdiction are ambiguous in old states.
CORE_ALIASES = {"travel_direction", "country", "jurisdiction"}
CORE_OPTIONS = {"destination_country": {"CN", "KR"}, "direction": {"INBOUND", "OUTBOUND"}}


class ConditionConflict(ValueError):
    def __init__(self, field: str):
        self.field = field
        super().__init__(f"Conflicting canonical and legacy condition: {field}")


def has_value(value: Any) -> bool:
    return bool(value.strip()) if isinstance(value, str) else value not in (None, [])


def _value(field: str, value: Any) -> Any:
    if not isinstance(value, str):
        return value
    text = value.strip()
    if field == "direction":
        return {"INBOUND": "INBOUND", "OUTBOUND": "OUTBOUND", "입국": "INBOUND", "출국": "OUTBOUND",
                "入境": "INBOUND", "出境": "OUTBOUND"}.get(text.upper(), value)
    if field == "destination_country":
        return {"CN": "CN", "KR": "KR", "中国": "CN", "韩国": "KR", "중국": "CN", "한국": "KR"}.get(text.upper(), value)
    if field == "traveler_status":
        aliases = {"resident": "居民旅客", "resident_traveler": "居民旅客",
                   "non_resident": "非居民旅客", "non_resident_traveler": "非居民旅客",
                   "general_traveler": "一般旅客", "frequent_traveler": "经常出入境人员"}
        if text.casefold() in aliases:
            return aliases[text.casefold()]
        return {"普通旅客": "一般旅客", "一般旅客": "一般旅客", "일반 여행자": "一般旅客",
                "居民旅客": "居民旅客", "거주자 여행자": "居民旅客",
                "非居民旅客": "非居民旅客", "비거주자 여행자": "非居民旅客",
                "经常出入境人员": "经常出入境人员", "자주 출입국하는 여행자": "经常出入境人员"}.get(text, value)
    return value


def condition_view(raw: dict[str, Any]) -> dict[str, Any]:
    """Read clear legacy direction semantics; never infer country from nationality."""
    view = {key: _value(key, value) for key, value in raw.items()}
    legacy = raw.get("travel_direction")
    if has_value(legacy):
        legacy = _value("direction", legacy)
        if legacy not in ("INBOUND", "OUTBOUND"):
            return view  # e.g. "return home" has no unambiguous policy direction.
        if has_value(view.get("direction")) and view["direction"] != legacy:
            raise ConditionConflict("direction")
        view["direction"] = legacy
    return view


def _direction_without_country(question: str, directions: set[str]) -> dict[str, str]:
    """Read an affirmative carrying action, not a route or a shop's name.

    Called only after the shared ambiguity guards and with no full scope pair.
    This deliberately returns no country, including when nationality is stated.
    """
    if len(directions) != 1 or not re.search(r"海关|通关|申报|免税|限额|限量|额度|规定|세관|통관|신고|면세|한도|규정", question):
        return {}
    if re.search(r"(?:去|到|往|向|赴).{0,12}(?:携带|带着)|(?:으로|로).{0,20}(?:휴대|가지고)", question):
        return {}  # A leg toward a destination does not identify the policy direction.
    targets = re.findall(r"([\u4e00-\u9fff]{2,8})(?:海关|政策)|([가-힣]{2,8})\s*(?:세관|정책)", question)
    if len({a or b for a, b in targets}) > 1:
        return {}
    for match in re.finditer(r"(?:携带|带着)([^，。！？；;\n]{1,24}?)(?:入境|出境)(?!免税店|商店)", question):
        if not re.search(r"去|到|往|向|赴|飞|转机|中转|离开|返回", match[1]):
            return {"direction": next(iter(directions))}
    if re.search(r"(?:入境|出境)(?:时|前|后|期间)?\s*(?:携带|带着)|"
                 r"(?:휴대(?:하여|하고|해서|한\s*채)|가지고)\s*(?:입국|출국)(?!장)", question):
        return {"direction": next(iter(directions))}
    return {}


def explicit_question_scope(question: str) -> dict[str, str]:
    """Conservative bilingual relations, not a country-keyword detector.

    No inference for negation, alternatives, quotes, or more than one scope.
    Unsupported grammar intentionally produces no facts rather than a guess.
    """
    question = normalize_korean_border_regions(question)
    if re.search(r"不是|并非|不会|没有|不确定|可能|也许|或者|还是|或|不要|请勿|禁止|不得|并未|无需|无须|不必|不.{0,12}[入出]境|"
                 r"(?:无需|无须|不必|禁止|不得|并未).{0,12}[入出]境|未[入出]境|"
                 r"(?:안|못)\s*(?:입국|출국)|(?:입국|출국)(?:은|는|을|를|이|하[지려]?)?\s*(?:안|못)\s*(?:하|해|했|할|합|되|돼)|"
                 r"않|아니|말고|미정|모르|아마|또는|혹은|없|금지|(?:입국|출국)하지\s*마|[\"'“”「」]", question):
        return {}
    if re.search(r"出境\s*(?:去|到|前往|赴|往)|출국.*(?:으로|로)\s*(?:가|이동|향)", question):
        return {}  # A departure leg toward another country is not its policy scope.
    if comparison_policy_countries(question) or re.search(r"比较|相比|区别|分别|不同|비교|차이|"
                 r"(?:和|与|及)\s*[\u4e00-\u9fff]{2,8}(?:海关|政策|规定)|"
                 r"(?:와|과|및)\s*[가-힣]{2,8}\s*(?:세관|정책|통관)", question):
        # A shared explicit border-time policy can establish direction without
        # selecting either comparison country as the destination.
        directions = {"INBOUND" if v in ("入境", "입국") else "OUTBOUND"
                      for v in re.findall(r"入境|出境|입국|출국", question)}
        if len(directions) == 1 and re.search(
                r"(?:入境|出境)时[^。！？；\n]{0,20}(?:免税|通关|申报|限额|额度)|"
                r"(?:입국|출국)\s*시[^.!?\n]{0,20}(?:면세|통관|신고|한도)", question):
            return {"direction": next(iter(directions))}
        return {}  # Never collapse a comparison into one policy country.
    # A single-country pair must not hide another unqualified border direction.
    directions = set(re.findall(r"入境|出境|입국|출국", question))
    semantic_directions = {"INBOUND" if value in ("入境", "입국") else "OUTBOUND" for value in directions}
    if len(semantic_directions) > 1:
        return {}
    pairs = set()
    countries = {"中国": "CN", "韩国": "KR", "중국": "CN", "한국": "KR"}
    for match in re.finditer(r"(中国|韩国)\s*(入境|出境)", question):
        # “从韩国入境中国” identifies China; Korea is only the origin.
        if match[2] == "入境" and re.search(r"(?:从|由|来自|离开|自|经|经由|途经)\s*$", question[:match.start()]):
            continue
        if match[2] == "出境" and re.search(r"(?:到|去|前往|赴|往|向|至)\s*$", question[:match.start()]):
            continue
        pairs.add((countries[match[1]], "INBOUND" if match[2] == "入境" else "OUTBOUND"))
    for match in re.finditer(r"(入境|出境)\s*(中国|韩国)(?=$|[\s，。！？；：、,.!?;:]|时|的|前|后|应|要|能|可|需|有|一般|规定|政策|免税|通关)", question):
        pairs.add((countries[match[2]], "INBOUND" if match[1] == "入境" else "OUTBOUND"))
    # 에/으로/로 mark the arrival country; 에서 marks the departure country.
    for pattern, direction in ((r"(한국|중국)(?:에|으로|로)\s*입국", "INBOUND"),
                               (r"(한국|중국)에서\s*출국", "OUTBOUND"),
                               (r"(한국|중국)\s+입국", "INBOUND"),
                               (r"(한국|중국)\s+출국(?=\s*(?:규정|정책|통관|면세|시|할\s*때))", "OUTBOUND")):
        for match in re.finditer(pattern, question):
            if match.start() and re.match(r"[가-힣A-Za-z]", question[match.start() - 1]):
                continue
            pairs.add((countries[match[1]], direction))
    if len(pairs) > 1:
        return {}
    if not pairs:
        return _direction_without_country(question, semantic_directions)
    country, direction = pairs.pop()
    # An itinerary's explicit exit must not override a different policy target.
    targets = re.findall(r"(中国|韩国)\s*(?:海关|通关|政策|法规|规定|免税)|"
                         r"(한국|중국)(?:의)?\s*(?:세관|관세|통관|정책|규정|면세)", question)
    if any(countries[a or b] != country for a, b in targets):
        return {}
    return {"destination_country": country, "direction": direction}


def explicit_question_facts(question: str) -> dict[str, str]:
    """Partial applicability facts, never nationality or an assumed exact age.

    The old border parser remains conservative. These additional relations can
    establish a policy country without establishing a direction (and vice versa).
    Ambiguous/negative clauses stay with the normal condition decision.
    """
    facts = explicit_question_scope(question)
    if comparison_policy_countries(question):
        # A shared policy comparison must not acquire one country from a local
        # phrase such as 'China customs'. Preserve any explicit shared direction.
        return facts
    if re.search(r"不是|并非|不确定|可能|也许|或者|还是|或|不要|禁止|不得|没有|不会|不.{0,12}(?:进入|入境|出境)|"
                 r"不(?:属于|讨论|涉及|查询|咨询|考虑)|未(?:进入|入境|出境)|无需|无须|不必|请勿|"
                 r"아니|않|말고|미정|모르|아마|또는|혹은|금지|(?:안|못)\s*(?:입국|출국)|"
                 r"[\"'“”「」]|比较|对比|相比|区别|差异|不同|비교|차이", question):
        return facts
    # Category names describe a person, not two actual border crossings.
    border_text = re.sub(r"经常出入境人员|자주\s*출입국하는\s*(?:사람|여행자)", "旅客", question)
    directions = set(re.findall(r"入境|出境|입국|출국", border_text))
    if len({"INBOUND" if d in ("入境", "입국") else "OUTBOUND" for d in directions}) > 1:
        return facts
    mapping = {"中国": "CN", "韩国": "KR", "중국": "CN", "한국": "KR"}
    # Include other named policy targets when detecting ambiguity; never select
    # a supported country simply because another target is unsupported.
    targets = re.findall(
        r"(中国|韩国|日本|泰国|新加坡|越南)(?:的)?\s*(?:海关|税收办法|税收规定|通关政策|政策|法规|规定)"
        r"(?!(?:的)?\s*(?:人员|工作人员|官员))|"
        r"(?<![가-힣A-Za-z])(중국|한국|일본|태국|싱가포르|베트남)(?:의)?\s*(?:세관|관세|통관\s*규정|정책)"
        r"(?!(?:의)?\s*(?:직원|공무원))", question)
    countries = {a or b for a, b in targets}
    entry = re.findall(r"(?:进入|入境)\s*(中国内地|中国大陆|韩国)(?=$|[\s，。！？；、,.!?;:]|的|时|前|后|有|能|可|应|需)", border_text)
    entry_countries = {"CN" if c.startswith("中国") else "KR" for c in entry}
    if len(countries) > 1 or len(entry_countries) > 1:
        return facts
    policy = mapping.get(next(iter(countries))) if countries else None
    if entry_countries:
        country = next(iter(entry_countries))
        if (policy and policy != country) or (countries and not policy) or "出境" in directions or "출국" in directions:
            return facts
        facts.update(destination_country=country, direction="INBOUND")
    elif policy:
        # A contradictory explicit border pair must not be silently re-scoped.
        border = explicit_question_scope(border_text)
        if border.get("destination_country", policy) == policy:
            facts["destination_country"] = policy
            policy_directions = re.findall(
                r"(?:中国|韩国)(?:的)?\s*(?:海关|税收办法|政策)(?:规定)?(?:的|关于)?[，,]?\s*(入境|出境)|"
                r"(?:중국|한국)(?:의)?\s*(?:세관|정책)(?:의)?\s*(입국|출국)", border_text)
            if len(directions) == 1 and policy_directions:
                token = next(a or b for a, b in policy_directions)
                facts["direction"] = "INBOUND" if token in ("入境", "입국") else "OUTBOUND"
    # Preserve the user's category as text. This does not decide legal eligibility
    # or turn 'adult' into an age. General rule questions can use this scope.
    categories = []
    for pattern, value in (
        (r"经常出入境人员|자주\s*출입국하는\s*(?:사람|여행자)", "经常出入境人员"),
        (r"(?<!非)居民旅客|(?<!비)거주자\s*여행자", "居民旅客"),
        (r"非居民旅客|비거주자\s*여행자", "非居民旅客"),
        (r"普通旅客|一般旅客|일반\s*여행자", "一般旅客"),
    ):
        if re.search(pattern, question):
            categories.append(value)
    if len(categories) == 1 and not re.search(
            r"不是|并非|非经常|不属于|是否属于|是不是|是否\s*(?:经常出入境人员|居民旅客|非居民旅客)|아닌|아니|않|인지", question):
        facts["traveler_status"] = categories[0]
    return facts


def local_question_scope(question: str) -> dict[str, str]:
    """Read explicit border relations within their clause, not unrelated negations.

    A negative goods description must not erase an affirmative arrival. Nationality,
    an origin and a mere travel destination remain insufficient policy relations.
    Conflicting relations are left unresolved; no value is chosen by order.
    """
    question = normalize_korean_border_regions(question)
    mapping = {"中国": "CN", "韩国": "KR", "한국": "KR", "중국": "CN"}
    pairs: set[tuple[str, str]] = set()
    for clause in re.split(r"[，。！？；;!?\n]", question):
        if re.search(r"不是|并非|不确定|可能|也许|未(?:进入|入境|出境)|"
                     r"不.{0,8}(?:入境|出境)|아니|않|말고|미정|모르|아마|또는|혹은|"
                     r"(?:안|못)\s*(?:입국|출국)", clause):
            continue
        if re.search(r"(?:入境|进境|出境)\s*(?:还是|或|或者)\s*(?:入境|进境|出境)|"
                     r"(?:还是|或者|或)\s*(?:去|到|入境|出境|进入)?\s*(?:中国|韩国|日本|美国)|"
                     r"(?:또는|혹은)\s*(?:한국|중국|일본|미국)", clause):
            continue
        for match in re.finditer(r"(?:入境|进境|进入)\s*(中国(?:内地|大陆)?|韩国)", clause):
            country = "中国" if match[1].startswith("中国") else match[1]
            pairs.add((mapping[country], "INBOUND"))
        for match in re.finditer(r"(中国|韩国)《(进境|出境)[^》]+》", clause):
            pairs.add((mapping[match[1]], "INBOUND" if match[2] == "进境" else "OUTBOUND"))
        for match in re.finditer(r"(中国|韩国)(?:的)?\s*(?:海关(?:规定)?[，,]?\s*)?(入境|进境|出境)", clause):
            if re.search(r"(?:从|由|来自|离开|自|经|经由|途经)\s*$", clause[:match.start()]):
                continue
            pairs.add((mapping[match[1]], "OUTBOUND" if match[2] == "出境" else "INBOUND"))
        # Commit to the whole particle: backtracking 에서 into 에 + 서 would
        # reinterpret the departure country as an arrival jurisdiction.
        for match in re.finditer(r"(?<![가-힣A-Za-z])(한국|중국)((?>에서|으로|에|로))\s*([^，。！？；;!?\n]{0,45}?)\b(입국|출국)", clause):
            between = match[3]
            if re.search(r"한국|중국|일본|미국|캐나다|호주|프랑스|않|아니|(?:안|못)\s*$", between):
                continue
            if re.search(r"(?:하지|하지는)\s*(?:않|못)|(?:하지\s*마)", clause[match.end():]):
                continue
            if match[2] == "에서" and match[4] != "출국":
                continue
            if match[2] != "에서" and match[4] != "입국":
                continue
            pairs.add((mapping[match[1]], "INBOUND" if match[4] == "입국" else "OUTBOUND"))
    if len(pairs) != 1:
        return {}
    country, direction = next(iter(pairs))
    return {"destination_country": country, "direction": direction}


def general_policy_question(question: str) -> bool:
    """Recognize explanation tasks; never turn a personal eligibility query into one."""
    if re.search(r"是否能|能否免税|可以免税吗|적용받을\s*수|면세받을\s*수", question):
        return False
    transfer = comparison_policy_countries(question) and re.search(
        r"套用|用作|是否因此|意味着|因此就|그대로.*적용|대신", question)
    if personal_policy_question(question) and not transfer:
        return False
    if transfer:
        return True
    return bool(re.search(r"定义|指什么|是什么|哪些|谁是|如何判断|如何界定|是否相同|"
                          r"完全相同|是否要求相同|解释|清单|相比|区别|分别|不同|多长时间|期限|何时|什么时间|套用|用作|适用范围|"
                          r"어떤\s*(?:사람|물품|정보)|무엇|정의|말하나요|뜻하나요|비교|차이|각각|기간|얼마", question))


def personal_policy_question(question: str) -> bool:
    return bool(re.search(r"我|(?:^|[，。；;\s])本人|(?<![가-힣])(?:저는|제가|나는|내가|제\s+(?!\d)|내\s)", question))


def border_classification_question(question: str) -> bool:
    return bool(re.search(r'过境|转机|환승', question) and re.search(
        r'(?:算|当作|视为|作为)[^。？?]{0,12}(?:进境|入境)|입국자[^.?]{0,15}(?:간주|해당)', question))


def explicit_user_qualifiers(question: str) -> dict[str, str]:
    """Independent negative facts, without turning them into a legal category."""
    result = {}
    if re.search(r'非经常出入境|(?<!是)不是经常出入境', question):
        result['frequent_traveler'] = 'false'
    if re.search(r'非乘务员|(?<!是)不是乘务员|승무원(?:이|은)?\s*아닙니다', question):
        result['crew'] = result['is_professional_crew'] = 'false'
    return result


def policy_question_country(question: str) -> str | None:
    """A named policy title/authority identifies jurisdiction, never nationality."""
    if re.search(r"不是|并非|不咨询|不讨论|不涉及|아니|말고|미정|모르", question):
        return None
    names = re.findall(r"(中国|韩国)(?:的)?\s*(?:《[^》]+》|海关(?!工作人员|人员|官员)|机场[^，。]{0,8}过境|(?:进出境|进境|出境)(?:物品|行李|人员|旅客))|"
                       r"(?<![가-힣A-Za-z])(한국|중국)(?:의)?\s*(?:세관(?!\s*(?:직원|공무원))|휴대품\s*통관|국제무역[기선])", question)
    countries = {"CN" if (a or b) in ("中国", "중국") else "KR" for a, b in names}
    return next(iter(countries)) if len(countries) == 1 else None


def complete_scope_questions(questions: list[ClarificationQuestion], known: dict[str, Any],
                             question: str) -> list[ClarificationQuestion]:
    """Collect an unresolved scope pair in one round, only if scope was requested.

    Do not impose a direction on general rules that the decision can explain
    conditionally, or collapse bilateral policy comparisons into one country.
    """
    fields = {q.field for q in questions}
    if not fields.intersection(CORE_OPTIONS) or comparison_policy_countries(question) or border_classification_question(question):
        return questions
    result = list(questions)
    ko = bool(re.search(r"[가-힣]", question))
    for field, prompt, options in (
        ("destination_country", "어느 국가의 세관 규정인가요?" if ko else "请确认适用的海关政策国家。", ["CN", "KR"]),
        ("direction", "입국 또는 출국 중 어느 규정인가요?" if ko else "请确认查询入境还是出境规定。", ["INBOUND", "OUTBOUND"]),
    ):
        if field not in fields and not has_value(known.get(field)):
            result.append(ClarificationQuestion(field=field, question=prompt, type="select", options=options))
    return result


def confirmed_conditions(question: str, raw: dict[str, Any]) -> dict[str, Any]:
    """Combine clear user facts in a view, without changing State/HTTP values."""
    view = condition_view(raw)
    facts = explicit_question_facts(question)
    actual_ages = re.findall(r'(?:我|本人)(?:今年)?\s*(\d+)\s*(?:周岁|岁)|'
                            r'(?:저는|제가|나는)\s*(?:만\s*)?(\d+)\s*세', question)
    ages = {a or b for a, b in actual_ages}
    if len(ages) == 1:
        facts['age'] = next(iter(ages))
    if not comparison_policy_countries(question):
        local = local_question_scope(question)
        country = policy_question_country(question)
        if local and (country is None or country == local["destination_country"]):
            facts.update(local)
        elif country and not local:
            facts.setdefault("destination_country", country)
    # Preserve explicit product names as user text, not guessed legal subtypes.
    # Multiple named products require the model's normal scope decision.
    items = re.findall(r"电子烟烟具|电子烟烟弹|전자담배\s*기기|전자담배\s*카트리지|"
                       r"烟液|액상|普通香烟|雪茄|烟丝|향수|香水|蜂蜜|꿀|茶叶|찻잎", question)
    if len(set(items)) == 1:
        facts["item_name"] = items[0]
    for field, value in facts.items():
        if has_value(view.get(field)) and view[field] != value:
            if field == 'item_name' and {view[field], value} <= {'香水', '향수', 'perfume'}:
                continue  # Same named item in another language, not a new fact.
            raise ConditionConflict(field)
        view[field] = value
    return view


def outside_supported_policy(view: dict[str, Any]) -> bool:
    country = view.get("destination_country")
    return has_value(country) and country not in ("CN", "KR")


def comparison_policy_countries(question: str) -> tuple[str, ...]:
    """Recognize explicit bilateral policy comparison, never a mere journey."""
    if re.search(r"不比较|不要比较|不讨论|不是|并非|不涉及|仅问|只问|只咨询|비교하지|아닌|아니라", question):
        return ()
    if not re.search(r"比较|对比|相比|区别|差异|不同|不一样|是否相同|哪一套|分别|套用|用作|是否因此|意味着|因此就|"
                     r"비교|차이|다른|달라|같은|각각|그대로.*적용|대신|compare|difference", question, re.I):
        return ()
    borders = re.findall(r'(中国|韩国)\s*(?:入境|出境)|'
                         r'(중국|한국)(?:에|에서)?\s*(?:입국|출국)', question)
    if (re.search(r'比较|对比|相比|区别|差异|套用|用作|是否因此|意味着|因此就|비교|차이|그대로.*적용|대신|compare|difference', question, re.I)
            and {('CN' if (a or b) in ('中国', '중국') else 'KR') for a, b in borders} == {'CN', 'KR'}):
        return ('CN', 'KR')
    policy = r"资料|政策|规定|法规|海关|通关|免税|자료|정책|규정|세관|통관|면세"
    if re.search(r"中韩\s*(?:" + policy + r")", question):
        return ("CN", "KR")
    qualifier = (r"(?:的|의)?\s*(?:普通旅客|一般旅客|旅客|일반\s*여행자|여행자)?\s*"
                 r"(?:(?:入境|出境|입국|출국)\s*(?:时|시)?\s*(?:的|의)?\s*)?")
    references = set(re.findall(r"(中国|韩国|중국|한국)" + qualifier + r"(?:" + policy + r")", question))
    pair = re.search(r"(中国|韩国|중국|한국)(?:的|의)?\s*(?:(?:" + policy + r")\s*)?(?:和|与|及|跟|、|以及|와|과|및)\s*"
                     r"(中国|韩国|중국|한국)" + qualifier + r"(?:" + policy + r")", question)
    if pair:
        references.update(pair.groups())
    countries = {"CN" if name in ("中国", "중국") else "KR" for name in references}
    return ("CN", "KR") if countries == {"CN", "KR"} else ()


def retrieval_policy_scope(question: str, raw: dict[str, Any]) -> dict[str, str] | None:
    """Optional narrowing only; never convert an ambiguous itinerary into scope."""
    if comparison_policy_countries(question):
        return None
    try:
        known = confirmed_conditions(question, raw)
    except ConditionConflict:
        return None  # The existing condition node owns the safe refusal.
    country = known.get("destination_country")
    if country not in ("CN", "KR"):
        return None
    if re.search(r"比较|相比|区别|差异|分别|两国|中韩|不同|或|还是|不确定|可能|并非|不是|不.{0,12}[入出]境|"
                 r"비교|차이|각각|양국|또는|혹은|아니|않|모르|(?:안|못)\s*(?:입국|출국)|"
                 r"(?:입국|출국)\s*(?:안|못)|compare|difference|both|[\"“”「」]", question, re.I):
        return None
    if re.search(r"(中国|韩国|중국|한국|\bCN\b|\bKR\b)\s*(?:资料|规定|政策|法规|海关|자료|규정|정책|세관)?\s*"
                 r"(?:和|与|及|、|跟|/|以及|와|과|및|and)\s*"
                 r"(?:中国|韩国|중국|한국|\bCN\b|\bKR\b)", question, re.I):
        return None
    directions = {"INBOUND" if v in ("入境", "입국") else "OUTBOUND"
                  for v in re.findall(r"入境|出境|입국|출국", question)}
    if len(directions) > 1:
        return None
    # Multiple country names alone may describe an origin/destination journey.
    # Only explicit policy/border relations can disqualify a single-country view.
    targets = re.finditer(r"(中国|韩国|日本|泰国|新加坡|越南)\s*(?:海关|政策|法规|通关|入境|出境)|"
                          r"(?:入境|出境)\s*(中国|韩国|日本|泰国|新加坡|越南)|"
                          r"(중국|한국|일본|태국|싱가포르|베트남)(?:의)?\s*(?:세관|정책|규정|통관)|"
                          r"(중국|한국|일본|태국|싱가포르|베트남)(?:에|으로|로)\s*입국", question)
    mapping = {"中国": "CN", "韩国": "KR", "중국": "CN", "한국": "KR"}
    for match in targets:
        if (match[1] and match[0].endswith("入境")
                and re.search(r"(?:从|由|来自|离开|自|经|经由|途经)\s*$", question[:match.start()])):
            continue  # Origin is not a second policy target.
        if mapping.get(next(value for value in match.groups() if value)) != country:
            return None
    scope = {"destination_country": country}
    if known.get("direction") in ("INBOUND", "OUTBOUND"):
        scope["direction"] = known["direction"]
    return scope


def normalize_condition_format(payload: Any) -> Any:
    """Repair only an optionless dynamic select in freshly generated JSON.

    There are no choices to invent or expand: retain the exact factual question
    as text. Core fields, aliases and malformed data still face strict validation.
    Never apply this to user conditions, persisted state or the public contract.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("missing_conditions"), list):
        return payload
    questions = []
    for question in payload["missing_conditions"]:
        if isinstance(question, dict):
            field = question.get("field")
            if (isinstance(field, str) and re.fullmatch(NEW_FIELD_PATTERN, field)
                    and field not in CORE_FIELDS and field not in CORE_ALIASES
                    and question.get("type") == "select" and question.get("options") == []):
                question = {**question, "type": "text"}
        questions.append(question)
    return {**payload, "missing_conditions": questions}


def validate_new_questions(questions: list[ClarificationQuestion]) -> None:
    """Only validate newly generated questions, not restored legacy clarification."""
    seen = set()
    for question in questions:
        field = question.field
        if re.fullmatch(NEW_FIELD_PATTERN, field) is None or field in CORE_ALIASES:
            raise ValueError("New clarification must use snake_case and canonical core fields")
        if field in seen:
            raise ValueError("Duplicate new clarification field")
        seen.add(field)
        if question.type == "text" and question.options:
            raise ValueError("New text clarification must use empty options")
        if question.type == "select" and field in CORE_OPTIONS:
            if len(question.options) != len(CORE_OPTIONS[field]) or set(question.options) != CORE_OPTIONS[field]:
                raise ValueError("New core clarification options must use canonical codes")
