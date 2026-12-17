"""Deterministic review consolidation. Preserve the original assessments verbatim."""
import json
import re
from collections import defaultdict
from uuid import uuid5

from ..database.models import ReviewFinding
from . import semantic
from .review_types import Finding
from .source_policy import source_lines

SEVERITY = ("high", "medium", "low", "info")
CONFIDENCE = ("high", "medium", "low", "unknown")


def _validate(item, scope, sha, records):
    ev = item.evidence
    if ev.snapshot_id != scope.snapshot_id or ev.commit_sha != sha:
        raise LookupError("Foreign evidence")
    parts = [records[key] for key in ev.chunk_ids]
    first = parts[0][0]
    cursor = first["start_offset"]
    for p, _ in parts:
        if (p["source_file_id"] != str(ev.source_file_id) or p["file_path"] != ev.file_path
                or p["source_hash"] != ev.source_hash or cursor != p["start_offset"]):
            raise LookupError("Changed evidence")
        cursor = p["end_offset"]
    content = "".join(t for _, t in parts)
    lines = re.findall(r"[^\r\n]*(?:\r\n?|\n|$)", content)[:-1]
    a, b = ev.start_line-first["start_line"], ev.end_line-first["start_line"]+1
    if not 0 <= a < b <= len(lines):
        raise LookupError("Invalid source range")
    excerpt = "".join(lines[a:b])
    symbols = tuple(dict.fromkeys(p["symbol"] for p, _ in parts if p["symbol"]))
    if excerpt[:1024] != ev.excerpt or ev.abbreviated != (len(excerpt) > 1024) or symbols != ev.symbols:
        raise LookupError("Changed source")
    if item.origin == "agent" and (not item.supporting_quote or item.supporting_quote not in excerpt):
        raise LookupError("Unsupported quote")


def _matches(tool: Finding, agent: Finding):
    """Require one identifiable occurrence in the cited quote at the tool location."""
    t, a = tool.evidence, agent.evidence
    if (tool.category != agent.category or t.source_file_id != a.source_file_id
            or not a.start_line <= t.start_line <= a.end_line or t.abbreviated):
        return False
    claim = agent.title + " " + agent.explanation
    if (tool.rule_id == "B307" and re.search(r"\beval\b", claim, re.I)
            and re.search(r"unsafe|untrusted|arbitrary code|code (execution|injection)|dangerous", claim, re.I)):
        pattern = r"\beval\s*\("
    elif tool.rule_id in ("F401", "F821"):
        symbol = re.search(r"\x60([.\w]+)\x60", tool.explanation)
        concern = "unused|not used" if tool.rule_id == "F401" else "undefined|not defined|nameerror"
        if not symbol or not re.search(concern, claim, re.I):
            return False
        pattern = r"(?<!\w)" + re.escape(symbol[1]) + r"(?!\w)"
        if not re.search(pattern, claim):
            return False
    else:
        return False
    quote = agent.supporting_quote
    if a.excerpt.count(quote) != 1 or len(re.findall(pattern, t.excerpt)) != 1:
        return False
    occurrences = list(re.finditer(pattern, quote))
    if len(occurrences) != 1:
        return False
    before = a.excerpt[:a.excerpt.index(quote) + occurrences[0].start()]
    return a.start_line + source_lines(before+"x") - 1 == t.start_line


def _priority(f):
    return (SEVERITY.index(f.severity), CONFIDENCE.index(f.confidence), f.evidence.file_path,
            f.evidence.start_line, f.column, str(f.id))


def consolidate(review_id, findings):
    tools = [f for f in findings if f.origin == "static"]
    grouped = defaultdict(list)
    for f in findings:
        matches = [t for t in tools if _matches(t, f)] if f.origin == "agent" else []
        key = str(matches[0].id if len(matches) == 1 else f.id)
        grouped[key].append(f)
    # Prefer the precise tool location, keep the highest severity's paired
    # confidence, and preserve disagreements in provenance rather than voting.
    ordered = sorted(grouped.items(), key=lambda pair: (min(map(_priority, pair[1])), pair[0]))
    for rank, (key, group) in enumerate(ordered, 1):
        group.sort(key=lambda f: (_priority(f), json.dumps(f.model_dump(mode="json"), sort_keys=True)))
        lead = group[0]
        anchor = next((f for f in group if f.origin == "static"), lead)
        ev = anchor.evidence
        meta = dict(path=ev.file_path, agent=next((f.agent for f in group if f.agent), None),
                    rules=sorted({f.rule_id for f in group if f.rule_id}),
                    observations=[f.model_dump(mode="json") for f in group])
        yield ReviewFinding(id=uuid5(review_id, key), review_id=review_id, dedup_key=key,
                            snapshot_id=ev.snapshot_id, source_file_id=ev.source_file_id, priority=rank,
                            category=lead.category, severity=lead.severity, confidence=lead.confidence,
                            verification_status=anchor.verification_status, start_line=ev.start_line,
                            end_line=ev.end_line, evidence=ev.excerpt, title=anchor.title,
                            explanation=anchor.explanation, impact=anchor.impact, recommendation=anchor.recommendation,
                            provenance_json=meta)


def verified_findings(db, scope, sha, rid, observations):
    accepted = [f for f in observations if f.verification_status != "rejected"]
    keys = list(dict.fromkeys(k for f in accepted for k in f.evidence.chunk_ids))
    records = {}
    for i in range(0, len(keys), 32):
        records.update(semantic.hydrate(db, scope, sha, keys[i:i+32]))
    for item in accepted:
        _validate(item, scope, sha, records)
    return list(consolidate(rid, accepted))
