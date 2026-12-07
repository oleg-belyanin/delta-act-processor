"""Подстановка примера в промпт.

В git лежит промпт с плейсхолдерами {{EX_...}} и вымышленный пример (form15_example.json). Реальные значения примера
(ФИО, адрес, номера), на которых дообучалась модель, лежат в form15_example.local.json вне git. Если локального файла
нет, подставляется вымышленный пример. Все потребители промпта (распознавание, сборка датасета, скрипты) вызывают
render_prompt, поэтому обучение и распознавание видят один и тот же текст.
"""
import json
import logging
import os
import re
from pathlib import Path

logger = logging.getLogger("act_processor.prompt")

_PLACEHOLDER = re.compile(r"\{\{(EX_[A-Z_]+)\}\}")
_EXAMPLE_NAME = "form15_example.json"
_LOCAL_NAME = "form15_example.local.json"
_warned = False


def example_path(prompt_dir: Path) -> Path:
    explicit = os.getenv("OCR_PROMPT_EXAMPLE_FILE", "").strip()
    if explicit:
        return Path(explicit)
    local = prompt_dir / _LOCAL_NAME
    return local if local.exists() else prompt_dir / _EXAMPLE_NAME


def render_prompt(text: str, prompt_dir: Path) -> str:
    """Подставляет значения примера. Текст без плейсхолдеров возвращается как есть."""
    names = set(_PLACEHOLDER.findall(text))
    if not names:
        return text
    path = example_path(prompt_dir)
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Не удалось прочитать пример для промпта {path}: {exc}") from exc
    missing = sorted(n for n in names if n not in values)
    if missing:
        raise RuntimeError(f"В файле примера {path} нет значений: {', '.join(missing)}")
    global _warned
    if path.name == _EXAMPLE_NAME and not _warned:
        # модель обучалась на реальном примере; на вымышленном точность надо перемерить
        logger.warning("Пример в промпте вымышленный (%s): положите %s рядом с промптом, чтобы текст совпадал "
                       "с обучением", path.name, _LOCAL_NAME)
        _warned = True
    return _PLACEHOLDER.sub(lambda m: str(values[m.group(1)]), text)
