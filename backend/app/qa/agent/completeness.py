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
    result: list[dict] = []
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
        absent = [atom for atom in check["required_limits"] if atom not in present]
        if absent:
            missing.append({**check, "missing_limits": absent})
    return missing
