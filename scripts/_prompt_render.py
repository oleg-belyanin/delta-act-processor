"""Подстановка примера в промпт для скриптов: тот же код, что и в API (docker/api/services/prompt_template.py)."""
import importlib.util
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "docker" / "api" / "services" / "prompt_template.py"
_spec = importlib.util.spec_from_file_location("prompt_template", _SRC)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)


def read_prompt_file(path: Path, strip: bool = True) -> str:
    text = Path(path).read_text(encoding="utf-8")
    text = _module.render_prompt(text.strip() if strip else text, Path(path).parent)
    return text
