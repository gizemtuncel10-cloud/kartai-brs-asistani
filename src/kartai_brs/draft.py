"""Taslağın saklanması: başlıklar, maddeler, düzeltmeler ve onaylar uygulama kapanınca kaybolmaz.

Kart başına ayar klasöründe durur; analiz dosyası değişirse eski taslak kullanılmaz.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, fields
from pathlib import Path

from .board import Board
from .config import config_dir
from .outline import Section
from .requirements import Requirement


def work_dir(board: Board) -> Path:
    digest = hashlib.sha256(json.dumps(board.doc, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
    return config_dir() / "calisma" / digest


def _make(cls, data: dict):
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in names})


def save_draft(board: Board, outline: list[Section], approved: bool, requirements: list[Requirement]) -> None:
    path = work_dir(board) / "taslak.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"outline": [asdict(s) for s in outline], "approved": approved,
                               "requirements": [asdict(r) for r in requirements]}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def load_draft(board: Board) -> tuple[list[Section], bool, list[Requirement]] | None:
    try:
        data = json.loads((work_dir(board) / "taslak.json").read_text(encoding="utf-8"))
        return ([_make(Section, s) for s in data["outline"]], bool(data["approved"]),
                [_make(Requirement, r) for r in data["requirements"]])
    except (OSError, ValueError, KeyError, TypeError):
        return None
