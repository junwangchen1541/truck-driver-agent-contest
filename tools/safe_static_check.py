from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
AGENT_FILE = ROOT / "agent" / "model_decision_service.py"

FORBIDDEN_PATTERNS = (
    "drivers.json",
    "cargo_dataset",
    "server/data",
    "calc_monthly_income",
    "config.json",
    "driver_id ==",
    "cargo_id ==",
)


def main() -> int:
    text = AGENT_FILE.read_text(encoding="utf-8")
    hits: list[str] = []
    for pattern in FORBIDDEN_PATTERNS:
        if pattern in text:
            hits.append(pattern)

    if hits:
        print("发现可疑模式：")
        for hit in hits:
            print(f"- {hit}")
        return 1

    print("静态安全检查通过：未发现明显数据泄漏或硬编码模式。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

