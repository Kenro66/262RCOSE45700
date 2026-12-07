"""Conservative corpus-scope gate, separate from nationality and travel route.

Only CN/KR policy is supported by the current corpus contract. Recognized names
are an extensible vocabulary, not evidence that a country's laws are known.
Unknown/ambiguous relations request the policy country rather than guessing it.
"""

import re
from typing import Any, Literal

from .state import ClarificationQuestion

SUPPORTED = {"CN", "KR"}
COUNTRIES = {
    "中国": "CN", "中国内地": "CN", "中国大陆": "CN", "중국": "CN",
    "韩国": "KR", "한국": "KR", "日本": "JP", "일본": "JP",
    "泰国": "TH", "태국": "TH", "新加坡": "SG", "싱가포르": "SG",
    "越南": "VN", "베트남": "VN", "美国": "US", "미국": "US",
    "法国": "FR", "프랑스": "FR", "德国": "DE", "독일": "DE",
    "英国": "GB", "영국": "GB", "澳大利亚": "AU", "호주": "AU",
    "加拿大": "CA", "캐나다": "CA", "马来西亚": "MY", "말레이시아": "MY",
}
NAME = re.compile("|".join(re.escape(s) for s in sorted(COUNTRIES, key=len, reverse=True)))
POLICY = r"(?:海关|政策|法规|税收办法|通关规定|免税规定|세관|정책|규정|관세)"


def normalize_korean_border_regions(question: str) -> str:
    """Comparison view only: mainland qualifiers retain the named policy country."""
    question = re.sub(r'(?<![가-힣A-Za-z])(' + NAME.pattern + r')\s+(?:본토|대륙)'
                      r'(?=(?:(?:에|으로|로|에서)\s*|\s+)(?:(?:직접|바로)\s+)?(?:입국|출국))', r'\1', question)
    return re.sub(r'(?<![가-힣A-Za-z])(' + NAME.pattern + r')((?:에|으로|로|에서)\s*)(?:직접|바로)\s+(?=입국|출국)',
                  r'\1\2', question)


def question_policy_countries(question: str) -> tuple[set[str], set[str]]:
    """Return explicit policy targets and all mentions; mentions never set scope.

    A named customs-policy target takes priority over border legs in a route.
    Mixed border legs without an explicit policy target remain ambiguous.
    """
    question = normalize_korean_border_regions(question)
    mentioned: set[str] = set()
    policies: set[str] = set()
    borders: set[str] = set()
    for match in NAME.finditer(question):
        name = match[0]
        if re.search(r"[가-힣]", name) and match.start() and re.match(r"[가-힣A-Za-z]", question[match.start()-1]):
            continue
        before, after = question[max(0, match.start()-24):match.start()], question[match.end():match.end()+48]
        before = re.split(r"[，。！？；,;\n]|而是|只问|仅问|只咨询|只讨论", before)[-1]
        if re.match(r"香港|澳门|台湾", after):
            continue  # Do not classify a distinct region by the 'China' prefix.
        code = COUNTRIES[name]
        mentioned.add(code)
        if re.search(r"[\"'“”「」]", question):
            continue
        if re.search(
            r"不是|并非|不问|不咨询|不涉及|不讨论|而非|不入境|不出境|不进入|"
            r"(?:无需|无须|不必)\s*(?:进入|入境|出境|离境)", before,
        ):
            continue
        if re.match(r"(?:이|가)?\s*(?:아닌|아니라)", after):
            continue
        if re.search(r"可能|不确定|或者|还是|아마|미정|혹은|또는", question):
            continue
        if re.match(r"(?:的|의)?\s*" + POLICY + r"(?:的|의)?\s*(?:人员|工作人员|官员|직원|공무원)", after):
            continue
        if re.match(r"(?:的|의)?\s*(?:" + POLICY + r"){1,2}(?:이|가|은|는)?\s*(?:不是|并非|아닌|아니)", after):
            continue
        if re.match(r"(?:에|으로|로|에서)?\s*(?:입국|출국)(?:하[지려]?|은|는|이|가)?\s*(?:않|안|못|아니)", after):
            continue
        direct = re.match(r"(?:的|의)?\s*" + POLICY, after)
        border_policy = re.match(r"\s*(?:入境|出境)(?:的)?\s*" + POLICY, after)
        korean_border_policy = re.match(r"\s*(?:입국|출국)\s*" + POLICY, after)
        if direct or border_policy or korean_border_policy:
            policies.add(code)
            continue
        origin = re.search(r"(?:从|由|来自|自|经|经由|途经)\s*$", before)
        if re.match(r"\s*(?:入境|出境)(?!免税店|商店)", after) and not origin:
            borders.add(code)
        if re.search(r"(?:入境|进入|出境|离境)\s*$", before) and not re.match(r"人|旅客|居民|国籍|香港|澳门|台湾", after):
            borders.add(code)
        if re.match(r"(?:에|으로|로)\s*입국|에서\s*출국", after):
            borders.add(code)
        if re.match(r"\s+(?:입국|출국)(?!장)", after):
            borders.add(code)
    if policies:
        return policies, mentioned
    # An itinerary can cross more than one policy border. Do not pick one.
    return (borders if len(borders) == 1 else set()), mentioned


def policy_scope_action(question: str, known: dict[str, Any]) -> Literal["continue", "refuse", "clarify"]:
    targets, mentioned = question_policy_countries(question)
    if targets - SUPPORTED:
        return "refuse"
    if targets or known.get("destination_country") in SUPPORTED:
        return "continue"
    if mentioned - SUPPORTED:
        return "clarify"
    return "continue"


def policy_country_question(question: str) -> ClarificationQuestion:
    ko = bool(re.search(r"[가-힣]", question))
    return ClarificationQuestion(field="destination_country", type="text", options=[], question=(
        "어느 국가 또는 지역의 세관 정책을 문의하시나요? 국적이나 출발지가 아닌 정책 적용 국가를 알려 주세요."
        if ko else "请说明您查询哪个国家或地区的海关政策，而不是旅客国籍或出发地。"))
