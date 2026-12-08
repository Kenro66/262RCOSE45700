"""Exact metric normalization only; no currency or policy interpretation."""

import re
import unicodedata
from decimal import Decimal


METRIC_UNITS = {
    'ml': ('ml', 1), '毫升': ('ml', 1), '밀리리터': ('ml', 1),
    'l': ('ml', 1000), '升': ('ml', 1000), '리터': ('ml', 1000),
    'g': ('g', 1), '克': ('g', 1), '그램': ('g', 1),
    'kg': ('g', 1000), '千克': ('g', 1000), '킬로그램': ('g', 1000),
}
METRIC = re.compile(r'(?<![0-9a-z.,])(?P<number>[+\-−]?\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<unit>'
                    + '|'.join(sorted(METRIC_UNITS, key=len, reverse=True)) + r')(?![a-z])', re.I)


def metric_value(value: str, unit: str) -> tuple[str, str]:
    canonical, factor = METRIC_UNITS.get(unit, (unit, 1))
    return format((Decimal(value) * factor).normalize(), 'f'), canonical


def metric_matches(text: str):
    text = unicodedata.normalize('NFKC', text).casefold()
    for match in METRIC.finditer(text):
        yield match, metric_value(match['number'].replace(',', '').replace('−', '-'), match['unit'])
