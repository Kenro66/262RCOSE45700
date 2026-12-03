"""Source-bound limit checks, not a general legal-entailment judge.

Only unambiguous rule units and recognizable literal measures are enforced.
Original Evidence/Citation text is never changed. Unparsed semantics remain the
responsibility of the existing evidence decision, not an invented default rule.
"""

import re
import unicodedata
from decimal import Decimal
from difflib import SequenceMatcher

from ..citation import Evidence, _conclusion_units
from ..evidence_completion import _article_body, _local_references

NUMBER = r"(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百千万]+|다섯|여섯|일|이|삼|사|오|육|칠|팔|구|십|한|두|세|네)"
UNIT = {
    "毫升": "ml", "밀리리터": "ml", "ml": "ml", "升": "l", "리터": "l", "l": "l",
    "克": "g", "그램": "g", "g": "g", "千克": "kg", "킬로그램": "kg", "kg": "kg",
    "个": "count", "件": "count", "개": "count", "支": "stick", "瓶": "bottle", "병": "bottle",
    "美元": "usd", "달러": "usd", "usd": "usd", "韩元": "krw", "원": "krw", "元": "cny",
}
MEASURE = re.compile(r"(?P<value>" + NUMBER + r")\s*(?P<unit>" + "|".join(sorted(UNIT, key=len, reverse=True)) + r")", re.I)
PERIOD = {"天": "day", "日": "day", "周": "week", "星期": "week", "个月": "month", "月": "month", "年": "year",
          "일": "day", "주": "week", "개월": "month", "월": "month", "년": "year"}
FREQUENCY = re.compile(
    r"(?:每|限)?(?P<p>" + NUMBER + r")?(?P<u>星期|个月|天|日|周|月|年)(?:内|中)?"
    r"(?:最多|至多|不超过|限|仅)?(?P<c>" + NUMBER + r")(?:次|回)|"
    r"(?:매)?(?P<kp>" + NUMBER + r")?(?P<ku>개월|일|주|월|년)(?:마다|에|당)?"
    r"(?:최대|총|한도)?(?P<kc>" + NUMBER + r")(?:회|번)|"
    r"(?P<word>하루|일주일|한달)(?:에|당)?(?:최대|총)?(?P<wc>" + NUMBER + r")(?:회|번)")
STOP = {"免税", "限量", "限额", "数量", "上限", "不超过", "以下", "最多", "一般", "旅客",
        "한도", "이하", "이상", "까지", *UNIT}
EXCEPTION = re.compile(r"^(?:但是|但|除|例外|不适用|다만|단[,，:]?|제외|예외)")

# Comparison-only vocabulary: no policy amounts, frequencies or state rewrites.
ROLES = {
    "frequent_traveler": r"经常出入境(?:人员|旅客)|频繁出入境(?:人员|旅客)|빈번한출입국자|자주출입국하는(?:여행자|사람)",
    "general_traveler": r"(?:普通|一般)(?:成年)?旅客|进境旅客|일반(?:성인)?여행자",
    "non_resident_traveler": r"非居民旅客|비거주자여행자",
    "resident_traveler": r"(?<!非)居民旅客|(?<!비)거주자여행자",
    "crew": r"乘务员|机组人员|승무원",
    "other": r"其他人员|其他旅客|기타여행자",
}
SUBJECTS = {
    "device": r"设备|装置|烟具|기기|장비",
    "liquid": r"烟液|液体|액상",
    "cartridge": r"烟弹|카트리지|팟",
    "alcohol": r"酒精饮料|酒类|주류|술",
    "cash": r"现金|현금",
    "baggage": r"行李物品|휴대품|휴대물품",
    "postal": r"寄递物品|우편물",
}
ROW = re.compile(r"(?m)^[ \t]*(?:[（(]\d+[）)]|\d+\.(?!\d)|[①②③④⑤⑥⑦⑧⑨⑩])")
HEADING = re.compile(r"(?m)^[ \t]*\d+[ \t]*\r?\n[^\n，,；;。]{1,24}(?:\r?\n|$)")


def compact(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"\s+|(?<=\d),(?=\d)", "", text)


def number(text: str | None) -> str | None:
    if text is None:
        return "1"
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return format(Decimal(text).normalize(), "f")
    native = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9,
              "십": 10, "한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6}
    if text in native:
        return str(native[text])
    digits = dict(zip("零〇一二两三四五六七八九", (0, 0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9)))
    total = pending = 0
    for char in text:
        if char in digits:
            pending = digits[char]
        elif char in "十百千":
            total += (pending or 1) * {"十": 10, "百": 100, "千": 1000}[char]
            pending = 0
        else:
            return None
    return str(total + pending)


def limits(text: str) -> list[dict[str, str]]:
    normalized = compact(text)
    found = []
    for match in MEASURE.finditer(normalized):
        value = number(match["value"])
        if value is not None:
            found.append({"kind": "measure", "value": value, "unit": UNIT[match["unit"].lower()]})
    for match in FREQUENCY.finditer(normalized):
        period: str | None
        if match["word"]:
            period, unit, count = "1", {"하루": "day", "일주일": "week", "한달": "month"}[match["word"]], number(match["wc"])
        else:
            period = number(match["p"] or match["kp"])
            unit = PERIOD[match["u"] or match["ku"]]
            count = number(match["c"] or match["kc"])
        if period is not None and count is not None:
            found.append({"kind": "frequency", "period": period, "unit": unit, "count": count})
    return found


def anchor(left: str, right: str) -> int:
    # Mere equal numbers/units or generic limit words do not bind two subjects.
    a, b = compact(left), compact(right)
    a, b = re.sub(NUMBER, "", a), re.sub(NUMBER, "", b)
    matches = SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
    return max((m.size for m in matches if m.size >= 2 and a[m.a:m.a+m.size] not in STOP), default=0)


def roles(text: str) -> set[str]:
    value = compact(text)
    return {key for key, pattern in ROLES.items() if re.search(pattern, value) or value == key}


def subject(text: str) -> str:
    """Remove roles/quantities before matching items, including bilingual parts."""
    value = compact(text)
    for pattern in ROLES.values():
        value = re.sub(pattern, "", value)
    value = FREQUENCY.sub("", MEASURE.sub("", value))
    for key, pattern in SUBJECTS.items():
        value = re.sub(pattern, key, value)
    for term in sorted(STOP | {"中国", "韩国", "중국", "한국", "成年", "성인", "入境", "进境", "입국",
                               "合计", "容量", "总量", "的", "为", "规定", "携带", "适用"}, key=len, reverse=True):
        value = value.replace(term, "")
    return re.sub(r"[^a-z\u3400-\u9fff\uac00-\ud7a3]", "", re.sub(NUMBER, "", value))


def source_units(text: str) -> list[str]:
    # A parent heading terminates the previous row (e.g. a new goods category).
    boundaries = sorted({0, len(text), *(m.start() for m in ROW.finditer(text)),
                         *(m.start() for m in HEADING.finditer(text))})
    return [text[a:b] for a, b in zip(boundaries, boundaries[1:]) if text[a:b].strip()]


def bound_units(question: str, known: dict, units: list[str]) -> tuple[list[str], bool]:
    target = subject(question + " " + str(known.get("item_name", "")))
    supplied_role = known.get("traveler_status")
    explicit_roles = roles(question)
    known_roles = roles(supplied_role) if isinstance(supplied_role, str) else set()
    # Negated/alternative identities are not an affirmative declaration.
    ambiguous = bool(re.search(r"不是|并非|或者|还是|아닌|아니라|또는|혹은", question))
    target_roles = known_roles | explicit_roles
    if len(target_roles) > 1 or ambiguous:
        target_roles = set()
    matched = []
    subjects = []
    unresolved = False
    for unit in units:
        positive = []
        for clause in re.split(r"[，,；;。！？!?]|\.(?!\d)", unit):
            if EXCEPTION.match(compact(clause)):
                break
            positive.append(clause)
        if not limits(" ".join(positive)):
            continue  # A category/definition alone has no quantitative limit to enforce.
        # Never select a row solely because its role, numbers or units match.
        item_subject = subject(" ".join(positive))
        if not anchor(item_subject, target):
            continue
        header = re.split(r"[，,；;。]", unit)[0]
        row_roles = roles(header)
        if row_roles:
            if not target_roles:
                if len(units) > 1 or explicit_roles or known_roles or ambiguous:
                    unresolved = True
                    continue
            elif row_roles != target_roles:
                continue
        elif isinstance(supplied_role, str) and compact(supplied_role) in compact(unit):
            if compact(supplied_role) not in compact(header):
                unresolved = True
                continue
        matched.append(unit)
        subjects.append(item_subject)
    # Distinct items may each have rules; overlapping items with the same role
    # still need a distinguishing premise, not an arbitrary first-row choice.
    ambiguous_rows = {i for i, left in enumerate(subjects) for j, right in enumerate(subjects)
                      if i != j and anchor(left, right)}
    return [unit for i, unit in enumerate(matched) if i not in ambiguous_rows], unresolved or bool(ambiguous_rows)


def rule_checks(question: str, known: dict, evidence: list[Evidence], audit: dict) -> list[dict]:
    """Attach recognizable limits to a grounded conclusion and exact source unit.

    Bind rows by their source boundary, explicit role and item, without treating
    all same-role rows as one rule. Unresolved scope is explicit repair/refusal
    feedback. A bare frequency cannot cross a new subject or exception.
    """
    claim = audit.get("core_claim") or question
    selected = {s["chunk_id"] for s in audit.get("core_support", [])}
    claim_limits = limits(claim)
    result: list[dict] = _audited_conditions(question, evidence, audit, known)
    for item in evidence:
        if selected and item.hit.chunk_id not in selected:
            continue
        units, unresolved = bound_units(question, known, source_units(item.hit.text))
        if unresolved:
            result.append({"conclusion": claim, "applicability": dict(known),
                           "chunk_id": item.hit.chunk_id, "evidence_id": item.evidence_id,
                           "source_unit": item.hit.text, "required_limits": [],
                           "binding_error": "Applicable traveler category cannot be established; do not guess a rule or borrow its limits"})
        for unit in units:
            previous_measure = False
            exceptions = [c for c in re.split(r"[，,；;。！？!?]|\.(?!\d)", compact(unit)) if EXCEPTION.match(c)]
            for clause in re.split(r"[，,；;。！？!?]|\.(?!\d)", compact(unit)):
                # The existing audit must resolve exception applicability. Never
                # inherit a later branch's limits into the main rule by proximity.
                if EXCEPTION.match(clause):
                    break
                atoms = limits(clause)
                relevant = bool(anchor(subject(clause), subject(claim)))
                measures = [a for a in atoms if a["kind"] == "measure" and (not selected or a in claim_limits)]
                frequencies = [a for a in atoms if a["kind"] == "frequency"]
                # An immediately attached bare frequency is in the same selected
                # rule row. A new noun/category or exception cannot inherit it.
                bare_frequency = bool(FREQUENCY.fullmatch(clause.removesuffix("만허용한다").removesuffix("만가능하다")))
                required = (measures if relevant else []) + (frequencies if relevant or (previous_measure and bare_frequency) else [])
                if required:
                    result.append({"conclusion": claim, "applicability": dict(known),
                        "chunk_id": item.hit.chunk_id, "evidence_id": item.evidence_id,
                        "source_unit": unit, "exceptions_for_scope_review": exceptions,
                        "comparison_clause": clause, "required_limits": required})
                previous_measure = bool(relevant and measures)
    return result


def missing_limits(answer: str, checks: list[dict], valid_ids: set[str] | None = None) -> list[dict]:
    missing = []
    for check in checks:
        if check.get("binding_error"):
            missing.append({**check, "missing_limits": []})
            continue
        candidates = [u for u in _conclusion_units(answer) if valid_ids is None or (
            check["evidence_id"] in valid_ids and f'[{check["evidence_id"]}]' in u)]
        present = [atom for unit in candidates for atom in limits(unit)]
        present.extend(atom for atom in check["required_limits"] if _qualitative_present(atom, candidates))
        absent = [atom for atom in check["required_limits"] if atom not in present]
        if absent:
            missing.append({**check, "missing_limits": absent})
    return missing


# Non-numeric obligations share the same ledger, source binding and repair path.
PURPOSE = {
    "personal_use": r"(?:仅限于?|只限于?|限于)个人(?:合理)?自用|개인사용(?:하는)?(?:목적|용도)?(?:으로|로|에)?(?:만)?(?:한정|제한)|개인사용(?:하는)?(?:목적|용도)?(?:으로|로|에)?만(?:사용|허용|가능)",
    "noncommercial": r"(?:不得|禁止|不能|不可)(?:用于)?商业用途|(?:仅限于?|只限于?|限于)非商业用途|(?<!비)상업용도(?:으로|로|로는|로도)?(?:사용할수없|사용해서는안|사용금지|사용불가)|비상업용도(?:으로|로|에)?만(?:한정|제한|허용|사용)",
}

# Normalize only use-purpose terms, never infer one obligation from another.
# Restriction/prohibition and its polarity are still matched independently.
PURPOSE_TERMS = (
    (r"个人使用|本人自用|本人使用", "个人自用"),
    (r"개인(?:의)?(?:자가)?(?:사용|자용|소비)|본인(?:이)?(?:직접)?사용|자가사용|개인용", "개인사용"),
    (r"상업적?(?:용도|목적)|상업용", "상업용도"),
)


def _qualitative_present(atom: dict, candidates: list[str]) -> bool:
    if atom["kind"] == "condition":
        return (any(atom["name"] in _purpose_names(compact(unit)) for unit in candidates)
                and not any(_contrary_purpose(atom["name"], unit) for unit in candidates))
    if atom["kind"] == "scope_relation":
        relations = set().union(*(_scope_polarities(unit, atom["from"], atom["to"]) for unit in candidates))
        return relations == {"not_applicable"}
    return False


def _audited_conditions(question: str, evidence: list[Evidence], audit: dict, known: dict) -> list[dict]:
    core_ids = {s["chunk_id"] for s in audit.get("core_support", [])}
    supported = {s["chunk_id"] for name in ("applicability", "exceptions", "complete_answer")
                 if audit.get(name, {}).get("status") == "supported" and audit[name].get("affects_core")
                 for s in audit[name].get("support", [])}
    cores = [e for e in evidence if e.hit.chunk_id in core_ids]
    checks = []
    for item in evidence:
        if item.hit.chunk_id not in supported | core_ids:
            continue
        parsed = _article_body(item.hit.text)
        linked = item.hit.chunk_id in core_ids
        for core in cores:
            owner = _article_body(core.hit.text)
            if parsed and owner and item.hit.document_id == core.hit.document_id and parsed[0] == owner[0]:
                linked |= owner[1] in _local_references(parsed[2], parsed[0])
                linked |= parsed[1] in _local_references(owner[2], owner[0])
        if not linked:
            continue
        # Only leading reference clauses or a single-clause core can supply a
        # global use restriction; do not import a later category's condition.
        body = parsed[2] if parsed else compact(item.hit.text)
        units = _purpose_units(body, question, known)
        required = [{"kind": "condition", "name": name}
                    for unit in units for name in _purpose_names(compact(unit))]
        required.extend(_scope_obligations(question, audit.get("core_claim", ""), item.hit.text))
        if required:
            checks.append({"conclusion": audit.get("core_claim", question), "chunk_id": item.hit.chunk_id,
                           "evidence_id": item.evidence_id, "source_unit": item.hit.text,
                           "required_limits": required})
    return checks


def _scope_obligations(question: str, claim: str, source: str) -> list[dict]:
    # Bounded negative applicability question, grounded in distinct enumerated
    # source items. Unknown relations remain with the existing evidence audit.
    query = compact(question)
    match = re.search(r"对(?P<from>[\u3400-\u9fff]{2,12}?)的(?:总值|金额|数量)条件(?:是否也|是否|也)?适用于(?P<to>[\u3400-\u9fff]{2,12}?)(?:吗|么)", query)
    if match is None:
        match = re.search(r"(?P<from>[가-힣]{2,16}?)에대한(?:총액|금액|수량)조건(?:이|은)(?P<to>[가-힣]{2,16}?)에도?적용", query)
    if match is None:
        return []
    left, right = _scope_text(match["from"]), _scope_text(match["to"])
    rows = [_scope_text(r) for r in re.split(r"[（(][一二三四五六七八九0-9]+[）)]|[①②③④⑤]", source)[1:]]
    a = [r for r in rows if left in r and right not in r]
    b = [r for r in rows if right in r and left not in r]
    if len(a) != 1 or len(b) != 1 or not re.search(r"总值|金额|数量|총액|금액|수량", a[0]) or re.search(r"总值|金额|数量|총액|금액|수량", b[0]):
        return []
    return [{"kind": "scope_relation", "from": left, "to": right, "polarity": "not_applicable"}]



def _purpose_names(text: str) -> list[str]:
    for pattern, replacement in PURPOSE_TERMS:
        text = re.sub(pattern, replacement, text)
    found = []
    for name, pattern in PURPOSE.items():
        for match in re.finditer(pattern, text):
            before = re.split(r"[，,；;。！？!?]|\.(?!\d)", text[:match.start()])[-1]
            after = text[match.end():match.end()+12]
            if (re.search(r"并非|不是|不要求|无需|不限于|불필요|不$|非$", before)
                    or re.match(r"(?:하|되|인|일|되어있)?지않|하지아니|이아니|아니|는아니|(?:는|은)?것(?:은|이)?아[니닌닙]|할필요가?없|할수없", after)):
                continue
            found.append(name)
    return found


def _contrary_purpose(name: str, text: str) -> bool:
    text = compact(text)
    for pattern, replacement in PURPOSE_TERMS:
        text = re.sub(pattern, replacement, text)
    if name == "noncommercial":
        return bool(re.search(r"(?:允许|可以)(?:用于)?商业用途|(?<!비)상업용도(?:로)?(?:사용할수있|사용가능|사용허용)", text))
    return bool(re.search(r"不是个人自用|非个人自用|개인사용(?:이|은|는)?아니", text))


def _scope_text(text: str) -> str:
    text = compact(text)
    for key, pattern in SUBJECTS.items():
        text = re.sub(pattern, key, text)
    return text


def _negative_scope(text: str) -> bool:
    text = compact(text)
    return bool(re.search(r"(?<!并非)(?<!不是)不适用|不能套用|적용되지않|적용할수없|해당하지않", text))


def _scope_polarities(text: str, left: str, right: str) -> set[str]:
    """Only a condition's named owner -> target relation satisfies the ledger."""
    text = _scope_text(text)
    zh = (re.escape(left) + r"的?(?:总值|金额|数量)条件(?:也|并)?"
          r"(?P<relation>不适用于|不能套用于|适用于)" + re.escape(right))
    ko = (re.escape(left) + r"(?:에대한|의)(?:총액|금액|수량)조건(?:은|이)?"
          + re.escape(right) + r"에도?(?P<relation>적용되지않|적용할수없|해당하지않|적용됩|적용된|적용한다)")
    found = set()
    for pattern in (zh, ko):
        for match in re.finditer(pattern, text):
            found.add("not_applicable" if _negative_scope(match["relation"]) else "applicable")
    return found


def _purpose_units(body: str, question: str, known: dict) -> list[str]:
    """Leading restrictions are shared; enumerated items retain their subjects."""
    rows = re.split(r"[（(][一二三四五六七八九十0-9]+[）)]|[①②③④⑤⑥⑦⑧⑨⑩]", body)
    def truncate(text: str) -> str:
        return re.split(r"但是|但|다만|例外|예외", text, maxsplit=1)[0]
    target = compact(question + " " + str(known.get("item_name", "")))
    target_subjects = {key for key, pattern in SUBJECTS.items() if re.search(pattern, target)}
    target_roles = roles(question) | roles(str(known.get("traveler_status", "")))
    def compatible(unit):
        names = {key for key, pattern in SUBJECTS.items() if re.search(pattern, compact(unit))}
        return not names or (len(target_subjects) == 1 and names == target_subjects)
    prefix = re.split(r"[。；;]", truncate(rows[0]))
    result = [unit for unit in prefix if compatible(unit)]
    for row in rows[1:]:
        row_subjects = {key for key, pattern in SUBJECTS.items() if re.search(pattern, compact(row))}
        row_roles = roles(row)
        if (len(target_subjects) == 1 and row_subjects == target_subjects
                and (not row_roles or row_roles == target_roles)):
            result.append(truncate(row))
    return result
