import argparse
import base64
import json
from pathlib import Path

import requests
from _prompt_render import read_prompt_file


def read_prompt(path: Path) -> str:
    return read_prompt_file(path)


def recognize(ollama_url: str, model: str, prompt: str, image_path: Path) -> dict:
    img_b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    payload = {
        "model": model,
        "stream": False,
        "messages": [
            {
                "role": "user",
                "content": prompt,
                "images": [img_b64],
            }
        ],
        "options": {"temperature": 0, "num_predict": 2000},
    }
    resp = requests.post(f"{ollama_url.rstrip('/')}/api/chat", json=payload, timeout=300)
    resp.raise_for_status()
    content = resp.json().get("message", {}).get("content", "")
    return {"image": str(image_path), "raw_response": content}


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Qwen3-VL baseline through Ollama for stage 1 acts")
    parser.add_argument("--images", default="stage1_demo/acts_demo", help="Images directory")
    parser.add_argument("--prompt", default="stage1_demo/prompts/form15_order_front_prompt.txt")
    parser.add_argument("--output", default="stage1_demo/results/baseline_ollama.jsonl")
    parser.add_argument("--model", default="qwen3-vl:8b")
    parser.add_argument("--ollama-url", default="http://localhost:11434")
    args = parser.parse_args()

    images_dir = Path(args.images)
    prompt = read_prompt(Path(args.prompt))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    images = sorted(
        p for p in images_dir.iterdir()
        if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
    )
    if not images:
        raise SystemExit(f"No images found in {images_dir}")

    with output.open("w", encoding="utf-8") as f:
        for image in images:
            print(f"recognize: {image}")
            result = recognize(args.ollama_url, args.model, prompt, image)
            f.write(json.dumps(result, ensure_ascii=False) + "\n")

    print(f"saved: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
