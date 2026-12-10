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
from ..measurements import metric_value
from .conditions import comparison_policy_countries

NUMBER = r"(?:(?:(?<![0-9.])[+\-−])?\d+(?:\.\d+)?(?:万|만)?|[零〇一二两三四五六七八九十百千万]+|열두|열한|열|스물|[일이삼사오육칠팔구]?십[일이삼사오육칠팔구]?|다섯|여섯|일|이|삼|사|오|육|칠|팔|구|한|두|세|네)"
UNIT = {
    "毫升": "ml", "밀리리터": "ml", "ml": "ml", "升": "l", "리터": "l", "l": "l",
    "克": "g", "그램": "g", "g": "g", "千克": "kg", "킬로그램": "kg", "kg": "kg",
    "个": "count", "件": "count", "개": "count", "支": "stick", "瓶": "bottle", "병": "bottle",
    "美元": "usd", "달러": "usd", "usd": "usd", "韩元": "krw", "원": "krw", "元": "cny",
}
MEASURE = re.compile(r"(?P<value>" + NUMBER + r")\s*(?P<unit>" + "|".join(
    '개(?!월)' if unit == '개' else unit for unit in sorted(UNIT, key=len, reverse=True)) + r")", re.I)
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
        if value is not None:
            value, unit = metric_value(value, UNIT[match['unit'].lower()])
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
    ranged = re.sub(r'(\d+(?:\.\d+)?)(?:('+units+r'))?(?:-|–|—|至|到|~|～)(\d+(?:\.\d+)?)(\s*(?:'+units+r'))',
                    lambda m: m[1]+(m[2] or m[4])+'以上'+m[3]+m[4]+'以下', compact(text))
    for clause in clauses(ranged):
        end = 0
        local_subjects: list[str] = []
        if not MEASURE.search(clause) and not FREQUENCY.search(clause):
            heads = [key for key, pattern in SUBJECTS.items() if re.search(pattern, clause)]
            if heads:
                previous_subjects = heads
        for match in MEASURE.finditer(clause):
            prefix = clause[end:match.start()]
            subjects = measure_subjects(prefix)
            if local_subjects and re.fullmatch(r'(?:이상|이하|부터|까지|에서|및|에서부터|至|到|以上|以下|且|并且|至少|最多|不得超过|不超过|不少于)*', prefix):
                subjects = local_subjects
            elif len(previous_subjects) == 1 and re.fullmatch(r'(?:但|但是|实际|也|仍|可以|可|允许|并且|且|其|该物品|上述物品|最多|至少|超过|이지만|하지만|그러나|그런데|실제로는|실제로|사실은|또한|최대|최소|초과)+', prefix):
                subjects = previous_subjects
            elif len(previous_subjects) == 1 and re.fullmatch(
                    r'(?:其|该物品|上述物品|해당물품|그물품)(?:的|免税|容量|重量|数量|价值|限额|上限|下限|为|是|은|는|의|면세|용량|한도|상한|하한|최대|최소)*', prefix):
                subjects = previous_subjects
            elif len(previous_subjects) == 1 and re.fullmatch(
                    r'(?:免税|容量|重量|数量|价值|限额|上限|下限|면세|용량|중량|수량|한도|상한|하한)+(?:为|是|은|는)?', prefix):
                subjects = previous_subjects
            # A prior quantity's suffix belongs to that quantity, not the next.
            local = clause[end:]
            if end:
                local = re.sub(r'^(?:이상|이하|以上|以下)', '', local)
            local_match = MEASURE.search(local)
            assert local_match is not None
            result.extend(({**atom, 'relation': constraint_relation(local, local_match.start(), local_match.end())}, subjects)
                          for atom in limits(match.group()))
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
    # A duration condition before a monetary/quantity bound is not that bound's
    # comparator ("1개월 미만이면 ... 90달러" does not mean less than 90 dollars).
    prefix = re.sub(r'\d+개월(?:미만|이상|이하|초과)', '', prefix)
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


def transport_kind(text: str) -> str:
    air = bool(re.search(r'국제무역기|항공기', text))
    sea = bool(re.search(r'국제무역선|선박', text))
    return 'air' if air and not sea else 'sea' if sea and not air else ''


def scoped_source_units(text: str, question: str) -> list[str]:
    units = source_units(text)
    requested = transport_kind(question)
    if not requested or not re.search(r'승무원', question):
        return units
    active, excluded = '', False
    result = []
    ordinary = bool(re.search(r'일반\s*물품', question))
    for unit in units:
        if re.match(r'\s*[①②③④⑤⑥⑦⑧⑨⑩]', unit):
            active = ''
            excluded = ordinary and bool(re.search(r'술|담배', unit.split('\n')[0]))
        branch = transport_kind(unit)
        if branch:
            active = branch
        if not excluded and active in ('', requested):
            result.append(unit)
    return result


def duration_signature(text: str) -> list[list[str]]:
    return [[value, relation] for value, relation in re.findall(r'(\d+)개월(미만|이상|이하|초과)', compact(text))]


def duration_schedule(question: str) -> bool:
    return bool(re.search(r'기간', question) and re.search(r'따라|각각|달라|구분', question))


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
    for row in scoped_source_units(text, question):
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


def role_scoped_units(units: list[str]) -> list[str]:
    """Split independently quantified roles, never a shared multi-role limit."""
    result = []
    for unit in units:
        if len(roles(unit)) < 2:
            result.append(unit)
            continue
        view = compact(unit)
        positions = sorted({m.start() for pattern in ROLES.values() for m in re.finditer(pattern, view)})
        boundaries = [0]
        for position in positions[1:]:
            if limits(view[boundaries[-1]:position]):
                boundaries.append(position)
        if len(boundaries) == 1:
            result.append(unit)
        else:
            result.extend(view[a:b] for a, b in zip(boundaries, boundaries[1:] + [len(view)]))
    return result


def source_role_view(question: str, known: dict) -> set[str]:
    supplied = known.get('traveler_status')
    found = roles(supplied) if isinstance(supplied, str) else set()
    explicit = roles(question)
    if str(known.get('is_professional_crew', known.get('crew', ''))).casefold() in {'false', '否'}:
        explicit.discard('crew')
    frequency = str(known.get('frequent_traveler', '')).casefold()
    if frequency in {'true', '是'}:
        found.add('frequent_traveler')
    elif (frequency in {'false', '否'} and known.get('direction') == 'INBOUND'
          and str(known.get('is_professional_crew', known.get('crew', ''))).casefold() in {'false', '否'}):
        # Source-row selection only: explicit negative exception facts select
        # the ordinary incoming-passenger row, not a resident/nonresident status.
        found.add('general_traveler')
        explicit.discard('frequent_traveler')
    return found | explicit


def bound_units(question: str, known: dict, units: list[str]) -> tuple[list[str], bool]:
    target = requested_target(question, known)
    supplied_role = known.get("traveler_status")
    explicit_roles = roles(question)
    known_roles = roles(supplied_role) if isinstance(supplied_role, str) else set()
    # Negated/alternative identities are not an affirmative declaration.
    ambiguous = any(re.search(r'(?:不是|并非)\s*(?:' + pattern + ')', question)
                    for pattern in ROLES.values()) or bool(re.search(r'아닌|아니라', question))
    target_roles = source_role_view(question, known)
    incompatible = any(pair <= target_roles for pair in (
        {'resident_traveler', 'non_resident_traveler'}, {'general_traveler', 'frequent_traveler'}))
    if incompatible or ambiguous:
        target_roles = set()
    matched = []
    subjects = []
    unresolved = False
    for unit in role_scoped_units(units):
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
            elif not row_roles.intersection(target_roles):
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
                          duration_schedule(question) and duration_signature(matched[i])
                          and duration_signature(matched[j])
                          and duration_signature(matched[i]) != duration_signature(matched[j])) and not (
                          len(age_categories(question)) == 2
                          and age_scope(matched[i], applicability_only=True)
                          and age_scope(matched[j], applicability_only=True)
                          and age_scope(matched[i], applicability_only=True) != age_scope(matched[j], applicability_only=True))}
    return [unit for i, unit in enumerate(matched) if i not in ambiguous_rows], unresolved or bool(ambiguous_rows)


def applicable_support_ids(audit: dict, selected: set[str]) -> set[str]:
    """Hard obligations require an audited applicable source, not retrieval alone."""
    applicable = set(selected)
    for key in ('applicability', 'complete_answer', 'exceptions'):
        coverage = audit.get(key, {})
        if coverage.get('status') == 'supported' and coverage.get('affects_core'):
            applicable.update(s['chunk_id'] for s in coverage.get('support', []))
    return applicable


def unaudited_candidate(audit: dict, applicable: set[str], chunk_id: str) -> bool:
    return bool(audit.get('accepted_sufficient') and applicable and chunk_id not in applicable)


def inapplicable_crew_amounts(question: str, known: dict, text: str) -> bool:
    """Explaining non-eligibility does not require quoting every crew allowance."""
    negative = str(known.get('is_professional_crew', known.get('crew', ''))).casefold() in {'false', '否'}
    eligibility = bool(re.search(r'适用|套用|적용받|적용할', question))
    numeric_request = bool(re.search(r'\d|多少|几|얼마|몇', question))
    return negative and eligibility and not numeric_request and bool(re.search(r'乘务员|승무원', text))


def mismatched_document_scope(question: str, known: dict, metadata: dict) -> bool:
    if comparison_policy_countries(question):
        return False
    country, direction = known.get('destination_country'), known.get('direction')
    if country in {'CN', 'KR'} and metadata.get('country') in {'CN', 'KR'} and metadata['country'] != country:
        return True
    return bool(direction in {'INBOUND', 'OUTBOUND'} and metadata.get('direction') in {'INBOUND', 'OUTBOUND'}
                and metadata['direction'] != direction)


def rule_checks(question: str, known: dict, evidence: list[Evidence], audit: dict,
                documents: dict | None = None) -> list[dict]:
    """Attach recognizable limits to a grounded conclusion and exact source unit.

    Bind rows by their source boundary, explicit role and item, without treating
    all same-role rows as one rule. Unresolved scope is explicit repair/refusal
    feedback. A bare frequency cannot cross a new subject or exception.
    """
    claim = audit.get("core_claim") or question
    target = requested_target(question, known)
    selected = {s["chunk_id"] for s in audit.get("core_support", [])}
    if selected and not any(item.hit.chunk_id in selected for item in evidence):
        return []  # Invalid audit support is not authority to invent a source.
    result: list[dict] = []
    definition_audit = audit.get('definitions', {})
    definition_ids = selected | {s['chunk_id'] for s in definition_audit.get('support', [])
                                 if definition_audit.get('status') == 'supported'}
    applicable = applicable_support_ids(audit, selected)
    for item in evidence:
        if unaudited_candidate(audit, applicable, item.hit.chunk_id) or inapplicable_crew_amounts(question, known, item.hit.text):
            # Retrieval is a candidate set, not a finding of legal applicability.
            # During the evidence decision all candidates are still presented.
            # Once audited, only grounded applicable clauses impose hard answer
            # obligations. Check ALL requested quantities within each such chunk,
            # independently of omissions in the model's core_claim.
            continue
        metadata = (documents or {}).get(item.hit.document_id, {})
        if mismatched_document_scope(question, known, metadata):
            continue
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
        scope_question = question + (' 成年' if category == 'adult' else ' 未成年' if category == 'minor' else '')
        units, unresolved = bound_units(scope_question, known, applicable_units(item.hit.text, scope_question))
        if unresolved:
            result.append({"conclusion": claim, "applicability": dict(known),
                           "chunk_id": item.hit.chunk_id, "evidence_id": item.evidence_id,
                           "source_unit": item.hit.text, "required_limits": [],
                           "required_subjects": list(dict.fromkeys(n for atom, names in bound_atoms(item.hit.text)
                                                     if atom['kind'] == 'measure' for n in names
                                                     if requested_subject(n, target))),
                           "binding_error": "Applicable traveler category cannot be established; do not guess a rule or borrow its limits"})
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
                        "duration_signature": duration_signature(unit) if duration_schedule(question) else [],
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
    return result


def support_signature(check: dict) -> tuple:
    """Normalize only typography/copulas, not legal scope or conditions."""
    text = compact(check.get('comparison_clause', check['source_unit']))
    text = re.sub(r'(?<=[\u3400-\u9fff])为(?=' + NUMBER + r')', '', text)
    text = re.sub(r'[，,；;。！？!?:：]|\.(?!\d)', '', text)
    header = re.split(r'[，,；;。]', check['source_unit'])[0]
    qualifiers = tuple(compact(c) for c in re.split(r'[，,；;。]', check['source_unit'])
                       if re.search(r'仅|只限|限于|必须|不得|如果|除|但|其中|不适用|未满|自用|适用于|成年|성인|미성년', c))
    return (text, tuple(sorted(roles(header))), qualifiers, check.get('branch_scope'), tuple(check.get('source_scope', ())), check.get('age_scope'),
            tuple(sorted(check['applicability'].items())),
            tuple(tuple(sorted(a.items())) for a in check['required_limits']),
            tuple(check.get('required_subjects', [])), tuple(tuple(v) for v in check.get('duration_signature', [])))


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
        r'(?:또한|그리고)?(?:해당|위|상기)(?:면세)?한도(?:의이용횟수)?(?:는|은)?', text)
    if prefix:
        tail = text[prefix.end():]
        match = FREQUENCY.match(tail)
        if match and re.fullmatch(r'(?:만이용가능합니다|(?:으)?로제한됩니다|만가능합니다|만허용됩니다)?', tail[match.end():]):
            return match[0]
    return None


def missing_limits(answer: str, checks: list[dict], valid_ids: set[str] | None = None) -> list[dict]:
    missing = []
    for check in checks:
        if check.get("binding_error"):
            missing.append({**check, "missing_limits": []})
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
            if check.get('duration_signature'):
                return [binding for part in clauses(text)
                        if duration_signature(part) == check['duration_signature']
                        for binding in bound_atoms(part, context)]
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
                                  and any(atom in c['required_limits'] and any(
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
            any(atom == found and any(same_subject(required, name) for name in names)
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
