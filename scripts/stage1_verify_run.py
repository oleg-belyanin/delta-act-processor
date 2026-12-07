"""Прогон режима сверки: модель получает фото и ожидаемые значения заявки (эксперимент, продакшн не затрагивает).

Запуск на хосте тем же python, что и MLX-сервер (нужны httpx, pillow, opencv):

    VLLM_URL=http://127.0.0.1:8090 VLLM_MODEL=models/Qwen3-VL-8B-form13-mlx8 CONFIG_PATH=/nonexistent \
      .serena/claude_tmp/mlx-venv/bin/python scripts/stage1_verify_run.py --run verify_8b --limit 1

Промпты (--prompt):
  v1   — form13_verify_prompt.txt: модель сама сравнивает и отвечает match/mismatch/unreadable (прогон 08.10);
  v2   — form13_verify_prompt_v2.txt: модель только читает акт со справочником заявки и выписывает все строки
         таблицы (sheet_rows); сравнение и сопоставление строк делает код;
  hint — обычный промпт извлечения + справочник ожидаемых значений, сравнение потом делает код.

Условия как в боевом пайплайне: лист выравнивается, один проход по листу, 1600 px, temperature 0.
Результат — stage1_demo/results/<run>.jsonl. Повторный запуск с тем же --run пропускает готовые сценарии.
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "docker" / "api"))
sys.path.insert(0, str(ROOT / "scripts"))

from _prompt_render import read_prompt_file  # noqa: E402
from services import ocr_service  # noqa: E402
from services.ocr_service import (  # noqa: E402
    _encode_image, _endpoint_config, _openai_max_tokens, _prepare_sheet, _recognize_once,
)

PROMPTS = ROOT / "stage1_demo" / "prompts"
HINT_SUFFIX = """

СПРАВОЧНИК ВОЗМОЖНЫХ ЗНАЧЕНИЙ ИЗ ЗАЯВКИ (подсказка для чтения; значения могут быть неверными, на акте может быть написано другое — тогда верни то, что написано на акте):
{expected}"""


PROMPT_FILES = {"v1": "form13_verify_prompt.txt", "v2": "form15_verify_prompt.txt"}  # v1 — архив Формы-13


def build_prompt(mode: str, expected: dict) -> str:
    text = json.dumps(expected, ensure_ascii=False, indent=2)
    if mode in PROMPT_FILES:
        return (PROMPTS / PROMPT_FILES[mode]).read_text(encoding="utf-8").replace("{{EXPECTED}}", text)
    return read_prompt_file(PROMPTS / "form15_order_front_prompt.txt", strip=False) + HINT_SUFFIX.format(expected=text)


def done_keys(path: Path) -> set:
    if not path.exists():
        return set()
    keys = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            if "error" not in row:
                keys.add((row["image"], row["scenario"]))
    return keys


async def main() -> int:
    parser = argparse.ArgumentParser(description="Прогон режима сверки по сценариям")
    parser.add_argument("--run", required=True, help="имя прогона (файл stage1_demo/results/<run>.jsonl)")
    parser.add_argument("--prompt", choices=["v1", "v2", "hint"], default="v1")
    parser.add_argument("--scenarios", type=Path, default=ROOT / "stage1_demo/eval/verify_scenarios.jsonl",
                        help="файл сценариев (stage1_verify_scenarios.py)")
    parser.add_argument("--scenario", default="all", help="all или имена сценариев через запятую: clean,perturbed_1,wrong_act")
    parser.add_argument("--only", default="", help="только акты с этими именами через запятую, например 001.jpg,002.jpg")
    parser.add_argument("--limit", type=int, default=0, help="только первые N сценариев")
    args = parser.parse_args()

    scenarios = [json.loads(l) for l in args.scenarios.read_text(encoding="utf-8").splitlines() if l.strip()]
    if args.scenario != "all":
        wanted_scenarios = set(args.scenario.split(","))
        scenarios = [s for s in scenarios if s["scenario"] in wanted_scenarios]
    if args.only:
        wanted = set(args.only.split(","))
        scenarios = [s for s in scenarios if s["image"] in wanted]
    if args.limit:
        scenarios = scenarios[: args.limit]

    out_path = ROOT / "stage1_demo/results" / f"{args.run}.jsonl"
    done = done_keys(out_path)
    todo = [s for s in scenarios if (s["image"], s["scenario"]) not in done]
    url, model = _endpoint_config()
    print(f"run={args.run} prompt={args.prompt} model={model} url={url} сценариев: {len(scenarios)}, осталось: {len(todo)}", file=sys.stderr)

    kept = [l for l in out_path.read_text(encoding="utf-8").splitlines()
            if l.strip() and (json.loads(l)["image"], json.loads(l)["scenario"]) in done] if out_path.exists() else []
    with out_path.open("w", encoding="utf-8") as f:
        for line in kept:
            f.write(line + "\n")
        for i, scenario in enumerate(todo, 1):
            started = time.time()
            before = json.loads(json.dumps(ocr_service.CALL_STATS))
            image_path = str(ROOT / "stage1_demo/acts_train" / scenario["image"])
            row = {"image": scenario["image"], "scenario": scenario["scenario"], "prompt": args.prompt}
            work_path, is_temp = image_path, False
            try:
                work_path, is_temp, _ = await asyncio.to_thread(_prepare_sheet, image_path)
                img_b64 = await asyncio.to_thread(_encode_image, work_path)
                prompt = build_prompt(args.prompt, scenario["expected"])
                row["data"] = await _recognize_once(prompt, img_b64, work_path, url, model, "openai", _openai_max_tokens())
            except Exception as exc:  # ошибка одного сценария не должна ронять весь прогон
                row["error"] = repr(exc)
            finally:
                if is_temp:
                    Path(work_path).unlink(missing_ok=True)
            after = ocr_service.CALL_STATS
            row.update({"model": model, "sec": round(time.time() - started, 1),
                        "usage": {"calls": after["calls"] - before["calls"],
                                  "prompt_tokens": after["prompt_tokens"] - before["prompt_tokens"],
                                  "completion_tokens": after["completion_tokens"] - before["completion_tokens"]}})
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            status = "ERR " + row["error"][:100] if "error" in row else "ok"
            print(f"[{i}/{len(todo)}] {scenario['image']} {scenario['scenario']} {row['sec']}s {status}", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
