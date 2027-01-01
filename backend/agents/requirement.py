from __future__ import annotations

import re
from typing import Any

from backend.agents.llm import LLMClient, LLMResult
from backend.agents.prompts import load_prompt
from backend.schemas.requirement import RequirementAnalysis, RequirementItem

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


def split_requirement_sections(text: str, max_chars: int = 700) -> list[dict[str, str]]:
    """Split long requirements into heading-aware chunks small local models can digest."""
    text = (text or "").strip()
    if not text:
        return []
    sections: list[tuple[str, list[str]]] = []
    current_title = "概述"
    buffer: list[str] = []

    def flush() -> None:
        body = "\n".join(buffer).strip()
        if body:
            sections.append((current_title, body.splitlines()))
        buffer.clear()

    for line in text.splitlines():
        match = _HEADING_RE.match(line)
        if match:
            flush()
            current_title = match.group(2).strip()
        else:
            buffer.append(line)
    flush()
    if not sections:
        sections = [("概述", text.splitlines())]

    chunks: list[dict[str, str]] = []
    # Greedily merge small sibling sections to reduce LLM calls while staying under max_chars.
    merged: list[tuple[list[str], str]] = []
    for title, lines in sections:
        body = "\n".join(lines).strip()
        if not body:
            continue
        piece = f"## {title}\n{body}"
        if merged and len(merged[-1][0]) < 2 and len("\n\n".join([merged[-1][1], piece])) <= max_chars:
            titles, text = merged[-1]
            merged[-1] = (titles + [title], text + "\n\n" + piece)
        else:
            merged.append(([title], piece))
    for titles, text in merged:
        label = " / ".join(titles)
        if len(text) <= max_chars:
            chunks.append({"section": label, "text": text})
            continue
        pieces: list[str] = []
        current = ""
        for part in re.split(r"(?<=[。；;\n])", text):
            if len(current) + len(part) > max_chars and current.strip():
                pieces.append(current.strip())
                current = part
            else:
                current += part
        if current.strip():
            pieces.append(current.strip())
        for idx, piece in enumerate(pieces, start=1):
            chunks.append({"section": f"{label} ({idx})", "text": piece})
    return chunks


def _merge_analyses(parts: list[RequirementAnalysis]) -> RequirementAnalysis:
    merged: list[RequirementItem] = []
    seen: set[tuple[str, str]] = set()
    counters = {"functional": 0, "non_functional": 0}
    for part in parts:
        for item in part.requirements:
            key = (item.kind, re.sub(r"\s+", "", item.title or item.description)[:80])
            if key in seen:
                continue
            seen.add(key)
            counters[item.kind] += 1
            prefix = "REQ" if item.kind == "functional" else "NFR"
            rule_prefix = "BR" if item.kind == "functional" else "NFR-RULE"
            merged.append(
                RequirementItem(
                    id=f"{prefix}-{counters[item.kind]:03d}",
                    title=item.title,
                    description=item.description,
                    kind=item.kind,
                    priority=item.priority,
                    rules=[rule.model_copy(update={"id": f"{rule_prefix}-{idx:03d}"}) for idx, rule in enumerate(item.rules, start=1)],
                    acceptance_criteria=item.acceptance_criteria,
                    ambiguities=item.ambiguities,
                )
            )
    return RequirementAnalysis(
        summary="；".join(part.summary for part in parts if part.summary)[:600],
        requirements=merged,
    )


def analyze_requirement(llm: LLMClient, requirement_text: str) -> LLMResult:
    """Backward-compatible single-shot entrypoint (used by stub/tests)."""
    return llm.structured(
        node="requirement_agent",
        schema_cls=RequirementAnalysis,
        system_prompt=load_prompt("requirement_v1.md"),
                prompt_name="requirement_v1.md",
        context={"requirement_text": requirement_text},
        num_predict=1000,
    )


def analyze_requirements(llm: LLMClient, requirement_text: str, max_chars: int | None = None) -> LLMResult:
    """Small-model friendly requirement extraction: map over sections, then reduce/merge."""
    max_chars = max_chars or llm.settings.requirement_chunk_chars
    if llm.settings.effective_llm_mode == "stub":
        return analyze_requirement(llm, requirement_text)
    sections = split_requirement_sections(requirement_text, max_chars=max_chars)
    if len(sections) <= 1:
        return analyze_requirement(llm, requirement_text)

    parts: list[RequirementAnalysis] = []
    errors: list[str] = []
    total_in = total_out = 0
    attempts = 0
    latency = 0.0
    raw_parts: list[str] = []
    last_result: LLMResult | None = None
    for index, section in enumerate(sections, start=1):
        text = f"[section {index}/{len(sections)}: {section['section']}]\n{section['text']}"
        try:
            result = llm.structured(
                node="requirement_agent",
                schema_cls=RequirementAnalysis,
                system_prompt=load_prompt("requirement_v1.md"),
                prompt_name="requirement_v1.md",
                context={"requirement_text": text, "chunk": f"{index}/{len(sections)}"},
                num_predict=1000,
            )
        except Exception as exc:  # noqa: BLE001 - keep processing other sections
            errors.append(f"section {index}: {exc}")
            continue
        last_result = result
        parts.append(result.data)
        total_in += result.prompt_tokens
        total_out += result.completion_tokens
        attempts += result.attempts
        latency += result.latency_ms
        raw_parts.append(result.raw)
    if not parts:
        raise RuntimeError("requirement analysis failed for all sections: " + "; ".join(errors)[:500])
    merged = _merge_analyses(parts)
    if errors:
        merged.summary = (merged.summary + f"（{len(errors)} 个分块解析失败）")[:600]
    return LLMResult(
        data=merged,
        attempts=attempts,
        prompt_tokens=total_in,
        completion_tokens=total_out,
        mode=last_result.mode if last_result else llm.settings.effective_llm_mode,
        model=last_result.model if last_result else "",
        latency_ms=round(latency, 1),
        raw="\n---\n".join(raw_parts),
    )