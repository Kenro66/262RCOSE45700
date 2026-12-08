"""Conservative numeral equivalence; validation copies only, never source edits."""
import re
import unicodedata
from decimal import Decimal

from .measurements import metric_value

NUM = r"(?:[0-9]+(?:,[0-9]{3})*(?:[.][0-9]+)?|[零〇一二两三四五六七八九十百千万亿兆]+|[일이삼사오육칠팔구십백천]+|열여덟|스물|다섯|여섯|한|두|세|네)"
UNITS = {"元人民币":"cny", "人民币":"cny", "위안":"cny", "rmb":"cny", "元":"cny",
         "美元":"usd", "달러":"usd", "usd":"usd", "韩元":"krw", "원":"krw",
         "周岁":"age", "岁":"age", "세":"age", "毫升":"ml", "밀리리터":"ml", "ml":"ml",
         "升":"l", "리터":"l", "l":"l", "个":"count", "件":"count", "개":"count", "支":"stick", "개비":"stick", "瓶":"bottle", "병":"bottle",
         "克":"g", "그램":"g", "g":"g", "千克":"kg", "킬로그램":"kg", "kg":"kg"}
# Shared currency grammar: a trailing qualifier is part of the unit, not prose.
CURRENCY_UNITS = {"元人民币":"cny", "元人民幣":"cny", "人民币":"cny", "人民幣":"cny", "元":"cny",
                  "rmb":"cny", "cny":"cny", "위안":"cny", "元港币":"hkd", "元港幣":"hkd",
                  "港币":"hkd", "港幣":"hkd", "港元":"hkd", "hkd":"hkd", "홍콩달러":"hkd",
                  "美元":"usd", "usd":"usd", "달러":"usd", "韩元":"krw", "원":"krw", "krw":"krw"}
UNITS.update(CURRENCY_UNITS)
_CURRENCY_LABEL = "|".join(sorted((k for k in CURRENCY_UNITS if k not in {"元", "원"}), key=len, reverse=True))
LITERAL = re.compile(r"(?<![0-9零〇一二两三四五六七八九十百千万亿兆일이삼사오육칠팔구십백천])(?P<sign>[+−-]|负|正|마이너스)?(?P<num>"+NUM+r")(?P<unit>"+"|".join(sorted(UNITS,key=len,reverse=True))+r")(?![a-z])", re.I)
OBJECTS = {"baggage":r"行李物品|휴대품|휴대물품", "minor":r"未成年人|미성년자", "device":r"设备|装置|烟具|장비|기기",
           "liquid":r"烟液|액상|액체", "postal":r"寄递物品|우편물", "cash":r"现金|현금", "cartridge":r"烟弹|카트리지|팟",
           "cigarette":r"香烟|卷烟|(?<!전자)담배", "cigar":r"雪茄|시가", "tobacco":r"烟丝|잎담배", "perfume":r"香水|향수", "alcohol":r"酒精饮料|酒类|주류|술"}
ROLES = {"nonresident":r"非居民旅客|비거주(?:자)?여행자", "resident":r"(?<!非)居民旅客|(?<!비)거주(?:자)?여행자"}


def integer(token: str) -> Decimal | None:
    if re.fullmatch(r"[0-9]+(?:,[0-9]{3})*(?:[.][0-9]+)?", token):
        return Decimal(token.replace(",", ""))
    native = {"한":1,"두":2,"세":3,"네":4,"다섯":5,"여섯":6,"열여덟":18,"스물":20}
    if token in native:
        return Decimal(native[token])
    korean = bool(re.search(r"[가-힣]",token))
    token = token.translate(str.maketrans("일이삼사오육칠팔구십백천", "一二三四五六七八九十百千"))
    digits = dict(zip("零〇一二两三四五六七八九", (0,0,1,2,2,3,4,5,6,7,8,9)))
    if re.search(r"[万亿]", token):
        for marker, scale in (("亿", 100000000), ("万", 10000)):
            if marker not in token:
                continue
            if token.count(marker) != 1:
                return None
            high, low = token.split(marker)
            if low and not low.startswith(("零", "〇")) and not re.search(r"[十百千万亿]", low):
                return None  # A bare trailing digit after 万/亿 is colloquially ambiguous.
            upper = integer(high) if high else None
            lower = integer(low.lstrip("零〇")) if low.lstrip("零〇") else Decimal(0)
            if upper is None or lower is None or upper <= 0 or upper >= scale or lower >= scale:
                return None
            return upper * scale + lower
    total, pending, previous, zero = 0, None, 10000, False
    for char in token:
        if char in digits:
            if pending is not None and digits[char] != 0:
                return None
            pending = digits[char]
            zero |= pending == 0
            if pending == 0:
                pending = None
        elif char in "十百千":
            unit = {"十":10,"百":100,"千":1000}[char]
            if unit >= previous:
                return None
            total += (pending or 1)*unit
            pending, previous = None, unit
        else:
            return None
    if pending and previous > 10 and total and not zero and not korean:
        return None  # colloquial 一百二 is ambiguous, not a proven 102.
    return Decimal(total+(pending or 0))



def validation_text(text: str) -> str:
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text).casefold())
    text = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", text)
    text = re.sub(r"(\d+(?:\.\d+)?)(?:万|만)(?=元|원|위안)",
                  lambda m: format(Decimal(m[1]) * 10000, "f"), text)
    units = "|".join(sorted(UNITS, key=len, reverse=True))
    return re.sub(r"(?<![\d.−-])(\d+(?:\.\d+)?)(?:" + r"(" + units + r"))?(?:-|–|—|至|到|~|～)(\d+(?:\.\d+)?)(" + units + r")(?![a-z])",
                  lambda m: m[1] + (m[2] or m[4]) + "以上" + m[3] + m[4] + "以下", text)

def literals(text: str) -> list[dict]:
    text = validation_text(text)
    # Mask only non-numeric product glosses in the validation copy. Keep offsets
    # and preserve any quantitative/negative content for the guard to inspect.
    text = re.sub(r"\([^()]*\)", lambda m: " " * len(m[0]) if not LITERAL.search(m[0])
                  and m[0][1:-1] not in UNITS and not re.search(r"不|无|未|非|아니|않|없|금지|제한", m[0]) else m[0], text)
    found: list[dict] = []
    for m in LITERAL.finditer(text):
        value = None if m["sign"] else integer(m["num"])  # Signed quantities are not unsigned allowances.
        start=max(text.rfind(mark,0,m.start()) for mark in "，,；;。!?！？")+1
        end=min([pos for mark in "，,；;。!?！？" if (pos:=text.find(mark,m.end()))>=0] or [len(text)])
        context=text[start:end]
        before = text[max(start,m.start()-12):m.start()]
        tail = text[m.end():]
        annotation = re.match(r"^[(]([a-z가-힣]+)[)]", tail)
        if annotation and UNITS.get(annotation[1]) == UNITS[m["unit"].lower()]:
            tail = tail[annotation.end():]  # Only the same explicit currency alias.
        if value is not None:
            tail = equivalent_annotation_tail(text, m, value, tail)
        if m["unit"].lower() in CURRENCY_UNITS:
            before = re.sub(r"(?<![a-z])(?:" + _CURRENCY_LABEL + r")$", "", before)
        bound = comparison(before, tail[:24])
        objects = literal_object(context, m.start()-start, m.end()-start)
        previous = [a for a in found if a["end"] <= m.start() and a["start"] >= start]
        if previous and re.fullmatch(r"以上|이상|以下|이하", text[previous[-1]["end"]:m.start()]):
            objects = previous[-1]["objects"]
            bound = comparison("", tail[:24])
        if start and re.fullmatch(r"(?:总值|金额|数量|总量)(?:不超过|超过|最多|至少)?", context[:m.start()-start]):
            prior_start = max(text.rfind(mark, 0, start-1) for mark in "，,；;。!?！？") + 1
            prior = text[prior_start:start-1]
            if not LITERAL.search(prior):
                carried = literal_object(prior + context, len(prior)+m.start()-start, len(prior)+m.end()-start)
                if carried:
                    objects = carried
        # Role is chosen from the closest preceding category, not all categories
        # elsewhere in the same source sentence.
        role_start=max(text.rfind(mark,0,m.start()) for mark in "；;。!?！？")+1
        roles=[(match.start(),key) for key,pattern in ROLES.items() for match in re.finditer(pattern,text[role_start:m.start()])]
        role=max(roles)[1] if roles else None
        unit_text = m["unit"].lower()
        unit = resolve_currency(text, m.start(), m.end(), unit_text)
        if unit is None:
            value, unit = None, "unresolved_currency"
        if value is not None:
            canonical, unit = metric_value(str(value), unit)
            value = Decimal(canonical)
        found.append({"value":value,"unit":unit,"bound":bound,
                      "objects":objects,"role":role,"distribution": quantity_distribution(context[:m.start()-start], objects),"notation":m["num"],
                      "start":m.start(),"end":m.end(),"number_end":m.end("num"),"context":context,
                      "nominal":bound == "eq" and _nominal_fragment(context, m.start()-start, m.end()-start),
                      "object_options": ([{k for k,p in OBJECTS.items() if re.search(p,part)}
                                          for part in re.split(r"或者|또는|혹은",context)]
                                         if re.search(r"或者|또는|혹은", context) and len(list(LITERAL.finditer(context))) == 1 else [objects])})
    return found + frequency_literals(text) + date_literals(text)


def equivalent_annotation_tail(text: str, match: re.Match, value: Decimal, tail: str) -> str:
    """Share a comparator only inside an explicit same-value/unit parenthesis."""
    if tail.startswith("("):
        annotation = LITERAL.match(tail, 1)
        if (annotation and tail[annotation.end():].startswith(")")
                and integer(annotation["num"]) == value
                and UNITS[annotation["unit"].lower()] == UNITS[match["unit"].lower()]):
            return tail[annotation.end()+1:]
    if tail.startswith(")"):
        prefix = text[:match.start()]
        if prefix.endswith("("):
            previous = [m for m in LITERAL.finditer(prefix[:-1]) if m.end() == len(prefix)-1]
            if (previous and integer(previous[-1]["num"]) == value
                    and UNITS[previous[-1]["unit"].lower()] == UNITS[match["unit"].lower()]):
                return tail[1:]
    return tail


def literal_object(context: str, begin: int, end: int) -> set[str]:
    coordinated = coordinated_objects(context, begin, end)
    if coordinated is not None:
        return coordinated
    mentions = [(m.start(), m.end(), key) for key, pattern in OBJECTS.items()
                for m in re.finditer(pattern, context)]
    previous = [m for m in mentions if m[1] <= begin]
    if previous:
        return {max(previous, key=lambda m: m[1])[2]}
    following = [m for m in mentions if m[0] >= end]
    next_number = LITERAL.search(context, end)
    if following:
        nearest = min(following, key=lambda m: m[0])
        if next_number is None or nearest[0] < next_number.start():
            return {nearest[2]}
    # No recognized item is not proof that the answer omitted its subject.
    suffix = context[end:]
    suffix = re.sub(r"^(?:以内|以下|以上|이하|이내|이상|미만|초과)", "", suffix)
    suffix = re.sub(r"(?:\[e[0-9]+\])", "", suffix)
    suffix = re.sub(r"^(?:的|분의)", "", suffix).strip(".。")
    suffix = re.sub(r"^(?:海关)?(?:予以)?免税放行$", "", suffix)
    suffix = re.sub(r"^物品(?:应当申报|须申报|需要申报)?$", "", suffix)
    if not re.fullmatch(r"(?:한도|수량)?(?:입니다|이다|입니다만|만|까지|이내입니다|이하입니다|이상입니다)?", suffix):
        trailing = re.match(r"[\u3400-\u9fff]{2,}|[가-힣]{2,}", suffix)
        if trailing:
            return {"unknown:" + trailing[0]}
    prefix = context[:begin]
    for pattern in ROLES.values():
        prefix = re.sub(pattern, "", prefix)
    prefix = re.sub(r"(?:不得超过|不超过|不少于|不低于|不高于|不大于|不小于|至多|最多|至少|超过|低于|高于|小于|大于|不满|未满|최대|최소)$", "", prefix)
    prefix = re.sub(r"(?:可以|允许|免税|携带|总值|金额|数量|重量范围|容量|限额|额度|上限|限量|一般|该物品|物品|中国|韩国|合成规则|合成测试|为|是|的|合计|限于|仅限|은|는|이|가|수량|한도|총액)", "", prefix)
    if re.search(r"(?:示例|例子|规定|规则|资料|예시|규정|자료)$", prefix):
        return set()  # A rule/example label is not a newly named goods category.
    unknown = re.search(r"[\u3400-\u9fff]{2,}|[가-힣]{2,}", prefix)
    return {"unknown:" + unknown[0]} if unknown else set()


def equivalent(candidate: dict, sources: list[dict]) -> bool:
    """One literal must be justified by one intact source rule, never a union."""
    matches = [s for s in sources if candidate["value"] == s["value"] and candidate["unit"] == s["unit"]
               and candidate["bound"] is not None and s["bound"] is not None
               and candidate["value"] is not None
               and (candidate["bound"] == s["bound"] or (
                   candidate.get("nominal") and candidate["notation"] == s["notation"]))
               and candidate["role"] == s["role"]
               and _distribution_supported(candidate, s)
               and _objects_supported(candidate, s)]
    if candidate["objects"]:
        return bool(matches)
    # An omitted item can refer to a single unambiguous unit-bearing rule.
    # Multiple source rules/categories are not resolved by equal numeric values.
    unit_rules = {(s["value"], s["bound"], s["role"], frozenset(s["objects"]))
                  for s in sources if s["unit"] == candidate["unit"] and s["role"] == candidate["role"]}
    return bool(matches) and len(unit_rules) == 1


# Match complete operators at the literal boundary. Long negated forms must
# consume their positive substring; no comparison is inferred from a union of
# words on opposite sides of the number.
PREFIX = {
    "gte": r"(?:不得|不能|不应|不可|不准|不允许)(?:低于|少于|小于)|不少于|不低于|不小于|至少|최소",
    "lte": r"(?:不得|不能|不应|不可|不准|不允许)(?:高于|超过|大于)|严禁超过|禁止超过|不超过|不高于|不大于|至多|最多|최대",
    "lt": r"不满|未满|少于|低于|小于",
    "gt": r"超过|高于|大于",
}
SUFFIX = {
    "gte": r"미만(?:이|은|가)?아[니닌닙]|미만이지않|이상|以上|보다낮지않",
    "lte": r"(?:를|을)?(?:초과할수없|초과하면안|초과해서는안|초과금지|초과하지않)|넘지않|이하|이내|以内|以下|보다높지않",
    "lt": r"이상(?:이|은|가)?아[니닌닙]|이상이지않|미만|보다낮",
    "gt": r"이하(?:이|는|가)?아[니닌닙]|이하이지않|초과|이내가아[니닌닙]|보다높",
}


def comparison(before: str, after: str) -> str | None:
    found: list[str] = []
    if re.search(r"제한없|제한이없|不受限制|没有限制|不限", before):
        return None
    prefixes = [(len(m[0]), name, m) for name, pattern in PREFIX.items()
                if (m := re.search(r"(?:" + pattern + r")$", before)) is not None]
    if prefixes:
        size = max(length for length, _, _ in prefixes)
        for length, name, match in prefixes:
            if length != size:
                continue
            if re.search(r"并非|不是|非|不$", before[:match.start()]):
                return None
            found.append(name)
    # Longest complete suffix wins; a negative construction must not fall back
    # to an earlier short positive match such as 미만 or 이하.
    options = [(m.end(), name) for name, pattern in SUFFIX.items()
               if (m := re.match(pattern, after)) is not None]
    if options:
        size = max(length for length, _ in options)
        found.extend(name for length, name in options if length == size)
    if len(set(found)) > 1:
        return None
    if found:
        return found[0]
    if re.search(r"不|未|非|최소|최대", before[-4:]) or re.match(r"(?:이상|이하|미만|초과).*아니", after):
        return None
    return "eq"


def _nominal_fragment(context: str, begin: int, end: int) -> bool:
    """A bare table-like label/value has no asserted equality or obligation."""
    labels = "|".join([*OBJECTS.values(), *ROLES.values(), "电子烟", "전자담배", "容量", "数量", "总值", "限额", "限量"])
    return (re.fullmatch(r"(?:" + labels + r")*", context[:begin].replace(" ", "")) is not None
            and re.fullmatch(r"(?:이며|이고)?(?:\[e[0-9]+\])*", context[end:]) is not None)


def normalized_numeric_span(text: str) -> str:
    """Keep the complete source wording while normalizing decimal typography."""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text).casefold())
    return re.sub(r"[0-9]+(?:,[0-9]{3})*(?:[.][0-9]+)?",
                  lambda m: format(Decimal(m[0].replace(",", "")).normalize(), "f"), text)


def coordinated_objects(context: str, begin: int, end: int) -> set[str] | None:
    """Bind every named item in a single shared-measure coordinated phrase."""
    previous = list(LITERAL.finditer(context[:begin]))
    prefix = context[previous[-1].end() if previous else 0:begin]
    following = LITERAL.search(context, end)
    suffix = context[end:following.start() if following else len(context)]
    connector = r"以及|和|与|及|跟|、|와|과|및"
    for phrase in (prefix, suffix):
        for pattern in SUFFIX.values():
            phrase = re.sub(r"^(?:" + pattern + r")", "", phrase)
        parts = re.split(connector, phrase)
        if len(parts) < 2:
            continue
        names = set()
        for part in parts:
            # Comparators and distributive words are predicates, not item names.
            for pattern in PREFIX.values():
                part = re.sub(r"(?:" + pattern + r")$", "", part)
            part = re.sub(r"(?:均|都|各|合计|总共|的|总量|容量|数量|은|는|이|가|모두|각각)+$", "", part)
            part = re.sub(r"^(?:以内|以下|以上|的)", "", part)
            part = re.sub(r"\[e[0-9]+\]|[.。]", "", part)
            known = {key for key, pattern in OBJECTS.items() if re.search(pattern, part)}
            if known:
                names.update(known)
            elif re.fullmatch(r"[\u3400-\u9fff]{1,20}|[가-힣]{2,20}", part):
                names.add("unknown:" + part)
            else:
                break
        else:
            return names
    return None


FREQUENCY_LITERAL = re.compile(
    r"(?:(?:每|限)?(?P<zp>" + NUM + r")(?P<zu>天|日|周|月|年)(?P<zc>" + NUM + r")(?:次|回)|"
    r"(?P<kp>" + NUM + r")(?P<ku>일|주|월|년)(?P<kc>" + NUM + r")(?:회|번)|"
    r"(?P<word>하루|일주일|한달)(?:에|당)?(?P<wc>" + NUM + r")(?:회|번))")


def frequency_literals(text: str) -> list[dict]:
    """Keep period and count together; equal digits alone prove no frequency."""
    periods = {"天": "day", "日": "day", "일": "day", "周": "week", "주": "week",
               "月": "month", "월": "month", "年": "year", "년": "year"}
    words = {"하루": "day", "일주일": "week", "한달": "month"}
    result = []
    for match in FREQUENCY_LITERAL.finditer(text):
        period = integer(match['zp'] or match['kp'] or '1')
        count = integer(match['zc'] or match['kc'] or match['wc'])
        unit = words[match['word']] if match['word'] else periods[match['zu'] or match['ku']]
        begin = max(text.rfind(mark, 0, match.start()) for mark in "，,；;。!?！？") + 1
        prefix = text[begin:match.start()]
        previous = list(LITERAL.finditer(prefix))
        if previous:
            prefix = prefix[previous[-1].end():]
        objects = {key for key, pattern in OBJECTS.items() if re.search(pattern, prefix)}
        # Only a supported positive frequency may match; do not discard negation.
        tail = text[match.end():match.end()+24]
        denied = re.search(r"不|无|未|非|아니|않|없|최소|至少|不少于", prefix + tail)
        result.append({"value": count, "unit": f"frequency:{unit}:{period}",
                       "bound": None if denied or period is None or re.search(r"[+−-]$", prefix) else "eq", "objects": objects, "role": None,
                       "notation": match[0], "start": match.start(), "end": match.end(),
                       "number_end": match.end(), "context": match[0], "nominal": False,
                       "object_options": [objects]})
    return result



def quantity_distribution(text: str, objects) -> str | None:
    """Joint caps and per-item caps are different rules, not interchangeable words."""
    names = {part for name in objects for part in re.split(r"和|与|及|、", name) if part}
    if len(names) < 2:
        return None
    total = bool(re.search(r"合计|总计|总共|一共|总量|합계|총량", text))
    each = bool(re.search(r"各自|各|分别|每种|각각|각품목", text))
    if total or each:
        return "ambiguous" if total and each else "total" if total else "each"
    if re.search(r"或者|或|또는|혹은", text):
        return None  # Product alternatives are not a joint list of separately carried items.
    # Do not equate two unrecognized distribution phrases merely because both
    # missed the vocabulary. Preserve their remaining source wording instead.
    remainder = text
    for pattern in (*OBJECTS.values(), *ROLES.values()):
        remainder = re.sub(pattern, "", remainder)
    remainder = re.sub(r"^(?:第[零〇一二两三四五六七八九十百千万0-9]+条|제[0-9]+조)", "", remainder)
    for pattern in PREFIX.values():
        remainder = re.sub(r"(?:" + pattern + r")$", "", remainder)
    remainder = re.sub(r"以及|和|与|及|、|와|과|및|[\s:：]", "", remainder)
    return "source_wording:" + remainder


def _distribution_supported(candidate: dict, source: dict) -> bool:
    left, right = candidate.get("distribution"), source.get("distribution")
    return left == right and left != "ambiguous" or (
        left is None and right == "each" and len(candidate["objects"]) == 1)


def _objects_supported(candidate: dict, source: dict) -> bool:
    return (candidate["unit"] == source["unit"] == "date" and candidate["objects"] == {"date:unspecified"}
            and any(o.endswith(":at:positive") for o in source["objects"])) or (not candidate["objects"] or all(option in source.get("object_options", [source["objects"]])
            for option in candidate.get("object_options", [candidate["objects"]])) or (
        source.get("distribution") == "each" and len(candidate["objects"]) == 1
        and candidate["objects"].issubset(source["objects"])))



def _currency_hint(fragment: str, *, before: bool) -> str | None:
    terms = _CURRENCY_LABEL
    fragment = re.sub(r"(?:不超过|最多|至多|至少|限额为?|최대|최소)$", "", fragment) if before else fragment.lstrip("(")
    match = re.search(r"(?<![a-z])(?:" + terms + r")$", fragment) if before else re.match(r"(?:" + terms + r")(?![a-z])", fragment)
    if match:
        return CURRENCY_UNITS[match[0]]
    unknown = re.search(r"[\u3400-\u9fff]{1,6}(?:币|幣|元)$", fragment) if before else re.match(r"[\u3400-\u9fff]{1,6}(?:币|幣|元)", fragment)
    latin = re.search(r"[a-z]+$", fragment) if before else re.match(r"[a-z]+", fragment)
    return "unknown" if unknown or latin else None


def resolve_currency(text: str, start: int, end: int, unit: str) -> str | None:
    """Bind explicit adjacent prefix/suffix currency labels; never exchange currencies."""
    if unit not in CURRENCY_UNITS:
        return UNITS[unit]
    hints = {hint for hint in (_currency_hint(text[:start], before=True),
                              _currency_hint(text[end:], before=False)) if hint is not None}
    if "unknown" in hints or len(hints) > 1:
        return None
    if unit == "元" and hints:
        return next(iter(hints))
    return CURRENCY_UNITS[unit] if not hints or hints == {CURRENCY_UNITS[unit]} else None


_DATE_EVENT = r"生效|施行|实施|公布|发布|废止|失效|시행|발효|공포|발표|폐지"
_DATE_MODIFIER = r"不是|并非|尚未|仍未|未|不|已经|正式|已|将|起|自|于|为|是|为止|[:：]|부터|은|는|이|가"


def _date_event(before: str, after: str, has_next: bool) -> str | None:
    prefix = re.search(r"(?P<event>" + _DATE_EVENT + r")(?:日期|时间|日|일)?(?P<qual>(?:" + _DATE_MODIFIER + r")*)$", before)
    suffix = re.match(r"(?P<qual>(?:" + _DATE_MODIFIER + r")*)(?P<event>" + _DATE_EVENT + r")", after)
    if suffix and has_next and re.fullmatch(r"(?:日期|时间|日|일)(?:为|是|은|는|[:：])?", after[suffix.end():]):
        suffix = None  # This label introduces the next date, not the current one.
    events = set()
    names = {"生效":"effective", "施行":"effective", "实施":"effective", "시행":"effective", "발효":"effective",
             "公布":"published", "发布":"published", "공포":"published", "발표":"published",
             "废止":"repealed", "폐지":"repealed", "失效":"expired"}
    for match, context in ((prefix, before), (suffix, after)):
        if match is None:
            continue
        qualifier = context[max(0, match.start()-4):match.start()] + match['qual']
        tail = after if match is prefix else after[match.end():]
        denied = bool(re.search(r"不是|并非|尚未|仍未|未|不|非$", qualifier)
                      or re.match(r"(?:이|가)?아[니닌닙]|하지않", tail))
        relation = "as_of" if re.search(r"截至|截止至", before) else "at"
        events.add(names[match['event']] + ":" + relation + (":negative" if denied else ":positive"))
    if len(events) == 1:
        return next(iter(events))
    if not events and re.fullmatch(r"(?:(?:日期|时间)(?:是|为|[:：])?)?", before) and not after:
        return "unspecified"
    return None


def date_literals(text: str) -> list[dict]:
    """Bind each complete valid calendar date to its own event, relation and polarity."""
    from datetime import date

    result = []
    matches = list(re.finditer(r"(?<![\d+−负-])(?P<y>\d{4})(?:年|년)(?P<m>\d{1,2})(?:月|월)(?P<d>\d{1,2})(?:日|일)", text))
    for index, match in enumerate(matches):
        try:
            value = date(int(match['y']), int(match['m']), int(match['d']))
        except ValueError:
            continue
        start = max(text.rfind(mark, 0, match.start()) for mark in "，,；;。!?") + 1
        ends = [p for mark in "，,；;。!?" if (p := text.find(mark, match.end())) >= 0]
        end = min(ends) if ends else len(text)
        before = text[max(start, matches[index-1].end() if index else start):match.start()]
        after = text[match.end():min(end, matches[index+1].start() if index+1 < len(matches) else end)]
        event = _date_event(before, after, index+1 < len(matches) and matches[index+1].start() < end)
        if event is None:
            continue  # Unproven events retain the original conservative source-span check.
        result.append({"value": Decimal(value.strftime('%Y%m%d')), "unit": "date", "bound": "eq",
                       "objects": {"date:" + event}, "object_options": [{"date:" + event}], "role": None,
                       "notation": match[0], "nominal": False, "context": text[start:end],
                       "start": match.start(), "end": match.end(), "number_end": match.end()})
    return result
