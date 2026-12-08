"""Source-bound limit checks, not a general legal-entailment judge.

Only unambiguous rule units and recognizable literal measures are enforced.
Original Evidence/Citation text is never changed. Unparsed semantics remain the
responsibility of the existing evidence decision, not an invented default rule.
"""

import re
import unicodedata
from decimal import Decimal
from datetime import date
from difflib import SequenceMatcher

from ..citation import Evidence, _conclusion_units
from ..evidence_completion import _article_body, _article_owner, _local_references
from ..measurements import metric_value
from ..numeric_equivalence import CURRENCY_UNITS, quantity_distribution, resolve_currency
from .conditions import comparison_policy_countries

NUMBER = r"(?:(?:(?<![0-9.])[+\-−])?\d+(?:\.\d+)?(?:万|만)?|[零〇一二两三四五六七八九十百千万]+|열두|열한|열|스물|[일이삼사오육칠팔구]?십[일이삼사오육칠팔구]?|다섯|여섯|일|이|삼|사|오|육|칠|팔|구|한|두|세|네)"
UNIT = {
    "毫升": "ml", "밀리리터": "ml", "ml": "ml", "升": "l", "리터": "l", "l": "l",
    "克": "g", "그램": "g", "g": "g", "千克": "kg", "킬로그램": "kg", "kg": "kg",
    "个": "count", "件": "count", "개": "count", "支": "stick", "瓶": "bottle", "병": "bottle",
    "美元": "usd", "달러": "usd", "usd": "usd", "韩元": "krw", "원": "krw", "元": "cny",
}
UNIT.update(CURRENCY_UNITS)
MEASURE = re.compile(r"(?P<value>" + NUMBER + r")\s*(?P<unit>" + "|".join(sorted(UNIT, key=len, reverse=True)) + r")(?![a-z])", re.I)
PERIOD = {"天": "day", "日": "day", "周": "week", "星期": "week", "个月": "month", "月": "month", "年": "year",
          "일": "day", "주": "week", "개월": "month", "월": "month", "년": "year"}
FREQUENCY = re.compile(
    r"(?:每|限)?(?P<p>" + NUMBER + r")?(?P<u>星期|个月|天|日|周|月|年)(?:内|中)?"
    r"(?:最多|至多|不得超过|不超过|只可使用|仅可使用|限|仅)?(?P<c>" + NUMBER + r")(?:次|回)|"
    r"(?:매)?(?P<kp>" + NUMBER + r")?(?P<ku>개월|일|주|월|년)(?:이내|내|동안|마다|에|당)?"
    r"(?:최대|총|한도)?(?P<kc>" + NUMBER + r")(?:회|번)|"
    r"(?P<word>하루|일주일|한달)(?:에|당)?(?:최대|총)?(?P<wc>" + NUMBER + r")(?:회|번)")
STOP = {"免税", "限量", "限额", "数量", "上限", "不超过", "以下", "最多", "一般", "旅客",
        "한도", "이하", "이상", "까지", "여행자", "휴대", "면세", "범위", "하는", "인가요", *UNIT}
EXCEPTION = re.compile(r"^(?:其中|但是|但|除|例外|不适用|다만|단[,，:]?|제외|예외)")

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
    "perfume": r"香水|향수",
}
ROW = re.compile(r"(?m)^[ \t]*(?:[（(]\d+[）)]|\d+\.(?!\d)|[가나다라마바사아자차카타파하]\.[ \t]+|[①②③④⑤⑥⑦⑧⑨⑩])")
HEADING = re.compile(r"(?m)^[ \t]*\d+[ \t]*\r?\n[^\n，,；;。]{1,24}(?:\r?\n|$)")
REGIONAL = re.compile(r'其中[，,]?(?:来自|自|从)(?:香港|澳门)')


def compact(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"\s+|(?<=\d),(?=\d)", "", text)


def number(text: str | None) -> str | None:
    if text is None:
        return "1"
    multiplied = re.fullmatch(r'([+\-−]?\d+(?:\.\d+)?)(?:万|만)', text)
    if multiplied:
        return format((Decimal(multiplied[1].replace('−', '-')) * 10000).normalize(), 'f')
    if re.fullmatch(r"[+\-−]?\d+(?:\.\d+)?", text):
        return format(Decimal(text.replace('−', '-')).normalize(), "f")
    native = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9,
              "십": 10, "한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6,
              "열": 10, "열한": 11, "열두": 12, "스물": 20}
    if text in native:
        return str(native[text])
    if re.fullmatch(r'[일이삼사오육칠팔구]?십[일이삼사오육칠팔구]?', text):
        tens, ones = text.split('십')
        return str(native.get(tens, 1) * 10 + native.get(ones, 0))
    digits = dict(zip("零〇一二两三四五六七八九", (0, 0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9)))
    total = pending = 0
    for char in text:
        if char in digits:
            pending = digits[char]
        elif char in "十百千":
            total += (pending or 1) * {"十": 10, "百": 100, "千": 1000}[char]
            pending = 0
        elif char == '万':
            total = (total + pending or 1) * 10000
            pending = 0
        else:
            return None
    return str(total + pending)


def limits(text: str) -> list[dict[str, str]]:
    normalized = compact(text)
    found = []
    for match in MEASURE.finditer(normalized):
        value = number(match["value"])
        unit = resolve_currency(normalized, match.start(), match.end(), match["unit"].lower())
        if value is not None and unit is not None:
            value, unit = metric_value(value, unit)
            found.append({"kind": "measure", "value": value, "unit": unit})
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
    for term in sorted(STOP | {"中国", "韩国", "중국", "한국", "成年", "성인", "入境", "进境", "입국",
                               "合计", "容量", "总量", "的", "为", "规定", "携带", "适用"}, key=len, reverse=True):
        value = value.replace(term, "")
    for key, pattern in SUBJECTS.items():
        value = re.sub(pattern, key, value)
    return re.sub(r"[^a-z\u3400-\u9fff\uac00-\ud7a3]", "", re.sub(NUMBER, "", value))


def measure_subjects(prefix: str) -> list[str]:
    """Bind a measure locally, not to every noun in its containing sentence.

    Alternatives name a product group (cartridges OR combined products), while
    an explicit 'each' may give several named items the same limit. A bare
    number has no item and cannot discharge another item's obligation.
    """
    # Ignore product glosses only for noun binding; retain their original text
    # for quantity and polarity parsing in bound_atoms.
    for _ in range(prefix.count('(')):
        previous = prefix
        prefix = re.sub(r'\([^()]*\)', lambda m: '' if not limits(m[0]) else m[0], prefix)
        if prefix == previous:
            break
    # Labels before a colon are not the measured item (and can coincidentally
    # overlap the question); keep the local noun phrase after that boundary.
    labelled = re.split(r"[:：]", prefix)
    prefix = labelled[-1]
    if len(labelled) > 1 and not any(re.search(p, prefix) for p in SUBJECTS.values()):
        # "향수: 100ml" names the item before the colon, while "질문: 장비
        # 2개" names it after. Only recognized item labels may be inherited.
        heads = [key for key, pattern in SUBJECTS.items() if re.search(pattern, labelled[-2])]
        if heads:
            prefix = labelled[-2] + prefix
    prefix = re.sub(r'^(?:或者|或|또는|혹은)', '', prefix)
    named = sorted((m.start(), key) for key, pattern in SUBJECTS.items()
                   for m in re.finditer(pattern, prefix))
    if named:
        if re.search(r"各|均|分别|각각", prefix):
            return list(dict.fromkeys(key for _, key in named))
        return [named[0][1] if re.search(r"或者|또는|혹은", prefix) else named[-1][1]]
    value = subject(prefix)
    return [value] if value else []


def same_subject(left: str, right: str) -> bool:
    if left in SUBJECTS or right in SUBJECTS:
        return left == right
    return bool(anchor(left, right))


def requested_subject(name: str, target: str) -> bool:
    return name in target if name in SUBJECTS else bool(anchor(name, target))


def requested_target(question: str, known: dict) -> str:
    text = question + ' ' + str(known.get('item_name', ''))
    target = subject(text)
    if not any(re.search(pattern, text) for key, pattern in SUBJECTS.items() if key != "baggage"):
        if re.search(SUBJECTS["baggage"], compact(text)):
            target += "baggage"
    # A category-only query asks about its source-listed components. An
    # explicit component query must not acquire all of its siblings.
    if re.search(r'电子烟|전자담배', text) and not any(
            re.search(SUBJECTS[key], text) for key in ('device', 'cartridge', 'liquid')):
        target += 'devicecartridgeliquid'
    return target


def requested_bound(atom: dict, question: str, names: list[str]) -> bool:
    """Read the requested boundary for this item, not for unrelated conjuncts."""
    parts = re.split(r'[，,；;。！？!?]|和|与|及|、|와|과|및', question)
    relevant = [p for p in parts if any(requested_subject(n, subject(p)) for n in names)]
    text = ' '.join(relevant) if relevant else question
    upper, lower = r'上限|最多|最大|최대|상한', r'下限|至少|最少|最低|최소|하한'
    # A bare noun before a conjunction can share the final modifier, e.g.
    # "设备和香水的上限". A noun with its own range request cannot.
    remainder = text
    for n in names:
        remainder = re.sub(SUBJECTS.get(n, re.escape(n)), '', remainder)
    if relevant and not re.sub(r'的|\s', '', remainder):
        text = question
    high, low = bool(re.search(upper, text)), bool(re.search(lower, text))
    return atom['kind'] != 'measure' or not ((atom.get('relation') in {'min','greater'} and high and not low)
                or (atom.get('relation') in {'max','less'} and low and not high))


def clauses(text: str) -> list[str]:
    """Split only outside parentheses, shared by source and answer parsing."""
    normalized = compact(text)
    # Commas inside a product definition cannot detach its head from its amount.
    depth, start = 0, 0
    parts = []
    for i, char in enumerate(normalized):
        depth += int(char == '(') - int(char == ')' and depth > 0)
        if depth == 0 and (char in '，,；;。！？!?' or (
                char == '.' and not normalized[i+1:i+2].isdigit())):
            parts.append(normalized[start:i])
            start = i + 1
    parts.append(normalized[start:])
    return parts


def bound_atoms(text: str, context: list[str] | None = None) -> list[tuple[dict[str, str], list[str]]]:
    """Literal measures/frequencies with local item context; no source mutation."""
    result: list[tuple[dict[str, str], list[str]]] = []
    previous_subjects: list[str] = list(context or [])
    # Comparison-only expansion of an explicit inclusive range. The displayed
    # source remains unchanged; both endpoints acquire the same item and unit.
    units = '|'.join(sorted(UNIT, key=len, reverse=True))
    ranged = re.sub(r'(\d+(?:\.\d+)?)(?:('+units+r'))?(?:-|–|—|至|到|~|～)(\d+(?:\.\d+)?)(\s*(?:'+units+r'))(?![a-z])',
                    lambda m: m[1]+(m[2] or m[4])+'以上'+m[3]+m[4]+'以下', compact(text))
    for clause in clauses(ranged):
        end = 0
        local_subjects: list[str] = []
        for match in MEASURE.finditer(clause):
            prefix = clause[end:match.start()]
            subjects = measure_subjects(prefix)
            if re.fullmatch(r"(?:[（(][一二三四五六七八九十0-9]+[）)])?(?:或者|或)?(?:总值|总量|合计|金额|不超过|超过|最多|限额|的)*", prefix):
                next_measure = MEASURE.search(clause, match.end())
                tail = clause[match.end():next_measure.start() if next_measure else len(clause)]
                named = sorted((m.start(), key) for key, pattern in SUBJECTS.items() for m in re.finditer(pattern, tail))
                if named:
                    subjects = [named[0][1]]
            if local_subjects and re.fullmatch(r'(?:이상|이하|부터|까지|에서|및|에서부터|至|到|以上|以下|且|并且|至少|最多|不得超过|不超过|不少于)*', prefix):
                subjects = local_subjects
            elif len(previous_subjects) == 1 and re.fullmatch(r'(?:但|但是|实际|也|仍|可以|可|允许|并且|且|其|该物品|上述物品|最多|至少|超过|이지만|하지만|그러나|그런데|실제로는|실제로|사실은|또한|최대|최소|초과)+', prefix):
                subjects = previous_subjects
            # A prior quantity's suffix belongs to that quantity, not the next.
            local = clause[end:]
            if end:
                local = re.sub(r'^(?:이상|이하|以上|以下)', '', local)
            local_match = MEASURE.search(local)
            assert local_match is not None
            distribution = quantity_distribution(prefix, subjects)
            resolved = resolve_currency(clause, match.start(), match.end(), match['unit'].lower())
            measures = limits(match.group()) if resolved is not None else []
            if resolved is not None and match['unit'].lower() in CURRENCY_UNITS:
                measures = [{**atom, 'unit': resolved} for atom in measures]
            result.extend(({**atom, 'relation': constraint_relation(local, local_match.start(), local_match.end()),
                            **({'distribution': distribution} if distribution else {})}, subjects)
                          for atom in measures)
            local_subjects = subjects
            previous_subjects = list(dict.fromkeys(previous_subjects + subjects))
            end = match.end()
        for match in FREQUENCY.finditer(clause):
            prefix = clause[end:match.start()] if match.start() >= end else clause[:match.start()]
            prefix = re.sub(r"^(?:이하|이상|이며|이고|입니다|은|는|에|당|최대|총|만|및|且|并且|并|仅限|限|上述限量|该限量)*$", "", prefix)
            subjects = measure_subjects(prefix) if prefix else previous_subjects
            result.extend(({**atom, 'relation': constraint_relation(clause, match.start(), match.end())}, subjects)
                          for atom in limits(match.group()))
        if not MEASURE.search(clause) and not FREQUENCY.search(clause) and re.search(r'(?:没有|无)(?:使用)?(?:数量|次数|频次)限制|(?:使用)?(?:数量|次数|频次)不限|不限(?:数量|次数|频次)', clause):
            names = [key for key, pattern in SUBJECTS.items() if re.search(pattern, clause)]
            result.append(({'kind':'denial', 'relation':'denied', 'target_kind': 'frequency' if re.search(r'次数|频次',clause) else 'measure'}, names or previous_subjects))
    return result


def constraint_relation(clause: str, start: int, end: int) -> str:
    """Recognize literal directional/negative modifiers; bare limits are maxima."""
    prefix, suffix = clause[:start], clause[end:]
    if re.search(r'严禁超过|禁止超过|不得超过|초과금지|초과하면안|초과해서는안|초과할수없|초과하지않', prefix):
        return 'max'
    if re.match(r'(?:를|을)?초과', suffix):
        return 'max' if re.search(r'초과할수없|초과해서는안|초과하지못|초과하지않|초과하면안|초과해서안', suffix) else 'greater'
    if re.search(r'不受|不限|无需|没有.*限制|不适用|제한(?:이|은)?없|적용되지않', prefix + suffix):
        return 'denied'
    if re.search(r'不得达到', prefix):
        return 'less'
    if re.search(r'至少|最少|不低于|不少于|不得少于|最低|최소', prefix) or re.match(r'以上|이상', suffix):
        return 'min'
    if re.search(r'(?<!不)(?<!未)(?<!得)超过|大于|초과', prefix):
        return 'greater'
    if re.search(r'少于|小于|미만', prefix) or re.match(r'未満|미만', suffix):
        return 'less'
    return 'max'


def departure_regions(question: str, value: str) -> tuple[set[str], set[str]]:
    aliases = {'hk':{'HK'},'mo':{'MO'},'hk_or_mo':{'HK','MO'},'香港':{'HK'},'澳门':{'MO'},
               '香港或澳门':{'HK','MO'},'non_hk_mo':{'OTHER'},'非港澳':{'OTHER'},'非港澳地区':{'OTHER'}}
    origins = set(aliases.get(value, {'OTHER'} if re.fullmatch(r'[a-z]{2}',value) else set()))
    excluded: set[str] = set()
    for match in re.finditer(r'(?:来自|从|自)([^，,。；;？！!?]{1,32}?)(?:出发|入境|进入|进境)', question):
        departure = re.split(r'乘坐|搭乘|乘|搭|坐|经由|途经',match[1])[0]
        departure = re.sub(r'(?:国际)?机场$|(?:的)?旅客$', '', departure)
        if re.search(r'或|还是|以及',departure):
            continue
        region = {'香港':'HK','澳门':'MO'}.get(departure)
        if region:
            if re.search(r'(?:不是|并非|并不|不|非)\s*$',question[max(0,match.start()-8):match.start()]):
                excluded.add(region)
            else:
                origins.add(region)
        elif re.fullmatch(r'[\u3400-\u9fff]{1,12}国|日本|新加坡|加拿大|澳大利亚|中国台湾|台湾|非港澳(?:地区)?',departure):
            origins.add('OTHER')
    for match in re.finditer(r'(홍콩|마카오|한국|일본|미국)에서',question):
        origins.add({'홍콩':'HK','마카오':'MO'}.get(match[1],'OTHER'))
    return origins, excluded


def applicable_branch(unit: str, question: str, known: dict) -> tuple[str, str, bool]:
    """Select a literal HK/MO sub-branch, never infer a travel origin."""
    marker = REGIONAL.search(compact(unit))
    if not marker:
        return unit, "", False
    # Work on normalized text only for comparison; source_unit stays untouched.
    text = compact(unit)
    origins, excluded = departure_regions(question,compact(str(known.get('departure_region',''))))
    main, special = text[:marker.start()], text[marker.start():].removeprefix('其中')
    target = requested_target(question, known)
    changed = {n for _, names in bound_atoms(special) for n in names}
    affected = {n for n in changed if requested_subject(n, target)}
    if not affected:
        return main, '', False
    header = re.split(r'进境|入境|进入|旅客',special,maxsplit=1)[0]
    special_regions = {code for name,code in [('香港','HK'),('澳门','MO')] if name in header}
    if origins and origins.issubset(special_regions) and not origins.intersection(excluded):
        # Subject-level projection happens below; deleting a whole clause here
        # loses siblings that share a measure with the overridden subject.
        return main + special, 'HK_MO', False
    if ((origins and origins.isdisjoint(special_regions) and not origins.intersection(excluded))
            or (not origins and special_regions.issubset(excluded))):
        return main, 'NON_HK_MO', False
    return '', 'UNRESOLVED_ORIGIN', True


def source_units(text: str) -> list[str]:
    # A parent heading terminates the previous row (e.g. a new goods category).
    boundaries = sorted({0, len(text), *(m.start() for m in ROW.finditer(text)),
                         *(m.start() for m in HEADING.finditer(text))})
    return [text[a:b] for a, b in zip(boundaries, boundaries[1:]) if text[a:b].strip()]


def repealed(unit: str, as_of: date) -> bool:
    """A dated repeal is evaluated at the supplied run date, not as timeless."""
    if not re.search(r'(?<!未)(?<!不)废止|已失效|폐지된|효력상실', unit):
        return False
    dated = re.search(r'(\d{4})\s*年(?:\s*(\d{1,2})\s*月)?(?:\s*(\d{1,2})\s*日)?\s*(?:起|开始)?(?:废止|失效)', unit)
    if dated:
        try:
            effective = date(int(dated[1]), int(dated[2] or 1), int(dated[3] or 1))
        except ValueError:
            return False  # An invalid date does not prove that a rule expired.
        return effective <= as_of
    return not bool(re.search(r'将于|将被|拟于|拟废止', unit))


def applicable_units(text: str, question: str, *, as_of: date | None = None) -> list[str]:
    """Filter explicit age/lifecycle scope at clause boundaries, not chunk scope.

    Comparison views are original substrings. The Evidence and citation quote
    retain the whole original chunk, including historical annotations.
    """
    result = []
    as_of = as_of or date.today()
    # An explicit self-repeal annotation covers the article, including earlier
    # sentences. A note repealing another act does not clear this article.
    status = re.search(r"(?:^|[。；;，,\n])\s*((?:本条|该条|此条)"
                       r"(?:已经|现已|已|将于|拟于|于|自|从|起|开始|年|月|日|[0-9]|\s)*(?:废止|失效))", text)
    if status and repealed(status[1], as_of):
        return []
    for row in source_units(text):
        if re.search(r'废止|失效|폐지|효력상실|适用于.*成年|(?:^|[。\n])(?:未)?成年旅客', row):
            groups: list[str] = []
            sentences = [part for match in re.finditer(r'[^。！？!?]+[。！？!?]*', row)
                         for part in re.split(r'(?<=[，,；;])(?=(?:旧|原)(?:办法|规定|条款))', match.group())]
            for sentence in sentences:
                attached_scope = not limits(sentence) and (
                    re.search(r'^\s*适用于', sentence) or
                    re.search(r'^\s*\d{4}\s*年.*(?:废止|失效)', sentence))
                bare_frequency = FREQUENCY.fullmatch(compact(sentence).strip('。！？!?'))
                if groups and (attached_scope or bare_frequency):
                    groups[-1] += sentence
                else:
                    groups.append(sentence)
        else:
            groups = [row]
        for unit in groups:
            if repealed(unit, as_of):
                continue
            source_age = age_scope(unit, applicability_only=True)
            if source_age and age_scope(question) and source_age != age_scope(question):
                continue
            result.append(unit)
    return result


def bound_units(question: str, known: dict, units: list[str]) -> tuple[list[str], bool]:
    target = requested_target(question, known)
    supplied_role = known.get("traveler_status")
    explicit_roles = roles(question)
    known_roles = roles(supplied_role) if isinstance(supplied_role, str) else set()
    # Negated/alternative identities are not an affirmative declaration.
    ambiguous = any(re.search(r'(?:不是|并非)\s*(?:' + pattern + ')', question)
                    for pattern in ROLES.values()) or bool(re.search(r'아닌|아니라', question))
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
        requested = {key for key in SUBJECTS if key in target}
        bindings = [name for _, names in bound_atoms(" ".join(positive)) for name in names]
        if requested and any(name in SUBJECTS for name in bindings) and not any(name in requested for name in bindings):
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
                      if i != j and anchor(left, right) and not (
                          len(age_categories(question)) == 2
                          and age_scope(matched[i], applicability_only=True)
                          and age_scope(matched[j], applicability_only=True)
                          and age_scope(matched[i], applicability_only=True) != age_scope(matched[j], applicability_only=True))}
    return [unit for i, unit in enumerate(matched) if i not in ambiguous_rows], unresolved or bool(ambiguous_rows)


def rule_checks(question: str, known: dict, evidence: list[Evidence], audit: dict,
                documents: dict | None = None) -> list[dict]:
    """Attach recognizable limits to a grounded conclusion and exact source unit.

    Bind rows by their source boundary, explicit role and item, without treating
    all same-role rows as one rule. Unresolved scope is explicit repair/refusal
    feedback. A bare frequency cannot cross a new subject or exception.
    """
    claim = audit.get("core_claim") or question
    numeric_question = _without_scope_question(question)
    target = requested_target(numeric_question, known)
    selected = {s["chunk_id"] for s in audit.get("core_support", [])}
    if selected and not any(item.hit.chunk_id in selected for item in evidence):
        return []  # Invalid audit support is not authority to invent a source.
    policy_evidence = [item for item in evidence if _policy_evidence_matches(question, known, item, documents)]
    qualitative = _audited_conditions(question, policy_evidence, audit, known)
    result: list[dict] = []
    definition_audit = audit.get('definitions', {})
    definition_ids = selected | {s['chunk_id'] for s in definition_audit.get('support', [])
                                 if definition_audit.get('status') == 'supported'}
    for item in policy_evidence:
        metadata = (documents or {}).get(item.hit.document_id, {})
        # core_claim/core_support can omit a requested item. They annotate the
        # audit, but must not gate this independent question/source check.
        age = str(known.get('age', ''))
        definition_question = bool(re.search(r'如何|怎样|界定|定义|判断|정의|판단|기준', question))
        if negated_age(age) or (negated_age(question) and not definition_question):
            result.append({'conclusion': claim, 'applicability': dict(known), 'chunk_id': item.hit.chunk_id,
                           'evidence_id': item.evidence_id, 'source_unit': item.hit.text, 'required_limits': [],
                           'binding_error': 'A negated or uncertain age category is not an affirmative adulthood fact'})
            continue
        category = age_scope(age)
        numeric_age = re.fullmatch(r'(\d+)(?:周岁|岁|세)?', compact(age))
        if not category and numeric_age:
            definition_text = ' '.join(u for e in evidence if e.hit.document_id == item.hit.document_id
                                       and (e.hit.chunk_id == item.hit.chunk_id or e.hit.chunk_id in definition_ids)
                                       for u in applicable_units(e.hit.text, question))
            definitions = re.findall(r'(?:年满|满)(\d+)(?:周)?岁(?:为|是|属于)成年(?:旅客)?|'
                                     r'(\d+)세이상(?:은|이면)?성인', compact(definition_text))
            thresholds = {int(a or b) for a, b in definitions}
            if len(thresholds) == 1 and int(numeric_age[1]) >= next(iter(thresholds)):
                category = 'adult'
        scope_question = numeric_question + (' 成年' if category == 'adult' else ' 未成年' if category == 'minor' else '')
        units, unresolved = bound_units(scope_question, known, applicable_units(item.hit.text, scope_question))
        if unresolved:
            result.append({"conclusion": claim, "applicability": dict(known),
                           "chunk_id": item.hit.chunk_id, "evidence_id": item.evidence_id,
                           "source_unit": item.hit.text, "required_limits": [],
                           "required_subjects": list(dict.fromkeys(n for atom, names in bound_atoms(item.hit.text)
                                                     if atom['kind'] == 'measure' for n in names
                                                     if requested_subject(n, target))),
                           "binding_error": "Applicable traveler category cannot be established; do not guess a rule or borrow its limits"})
        relations = _scope_obligations(question, claim, item.hit.text)
        if _scope_question(question) is not None and not re.search(
                r"限量|限额|数量|额度|金额|总值|频次|频率|多少|几|한도|수량|금액|빈도|얼마|몇", numeric_question):
            continue
        for unit in units:
            branch, scope, origin_missing = applicable_branch(unit, question, known)
            if origin_missing:
                result.append({'conclusion': claim, 'applicability': dict(known),
                               'chunk_id': item.hit.chunk_id, 'evidence_id': item.evidence_id,
                               'source_unit': unit, 'required_limits': [],
                               'required_subjects': list(dict.fromkeys(n for _, names in bound_atoms(unit)
                                                        for n in names if requested_subject(n, target))),
                               'binding_error': 'Departure region is needed to select the applicable limit'})
                continue
            previous_subjects: list[str] = []
            marker = REGIONAL.search(compact(unit))
            override = ({n for a, names in bound_atoms(compact(unit)[marker.end():])
                         if a['kind'] == 'measure' for n in names}
                        if scope == 'HK_MO' and marker is not None else set())
            frequency_override = ({n for a, names in bound_atoms(compact(unit)[marker.end():])
                                   if a['kind'] == 'frequency' for n in names}
                                  if scope == 'HK_MO' and marker is not None else set())
            in_exception = False
            exceptions = [c for c in re.split(r"[，,；;。！？!?]|\.(?!\d)", compact(unit)) if EXCEPTION.match(c)]
            for clause in clauses(branch):
                if scope == 'HK_MO' and re.match(r'(?:来自|自|从)(?:香港|澳门)', clause):
                    in_exception = True
                # The existing audit must resolve exception applicability. Never
                # inherit a later branch's limits into the main rule by proximity.
                if EXCEPTION.match(clause):
                    break
                if any(r["from"] in _scope_text(clause) and r["to"] not in _scope_text(clause) for r in relations):
                    continue
                relevant = bool(anchor(subject(clause), target))
                bindings = bound_atoms(clause)
                all_measures = [(a, [name for name in names if requested_subject(name, target)])
                            for a, names in bindings if a['kind'] == 'measure']
                measures = [(a, [n for n in names if in_exception or n not in override]) for a, names in all_measures]
                measures = [(a, names) for a, names in measures if names]
                frequencies = [(a, names) for a, names in bindings if a["kind"] == "frequency"]
                # An immediately attached bare frequency is in the same selected
                # rule row. A new noun/category or exception cannot inherit it.
                bare_frequency = bool(referenced_frequency(clause) or FREQUENCY.fullmatch(clause.removesuffix("만허용한다").removesuffix("만가능하다")))
                required = measures + (
                    [(a, [n for n in (names or previous_subjects) if requested_subject(n, target)
                           and (in_exception or n not in frequency_override)])
                     for a, names in frequencies]
                    if relevant or (previous_subjects and bare_frequency) else [])
                for atom, names in required:
                    if not names:
                        continue
                    result.append({"conclusion": claim, "applicability": dict(known),
                        "required_for_question": requested_bound(atom, question, names),
                        "source_scope": (metadata.get('country'), metadata.get('direction')),
                        "age_scope": age_scope(unit, applicability_only=True),
                        "requires_age_label": len(age_categories(question)) == 2,
                        "chunk_id": item.hit.chunk_id, "evidence_id": item.evidence_id,
                        "source_unit": unit, "exceptions_for_scope_review": exceptions,
                        "comparison_clause": clause, "required_limits": [atom],
                        "required_subjects": names, "branch_scope": scope})
                if any(names for _, names in all_measures):
                    previous_subjects = list(dict.fromkeys(previous_subjects + [n for _, names in all_measures for n in names]))
                elif bindings and not bare_frequency:
                    # Other items in the same source row do not erase its
                    # trailing row-wide frequency; a new identity does.
                    if roles(clause):
                        previous_subjects = []
    if selected:
        trusted = selected | {s['chunk_id'] for s in audit.get('applicability', {}).get('support', [])}
        supported_subjects = {n for c in result if c['chunk_id'] in selected for n in c.get('required_subjects', [])}
        equivalent_support = {support_signature(c) for c in result if c['chunk_id'] in trusted and not c.get('binding_error')}
        # Unselected alternative limits for an already supported item need
        # applicability evidence. Independent requested items still cannot be
        # erased merely because core_support omitted them.
        result = [c for c in result if c['chunk_id'] in trusted or (not c.get('binding_error') and
                  support_signature(c) in equivalent_support) or not
                  (c.get('required_subjects') and all(any(same_subject(a, b) for b in supported_subjects)
                                                     for a in c['required_subjects']))]
    return result + qualitative


def support_signature(check: dict) -> tuple:
    """Normalize only typography/copulas, not legal scope or conditions."""
    text = compact(check.get('comparison_clause', check['source_unit']))
    text = re.sub(r'(?<=[\u3400-\u9fff])为(?=' + NUMBER + r')', '', text)
    text = re.sub(r'[，,；;。！？!?:：]|\.(?!\d)', '', text)
    header = re.split(r'[，,；;。]', check['source_unit'])[0]
    qualifiers = tuple(compact(c) for c in re.split(r'[，,；;。]', check['source_unit'])
                       if re.search(r'仅|只限|限于|必须|不得|如果|除|但|其中|不适用|未满|自用|适用于|成年|성인|미성년', c))
    return (text, tuple(sorted(roles(header))), qualifiers, check.get('branch_scope'), tuple(check.get('source_scope', ())), check.get('age_scope'),
            tuple(sorted(check.get('applicability', {}).items())),
            tuple(tuple(sorted(a.items())) for a in check['required_limits']),
            tuple(check.get('required_subjects', [])))


def negated_age(text: str) -> bool:
    return bool(re.search(r'(?:不是|并非|不属于|是不是|是否|非)(?:未)?成年|'
                          r'(?:미성년|성인)(?:이|은|는|인지)?(?:아니|아닌|아닙|않)', compact(text)))


def age_categories(text: str) -> set[str]:
    found = set()
    if re.search(r'未成年|미성년', text):
        found.add('minor')
    if re.search(r'成年|성인', re.sub(r'未成年|미성년', '', text)):
        found.add('adult')
    return found


def age_scope(text: str, *, applicability_only: bool = False) -> str:
    if negated_age(text):
        return ''
    if applicability_only:
        text = ROW.sub('', text, count=1)
        text = ' '.join(re.findall(r'(?:适用于|适用对象为)[^，,；;。\n]+', text)
                        + re.findall(r'^\s*(?:未)?成年旅客', text))
    found = age_categories(text)
    return next(iter(found)) if len(found) == 1 else ''


def conflicting_direction(required: dict, found: dict) -> bool:
    """Reject an opposing bound, without rejecting compatible lower/upper pairs."""
    if found['kind'] == 'denial':
        return required['kind'] == found.get('target_kind','measure')
    if required['kind'] != found['kind']:
        return False
    if required['unit'] != found['unit']:
        return True
    left, right = required.get('relation'), found.get('relation')
    if right == 'denied':
        return left != 'denied'
    if left == right:
        key = 'value' if required['kind'] == 'measure' else 'count'
        return required[key] != found[key] or (required['kind'] == 'frequency' and required['period'] != found['period'])
    if required['kind'] == 'frequency' and required['period'] != found['period']:
        return True
    key = 'value' if required['kind'] == 'measure' else 'count'
    limit, claim = Decimal(required[key]), Decimal(found[key])
    if left == 'max' and right in {'min', 'greater'}:
        return claim >= limit
    if left == 'min' and right in {'max', 'less'}:
        return claim <= limit
    return claim == limit and left != right


def referenced_frequency(span: str) -> str | None:
    """Accept only bare or explicit anaphoric frequency tails, not item claims."""
    text = compact(span).strip('，,；;。！？!?.')
    if FREQUENCY.fullmatch(text):
        return text
    prefix = re.match(
        r'(?:且|并且|同时)?(?:该|上述|这些)(?:免税)?(?:限量|额度|规定)(?:限制|仅限|限|为|是)?|'
        r'(?:또한|그리고)?(?:해당|위|상기)(?:면세)?한도(?:의이용횟수|이용횟수)?(?:는|은)?', text)
    if prefix:
        tail = text[prefix.end():]
        match = FREQUENCY.match(tail)
        if match and tail[match.end():].startswith('('):
            annotation = re.match(r"\(([^()]*)\)", tail[match.end():])
            if annotation and limits(annotation[1]) == limits(match[0]):
                tail = tail[:match.end()] + tail[match.end()+annotation.end():]
        if match and re.fullmatch(r'(?:만이용가능합니다|(?:으)?로제한됩니다|만가능합니다|만허용됩니다)?', tail[match.end():]):
            return match[0]
    return None


def missing_limits(answer: str, checks: list[dict], valid_ids: set[str] | None = None) -> list[dict]:
    missing = []
    checks = _normalized_checks(checks)
    for check in checks:
        if check.get("binding_error"):
            missing.append({**check, "missing_limits": []})
            continue
        if all(atom["kind"] in {"condition", "scope_relation"} for atom in check["required_limits"]):
            missing.extend(_missing_qualitative(answer, check, valid_ids))
            continue
        equivalent = [c for c in checks if not c.get('binding_error')
                      and support_signature(c) == support_signature(check)]
        allowed = {c['evidence_id'] for c in equivalent}
        candidates: list[tuple[dict[str, str], list[str]]] = []
        claims: list[tuple[dict[str, str], list[str], set[str] | None]] = []
        uncited: list[tuple[dict[str, str], list[str]]] = []
        contexts: dict[str, list[str]] = {}
        context_groups: dict[str, set[tuple[str, str]]] = {}
        active_answer_age = ''
        def bindings_for(text: str, context: list[str] | None = None, prior_age: str = ''):
            if not check.get('requires_age_label'):
                return bound_atoms(text, context)
            found = []
            current_age = prior_age
            for part in clauses(text):
                current_age = age_scope(part) or current_age
                if current_age == check.get('age_scope'):
                    found.extend(bound_atoms(part, context))
            return found
        for unit in _conclusion_units(answer):
            if valid_ids is None:
                bindings = bindings_for(unit)
                candidates.extend(bindings)
                claims.extend((a, n, None) for a, n in bindings)
                continue
            if not allowed.intersection(valid_ids):
                continue
            # A trailing reference covers the preceding span, not a later
            # item's measure with a different reference in the same sentence.
            end = 0
            for cited in re.finditer(r"(?:\[E\d+\]\s*)+", unit):
                ids = set(re.findall(r'E\d+', cited.group()))
                for eid in ids & valid_ids:
                    span = unit[end:cited.start()]
                    frequency = referenced_frequency(span)
                    bindings = bound_atoms(frequency, contexts.get(eid)) if frequency else bindings_for(span, contexts.get(eid),active_answer_age)
                    labels = [age_scope(p) for p in clauses(span) if age_scope(p)]
                    if labels:
                        active_answer_age = labels[-1]
                    if eid in allowed:
                        candidates.extend(bindings)
                        claims.extend((a, n, ids & valid_ids) for a, n in bindings)
                    named = [n for atom, names in bindings if atom['kind'] == 'measure' for n in names]
                    if named:
                        groups = {(c['chunk_id'], c['source_unit']) for c in checks
                                  if c['evidence_id'] == eid and not c.get('binding_error')
                                  and any(any(_same_limit(required, atom, c.get('required_subjects', []), names)
                                              for required in c['required_limits']) and any(
                                      same_subject(a, b) for a in names for b in c.get('required_subjects', []))
                                      for atom, names in bindings if atom['kind'] == 'measure')}
                        prior = contexts.get(eid, []) if groups & context_groups.get(eid, set()) else []
                        contexts[eid] = list(dict.fromkeys(prior + named)) if groups else []
                        context_groups[eid] = groups
                    elif not frequency:
                        contexts.pop(eid, None)
                        context_groups.pop(eid, None)
                end = cited.end()
            only_context = next(iter(contexts.values())) if len(contexts) == 1 else None
            uncited.extend(bindings_for(unit[end:], only_context,active_answer_age))
        claims.extend((a, n, set()) for a, n in uncited)
        present = candidates
        required_subjects = check.get("required_subjects", subject(check.get("comparison_clause", "")))
        if isinstance(required_subjects, str):
            required_subjects = [required_subjects] if required_subjects else []
        absent = [atom for atom in check["required_limits"] if not required_subjects or not all(
            any(_same_limit(atom, found, required_subjects, names) and any(same_subject(required, name) for name in names)
                for found, names in present) for required in required_subjects)]
        if not check.get('required_for_question', True):
            absent = []
        conflicts = [found for found, names, refs in claims if any(
            any(same_subject(required, name) for required in required_subjects for name in names)
            and (conflicting_direction(atom, found) or (
                atom['kind'] == found['kind'] == 'measure' and atom.get('relation') != found.get('relation')))
            and not any(
                found in other['required_limits'] and not other.get('binding_error')
                and other.get('source_scope') == check.get('source_scope')
                and other.get('age_scope') == check.get('age_scope')
                and (refs is None or other['evidence_id'] in refs)
                and any(same_subject(a, b) for a in names for b in other.get('required_subjects', []))
                for other in checks)
            for atom in check['required_limits'])]
        if absent or conflicts:
            missing.append({**check, "missing_limits": absent, "conflicting_limits": conflicts})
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
    cores = [e for e in evidence if e.hit.chunk_id in core_ids and applicable_units(e.hit.text, question)]
    checks = []
    for item in evidence:
        active = applicable_units(item.hit.text, question)
        if not active:
            continue
        parsed = _article_owner(item.hit.text)
        if parsed is None and _article_body(item.hit.text) is not None:
            continue
        linked = item.hit.chunk_id in core_ids
        for core in cores:
            owner = _article_owner(core.hit.text)
            if parsed and owner and item.hit.document_id == core.hit.document_id and parsed[0] == owner[0]:
                linked |= owner[1] in _local_references(parsed[2], parsed[0])
                linked |= parsed[1] in _local_references(owner[2], owner[0])
        if not linked:
            continue
        # Only leading reference clauses or a single-clause core can supply a
        # global use restriction; do not import a later category's condition.
        units = []
        for scoped in active:
            header = _article_body(scoped)
            units.extend(_purpose_units(header[2] if header else scoped, question, known))
        required = [{"kind": "condition", "name": name}
                    for unit in units for name in _purpose_names(compact(unit))]
        required.extend(_scope_obligations(question, audit.get("core_claim", ""), "".join(active)))
        if required:
            checks.append({"conclusion": audit.get("core_claim", question), "chunk_id": item.hit.chunk_id,
                           "evidence_id": item.evidence_id, "source_unit": item.hit.text,
                           "required_limits": required})
    return checks


def _scope_obligations(question: str, claim: str, source: str) -> list[dict]:
    # Bounded negative applicability question, grounded in distinct enumerated
    # source items. Unknown relations remain with the existing evidence audit.
    pair = _scope_question(question)
    if pair is None:
        return []
    left, right = pair
    heading = _scope_text(re.split(r"[（(][一二三四五六七八九0-9]+[）)]|[①②③④⑤]", source)[0])
    if (re.search(r"总值|金额|数量|총액|금액|수량", heading)
            and (re.search(r"下列|以下|各项|所有|每项|다음|각|모든", heading)
                 or all(term in heading for term in (left, right)))):
        return []  # A shared leading limit cannot be declared inapplicable by item separation.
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
    # Interrogative echoes contain a relation but do not assert its conclusion.
    statements = [part for part in re.split(r"(?<=[。！？!?；;])", text)
                  if not re.search(r"[？?]|吗|么|是否|难道|莫非|(?:까요|나요|는가|인가|인지|습니까|는지|을까|일까)", part)]
    text = _scope_text("。".join(statements))
    zh = (re.escape(left) + r"的?(?:总值|金额|数量)条件(?:也|并)?"
          r"(?P<relation>不适用于|不能套用于|适用于)" + re.escape(right))
    ko = (re.escape(left) + r"(?:에대한|의)(?:총액|금액|수량)조건(?:은|이)?"
          + re.escape(right) + r"에도?(?P<relation>적용되지않|적용할수없|해당하지않|적용됩|적용된|적용한다)")
    found = set()
    bare = re.sub(r"\[e[0-9]+\]", "", text).strip("。.;；")
    if bare in {"不适用", "不能套用", "적용되지않습니다", "적용할수없습니다"}:
        found.add("not_applicable")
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
        unit_roles = roles(unit)
        return ((not names or (len(target_subjects) == 1 and names == target_subjects))
                and (not unit_roles or unit_roles == target_roles))
    prefix = re.split(r"[。；;]", truncate(rows[0]))
    result = [unit for unit in prefix if compatible(unit)]
    for row in rows[1:]:
        row_subjects = {key for key, pattern in SUBJECTS.items() if re.search(pattern, compact(row))}
        row_roles = roles(row)
        if (len(target_subjects) == 1 and row_subjects == target_subjects
                and (not row_roles or row_roles == target_roles)):
            result.append(truncate(row))
    return result


def _scope_question_match(question: str) -> re.Match | None:
    query = compact(question)
    match = re.search(r"对(?P<from>[\u3400-\u9fff]{2,12}?)的(?:总值|金额|数量)条件(?:是否也|是否|也)?适用于(?P<to>[\u3400-\u9fff]{2,12}?)(?:吗|么|[？?]|$)", query)
    if match is None:
        match = re.search(r"(?P<from>[가-힣]{2,16}?)에대한(?:총액|금액|수량)조건(?:이|은)(?P<to>[가-힣]{2,16}?)에도?적용", query)
    return match


def _scope_question(question: str) -> tuple[str, str] | None:
    match = _scope_question_match(question)
    return (_scope_text(match["from"]), _scope_text(match["to"])) if match is not None else None


def _without_scope_question(question: str) -> str:
    text = compact(question)
    while (match := _scope_question_match(text)) is not None:
        text = text[:match.start()] + text[match.end():]
    return text


def _policy_evidence_matches(question: str, known: dict, item: Evidence, documents: dict | None) -> bool:
    metadata = (documents or {}).get(item.hit.document_id, {})
    if comparison_policy_countries(question):
        return True
    country, direction = known.get("destination_country"), known.get("direction")
    return not ((country in {"CN", "KR"} and metadata.get("country") in {"CN", "KR"} and metadata["country"] != country)
                or (direction in {"INBOUND", "OUTBOUND"} and metadata.get("direction") in {"INBOUND", "OUTBOUND"} and metadata["direction"] != direction))


def _missing_qualitative(answer: str, check: dict, valid_ids: set[str] | None) -> list[dict]:
    units = [u for u in _conclusion_units(answer) if valid_ids is None or (
        check["evidence_id"] in valid_ids and f'[{check["evidence_id"]}]' in u)]
    absent = [atom for atom in check["required_limits"] if not _qualitative_present(atom, units)]
    return [{**check, "missing_limits": absent}] if absent else []


def _normalized_checks(checks: list[dict]) -> list[dict]:
    return [{**check, "required_limits": [
        {"relation": "max", **atom} if atom["kind"] in {"measure", "frequency"} else atom
        for atom in check["required_limits"]]} for check in checks]



def _same_limit(required: dict, found: dict, required_names, found_names) -> bool:
    left, right = required.get("distribution"), found.get("distribution")
    if left != right and not (left == "each" and right is None and len(found_names) == 1
                             or left is None and right == "each" and len(required_names) == 1):
        return False
    return left != "ambiguous" and ({k:v for k,v in required.items() if k != "distribution"}
                                    == {k:v for k,v in found.items() if k != "distribution"})
