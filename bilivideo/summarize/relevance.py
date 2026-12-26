"""Conservative checks for summaries assembled from unrelated transcripts."""

from __future__ import annotations

import re

_CHINESE_RUN = re.compile(r"[\u4e00-\u9fff]+")
_LATIN_TERM = re.compile(r"[a-z][a-z0-9]*(?:[.-][a-z0-9]+)*", re.IGNORECASE)
_GENERIC_TERMS = {"pro", "max", "plus", "ultra", "mini", "lite", "flash", "video", "news", "review"}
_NO_MEDIA = re.compile(
    r"(?:未提供|未收到|没有收到|缺少|缺乏|无法(?:读取|访问|观看|获取))[^。！？\n]{0,32}"
    r"(?:视频(?:内容|字幕|画面|素材)|音频转录|画面(?:证据|信息))|"
    r"(?:仅|只)(?:能)?(?:从|根据|依据|基于)(?:视频)?标题",
)
_NO_SUMMARY = re.compile(
    r"(?:无法|不能|不足以|没法)[^。！？\n]{0,14}(?:生成|给出|提供|完成|进行)"
    r"[^。！？\n]{0,12}(?:总结|摘要|概述)",
)


def visual_summary_lacks_evidence(markdown: str) -> bool:
    """Reject an explicit no-input refusal, while allowing specific caveats."""
    body = re.sub(r"(?m)^# .*\n?", "", markdown)
    return bool(_NO_MEDIA.search(body) and _NO_SUMMARY.search(body))


def _grams(text: str, size: int) -> set[str]:
    return {
        run[i : i + size]
        for match in _CHINESE_RUN.finditer(text)
        for run in (match.group(),)
        for i in range(len(run) - size + 1)
    }


def _body(markdown: str) -> str:
    # Quoted titles in the header or preamble are not evidence of topic relevance.
    body = markdown.partition("\n")[2]
    section = re.search(r"(?m)^##\s", body)
    return body[section.start():] if section else body


def title_conflicts_with_text(title: str, text: str) -> bool:
    """Flag specific Chinese or mixed-language titles absent from substantial text."""

    runs = [match.group() for match in _CHINESE_RUN.finditer(title)]
    specific_runs = [run for run in runs if len(run) >= 4]
    if len(text.strip()) < 120:
        return False
    title_phrases = _grams(title, 3)
    latin_terms = {
        term.casefold()
        for term in _LATIN_TERM.findall(title)
        if len(re.sub(r"[^a-z]", "", term, flags=re.IGNORECASE)) >= 3
        and term.casefold() not in _GENERIC_TERMS
    }
    specific = (
        len(title_phrases) >= 6
        and (len(specific_runs) >= 2 or any(len(run) >= 10 for run in specific_runs))
    ) or bool(
        latin_terms and (specific_runs or re.search(r"\d", title))
    )
    if not specific:
        return False
    text_terms = {term.casefold() for term in _LATIN_TERM.findall(text)}
    # ASR may split brands and paraphrase hooks while preserving short topic words.
    shared_words = _grams(title, 2) & _grams(text, 2)
    return not (title_phrases & _grams(text, 3) or latin_terms & text_terms or len(shared_words) >= 2)


def summary_conflicts_with_title(title: str, markdown: str) -> bool:
    """Check summary sections without accepting a copied title as evidence."""

    return title_conflicts_with_text(title, _body(markdown))


def summary_conflicts_with_transcript(transcript: str, markdown: str) -> bool:
    """Catch gross topic swaps, not ordinary paraphrasing or brief summaries."""

    body = _body(markdown)
    if len(transcript) < 200 or len(body) < 120:
        return False
    summary_phrases = _grams(body, 3)
    if len(summary_phrases) < 20:
        return False
    return len(summary_phrases & _grams(transcript, 3)) < 2
