"""配置、预设标签、工作区状态的读写。

配置沿用旧版 PyQt 打标器的 ``code/config.ini``（``[OLLAMA]`` 段保存 API 设置，
``[PROMPTS]``、``[FILTER_WORDS]``、``[MAX_CAPTION_LENGTH]`` 保存生成规则），
这样升级 WebUI 后旧配置无需迁移；命名配置继续以额外 section 的形式保存在同一文件里。
"""

from __future__ import annotations

import configparser
import json
import os
import re
import threading
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CODE_DIR = BASE_DIR / "code"
CONFIG_PATH = CODE_DIR / "config.ini"
PRESETS_PATH = CODE_DIR / "presets.json"
STATE_PATH = CODE_DIR / "workspace_state.json"
THUMB_CACHE_DIR = BASE_DIR.parents[2] / ".cache" / "image_tagger" / "thumbs"

RESERVED_SECTIONS = {
    "DEFAULT",
    "PROCESSING",
    "OLLAMA",
    "VLLM",
    "PROMPTS",
    "FILTER_WORDS",
    "MAX_CAPTION_LENGTH",
}

DEFAULT_PROMPT = (
    "中文回答，你是一名专业的提示词反推大师，请放心使用最大胆直白的短语和明确清晰的词汇"
    "描述人物服装、发型、姿势动作、背景等，禁止隐瞒、暗示或者用笼统和词义不单一的词汇。"
    "使用逗号分隔提示词。只输出内容本身，不要重复和输出其他内容，中文回答。"
)

DEFAULT_CONFIG = {
    "api_base_url": "http://127.0.0.1:11434/v1",
    "api_key": "ollama",
    "model_name": "qwen3-vl:30b",
    "max_tokens": 16384,
    "temperature": 0.3,
    "top_p": 0.9,
    "prompt": DEFAULT_PROMPT,
    "filter_words": [],
    "max_caption_length": 2000,
}

PRESET_SERVICES = [
    {"name": "Ollama (本地)", "base_url": "http://127.0.0.1:11434/v1", "api_key": "ollama"},
    {"name": "LM Studio / 本地网关", "base_url": "http://127.0.0.1:1234/v1", "api_key": "lm-studio"},
    {"name": "vLLM (本地)", "base_url": "http://127.0.0.1:8000/v1", "api_key": "EMPTY"},
    {"name": "OpenAI", "base_url": "https://api.openai.com/v1", "api_key": ""},
    {"name": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "api_key": ""},
    {"name": "SiliconCloud", "base_url": "https://api.siliconflow.cn/v1", "api_key": ""},
]

PRESET_MODELS = [
    # Qwen 系列
    "qwen3-vl:30b",
    "qwen3-vl:8b",
    "qwen2.5-vl:72b",
    "qwen2.5-vl:32b",
    "qwen2.5-vl:7b",
    "qwen3-30b-a3b",
    "qwen3-32b",
    "qwen3-14b",
    "qwen3-7b",
    # Llama 系列
    "llama-3.2-90b-vision-instruct",
    "llama-3.2-11b-vision-instruct",
    "llama-3.1-70b-instruct",
    "llama-3.1-8b-instruct",
    # InternVL 系列
    "internvl2_5-78b",
    "internvl2_5-38b",
    "internvl2_5-26b",
    "internvl2_5-8b",
    # DeepSeek 系列
    "deepseek-vl2",
    "deepseek-vl-7b",
    # 其他
    "moondream2",
    "bakllava",
    "llava-llama-3-8b",
    "phi-3.5-vision-instruct",
]

_lock = threading.RLock()

_FILTER_SPLIT = re.compile(r"[,，、;；\n\r]+")


# --------------------------------------------------------------------------- #
# 通用工具
# --------------------------------------------------------------------------- #
def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    os.replace(tmp, path)


def _read_ini() -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None)
    if CONFIG_PATH.exists():
        try:
            parser.read(CONFIG_PATH, encoding="utf-8")
        except Exception:
            # 配置损坏时不让整个工具起不来，退回默认值
            parser = configparser.ConfigParser(interpolation=None)
    return parser


def _write_ini(parser: configparser.ConfigParser) -> None:
    import io

    buf = io.StringIO()
    parser.write(buf)
    _atomic_write_text(CONFIG_PATH, buf.getvalue())


def parse_filter_words(raw) -> list[str]:
    if isinstance(raw, (list, tuple)):
        items = [str(x) for x in raw]
    else:
        items = _FILTER_SPLIT.split(str(raw or ""))
    out, seen = [], set()
    for item in items:
        word = item.strip()
        if word and word not in seen:
            seen.add(word)
            out.append(word)
    return out


def _safe_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------- #
# 当前生效的配置
# --------------------------------------------------------------------------- #
def load_config() -> dict:
    with _lock:
        parser = _read_ini()
        cfg = dict(DEFAULT_CONFIG)
        cfg["filter_words"] = list(DEFAULT_CONFIG["filter_words"])

        if parser.has_section("OLLAMA"):
            sec = parser["OLLAMA"]
            cfg["api_base_url"] = sec.get("api_base_url", cfg["api_base_url"]).strip()
            cfg["api_key"] = sec.get("api_key", cfg["api_key"]).strip()
            cfg["model_name"] = sec.get("model_name", cfg["model_name"]).strip()
            cfg["max_tokens"] = _safe_int(sec.get("max_tokens"), cfg["max_tokens"])
            cfg["temperature"] = _safe_float(sec.get("temperature"), cfg["temperature"])
            cfg["top_p"] = _safe_float(sec.get("top_p"), cfg["top_p"])

        if parser.has_section("PROMPTS"):
            prompt = parser["PROMPTS"].get("image_prompt", "").strip()
            if prompt:
                cfg["prompt"] = prompt

        if parser.has_section("FILTER_WORDS"):
            cfg["filter_words"] = parse_filter_words(parser["FILTER_WORDS"].get("words", ""))

        if parser.has_section("MAX_CAPTION_LENGTH"):
            cfg["max_caption_length"] = _safe_int(
                parser["MAX_CAPTION_LENGTH"].get("max_length"), cfg["max_caption_length"]
            )

        cfg["max_tokens"] = max(1, min(131072, cfg["max_tokens"]))
        cfg["temperature"] = max(0.0, min(2.0, cfg["temperature"]))
        cfg["top_p"] = max(0.0, min(1.0, cfg["top_p"]))
        cfg["max_caption_length"] = max(50, min(20000, cfg["max_caption_length"]))
        return cfg


def _sanitize_payload(payload: dict) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg["api_base_url"] = str(payload.get("api_base_url", cfg["api_base_url"])).strip()
    cfg["api_key"] = str(payload.get("api_key", "")).strip()
    cfg["model_name"] = str(payload.get("model_name", cfg["model_name"])).strip()
    cfg["max_tokens"] = max(1, min(131072, _safe_int(payload.get("max_tokens"), cfg["max_tokens"])))
    cfg["temperature"] = max(0.0, min(2.0, _safe_float(payload.get("temperature"), cfg["temperature"])))
    cfg["top_p"] = max(0.0, min(1.0, _safe_float(payload.get("top_p"), cfg["top_p"])))
    prompt = str(payload.get("prompt", "")).strip()
    cfg["prompt"] = prompt or DEFAULT_PROMPT
    cfg["filter_words"] = parse_filter_words(payload.get("filter_words", []))
    cfg["max_caption_length"] = max(
        50, min(20000, _safe_int(payload.get("max_caption_length"), cfg["max_caption_length"]))
    )
    return cfg


def save_config(payload: dict) -> dict:
    """把表单里的配置写回 config.ini，保留命名配置等其它 section。"""
    cfg = _sanitize_payload(payload)
    with _lock:
        parser = _read_ini()
        if not parser.has_section("OLLAMA"):
            parser.add_section("OLLAMA")
        parser.set("OLLAMA", "api_base_url", cfg["api_base_url"])
        parser.set("OLLAMA", "api_key", cfg["api_key"])
        parser.set("OLLAMA", "model_name", cfg["model_name"])
        parser.set("OLLAMA", "max_tokens", str(cfg["max_tokens"]))
        parser.set("OLLAMA", "temperature", str(cfg["temperature"]))
        parser.set("OLLAMA", "top_p", str(cfg["top_p"]))

        if not parser.has_section("PROMPTS"):
            parser.add_section("PROMPTS")
        parser.set("PROMPTS", "image_prompt", cfg["prompt"].replace("\n", " ").strip())

        if not parser.has_section("FILTER_WORDS"):
            parser.add_section("FILTER_WORDS")
        parser.set("FILTER_WORDS", "words", ",".join(cfg["filter_words"]) + ("," if cfg["filter_words"] else ""))

        if not parser.has_section("MAX_CAPTION_LENGTH"):
            parser.add_section("MAX_CAPTION_LENGTH")
        parser.set("MAX_CAPTION_LENGTH", "max_length", str(cfg["max_caption_length"]))
        _write_ini(parser)
    return cfg


# --------------------------------------------------------------------------- #
# 命名配置（config.ini 的额外 section）
# --------------------------------------------------------------------------- #
def list_named_configs() -> list[dict]:
    with _lock:
        parser = _read_ini()
        items = []
        for section in parser.sections():
            if section in RESERVED_SECTIONS:
                continue
            sec = parser[section]
            items.append(
                {
                    "name": section,
                    "api_base_url": sec.get("api_base_url", ""),
                    "api_key": sec.get("api_key", ""),
                    "model_name": sec.get("model_name", ""),
                    "max_tokens": _safe_int(sec.get("max_tokens"), 16384),
                    "temperature": _safe_float(sec.get("temperature"), 0.3),
                    "top_p": _safe_float(sec.get("top_p"), 0.9),
                }
            )
        return items


def save_named_config(name: str, payload: dict) -> list[dict]:
    name = (name or "").strip()
    if not name:
        raise ValueError("配置名称不能为空")
    if name in RESERVED_SECTIONS:
        raise ValueError(f"'{name}' 是系统保留名称，请换一个名称")
    if len(name) > 60 or any(ch in name for ch in "[]\n\r"):
        raise ValueError("配置名称不能包含方括号或换行，且不超过 60 个字符")
    cfg = _sanitize_payload(payload)
    with _lock:
        parser = _read_ini()
        if not parser.has_section(name):
            parser.add_section(name)
        parser.set(name, "api_base_url", cfg["api_base_url"])
        parser.set(name, "api_key", cfg["api_key"])
        parser.set(name, "model_name", cfg["model_name"])
        parser.set(name, "max_tokens", str(cfg["max_tokens"]))
        parser.set(name, "temperature", str(cfg["temperature"]))
        parser.set(name, "top_p", str(cfg["top_p"]))
        _write_ini(parser)
    return list_named_configs()


def delete_named_config(name: str) -> list[dict]:
    name = (name or "").strip()
    if name in RESERVED_SECTIONS:
        raise ValueError("不能删除系统配置")
    with _lock:
        parser = _read_ini()
        if parser.has_section(name):
            parser.remove_section(name)
            _write_ini(parser)
    return list_named_configs()


def config_public() -> dict:
    cfg = load_config()
    cfg["named_configs"] = list_named_configs()
    cfg["services"] = PRESET_SERVICES
    cfg["preset_models"] = PRESET_MODELS
    cfg["default_prompt"] = DEFAULT_PROMPT
    cfg["config_path"] = str(CONFIG_PATH)
    return cfg


# --------------------------------------------------------------------------- #
# 预设标签组 / 工作区状态
# --------------------------------------------------------------------------- #
def _load_json(path: Path, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def _save_json(path: Path, data) -> None:
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2))


def _normalize_groups(groups) -> list[list[str]]:
    out = []
    for group in groups or []:
        if not isinstance(group, (list, tuple)):
            continue
        tags, seen = [], set()
        for tag in group:
            t = str(tag).strip()
            if t and t not in seen:
                seen.add(t)
                tags.append(t)
        if tags:
            out.append(tags)
    return out


def load_presets() -> list[list[str]]:
    with _lock:
        raw = _load_json(PRESETS_PATH, [])
        if isinstance(raw, dict):
            raw = raw.get("groups", [])
        return _normalize_groups(raw)


def save_presets(groups) -> list[list[str]]:
    clean = _normalize_groups(groups)
    with _lock:
        _save_json(PRESETS_PATH, {"groups": clean})
    return clean


def load_workspace_state() -> dict:
    with _lock:
        raw = _load_json(STATE_PATH, {})
        if not isinstance(raw, dict):
            raw = {}
        folders = [str(p) for p in raw.get("folders", []) if isinstance(p, str)]
        recents = [str(p) for p in raw.get("recents", []) if isinstance(p, str)]
        return {"folders": folders, "recents": recents}


def save_workspace_state(folders: list[str], recents: list[str]) -> None:
    with _lock:
        _save_json(
            STATE_PATH,
            {"folders": list(folders)[:12], "recents": list(recents)[:12]},
        )
