"""Modelden denetlenmiş JSON cevabı: kesilen cevabı sürdürme, kendini tekrarı kırpma, hatayı yazıp düzelttirme.

Yöntemler KARTAI'nin üretim aşamasındakilerle aynıdır.
"""
from __future__ import annotations

import json
from collections.abc import Callable

from .client import JSONParseError, LLMError, empty_answer_note, looks_unfinished, parse_json_response

MAX_CORRECTIONS = 3
MAX_CONTINUATIONS = 2
_LOOP_WINDOW, _LOOP_REPEATS = 300, 3


class EmptyAnswer(LLMError):
    """Model cevap yazmadı (düşünme çıktı sınırını doldurdu): iş küçültülüp yeniden sorulur."""


class Cancelled(Exception):
    pass


class TokenEstimate:
    """Başta 3 karakter = 1 token; sunucunun bildirdiği gerçek sayıyla düzeltilir."""

    def __init__(self) -> None:
        self.ratio = 3.0

    def observe(self, chars: int, tokens: int | None) -> None:
        if chars > 0 and tokens:
            real = min(max(chars / tokens, 1.0), 8.0)
            self.ratio = real if real < self.ratio else self.ratio + (real - self.ratio) * 0.2

    def of(self, text: str) -> int:
        return int(len(text) / self.ratio) + 1


def trim_repetition(text: str) -> str | None:
    if len(text) < _LOOP_WINDOW * _LOOP_REPEATS * 2:
        return None
    tail = text[-_LOOP_WINDOW:]
    if text.count(tail) < _LOOP_REPEATS:
        return None
    first = text.find(tail)
    period, start = text.find(tail, first + 1) - first, first
    while start > 0 and text[start - 1] == text[start - 1 + period]:
        start -= 1
    return text[:start + period]


def _join(text: str, part: str) -> str:
    part = part.lstrip()
    if part.startswith("```"):
        part = part.split("\n", 1)[-1]
    for n in range(min(len(text), len(part), 400), 7, -1):
        if text.endswith(part[:n]):
            return text + part[n:]
    return text + part


def ask_json(client, messages: list[dict], check: Callable[[dict], list[str]], tokens: TokenEstimate | None = None,
             cancelled: Callable[[], bool] = lambda: False) -> tuple[dict, list[str]]:
    """``(cevap, kalan hatalar)``. Düzeltme turları biterse en az hatalı cevap kalan hatalarıyla döner;
    hiç ayrıştırılabilir cevap gelmediyse LLMError."""
    convo, best, last_error = list(messages), None, ""
    for _round in range(MAX_CORRECTIONS + 1):
        text, call = "", convo
        for turn in range(MAX_CONTINUATIONS + 1):
            if cancelled():
                raise Cancelled
            result = client.chat(call)
            if tokens is not None:
                tokens.observe(result.request_chars, result.prompt_tokens)
            text = _join(text, result.content) if turn else result.content
            if not text.strip() and (result.truncated or result.reasoning):
                raise EmptyAnswer(empty_answer_note(result))
            trimmed = trim_repetition(text)
            if trimmed is not None:
                text = trimmed
                break
            limit, used = client.model.max_output_tokens, result.completion_tokens
            cut = result.truncated or looks_unfinished(text) and (
                used is None or used >= 0.9 * limit or len(result.content) >= 4000)
            if not cut:
                break
            call = [*call, {"role": "assistant", "content": text},
                    {"role": "user", "content": "Your JSON was cut off. Continue exactly from the last character. "
                                                "Do not repeat anything and do not add a code fence."}]
        try:
            obj = parse_json_response(text)
            errors = check(obj)
        except JSONParseError as exc:
            obj, errors = None, [f"invalid JSON: {exc}"]
        except (TypeError, AttributeError, KeyError, ValueError) as exc:
            obj, errors = None, [f"unexpected structure: {exc}"]
        if obj is not None and not errors:
            return obj, []
        if obj is not None and (best is None or len(errors) < len(best[1])):
            best = (obj, errors)
        last_error = errors[0]
        convo = [*messages, {"role": "assistant", "content": text or "{}"},
                 {"role": "user", "content": "Fix these problems and return the whole corrected JSON object only:\n"
                  + json.dumps(errors[:25], ensure_ascii=False)}]
    if best is not None:
        return best
    raise LLMError(f"Geçerli cevap alınamadı: {last_error}")
