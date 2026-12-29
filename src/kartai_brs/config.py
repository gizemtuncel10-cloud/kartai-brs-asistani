"""Uygulama ayarları. API anahtarı burada tutulmaz (bkz. keystore)."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

CONFIG_DIR_ENV = "KARTAI_BRS_CONFIG_DIR"
CONFIG_FILE_NAME = "config.json"
LANGUAGES = {"en": "İngilizce", "tr": "Türkçe"}


@dataclass
class ModelConfig:
    model_id: str = "model1"
    api_url: str = ""
    model_name: str = ""
    timeout_s: float = 300.0         # akışlı cevapta iki parça arasındaki en uzun sessizlik
    context_window: int = 128_000
    max_output_tokens: int = 8_192
    temperature: float = 0.1
    ssl_mode: str = "on"             # on | off | custom_ca
    ca_file: str = ""
    max_retries: int = 3
    requests_per_minute: int = 0
    stream: bool = True


@dataclass
class AppConfig:
    model: ModelConfig = field(default_factory=ModelConfig)
    analysis_file: str = ""
    datasheet_dir: str = ""
    examples_file: str = ""
    sample_brs_file: str = ""
    output_dir: str = ""
    review_brs_file: str = ""
    review_rules_file: str = ""
    review_design: bool = True
    language: str = "en"
    write_excel: bool = True
    write_word: bool = True

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "AppConfig":
        cfg = cls()
        _fill(cfg.model, data.get("model"))
        _fill(cfg, {k: v for k, v in data.items() if k != "model"})
        if cfg.language not in LANGUAGES:
            cfg.language = "en"
        return cfg


def _fill(obj, data) -> None:
    """Bilinmeyen anahtarı ve türü uymayan değeri atlar; varsayılan kalır."""
    if not isinstance(data, dict):
        return
    for f in fields(obj):
        if f.name not in data:
            continue
        value, current = data[f.name], getattr(obj, f.name)
        if isinstance(current, float) and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        if type(value) is type(current):
            setattr(obj, f.name, value)


def config_dir() -> Path:
    override = os.environ.get(CONFIG_DIR_ENV)
    if override:
        return Path(override)
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "kartai_brs"


def load_config() -> AppConfig:
    try:
        data = json.loads((config_dir() / CONFIG_FILE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return AppConfig()
    return AppConfig.from_dict(data if isinstance(data, dict) else {})


def save_config(cfg: AppConfig) -> Path:
    path = config_dir() / CONFIG_FILE_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path
