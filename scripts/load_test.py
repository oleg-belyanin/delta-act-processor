"""Нагрузочный тест POST /process-act: задержка на акт и пропускная способность при разной параллельности.

Шлёт реальные фото из stage1_demo/acts_train. Справочник заявки берётся из сценария clean
(stage1_demo/eval/verify_scenarios_full.jsonl), поэтому при verify_mode=on|shadow работает и проход со справочником.
Без справочника — --no-reference. Запросы не подменяют данные в БД: у каждого запроса свой request_id.

    python3 scripts/load_test.py --url https://127.0.0.1/api --api-key $API_KEY \
        --concurrency 1,2,4,8 --acts 16 --name vllm_fp8_seqs8

Пиковый поток (акты приходят по расписанию, а не «как освободится»):

    python3 scripts/load_test.py --url ... --rate-per-hour 400 --acts 40 --name peak400

Нужен httpx (он есть в зависимостях API). Результат: stage1_demo/results/load_<name>.json.
"""
import argparse
import asyncio
import json
import statistics
import sys
import time
import uuid
from pathlib import Path

import os

import httpx

# самоподписанный сертификат на пилоте: проверка включается переменной ACT_VERIFY_TLS=1
VERIFY_TLS = os.getenv("ACT_VERIFY_TLS") == "1"

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ROOT / "stage1_demo/eval/verify_scenarios_full.jsonl"
IMAGES = ROOT / "stage1_demo/acts_train"
PROCESSED = {200, 202, 422}  # акт обработан; 422 — обычный ответ «исправьте акт»


def load_cases(limit: int, with_reference: bool) -> list[dict]:
    expected = {}
    if with_reference and SCENARIOS.exists():
        for line in SCENARIOS.read_text(encoding="utf-8").splitlines():
            row = json.loads(line) if line.strip() else None
            if row and row["scenario"] == "clean":
                expected[row["image"]] = row["expected"]
    cases = []
    for path in sorted(IMAGES.glob("[0-9]*.jpg")):
        if with_reference and path.name not in expected:
            continue
        cases.append({"path": path, "reference": expected.get(path.name), "act_number": (expected.get(path.name) or {}).get("act_number", "")})
    if not cases:
        sys.exit(f"Нет фото в {IMAGES}" + (" со сценарием clean" if with_reference else ""))
    return [cases[i % len(cases)] for i in range(limit)]


async def one(client: httpx.AsyncClient, case: dict, url: str, headers: dict) -> dict:
    data = {"request_id": f"load-{uuid.uuid4().hex[:12]}", "engineer_id": "load-test", "act_number": case["act_number"]}
    if case["reference"]:
        data["stroybat_data"] = json.dumps(case["reference"], ensure_ascii=False)
    started = time.perf_counter()
    try:
        response = await client.post(f"{url}/process-act", data=data, headers=headers,
                                     files={"image": (case["path"].name, case["path"].read_bytes(), "image/jpeg")})
        status, error = response.status_code, None
    except httpx.HTTPError as exc:
        status, error = None, type(exc).__name__
    return {"image": case["path"].name, "sec": time.perf_counter() - started, "http": status, "error": error}


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(p * (len(ordered) - 1))))]


def summarize(label: str, results: list[dict], wall: float) -> dict:
    ok = [r for r in results if r["http"] in PROCESSED]
    times = [r["sec"] for r in ok]
    summary = {
        "label": label, "acts": len(results), "processed": len(ok), "errors": len(results) - len(ok),
        "wall_sec": round(wall, 1), "acts_per_hour": round(len(ok) / wall * 3600) if wall else 0,
        "p50": round(statistics.median(times), 1) if times else None,
        "p95": round(percentile(times, 0.95), 1) if times else None,
        "max": round(max(times), 1) if times else None,
        "http": {str(k): sum(1 for r in results if (r["http"] or r["error"]) == k)
                 for k in {r["http"] or r["error"] for r in results}},
    }
    print(f"{label:>14}: обработано {summary['processed']}/{summary['acts']}, p50 {summary['p50']} с, "
          f"p95 {summary['p95']} с, max {summary['max']} с, {summary['acts_per_hour']} актов/ч, ответы {summary['http']}")
    return summary


async def closed_loop(cases: list[dict], concurrency: int, url: str, headers: dict, timeout: float) -> dict:
    """concurrency инженеров подряд отправляют акты: освободился — следующий."""
    queue = list(reversed(cases))
    results: list[dict] = []
    async with httpx.AsyncClient(timeout=timeout, verify=VERIFY_TLS) as client:
        async def worker():
            while queue:
                results.append(await one(client, queue.pop(), url, headers))
        started = time.perf_counter()
        await asyncio.gather(*(worker() for _ in range(concurrency)))
        wall = time.perf_counter() - started
    return summarize(f"параллельно {concurrency}", results, wall)


async def open_loop(cases: list[dict], per_hour: float, url: str, headers: dict, timeout: float) -> dict:
    """Акты приходят равномерно по расписанию, независимо от того, успевает ли сервис."""
    interval = 3600 / per_hour
    async with httpx.AsyncClient(timeout=timeout, verify=VERIFY_TLS) as client:
        started = time.perf_counter()
        tasks = []
        for i, case in enumerate(cases):
            await asyncio.sleep(max(0.0, started + i * interval - time.perf_counter()))
            tasks.append(asyncio.create_task(one(client, case, url, headers)))
        results = await asyncio.gather(*tasks)
        wall = time.perf_counter() - started
    return summarize(f"{per_hour:g} актов/ч", list(results), wall)


async def main() -> int:
    parser = argparse.ArgumentParser(description="Нагрузочный тест /process-act")
    parser.add_argument("--url", default="https://127.0.0.1/api", help="база API без /process-act")
    parser.add_argument("--api-key", default="", help="Bearer-ключ интеграции (REQUIRE_API_KEY=true)")
    parser.add_argument("--concurrency", default="1,2,4", help="список параллельностей через запятую")
    parser.add_argument("--acts", type=int, default=12, help="сколько актов на каждый уровень")
    parser.add_argument("--rate-per-hour", type=float, default=0, help="пиковый поток: без списка параллельностей")
    parser.add_argument("--no-reference", action="store_true", help="без stroybat_data: проход со справочником не делается")
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("--name", default="run", help="имя прогона (файл stage1_demo/results/load_<name>.json)")
    args = parser.parse_args()

    headers = {"Authorization": f"Bearer {args.api_key}"} if args.api_key else {}
    url = args.url.rstrip("/")
    cases = load_cases(args.acts, not args.no_reference)
    summaries = []
    if args.rate_per_hour:
        summaries.append(await open_loop(cases, args.rate_per_hour, url, headers, args.timeout))
    else:
        for level in [int(x) for x in args.concurrency.split(",") if x.strip()]:
            summaries.append(await closed_loop(cases, level, url, headers, args.timeout))
    out = ROOT / "stage1_demo/results" / f"load_{args.name}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"name": args.name, "url": url, "with_reference": not args.no_reference,
                               "summaries": summaries}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Сохранено:", out.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
