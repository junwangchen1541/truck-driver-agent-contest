from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import sys
import types
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

simkit_module = types.ModuleType("simkit")
ports_module = types.ModuleType("simkit.ports")


class SimulationApiPort:
    pass


ports_module.SimulationApiPort = SimulationApiPort
simkit_module.ports = ports_module
sys.modules.setdefault("simkit", simkit_module)
sys.modules.setdefault("simkit.ports", ports_module)

from agent.model_decision_service import ModelDecisionService


@dataclass
class MockApi:
    now: int = 8 * 60
    history: list[dict[str, Any]] = field(default_factory=list)

    def get_driver_status(self, driver_id: str) -> dict[str, Any]:
        return {
            "driver_id": driver_id,
            "simulation_progress_minutes": self.now,
            "current_lat": 23.13,
            "current_lng": 113.26,
            "location": {"lat": 23.13, "lng": 113.26, "address": "广东省广州市"},
            "truck_length": 4.2,
            "vehicle_type": "厢式货车",
            "preferences": [
                {
                    "content": "每天至少连续停车熄火休息满8小时。",
                    "penalty_amount": 2400,
                    "penalty_cap": 74400,
                },
                {
                    "content": "机械设备这类活儿我干不了，每接一次都要扣钱。",
                    "penalty_amount": 2100,
                    "penalty_cap": None,
                },
            ],
        }

    def query_cargo(
        self,
        driver_id: str,
        latitude: float | None = None,
        longitude: float | None = None,
        k: int = 100,
    ) -> dict[str, Any]:
        return {
            "items": [
                {
                    "distance_km": 2.5,
                    "cargo": {
                        "cargo_id": "mock_cargo_001",
                        "cargo_name": "食品饮料",
                        "price": 1800,
                        "start": {"lat": 23.14, "lng": 113.28, "address": "广东省广州市"},
                        "end": {"lat": 22.55, "lng": 114.05, "address": "广东省深圳市"},
                        "load_time": ["2026-03-01 09:00:00", "2026-03-01 12:00:00"],
                        "create_time": "2026-03-01 07:00:00",
                        "remove_time": "2026-03-01 12:00:00",
                        "cost_time_minutes": 240,
                        "truck_length": [4.2],
                    },
                }
            ][:k]
        }

    def query_decision_history(self, driver_id: str, limit: int = -1) -> dict[str, Any]:
        return {"records": self.history if limit < 0 else self.history[-limit:]}

    def model_chat_completion(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {"choices": [{"message": {"content": "{}"}}]}


def main() -> None:
    agent = ModelDecisionService(MockApi())
    decision = agent.decide("D001")
    print(decision)


if __name__ == "__main__":
    main()
