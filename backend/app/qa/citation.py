"""Request-local evidence IDs and citation resolution, without database access."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from math import isfinite
import re
from typing import Any
import unicodedata

from ..contracts import Chunk, Citation, DocumentRecord, DocumentStatus, SearchHit
from .evidence_completion import SupplementalEvidence


REFERENCE = re.compile(r"\[E\d+\]")


@dataclass(frozen=True)
class Evidence:
    evidence_id: str
    hit: SearchHit | Chunk


def validate_hits(hits: Sequence[SearchHit | dict[str, Any]]) -> list[SearchHit]:
    if not isinstance(hits, (list, tuple)):
        raise ValueError("Retrieval must return a list or tuple of SearchHit")
    validated = []
    for row in hits:
        hit = SearchHit.model_validate(row)
        if not hit.chunk_id.strip() or not hit.document_id.strip() or not hit.text.strip() or not isfinite(hit.score):
            raise ValueError("Retrieval returned invalid evidence")
        validated.append(hit)
    return validated


def build_evidence(hits: Sequence[SearchHit | dict[str, Any]]) -> list[Evidence]:
    return [Evidence(f"E{index}", hit) for index, hit in enumerate(validate_hits(hits), 1)]


def assemble_evidence(initial: list[SearchHit], supplemental: Sequence[SupplementalEvidence]) -> list[Evidence]:
    evidence = build_evidence(initial)
    existing = {hit.chunk_id for hit in initial}
    if len(supplemental) == 1 and supplemental[0].chunk.chunk_id not in existing:
        evidence.append(Evidence(f"E{len(evidence) + 1}", supplemental[0].chunk))
    return evidence


def resolve_citations(text: str, evidence: list[Evidence], documents: Mapping) -> tuple[str, list[Citation]]:
    """Resolve trusted document metadata; missing/non-READY records are unusable."""
    if not isinstance(documents, Mapping):
        raise ValueError("get_documents must return a document_id-keyed mapping")
    by_id = {item.evidence_id: item.hit for item in evidence}
    citations: dict[str, Citation] = {}
    for marker in REFERENCE.findall(text):
        evidence_id = marker[1:-1]
        if evidence_id in citations or evidence_id not in by_id:
            continue
        hit = by_id[evidence_id]
        metadata = documents.get(hit.document_id)
        if metadata is None:
            continue
        if isinstance(metadata, DocumentRecord):
            metadata = metadata.model_dump()
        if not isinstance(metadata, Mapping):
            raise ValueError("Document metadata must be a mapping or DocumentRecord")
        filename = metadata.get("filename")
        if not isinstance(filename, str) or not filename.strip():
            raise ValueError("Document metadata requires filename, not file_name")
        if metadata.get("document_id", hit.document_id) != hit.document_id:
            raise ValueError("Document metadata ID mismatch")
        status = DocumentStatus(metadata.get("status"))
        if status != DocumentStatus.READY:
            continue
        citations[evidence_id] = Citation(evidence_id=evidence_id, filename=filename,
                                          page=hit.page_number, quote=hit.text)
    cleaned = REFERENCE.sub(lambda m: m.group() if m.group()[1:-1] in citations else "", text).strip()
    return cleaned, list(citations.values())


def _conclusion_units(text: str) -> list[str]:
    # Normalize only a validation copy; never rewrite the displayed answer or quote.
    text = "\n".join(text.translate(str.maketrans("｡．․﹒", "。...")).splitlines())
    boundary = re.compile(r"(?:[。！？!?]|(?<!\d)\.|\.(?!\d)|\n)[ \t]*(?:\[E\d+\][ \t]*)*")
    start = 0
    units = []
    for match in boundary.finditer(text):
        units.append(text[start:match.end()])
        start = match.end()
    units.append(text[start:])
    return units


def has_cited_conclusions(text: str) -> bool:
    """Require a marker on each sentence/line; this is not semantic entailment."""
    for unit in _conclusion_units(text):
        content = REFERENCE.sub("", unit)
        if any(character.isalnum() for character in content) and not REFERENCE.search(unit):
            return False
    return True


def _numbers(text: str) -> set:
    text = unicodedata.normalize("NFKC", REFERENCE.sub("", text))
    values = set()
    for token in re.findall(r"[0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?", text):
        integer = token.split(".", 1)[0]
        if "," in integer and not re.fullmatch(r"[0-9]{1,3}(?:,[0-9]{3})+", integer):
            values.add(token)
        else:
            values.add(Decimal(token.replace(",", "")))
    return values


def has_unsupported_numbers(text: str, citations: Sequence[Citation]) -> bool:
    """Validate every occurrence against intact rules from its cited sources."""
    from .numeric_equivalence import equivalent, literals, normalized_numeric_span, validation_text
    sources = {c.evidence_id: literals(c.quote) for c in citations}
    quotes = {c.evidence_id: c.quote for c in citations}
    for unit in _numeric_citation_spans(text):
        ids = [marker[1:-1] for marker in REFERENCE.findall(unit)]
        original = validation_text(REFERENCE.sub("", unit))
        normalized = re.sub(r"\s+", "", unicodedata.normalize("NFKC", original).casefold())
        normalized = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", normalized)
        atoms = literals(original)
        source_atoms = [atom for key in ids for atom in sources.get(key, [])]
        if any(not equivalent(atom, source_atoms) for atom in atoms):
            return True
        # Non-measure numbers (e.g. an article identifier) need a verbatim local
        # source span. Do not fall back to a bag/set of numbers from citations.
        for match in re.finditer(r"[0-9]+(?:,[0-9]+)*(?:[.][0-9]+)?", normalized):
            if any(a["start"] <= match.start() and match.end() <= a["number_end"] for a in atoms):
                continue
            begin = max(normalized.rfind(mark, 0, match.start()) for mark in "，,；;。!?")+1
            ends = [pos for mark in "，,；;。!?" if (pos := normalized.find(mark, match.end())) >= 0]
            local = normalized[begin:min(ends) if ends else len(normalized)].strip("。.;；,，")
            if not re.search(r"[^0-9,.]", local):
                return True
            if not any(normalized_numeric_span(local) in normalized_numeric_span(quotes.get(key, "")) for key in ids):
                return True
    return False


def _numeric_citation_spans(text: str) -> list[str]:
    """Keep PR #104's per-inline-reference boundary; never borrow later citations."""
    spans = []
    for unit in _conclusion_units(text):
        start = 0
        for cited in re.finditer(r"(?:\[E\d+\]\s*)+", unit):
            spans.append(unit[start:cited.end()])
            start = cited.end()
        if unit[start:].strip():
            spans.append(unit[start:])
    return spans
