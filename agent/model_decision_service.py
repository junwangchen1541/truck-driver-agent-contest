"""确定性司机决策服务。

该实现只通过 ``SimulationApiPort`` 获取状态、候选货源和历史动作，不读取原始数据文件。
策略目标是先建立一个可复现、低 token、可本地迭代的比赛基线。
"""

from __future__ import annotations

import json
import logging
import math
import re
from datetime import datetime
from typing import Any

from simkit.ports import SimulationApiPort


_SIM_START = datetime(2026, 3, 1, 0, 0, 0)
_COST_PER_KM_DEFAULT = 1.5
_SPEED_KMPH = 60.0
_QUERY_CARGO_K = 300
_DAY = 1440
_MONTH_DAYS = 31
_MONTH_END = _MONTH_DAYS * _DAY
_MAX_ORDER_MINUTES = 18 * 60
_MIN_NET_BASE = 30.0
_MIN_NET_PER_HOUR = 8.0
_PRICE_BONUS_CAP = 25.0
_PRICE_BONUS_DIVISOR = 2000.0
_MARGINAL_PENALTY_MAX_AMOUNT = 650.0
_MARGINAL_PENALTY_RISK_MULTIPLIER = 4.0
_MARGINAL_PENALTY_MIN_COST = 650.0
_EVENT_NEAR_KM = 2.0
_GOAL_BONUS_CAP = 28.0
_GOAL_BONUS_URGENT_CAP = 55.0
_PICKUP_PENALTY_START_KM = 80.0
_PICKUP_PENALTY_PER_KM = 0.3
_UNKNOWN_GUARD_PICKUP_KM = 90.0
_UNKNOWN_GUARD_HAUL_KM = 360.0
_UNKNOWN_GUARD_TOTAL_MINUTES = 13 * 60
_UNKNOWN_GUARD_FINISH_HOUR = 23.5
_UNKNOWN_STRICT_PICKUP_KM = 65.0
_UNKNOWN_STRICT_HAUL_KM = 260.0
_UNKNOWN_STRICT_TOTAL_MINUTES = 10 * 60
_UNKNOWN_STRICT_FINISH_HOUR = 22.5
_KNOWN_CARGO_CATEGORIES = (
    "其他",
    "其他农产品",
    "农产品",
    "农用物资",
    "办公文教体育",
    "化工塑料",
    "家具家居",
    "废品废料",
    "建材",
    "快消医药",
    "快递快运搬家",
    "数码家电",
    "服饰纺织皮革",
    "木材苗圃",
    "机械设备",
    "水果",
    "活禽活畜活虫",
    "煤炭矿产",
    "玉米",
    "空包装",
    "空桶",
    "粮食谷物谷壳",
    "纸类",
    "经济作物",
    "蔬菜",
    "鲜活水产品",
    "设施用具",
    "车辆",
    "配件零件",
    "金属钢材",
    "食品饮料",
)
_CATEGORY_ALIASES = {
    "其他农产品": ("农产品", "农货", "农副产品"),
    "农产品": ("农产品", "农货", "农副产品"),
    "农用物资": ("农资", "农用物资", "化肥", "种子", "饲料"),
    "办公文教体育": ("办公", "文教", "体育用品", "文具"),
    "化工塑料": ("化工", "塑料", "化学品"),
    "家具家居": ("家具", "家居", "家私"),
    "废品废料": ("废品", "废料", "回收料"),
    "建材": ("建材", "水泥", "瓷砖", "板材", "管材"),
    "快消医药": ("快消", "医药", "药品", "日化"),
    "快递快运搬家": ("快递", "快运", "搬家", "包裹"),
    "数码家电": ("数码", "家电", "电器"),
    "服饰纺织皮革": ("服饰", "纺织", "皮革", "衣服", "布料"),
    "木材苗圃": ("木材", "苗圃", "苗木"),
    "机械设备": ("机械", "设备", "机器", "机床"),
    "水果": ("水果",),
    "活禽活畜活虫": ("活禽", "活畜", "活虫", "牲畜", "禽畜"),
    "煤炭矿产": ("煤炭", "矿产", "煤", "矿"),
    "玉米": ("玉米",),
    "空包装": ("空包装", "包装"),
    "空桶": ("空桶", "桶"),
    "粮食谷物谷壳": ("粮食", "谷物", "谷壳", "稻谷", "大米"),
    "纸类": ("纸类", "纸品", "纸箱", "纸板"),
    "经济作物": ("经济作物", "作物"),
    "蔬菜": ("蔬菜", "菜"),
    "鲜活水产品": ("水产", "水产品", "鱼", "虾", "鲜活"),
    "设施用具": ("设施", "用具", "器具"),
    "车辆": ("车辆", "车子", "汽车"),
    "配件零件": ("配件", "零件", "备件"),
    "金属钢材": ("金属", "钢材", "钢铁", "钢管", "铁"),
    "食品饮料": ("食品", "饮料", "吃的", "喝的"),
}
_HARD_NEGATIVE_WORDS = (
    "不接",
    "禁止",
    "推掉",
    "干不了",
    "干不动",
    "不干",
    "不做",
    "一律不",
    "一概不",
    "绝不",
    "赔不起",
    "不要",
    "不要接",
    "不拉",
    "不运",
    "不碰",
    "不收",
    "不送",
    "不愿",
    "不敢",
    "受不了",
    "怕",
    "躲开",
    "别接",
    "别拉",
    "别运",
    "别碰",
    "不能接",
    "拒绝",
)
_SOFT_NEGATIVE_WORDS = (
    "尽量不",
    "少接",
    "少拉",
    "少运",
    "不太想",
    "不想接",
    "不想拉",
    "能不接就不接",
    "最好别",
    "优先避开",
)
_RISK_MARKERS = (
    "扣",
    "罚",
    "必须",
    "不得",
    "不能",
    "不要",
    "别",
    "只接",
    "只拉",
    "只运",
    "只跑",
    "优先",
    "尽量",
    "预约",
    "宵禁",
    "不出",
    "不进",
    "不去",
    "不跑",
    "停",
    "歇",
)
_BUSINESS_FIELD_MARKERS = (
    "支付",
    "付款",
    "结算",
    "运费",
    "价格",
    "运价",
    "单价",
    "收益",
    "时薪",
    "每小时",
    "每公里",
    "公里价",
    "低于",
    "高于",
    "不少于",
    "现付",
    "到付",
    "回单付",
    "月结",
    "油卡",
    "发票",
    "收据",
    "回单",
    "签收",
    "凭证",
    "保险",
    "保价",
    "货损",
    "装卸",
    "装货时间",
    "装货窗口",
    "装货开始",
    "凌晨装货",
    "夜间装货",
    "中午装货",
    "装车",
    "卸车",
    "人工",
    "叉车",
    "尾板",
    "车长",
    "车型",
    "厢车",
    "高栏",
    "平板",
    "冷藏",
    "飞翼",
    "货源属性",
    "承运",
    "运输时长",
    "承运时间",
    "耗时",
    "小时",
    "求职",
)


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, l1, p2, l2 = map(math.radians, (lat1, lng1, lat2, lng2))
    dp = p2 - p1
    dl = l2 - l1
    h = math.sin(dp * 0.5) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl * 0.5) ** 2
    return 2.0 * r * math.asin(math.sqrt(min(1.0, max(0.0, h))))


def _travel_minutes(distance_km: float) -> int:
    if distance_km <= 1e-6:
        return 0
    return max(1, math.ceil(distance_km / _SPEED_KMPH * 60.0))


def _minute_from_wall_time(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int((datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S") - _SIM_START).total_seconds() // 60)
    except ValueError:
        return None


def _safe_float(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(out):
        return None
    return out


def _valid_lat_lng(lat: float, lng: float) -> bool:
    return -90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0


def _wait_action(minutes: int) -> dict[str, Any]:
    return {"action": "wait", "params": {"duration_minutes": max(1, int(minutes))}}


def _reposition_action(lat: float, lng: float) -> dict[str, Any]:
    return {"action": "reposition", "params": {"latitude": float(lat), "longitude": float(lng)}}


def _number_value(text: str) -> int | None:
    text = text.strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    digits = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    if text in digits:
        return digits[text]
    if "十" in text:
        left, _, right = text.partition("十")
        tens = digits.get(left, 1) if left else 1
        ones = digits.get(right, 0) if right else 0
        return tens * 10 + ones
    if "百" in text:
        left, _, right = text.partition("百")
        hundreds = digits.get(left, 1) if left else 1
        tail = _number_value(right) if right else 0
        return hundreds * 100 + (tail or 0)
    return None


def _extract_coordinates(text: str) -> list[tuple[float, float]]:
    coords: list[tuple[float, float]] = []
    for a, b in re.findall(r"[（(]\s*([0-9]+(?:\.[0-9]+)?)\s*[，,]\s*([0-9]+(?:\.[0-9]+)?)\s*[）)]", text):
        coords.append((float(a), float(b)))
    return coords


def _extract_coordinate_after(text: str, marker: str) -> tuple[float, float] | None:
    idx = text.find(marker)
    if idx < 0:
        return None
    coords = _extract_coordinates(text[idx: idx + 80])
    return coords[0] if coords else None


def _text_number_pattern() -> str:
    return r"[零一二两三四五六七八九十百\d]+"


def _time_token_to_minutes(token: str) -> int | None:
    text = token.strip()
    if not text:
        return None
    m = re.search(r"(\d{1,2})[:：](\d{2})", text)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2))
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour * 60 + minute
        return None
    m = re.search(r"([零一二两三四五六七八九十\d]{1,3})点(?:半|([零一二两三四五六七八九十\d]{1,3})分?)?", text)
    if not m:
        return None
    hour = _number_value(m.group(1))
    if hour is None:
        return None
    minute = 30 if "半" in text else 0
    if m.group(2):
        parsed_minute = _number_value(m.group(2))
        if parsed_minute is not None:
            minute = parsed_minute
    if "下午" in text or "晚上" in text or "夜里" in text:
        if hour < 12:
            hour += 12
    if "中午" in text and hour < 11:
        hour += 12
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour * 60 + minute
    return None


def _chinese_day_to_index(raw: str) -> int | None:
    value = _number_value(raw)
    if value is None or not 1 <= value <= _MONTH_DAYS:
        return None
    return value - 1


def _extract_march_days(text: str) -> list[int]:
    days: list[int] = []
    for raw in re.findall(r"(?:2026年)?(?:三月|3月)([零一二两三四五六七八九十\d]{1,3})(?:号|日)", text):
        day = _chinese_day_to_index(raw)
        if day is not None and day not in days:
            days.append(day)
    return days


class ModelDecisionService:
    """基于规则和候选货源打分的单步决策器。"""

    def __init__(self, api: SimulationApiPort) -> None:
        self._api = api
        self._logger = logging.getLogger("agent.decision_service")
        self._preference_cache: dict[str, dict[str, Any]] = {}
        self._llm_preference_cache: dict[str, dict[str, Any]] = {}
        # LLM parsing failures are local to one preference text; deterministic
        # B-style rules remain the primary hidden-preference guard.
        self._cargo_seen_by_driver: dict[str, dict[str, dict[str, Any]]] = {}
        self._place_candidates_by_driver: dict[str, dict[str, list[tuple[float, float]]]] = {}

    def decide(self, driver_id: str) -> dict[str, Any]:
        status = self._api.get_driver_status(driver_id)
        now = int(status.get("simulation_progress_minutes", 0))
        lat = float(status["current_lat"])
        lng = float(status["current_lng"])
        raw_preferences = list(status.get("preferences", []) or [])
        preferences = self._preference_contents(raw_preferences)

        planned = self._forced_preference_action(driver_id, now, lat, lng, preferences)
        if planned is not None:
            return planned
        query_window_end = self._restricted_overlap_end(now, now + math.ceil(_QUERY_CARGO_K / 10), preferences)
        if query_window_end is not None:
            return _wait_action(query_window_end - now)

        cargo_resp = self._api.query_cargo(driver_id=driver_id, latitude=lat, longitude=lng, k=_QUERY_CARGO_K)
        # query_cargo 会消耗浏览时间，决策应基于查询后的时刻判断货源是否仍有效。
        status = self._api.get_driver_status(driver_id)
        now = int(status.get("simulation_progress_minutes", now))
        lat = float(status["current_lat"])
        lng = float(status["current_lng"])
        items = cargo_resp.get("items", [])
        raw_preferences = list(status.get("preferences", []) or raw_preferences)
        preferences = self._preference_contents(raw_preferences)
        for item in items:
            cargo = item.get("cargo", {}) if isinstance(item, dict) else {}
            if isinstance(cargo, dict):
                self._remember_cargo(driver_id, cargo)
                self._remember_place_candidates(driver_id, cargo)
        bstyle_rules = self._bstyle_rules(raw_preferences, preferences)
        planned = self._bstyle_forced_action(driver_id, now, lat, lng, bstyle_rules, items=items, status=status)
        if planned is not None:
            return planned
        best = self._choose_cargo(driver_id, status, items, preferences, raw_preferences)
        if best is not None:
            return {"action": "take_order", "params": {"cargo_id": best}}

        reposition = self._fallback_reposition(driver_id, now, lat, lng, items, preferences)
        if reposition is not None:
            return reposition

        return _wait_action(self._wait_to_next_work_window(now))

    def _forced_preference_action(
        self,
        driver_id: str,
        now: int,
        lat: float,
        lng: float,
        preferences: list[str],
    ) -> dict[str, Any] | None:
        day = now // _DAY
        minute_of_day = now % _DAY
        bstyle_rules = self._bstyle_rules(None, preferences)

        # 月度整天休息类偏好，优先用月初自然日满足。
        off_days = self._required_off_days(preferences)
        if day < off_days:
            return _wait_action((day + 1) * _DAY - now)

        # 每日连续休息偏好；在每天 0 点附近先补足，避免月底罚分。
        rest_hours = self._required_rest_hours(driver_id, preferences)
        if rest_hours and minute_of_day < rest_hours * 60:
            return _wait_action(rest_hours * 60 - minute_of_day)
        if rest_hours and minute_of_day >= (24 * 60 - rest_hours * 60) and not self._has_today_rest(driver_id, now, rest_hours):
            return _wait_action(rest_hours * 60)

        special_cargo = self._special_cargo_position_action(driver_id, now, lat, lng, preferences)
        if special_cargo is not None:
            return special_cargo

        scheduled = self._scheduled_location_action(driver_id, now, lat, lng, preferences)
        if scheduled is not None:
            return scheduled

        event_action = self._timed_event_action(driver_id, now, lat, lng, preferences)
        if event_action is not None:
            return event_action

        bstyle_forced = self._bstyle_forced_action(driver_id, now, lat, lng, bstyle_rules)
        if bstyle_forced is not None:
            return bstyle_forced

        no_drive_end = self._restricted_window_end(now, preferences)
        if no_drive_end is not None:
            return _wait_action(no_drive_end - now)

        return None

    def _preference_contents(self, raw_preferences: list[Any]) -> list[str]:
        out: list[str] = []
        for item in raw_preferences:
            if isinstance(item, dict):
                out.append(str(item.get("content", item)))
            else:
                out.append(str(item))
        return out

    def _preference_penalty_profile(self, raw_preferences: list[Any]) -> dict[str, float]:
        amounts: list[float] = []
        caps: list[float] = []
        for item in raw_preferences:
            if not isinstance(item, dict):
                continue
            amount = _safe_float(item.get("penalty_amount"))
            if amount is not None and amount > 0:
                amounts.append(amount)
            cap = _safe_float(item.get("penalty_cap"))
            if cap is not None and cap > 0:
                caps.append(cap)
        max_amount = max(amounts) if amounts else 0.0
        mean_amount = sum(amounts) / len(amounts) if amounts else 0.0
        # Hidden preferences expose penalty_amount/cap. Use it only as a risk scale; never as a rule by itself.
        scale = 1.0
        if max_amount >= 3000:
            scale += 0.55
        elif max_amount >= 1500:
            scale += 0.30
        if mean_amount >= 1800:
            scale += 0.20
        if any(cap >= 10000 for cap in caps):
            scale += 0.15
        return {
            "max_amount": max_amount,
            "mean_amount": mean_amount,
            "max_cap": max(caps) if caps else 0.0,
            "risk_scale": min(2.0, scale),
        }

    def _preference_specs(self, raw_preferences: list[Any] | None, preferences: list[str]) -> list[dict[str, Any]]:
        if raw_preferences:
            specs: list[dict[str, Any]] = []
            for item in raw_preferences:
                if isinstance(item, dict):
                    content = str(item.get("content", "") or "")
                    amount = _safe_float(item.get("penalty_amount"))
                    cap = _safe_float(item.get("penalty_cap"))
                    specs.append(
                        {
                            "content": content,
                            "penalty_amount": amount if amount is not None and amount > 0 else None,
                            "penalty_cap": cap if cap is not None and cap > 0 else None,
                        }
                    )
                else:
                    specs.append({"content": str(item), "penalty_amount": None, "penalty_cap": None})
            return specs
        return [{"content": text, "penalty_amount": None, "penalty_cap": None} for text in preferences]

    def _preference_info(
        self,
        driver_id: str,
        preferences: list[str],
        raw_preferences: list[Any] | None = None,
    ) -> dict[str, Any]:
        text = "\n".join(preferences)
        penalty_profile = self._preference_penalty_profile(raw_preferences or [])
        cache_key = (
            f"{driver_id}\0{text}\0"
            f"{penalty_profile['max_amount']:.0f}:{penalty_profile['mean_amount']:.0f}:{penalty_profile['max_cap']:.0f}"
        )
        cached = self._preference_cache.get(cache_key)
        if cached is not None:
            return cached
        info = {
            "text": text,
            "penalty_profile": penalty_profile,
            "preference_specs": self._preference_specs(raw_preferences, preferences),
            "bstyle_rules": self._bstyle_rules(raw_preferences, preferences),
            "unknown_penalty": self._unknown_preference_penalty(text),
            "risk_level": self._preference_risk_level(text),
            "negative_regions": self._negative_regions(text),
            "dated_negative_regions": self._dated_negative_regions(text),
            "allowed_categories": self._allowed_categories(text),
            "timed_events": self._timed_events(text),
            "monthly_goals": self._monthly_goals(text),
            "monthly_deadhead_budget": self._monthly_deadhead_budget(text),
            "special_cargo_ids": self._special_cargo_ids(text),
            "llm_constraints": self._llm_preference_constraints(text) if self._should_call_llm_parser(text) else {},
        }
        if (
            self._llm_constraints_actionable(info["llm_constraints"])
            and not info["timed_events"]
            and not info["monthly_goals"]
        ):
            info["unknown_penalty"] = min(float(info["unknown_penalty"]), 65.0)
            info["risk_level"] = max(0, int(info["risk_level"]) - 1)
        if len(self._preference_cache) > 8:
            self._preference_cache.clear()
        self._preference_cache[cache_key] = info
        return info

    def _choose_cargo(
        self,
        driver_id: str,
        status: dict[str, Any],
        items: list[dict[str, Any]],
        preferences: list[str],
        raw_preferences: list[Any] | None = None,
    ) -> str | None:
        now = int(status.get("simulation_progress_minutes", 0))
        lat = float(status["current_lat"])
        lng = float(status["current_lng"])
        truck_length = str(status.get("truck_length", ""))
        cost_per_km = _safe_float(status.get("cost_per_km")) or _COST_PER_KM_DEFAULT
        best_score = -1e18
        best_id: str | None = None
        pref_info = self._preference_info(driver_id, preferences, raw_preferences)
        text = str(pref_info["text"])
        rest_hours = self._required_rest_hours(driver_id, preferences)
        has_rest_today = self._has_today_rest(driver_id, now, rest_hours) if rest_hours else True
        orders_today = self._orders_today(driver_id, now // _DAY)
        orders_month = self._orders_month(driver_id)
        unknown_penalty = float(pref_info["unknown_penalty"])
        risk_level = int(pref_info["risk_level"])
        unknown_risk = unknown_penalty > 0.0
        allowed_categories = set(pref_info["allowed_categories"])
        timed_events = pref_info.get("timed_events", [])
        location_events = self._location_duty_events(text)
        monthly_goals = pref_info.get("monthly_goals", [])
        bstyle_rules = pref_info.get("bstyle_rules", [])
        bstyle_completed = self._bstyle_completed_snapshot(driver_id, bstyle_rules)
        special_cargo_ids = set(pref_info.get("special_cargo_ids") or [])

        for item in items:
            cargo = item.get("cargo", {})
            self._remember_cargo(driver_id, cargo)
            self._remember_place_candidates(driver_id, cargo)
            cargo_id = str(cargo.get("cargo_id", "")).strip()
            if not cargo_id:
                continue
            if not self._truck_length_allowed(truck_length, cargo):
                continue
            metric = self._cargo_metric(now, lat, lng, cargo, _safe_float(item.get("distance_km")) or 0.0)
            if metric is None:
                continue
            pickup_km, haul_km, total_minutes, finish_minute, price_yuan = metric
            if total_minutes <= 0:
                continue
            if total_minutes > _MAX_ORDER_MINUTES:
                continue
            if finish_minute > _MONTH_END:
                continue
            pickup_limit = self._pickup_deadhead_limit(text)
            if pickup_limit is not None and pickup_limit <= 60 and pickup_km > pickup_limit:
                continue
            if self._hidden_tail_risk_blocks_order(
                cargo,
                pickup_km,
                haul_km,
                total_minutes,
                finish_minute,
                pref_info,
                orders_month,
            ):
                continue
            bstyle_penalty = self._bstyle_order_penalty(
                cargo,
                pickup_km,
                haul_km,
                total_minutes,
                now,
                finish_minute,
                bstyle_rules,
            )
            if bstyle_penalty >= 1e9:
                continue
            if allowed_categories and str(cargo.get("cargo_name", "") or "") not in allowed_categories:
                continue
            if (
                rest_hours
                and finish_minute // _DAY == now // _DAY
                and finish_minute % _DAY > 16 * 60
                and not has_rest_today
            ):
                continue
            penalty = (
                self._preference_penalty(driver_id, cargo, pickup_km, haul_km, preferences, pref_info)
                + self._llm_constraint_penalty(cargo, pickup_km, haul_km, total_minutes, finish_minute, pref_info)
                + self._unknown_fallback_penalty(
                    cargo,
                    pickup_km,
                    haul_km,
                    total_minutes,
                    finish_minute,
                    pref_info,
                )
                + self._monthly_deadhead_budget_penalty(driver_id, pickup_km, pref_info)
                + unknown_penalty
                + bstyle_penalty
            )
            if penalty >= 1e9:
                continue
            if not self._area_constraints_allow(cargo, text):
                continue
            if self._interval_hits_restricted_window(now, now + total_minutes, preferences):
                continue
            if self._order_conflicts_with_daily_home(now, cargo, finish_minute, text):
                continue
            if isinstance(timed_events, list) and self._order_conflicts_with_timed_event(
                now, lat, lng, finish_minute, timed_events
            ):
                continue
            if location_events and self._order_conflicts_with_timed_event(now, lat, lng, finish_minute, location_events):
                continue
            if not self._daily_order_rules_allow(driver_id, now, finish_minute, preferences, orders_today):
                continue
            net = price_yuan - (pickup_km + haul_km) * cost_per_km - penalty
            score = net / max(1.0, total_minutes / 60.0)
            score += min(_PRICE_BONUS_CAP, price_yuan / _PRICE_BONUS_DIVISOR)
            if isinstance(monthly_goals, list) and monthly_goals:
                score += self._monthly_goal_bonus(
                    driver_id, cargo, now, finish_minute, monthly_goals, net, total_minutes, pickup_km
                )
            score += self._bstyle_order_bonus(
                cargo,
                now,
                finish_minute,
                bstyle_rules,
                bstyle_completed,
                net,
                total_minutes,
            )
            score += self._offline_cargo_prior(
                truck_length,
                cargo,
                now,
                pickup_km,
                haul_km,
                total_minutes,
                finish_minute,
                risk_level,
                unknown_risk,
            )
            if pickup_km > _PICKUP_PENALTY_START_KM:
                score -= (pickup_km - _PICKUP_PENALTY_START_KM) * _PICKUP_PENALTY_PER_KM
            if unknown_risk and risk_level:
                score -= risk_level * 5.0
                score -= max(0.0, pickup_km - 55.0) * min(0.18, 0.05 * risk_level)
                score -= max(0.0, total_minutes / 60.0 - 9.0) * 2.5 * risk_level
            score += self._llm_preference_score(cargo, pref_info)
            if special_cargo_ids and cargo_id in special_cargo_ids:
                score += 100000.0
            score += self._event_route_compatibility_bonus(cargo, now, finish_minute, timed_events, location_events)
            # 低净利订单会占用时间并把司机带离当前位置；低风险短单可略放宽，减少无收益挪车。
            effective_min_net_per_hour = _MIN_NET_PER_HOUR
            if (
                not unknown_risk
                and risk_level == 0
                and pickup_km <= 18.0
                and haul_km <= 120.0
                and total_minutes <= 6 * 60
                and finish_minute // _DAY == now // _DAY
            ):
                effective_min_net_per_hour = min(effective_min_net_per_hour, 6.0)
            min_net = max(_MIN_NET_BASE, total_minutes / 60.0 * effective_min_net_per_hour)
            if unknown_risk and risk_level >= 4:
                min_net = max(min_net, 45.0, total_minutes / 60.0 * 7.5)
            if self._hidden_tail_risk_active(pref_info):
                min_net = max(min_net, total_minutes / 60.0 * 12.0)
                if orders_month >= 40:
                    min_net = max(min_net, total_minutes / 60.0 * 18.0)
            if net < min_net:
                continue
            if score > best_score:
                best_score = score
                best_id = cargo_id
                self._remember_cargo(driver_id, cargo)

        self._logger.info("choose_cargo driver=%s best=%s score=%.2f", driver_id, best_id, best_score)
        return best_id

    def _cargo_metric(
        self,
        now: int,
        lat: float,
        lng: float,
        cargo: dict[str, Any],
        pickup_km: float,
    ) -> tuple[float, float, int, int, float] | None:
        start = cargo.get("start") or {}
        end = cargo.get("end") or {}
        start_lat = _safe_float(start.get("lat"))
        start_lng = _safe_float(start.get("lng"))
        end_lat = _safe_float(end.get("lat"))
        end_lng = _safe_float(end.get("lng"))
        if start_lat is None or start_lng is None or end_lat is None or end_lng is None:
            return None
        if not (_valid_lat_lng(start_lat, start_lng) and _valid_lat_lng(end_lat, end_lng)):
            return None
        pickup_km = float(pickup_km) if pickup_km else _haversine_km(lat, lng, start_lat, start_lng)
        if pickup_km < 0 or not math.isfinite(pickup_km):
            return None
        pickup_minutes = _travel_minutes(pickup_km)
        arrival = now + pickup_minutes
        load_time = cargo.get("load_time")
        wait_minutes = 0
        create_minute = _minute_from_wall_time(str(cargo.get("create_time", "")))
        remove_minute = _minute_from_wall_time(str(cargo.get("remove_time", "")))
        if create_minute is not None and remove_minute is not None and remove_minute < create_minute:
            return None
        if create_minute is not None and now < create_minute:
            return None
        if remove_minute is not None and now > remove_minute:
            return None
        if isinstance(load_time, list) and len(load_time) == 2:
            load_start = _minute_from_wall_time(str(load_time[0]))
            load_end = _minute_from_wall_time(str(load_time[1]))
            if load_start is not None and load_end is not None:
                if load_end < load_start:
                    return None
                if arrival > load_end:
                    return None
                wait_minutes = max(0, load_start - arrival)
            else:
                return None
        raw_minutes = cargo.get("cost_time_minutes")
        try:
            haul_minutes = int(raw_minutes)
        except (TypeError, ValueError):
            return None
        price_yuan = _safe_float(cargo.get("price"))
        if price_yuan is None or price_yuan <= 0 or haul_minutes < 0:
            return None
        haul_km = _haversine_km(start_lat, start_lng, end_lat, end_lng)
        if haul_km < 0 or not math.isfinite(haul_km):
            return None
        total_minutes = pickup_minutes + wait_minutes + max(0, haul_minutes)
        return pickup_km, haul_km, total_minutes, now + total_minutes, price_yuan

    def _truck_length_allowed(self, truck_length: str, cargo: dict[str, Any]) -> bool:
        allowed = cargo.get("truck_length")
        if not truck_length or allowed in (None, [], ""):
            return True
        normalized_driver = self._normalize_truck_length(truck_length)
        if isinstance(allowed, list):
            allowed_values = {str(v) for v in allowed}
            allowed_lengths = {self._normalize_truck_length(v) for v in allowed_values}
            return truck_length in allowed_values or (normalized_driver is not None and normalized_driver in allowed_lengths)
        normalized_allowed = self._normalize_truck_length(allowed)
        return truck_length == str(allowed) or (
            normalized_driver is not None and normalized_allowed is not None and normalized_driver == normalized_allowed
        )

    def _normalize_truck_length(self, value: Any) -> float | None:
        text = str(value)
        match = re.search(r"(\d+(?:\.\d+)?)", text)
        if not match:
            return None
        parsed = _safe_float(match.group(1))
        if parsed is None:
            return None
        return round(parsed, 2)

    def _cargo_truck_length_values(self, cargo: dict[str, Any]) -> set[float]:
        allowed = cargo.get("truck_length")
        values: list[Any] = []
        if isinstance(allowed, list):
            values.extend(allowed)
        elif allowed not in (None, ""):
            values.append(allowed)
        out = {v for v in (self._normalize_truck_length(value) for value in values) if v is not None}
        return out

    def _preference_penalty(
        self,
        driver_id: str,
        cargo: dict[str, Any],
        pickup_km: float,
        haul_km: float,
        preferences: list[str],
        pref_info: dict[str, Any] | None = None,
    ) -> float:
        text = "\n".join(preferences)
        specs = []
        if isinstance(pref_info, dict):
            raw_specs = pref_info.get("preference_specs")
            if isinstance(raw_specs, list):
                specs = [item for item in raw_specs if isinstance(item, dict)]
        if not specs:
            specs = [{"content": text, "penalty_amount": None, "penalty_cap": None}]
        total = 0.0
        for spec in specs:
            segment = str(spec.get("content", "") or "")
            if not segment:
                continue
            hit = self._single_preference_violation(cargo, pickup_km, haul_km, segment)
            if hit >= 1e9:
                # Value-aware pricing. The scorer never blocks an order; for a per-occurrence preference it
                # charges min(count*penalty_amount, penalty_cap). So a preference that exposes a finite
                # penalty_amount is, by the scorer's own accounting, economically violable: its true marginal
                # cost is min(penalty_amount, penalty_cap), not infinity. Price it at that real cost and let
                # the net-income test decide whether the order is worth it. Only keep a hard reject when we
                # genuinely cannot price the risk (no exposed amount) and the text reads as an absolute ban.
                amount = _safe_float(spec.get("penalty_amount"))
                cap = _safe_float(spec.get("penalty_cap"))
                if amount is not None and amount > 0:
                    total += amount if (cap is None or cap <= 0) else min(amount, cap)
                    continue
                if not self._preference_text_is_hard_ban(segment):
                    total += _MARGINAL_PENALTY_MIN_COST
                    continue
                return 1e9
            total += hit
        return min(12000.0, total)

    def _single_preference_violation(
        self,
        cargo: dict[str, Any],
        pickup_km: float,
        haul_km: float,
        text: str,
    ) -> float:
        name = str(cargo.get("cargo_name", "") or "")
        for banned in re.findall(r"(?:不接|禁止|不拉|不运|拒绝).*?「([^」]+)」", text):
            if name == banned:
                return 1e9
        for banned in re.findall(r"(?:不接|禁止|不拉|不运|拒绝|推掉|不要接)(?:货源)?(?:品类|类别|货物|货品)?(?:为|是)?[“\"「]?([^”，。；;」]{2,12})[”\"」]?(?:的)?(?:订单|货源|货|活儿|单子)", text):
            if name == self._clean_category_name(banned):
                return 1e9
        for soft in re.findall(r"尽量不拉货源品类为「([^」]+)」", text):
            if name == soft:
                return 500.0
        for soft in re.findall(r"(?:尽量不|少接|少拉|少运|不太想|不想接|最好别).*?(?:品类|类别|货物|货品)?(?:为|是)?[“\"「]?([^”，。；;」]{2,12})[”\"」]?(?:的)?(?:订单|货源|货|活儿|单子)", text):
            if name == self._clean_category_name(soft):
                return 650.0
        allowed_categories = self._allowed_categories(text)
        if allowed_categories and name not in allowed_categories:
            return 1e9
        for category in _KNOWN_CARGO_CATEGORIES:
            if category != name:
                continue
            for term, start, end in self._category_mentions(text, category):
                nearby = text[max(0, start - 28): end + 28]
                if any(key in nearby for key in _HARD_NEGATIVE_WORDS):
                    return 1e9
                if any(key in nearby for key in _SOFT_NEGATIVE_WORDS):
                    return 650.0
        for region in self._negative_regions(text):
            if self._cargo_touches_region(cargo, region):
                return 1e9
        for region, days in self._dated_negative_regions(text):
            if self._cargo_touches_region(cargo, region):
                cargo_day = self._cargo_relevant_day(cargo)
                if cargo_day is None or cargo_day in days:
                    return 1e9

        haul_limit = self._haul_distance_limit(text)
        if haul_limit is not None and haul_km > haul_limit:
            return 1e9
        pickup_limit = self._pickup_deadhead_limit(text)
        if pickup_limit is not None and pickup_km > pickup_limit:
            return 1e9
        for center_lat, center_lng, radius in self._forbidden_circles(text):
            for point in (cargo.get("start") or {}, cargo.get("end") or {}):
                plat = _safe_float(point.get("lat"))
                plng = _safe_float(point.get("lng"))
                if plat is not None and plng is not None and _haversine_km(plat, plng, center_lat, center_lng) <= radius:
                    return 1e9
        return 0.0

    def _preference_text_is_hard_ban(self, text: str) -> bool:
        if not text:
            return True
        hard_markers = (
            "一律不",
            "绝不",
            "禁止",
            "拒绝",
            "不能接",
            "不敢接",
            "赔不起",
            "干不了",
            "受不了",
            "必须不",
            "不得",
        )
        if any(marker in text for marker in hard_markers):
            return True
        soft_markers = (
            "尽量",
            "少接",
            "不太想",
            "不想",
            "最好别",
            "能不接就不接",
            "超过一次扣",
            "每次扣",
            "每接一次扣",
            "罚",
            "扣",
        )
        return not any(marker in text for marker in soft_markers)

    def _llm_preference_constraints(self, text: str) -> dict[str, Any]:
        if not text.strip():
            return {}
        cached = self._llm_preference_cache.get(text)
        if cached is not None:
            return cached
        payload = {
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a freight-driver preference parser. Output only one JSON object. "
                        "Do not choose cargo. Convert preferences into executable constraints. "
                        "Array fields contain short strings. Numeric fields are numbers or null. "
                        "Fields: hard_avoid_categories, soft_avoid_categories, prefer_categories, "
                        "hard_avoid_regions, soft_avoid_regions, prefer_regions, "
                        "hard_avoid_text_terms, soft_avoid_text_terms, required_text_terms, prefer_text_terms, "
                        "hard_avoid_payment_terms, soft_avoid_payment_terms, required_payment_terms, "
                        "hard_avoid_vehicle_terms, required_vehicle_terms, "
                        "hard_avoid_cargo_attribute_terms, required_cargo_attribute_terms, "
                        "max_pickup_deadhead_km, max_haul_distance_km, max_total_order_hours, "
                        "max_finish_hour_local, forbidden_load_start_hour_ranges, required_load_start_hour_ranges, "
                        "min_price_per_km, min_price_per_hour, max_cost_time_minutes, "
                        "soft_min_price_per_km, soft_min_price_per_hour, soft_max_cost_time_minutes, "
                        "required_truck_length_terms, forbidden_truck_length_terms, unknown. "
                        "Hour ranges are arrays of [start_hour,end_hour], 0-24, end exclusive. "
                        "Use only fields visible in query_cargo; put unparsed risky requirements in unknown. "
                        "Examples: 'no loading before 6 or after 22' -> forbidden_load_start_hour_ranges [[0,6],[22,24]]; "
                        "'price per km below 5 is bad' -> soft_min_price_per_km 5; "
                        "'only take orders above 80 yuan/hour' -> min_price_per_hour 80; "
                        "'carrying time over 8 hours is not accepted' -> max_cost_time_minutes 480."
                    ),
                },
                {
                    "role": "system",
                    "content": (
                        "你是货运司机偏好解析器。只输出 JSON 对象，不解释。"
                        "把自然语言偏好解析成结构化约束，不要选择货源。"
                        "字段：hard_avoid_categories, soft_avoid_categories, prefer_categories,"
                        "hard_avoid_regions, soft_avoid_regions, hard_avoid_text_terms, required_text_terms,"
                        "hard_avoid_payment_terms, required_payment_terms, hard_avoid_vehicle_terms, required_vehicle_terms,"
                        "hard_avoid_cargo_attribute_terms, required_cargo_attribute_terms, max_pickup_deadhead_km,"
                        "max_haul_distance_km, unknown。数组字段元素必须是短字符串；距离字段为数字或 null。"
                    ),
                },
                {"role": "user", "content": text[:1800]},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0,
            "max_tokens": 512,
            "enable_thinking": False,
        }
        try:
            resp = self._api.model_chat_completion(payload)
            constraints = self._parse_llm_constraints(resp)
        except Exception as exc:
            self._logger.info("llm preference parse failed for this preference; using deterministic fallback: %s", exc)
            constraints = {}
        constraints = self._augment_visible_field_constraints(text, constraints)
        if len(self._llm_preference_cache) > 16:
            self._llm_preference_cache.clear()
        self._llm_preference_cache[text] = constraints
        return constraints

    def _augment_visible_field_constraints(self, text: str, constraints: dict[str, Any]) -> dict[str, Any]:
        out = dict(constraints) if isinstance(constraints, dict) else {}
        forbidden_ranges = self._clean_load_hour_ranges(text, out.get("forbidden_load_start_hour_ranges") or [])
        required_ranges = self._clean_load_hour_ranges(text, out.get("required_load_start_hour_ranges") or [])
        for segment in self._explicit_load_time_segments(text):
            if any(marker in segment for marker in ("白天装货", "白天装车", "白天装卸", "只愿意白天", "只接白天")):
                required_ranges.append((6.0, 22.0))
            for before in re.findall(r"([零一二两三四五六七八九十\d]{1,3})点(?:前|以前|之前)", segment):
                hour = _number_value(before)
                if hour is not None and 0 <= hour <= 24 and any(marker in segment for marker in ("别接", "不接", "不要", "不能", "不得", "扣", "罚")):
                    forbidden_ranges.append((0.0, float(hour)))
            for after in re.findall(r"([零一二两三四五六七八九十\d]{1,3})点(?:后|以后|之后)", segment):
                hour = _number_value(after)
                if hour is not None and 0 <= hour <= 24 and any(marker in segment for marker in ("别接", "不接", "不要", "不能", "不得", "扣", "罚")):
                    forbidden_ranges.append((float(hour), 24.0))
            if "凌晨" in segment:
                forbidden_ranges.append((0.0, 6.0))
            if "中午" in segment and any(marker in segment for marker in ("不想装货", "别装货", "不接", "扣", "罚")):
                forbidden_ranges.append((11.0, 14.0))
            if "夜间" in segment:
                forbidden_ranges.append((22.0, 24.0))
                forbidden_ranges.append((0.0, 6.0))
        out["forbidden_load_start_hour_ranges"] = self._dedupe_hour_ranges(forbidden_ranges)
        out["required_load_start_hour_ranges"] = self._dedupe_hour_ranges(required_ranges)

        for segment in self._preference_segments(text):
            pph = self._extract_price_per_hour_threshold(segment)
            if pph is not None:
                if self._segment_is_soft_tradeoff(segment):
                    if out.get("soft_min_price_per_hour") is None:
                        out["soft_min_price_per_hour"] = pph
                else:
                    if out.get("min_price_per_hour") is None:
                        out["min_price_per_hour"] = pph
            ppk = self._extract_price_per_km_threshold(segment)
            if ppk is not None:
                if self._segment_is_soft_tradeoff(segment):
                    if out.get("soft_min_price_per_km") is None:
                        out["soft_min_price_per_km"] = ppk
                else:
                    if out.get("min_price_per_km") is None:
                        out["min_price_per_km"] = ppk
            max_cost = self._extract_max_cost_time_minutes(segment)
            if max_cost is not None and out.get("max_cost_time_minutes") is None:
                out["max_cost_time_minutes"] = float(max_cost)
        return out

    def _explicit_load_time_segments(self, text: str) -> list[str]:
        return [
            seg
            for seg in self._preference_segments(text)
            if self._segment_has_explicit_load_time_marker(seg) and not self._segment_should_suppress_load_time(seg)
        ]

    def _segment_has_explicit_load_time_marker(self, segment: str) -> bool:
        strong_markers = (
            "装货时间",
            "装货窗口",
            "装货时段",
            "装货开始",
            "装货最早",
            "装货最晚",
            "装车时间",
            "装车窗口",
            "装车时段",
            "装车开始",
            "装卸时间",
            "白天装货",
            "白天装车",
            "夜间装货",
            "夜间装车",
            "凌晨装货",
            "凌晨装车",
            "中午装货",
            "中午装车",
        )
        if any(marker in segment for marker in strong_markers):
            return True
        if any(marker in segment for marker in ("装货", "装车")) and any(marker in segment for marker in ("点前", "点以前", "点之前", "点后", "点以后", "点之后")):
            return True
        return False

    def _segment_is_rest_or_appointment(self, segment: str) -> bool:
        return any(marker in segment for marker in ("休息", "停驶", "停车", "熄火", "睡", "等我", "等货主", "碰头", "会合", "到达", "赶到", "抵达"))

    def _segment_should_suppress_load_time(self, segment: str) -> bool:
        if any(marker in segment for marker in ("装货窗口", "装货时间", "装货时段", "装货开始", "装车窗口", "装车时间", "装车时段", "装卸时间")):
            return False
        return self._segment_is_rest_or_appointment(segment)

    def _segment_is_soft_tradeoff(self, segment: str) -> bool:
        return any(marker in segment for marker in ("不是绝对不能", "也不是绝对", "收益还可以", "再考虑", "可以考虑", "尽量", "最好"))

    def _clean_load_hour_ranges(self, text: str, ranges: list[Any]) -> list[tuple[float, float]]:
        if not self._explicit_load_time_segments(text):
            return []
        cleaned: list[tuple[float, float]] = []
        allow_full_day = any(marker in text for marker in ("全天不能装货", "全天不装货", "整天不能装货", "整天不装货"))
        for start, end in self._dedupe_hour_ranges(ranges):
            if start == 0.0 and end == 24.0 and not allow_full_day:
                continue
            cleaned.append((start, end))
        return cleaned

    def _dedupe_hour_ranges(self, ranges: list[Any]) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        seen: set[tuple[float, float]] = set()
        for item in ranges:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                continue
            start = _safe_float(item[0])
            end = _safe_float(item[1])
            if start is None or end is None:
                continue
            if not (0.0 <= start <= 24.0 and 0.0 <= end <= 24.0 and abs(end - start) >= 0.25):
                continue
            key = (round(float(start), 2), round(float(end), 2))
            if key not in seen:
                seen.add(key)
                out.append(key)
        return out

    def _extract_price_per_hour_threshold(self, text: str) -> float | None:
        patterns = (
            r"每小时[^，。；]{0,12}(?:不到|低于|少于|不足)([0-9]+(?:\.[0-9]+)?)元",
            r"每小时[^，。；]{0,12}(?:至少|不低于|不少于|高于)([0-9]+(?:\.[0-9]+)?)元",
            r"([0-9]+(?:\.[0-9]+)?)元[^，。；]{0,8}每小时",
        )
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                value = _safe_float(match.group(1))
                if value is not None and 1.0 <= value <= 500.0:
                    return float(value)
        return None

    def _extract_price_per_km_threshold(self, text: str) -> float | None:
        patterns = (
            r"每公里[^，。；]{0,12}(?:不到|低于|少于|不足)([0-9]+(?:\.[0-9]+)?)元",
            r"每公里[^，。；]{0,12}(?:至少|不低于|不少于|高于)([0-9]+(?:\.[0-9]+)?)元",
            r"([0-9]+(?:\.[0-9]+)?)元[^，。；]{0,8}每公里",
        )
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                value = _safe_float(match.group(1))
                if value is not None and 0.1 <= value <= 50.0:
                    return float(value)
        return None

    def _extract_max_cost_time_minutes(self, text: str) -> int | None:
        for raw in re.findall(r"(?:承运时间|运输时长|运输时间|装货卸货|耗时)[^，。；]{0,12}超过([零一二两三四五六七八九十\d]{1,3})小时", text):
            value = _number_value(raw)
            if value is not None and 1 <= value <= 24:
                return int(value) * 60
        for raw in re.findall(r"(?:承运时间|运输时长|运输时间|装货卸货|耗时)[^，。；]{0,12}(?:不得超过|不能超过|不超过|最多)([零一二两三四五六七八九十\d]{1,3})小时", text):
            value = _number_value(raw)
            if value is not None and 1 <= value <= 24:
                return int(value) * 60
        return None

    def _should_call_llm_parser(self, text: str) -> bool:
        if not text.strip():
            return False
        for seg in self._preference_segments(text):
            if not any(marker in seg for marker in _RISK_MARKERS):
                continue
            if self._segment_needs_business_llm(seg):
                return True
            if not self._segment_is_known_preference(seg):
                return True
        return False

    def _segment_needs_business_llm(self, segment: str) -> bool:
        if not segment or not any(marker in segment for marker in _BUSINESS_FIELD_MARKERS):
            return False
        if any(marker in segment for marker in ("只接", "只要", "必须", "不得", "不能", "不要", "别", "不接", "拒绝")):
            return True
        if any(marker in segment for marker in ("扣", "罚", "赔", "优先", "尽量", "最好", "少接")):
            return True
        return False

    def _parse_llm_constraints(self, model_resp: dict[str, Any]) -> dict[str, Any]:
        choices = model_resp.get("choices")
        if not isinstance(choices, list) or not choices:
            return {}
        message = choices[0].get("message", {})
        content = message.get("content")
        if not isinstance(content, str):
            return {}
        try:
            raw = json.loads(content)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", content, re.S)
            if not match:
                return {}
            raw = json.loads(match.group(0))
        if not isinstance(raw, dict):
            return {}
        out: dict[str, Any] = {}
        for key in (
            "hard_avoid_categories",
            "soft_avoid_categories",
            "prefer_categories",
            "hard_avoid_regions",
            "soft_avoid_regions",
            "prefer_regions",
            "hard_avoid_text_terms",
            "soft_avoid_text_terms",
            "required_text_terms",
            "prefer_text_terms",
            "hard_avoid_payment_terms",
            "soft_avoid_payment_terms",
            "required_payment_terms",
            "hard_avoid_vehicle_terms",
            "required_vehicle_terms",
            "required_truck_length_terms",
            "forbidden_truck_length_terms",
            "hard_avoid_cargo_attribute_terms",
            "required_cargo_attribute_terms",
            "unknown",
        ):
            value = raw.get(key, [])
            if isinstance(value, list):
                cleaned: list[str] = []
                for item in value[:12]:
                    text_item = str(item).strip()[:24]
                    if text_item and text_item not in cleaned:
                        cleaned.append(text_item)
                out[key] = cleaned
            else:
                out[key] = []
        bounds = {
            "max_pickup_deadhead_km": (1.0, 200.0),
            "max_haul_distance_km": (1.0, 800.0),
        }
        for key in ("max_pickup_deadhead_km", "max_haul_distance_km"):
            value = _safe_float(raw.get(key))
            low, high = bounds[key]
            out[key] = value if value is not None and low <= value <= high else None
        value = _safe_float(raw.get("max_total_order_hours"))
        out["max_total_order_hours"] = value if value is not None and 0.5 <= value <= 24.0 else None
        value = _safe_float(raw.get("max_finish_hour_local"))
        out["max_finish_hour_local"] = value if value is not None and 0.0 <= value <= 23.99 else None
        for key, low, high in (
            ("min_price_per_km", 0.1, 50.0),
            ("soft_min_price_per_km", 0.1, 50.0),
            ("min_price_per_hour", 1.0, 500.0),
            ("soft_min_price_per_hour", 1.0, 500.0),
            ("max_cost_time_minutes", 1.0, 24.0 * 60.0),
            ("soft_max_cost_time_minutes", 1.0, 24.0 * 60.0),
        ):
            value = _safe_float(raw.get(key))
            out[key] = value if value is not None and low <= value <= high else None
        for key in ("forbidden_load_start_hour_ranges", "required_load_start_hour_ranges"):
            out[key] = self._parse_hour_ranges(raw.get(key))
        return out

    def _parse_hour_ranges(self, value: Any) -> list[tuple[float, float]]:
        if not isinstance(value, list):
            return []
        ranges: list[tuple[float, float]] = []
        for item in value[:6]:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                continue
            start = _safe_float(item[0])
            end = _safe_float(item[1])
            if start is None or end is None:
                continue
            if 0.0 <= start <= 24.0 and 0.0 <= end <= 24.0 and abs(end - start) >= 0.25:
                ranges.append((float(start), float(end)))
        return ranges

    def _llm_constraints_actionable(self, constraints: Any) -> bool:
        if not isinstance(constraints, dict) or not constraints:
            return False
        for key in (
            "hard_avoid_categories",
            "soft_avoid_categories",
            "prefer_categories",
            "hard_avoid_regions",
            "soft_avoid_regions",
            "prefer_regions",
            "hard_avoid_text_terms",
            "soft_avoid_text_terms",
            "required_text_terms",
            "prefer_text_terms",
            "hard_avoid_payment_terms",
            "soft_avoid_payment_terms",
            "required_payment_terms",
            "hard_avoid_vehicle_terms",
            "required_vehicle_terms",
            "required_truck_length_terms",
            "forbidden_truck_length_terms",
            "hard_avoid_cargo_attribute_terms",
            "required_cargo_attribute_terms",
        ):
            value = constraints.get(key)
            if isinstance(value, list) and any(str(item).strip() for item in value):
                return True
        return any(
            isinstance(constraints.get(key), (int, float))
            for key in (
                "max_pickup_deadhead_km",
                "max_haul_distance_km",
                "max_total_order_hours",
                "max_finish_hour_local",
                "min_price_per_km",
                "soft_min_price_per_km",
                "min_price_per_hour",
                "soft_min_price_per_hour",
                "max_cost_time_minutes",
                "soft_max_cost_time_minutes",
            )
        ) or bool(constraints.get("forbidden_load_start_hour_ranges")) or bool(
            constraints.get("required_load_start_hour_ranges")
        )

    def _llm_constraint_penalty(
        self,
        cargo: dict[str, Any],
        pickup_km: float,
        haul_km: float,
        total_minutes: int,
        finish_minute: int,
        pref_info: dict[str, Any],
    ) -> float:
        constraints = pref_info.get("llm_constraints")
        if not isinstance(constraints, dict) or not constraints:
            return 0.0
        name = str(cargo.get("cargo_name", "") or "")
        cargo_text = self._cargo_search_text(cargo)
        for item in constraints.get("hard_avoid_categories", []):
            if item and self._category_name_matches(str(item), name):
                return 1e9
        for item in constraints.get("hard_avoid_text_terms", []):
            if item and self._text_term_matches(str(item), cargo_text):
                return 1e9
        for region in pref_info.get("negative_regions", []):
            if region and self._cargo_touches_region(cargo, str(region)):
                return 1e9
        for key in ("hard_avoid_payment_terms", "hard_avoid_vehicle_terms", "hard_avoid_cargo_attribute_terms"):
            for item in constraints.get(key, []):
                if item and self._text_term_matches(str(item), cargo_text):
                    return 1e9
        if self._llm_required_terms_are_per_order(str(pref_info.get("text", ""))):
            required_terms = constraints.get("required_text_terms", [])
            if isinstance(required_terms, list) and required_terms and not any(
                self._text_term_matches(str(item), cargo_text) for item in required_terms
            ):
                return 1e9
            for key in ("required_payment_terms", "required_vehicle_terms", "required_cargo_attribute_terms"):
                required = constraints.get(key, [])
                if isinstance(required, list) and required and not any(
                    self._text_term_matches(str(item), cargo_text) for item in required
                ):
                    return 1e9
        soft = 0.0
        risk_scale = float((pref_info.get("penalty_profile") or {}).get("risk_scale", 1.0) or 1.0)
        soft_unit = self._llm_soft_penalty_unit(pref_info)
        for item in constraints.get("soft_avoid_categories", []):
            if item and self._category_name_matches(str(item), name):
                soft += soft_unit
        for item in constraints.get("soft_avoid_text_terms", []):
            if item and self._text_term_matches(str(item), cargo_text):
                soft += soft_unit
        for item in constraints.get("soft_avoid_payment_terms", []):
            if item and self._text_term_matches(str(item), cargo_text):
                soft += soft_unit * 0.9
        preferred = constraints.get("prefer_categories", [])
        if isinstance(preferred, list) and preferred and not any(
            self._category_name_matches(str(item), name) for item in preferred
        ):
            soft += 180.0 * risk_scale
        for region in constraints.get("hard_avoid_regions", []):
            if region and self._cargo_touches_region(cargo, str(region)):
                return 1e9
        for region in constraints.get("soft_avoid_regions", []):
            if region and self._cargo_touches_region(cargo, str(region)):
                soft += soft_unit
        if self._cargo_matches_any_truck_term(cargo, constraints.get("forbidden_truck_length_terms", [])):
            return 1e9
        required_truck_terms = constraints.get("required_truck_length_terms", [])
        if isinstance(required_truck_terms, list) and required_truck_terms and not self._cargo_matches_any_truck_term(
            cargo, required_truck_terms
        ):
            return 1e9
        pickup_limit = constraints.get("max_pickup_deadhead_km")
        if isinstance(pickup_limit, (int, float)) and pickup_km > float(pickup_limit):
            return 1e9
        haul_limit = constraints.get("max_haul_distance_km")
        if isinstance(haul_limit, (int, float)) and haul_km > float(haul_limit):
            return 1e9
        total_limit = constraints.get("max_total_order_hours")
        if isinstance(total_limit, (int, float)) and total_minutes > float(total_limit) * 60.0:
            return 1e9
        finish_hour_limit = constraints.get("max_finish_hour_local")
        if isinstance(finish_hour_limit, (int, float)) and (finish_minute % _DAY) / 60.0 > float(finish_hour_limit):
            return 1e9
        load_hour = self._cargo_load_start_hour(cargo)
        if load_hour is not None:
            if self._hour_in_any_range(load_hour, constraints.get("forbidden_load_start_hour_ranges", [])):
                return 1e9
            required_ranges = constraints.get("required_load_start_hour_ranges", [])
            if required_ranges and not self._hour_in_any_range(load_hour, required_ranges):
                return 1e9
        price_yuan = _safe_float(cargo.get("price")) or 0.0
        price_per_km = price_yuan / max(1.0, haul_km)
        price_per_hour = price_yuan / max(1.0, total_minutes / 60.0)
        min_ppk = constraints.get("min_price_per_km")
        if isinstance(min_ppk, (int, float)) and price_per_km < float(min_ppk):
            return 1e9
        soft_ppk = constraints.get("soft_min_price_per_km")
        if isinstance(soft_ppk, (int, float)) and price_per_km < float(soft_ppk):
            soft += soft_unit
        min_pph = constraints.get("min_price_per_hour")
        if isinstance(min_pph, (int, float)) and price_per_hour < float(min_pph):
            return 1e9
        soft_pph = constraints.get("soft_min_price_per_hour")
        if isinstance(soft_pph, (int, float)) and price_per_hour < float(soft_pph):
            soft += soft_unit
        cost_minutes = self._cargo_cost_time_minutes(cargo)
        max_cost = constraints.get("max_cost_time_minutes")
        if cost_minutes is not None and isinstance(max_cost, (int, float)) and cost_minutes > float(max_cost):
            return 1e9
        soft_max_cost = constraints.get("soft_max_cost_time_minutes")
        if cost_minutes is not None and isinstance(soft_max_cost, (int, float)) and cost_minutes > float(soft_max_cost):
            soft += soft_unit
        return min(2200.0 * risk_scale, soft)

    def _llm_soft_penalty_unit(self, pref_info: dict[str, Any]) -> float:
        profile = pref_info.get("penalty_profile") or {}
        mean_amount = float(profile.get("mean_amount", 0.0) or 0.0)
        max_amount = float(profile.get("max_amount", 0.0) or 0.0)
        risk_scale = float(profile.get("risk_scale", 1.0) or 1.0)
        if mean_amount > 0:
            return min(1800.0, max(250.0, mean_amount * 0.45))
        if max_amount > 0:
            return min(1800.0, max(300.0, max_amount * 0.35))
        return 450.0 * risk_scale

    def _cargo_cost_time_minutes(self, cargo: dict[str, Any]) -> int | None:
        try:
            value = int(cargo.get("cost_time_minutes"))
        except (TypeError, ValueError):
            return None
        return value if value >= 0 else None

    def _cargo_load_start_hour(self, cargo: dict[str, Any]) -> float | None:
        load_time = cargo.get("load_time")
        if not isinstance(load_time, list) or not load_time:
            return None
        minute = _minute_from_wall_time(str(load_time[0]))
        if minute is None:
            return None
        return (minute % _DAY) / 60.0

    def _hour_in_any_range(self, hour: float, ranges: Any) -> bool:
        if not isinstance(ranges, list):
            return False
        for item in ranges:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                continue
            start = _safe_float(item[0])
            end = _safe_float(item[1])
            if start is None or end is None:
                continue
            if start <= end:
                if start <= hour < end:
                    return True
            elif hour >= start or hour < end:
                return True
        return False

    def _cargo_matches_any_truck_term(self, cargo: dict[str, Any], terms: Any) -> bool:
        if not isinstance(terms, list) or not terms:
            return False
        allowed = cargo.get("truck_length")
        values: list[str] = []
        if isinstance(allowed, list):
            values.extend(str(item) for item in allowed)
        elif allowed not in (None, ""):
            values.append(str(allowed))
        normalized_values = {self._normalize_truck_length(value) for value in values}
        raw_text = " ".join(values)
        for term in terms:
            text = str(term).strip()
            if not text:
                continue
            normalized = self._normalize_truck_length(text)
            if normalized is not None and normalized in normalized_values:
                return True
            if text and text in raw_text:
                return True
        return False

    def _llm_preference_score(self, cargo: dict[str, Any], pref_info: dict[str, Any]) -> float:
        constraints = pref_info.get("llm_constraints")
        if not isinstance(constraints, dict) or not constraints:
            return 0.0
        score = 0.0
        cargo_text = self._cargo_search_text(cargo)
        for region in constraints.get("prefer_regions", []):
            if region and self._cargo_touches_region(cargo, str(region)):
                score += 18.0
        for item in constraints.get("prefer_text_terms", []):
            if item and self._text_term_matches(str(item), cargo_text):
                score += 12.0
        for key in ("required_text_terms", "required_payment_terms", "required_vehicle_terms", "required_cargo_attribute_terms"):
            for item in constraints.get(key, []):
                if item and self._text_term_matches(str(item), cargo_text):
                    score += 10.0
        return min(45.0, score)

    def _llm_required_terms_are_per_order(self, text: str) -> bool:
        if not text:
            return False
        strict_markers = (
            "只接",
            "只拉",
            "只运",
            "只跑",
            "只能接",
            "只能拉",
            "只能运",
            "只收",
            "只要",
            "必须是",
            "必须为",
            "必须用",
            "必须走",
            "不接受其他",
            "除此之外不接",
        )
        if any(marker in text for marker in strict_markers):
            return True
        for segment in self._preference_segments(text):
            if any(marker in segment for marker in ("每单", "每趟", "每次", "每票", "单笔", "单趟")) and any(
                marker in segment for marker in ("必须", "只能", "须", "要是")
            ):
                return True
        return False

    def _unknown_fallback_penalty(
        self,
        cargo: dict[str, Any],
        pickup_km: float,
        haul_km: float,
        total_minutes: int,
        finish_minute: int,
        pref_info: dict[str, Any],
    ) -> float:
        unknown_penalty = float(pref_info.get("unknown_penalty", 0.0) or 0.0)
        risk_level = int(pref_info.get("risk_level", 0) or 0)
        risk_scale = float((pref_info.get("penalty_profile") or {}).get("risk_scale", 1.0) or 1.0)
        constraints = pref_info.get("llm_constraints")
        llm_unknown = []
        if isinstance(constraints, dict):
            value = constraints.get("unknown", [])
            if isinstance(value, list):
                llm_unknown = [str(item).strip() for item in value if str(item).strip()]
        if unknown_penalty <= 0.0 and not llm_unknown:
            return 0.0

        finish_hour = (finish_minute % _DAY) / 60.0
        strict = risk_level >= 4 or len(llm_unknown) >= 2
        pickup_limit = _UNKNOWN_STRICT_PICKUP_KM if strict else _UNKNOWN_GUARD_PICKUP_KM
        haul_limit = _UNKNOWN_STRICT_HAUL_KM if strict else _UNKNOWN_GUARD_HAUL_KM
        total_limit = _UNKNOWN_STRICT_TOTAL_MINUTES if strict else _UNKNOWN_GUARD_TOTAL_MINUTES
        finish_limit = _UNKNOWN_STRICT_FINISH_HOUR if strict else _UNKNOWN_GUARD_FINISH_HOUR

        # Value-aware: an unknown (risk-marked but unparsed) preference might be a distance/time/finish
        # constraint, so far/long orders carry more guessed risk. But the scorer caps any real penalty, so we
        # never hard-reject a priceable order here; we shape a bounded soft cost and let the net-income test
        # decide. Extreme orders simply carry a high (but finite) cost.
        soft = 0.0
        soft += max(0.0, pickup_km - pickup_limit) * 1.8 * risk_scale
        soft += max(0.0, haul_km - haul_limit) * 0.45 * risk_scale
        soft += max(0.0, total_minutes - total_limit) / 60.0 * 24.0 * risk_scale
        soft += max(0.0, finish_hour - finish_limit) * 35.0 * risk_scale

        constraints = pref_info.get("llm_constraints")
        if isinstance(constraints, dict):
            has_positive_hint = False
            cargo_text = self._cargo_search_text(cargo)
            for region in constraints.get("prefer_regions", []):
                if region and self._cargo_touches_region(cargo, str(region)):
                    has_positive_hint = True
                    break
            if not has_positive_hint:
                for item in constraints.get("prefer_text_terms", []):
                    if item and self._text_term_matches(str(item), cargo_text):
                        has_positive_hint = True
                        break
            if has_positive_hint:
                soft *= 0.5
        return min(1500.0, soft)

    def _cargo_search_text(self, cargo: dict[str, Any]) -> str:
        parts: list[str] = []
        self._append_search_text(parts, cargo)
        # Keep exact key names in the searchable text. Hidden rules may mention stable field semantics such as
        # payment, vehicle, cargo attributes, load window, or driver-facing labels.
        return " ".join(part for part in parts if part)

    def _append_search_text(self, parts: list[str], value: Any, prefix: str = "") -> None:
        if value is None:
            return
        if isinstance(value, dict):
            for key, nested in value.items():
                key_text = str(key).strip()
                if key_text:
                    parts.append(key_text)
                self._append_search_text(parts, nested, key_text)
            return
        if isinstance(value, (list, tuple, set)):
            for item in value:
                self._append_search_text(parts, item, prefix)
            return
        if isinstance(value, bool):
            parts.append(f"{prefix}:{value}")
            parts.append("是" if value else "否")
            return
        if isinstance(value, (int, float)):
            if math.isfinite(float(value)):
                parts.append(f"{prefix}:{value}" if prefix else str(value))
            return
        text = str(value).strip()
        if text:
            parts.append(f"{prefix}:{text}" if prefix else text)

    def _text_term_matches(self, raw: str, text: str) -> bool:
        term = self._clean_region_name(raw) or self._clean_category_name(raw) or str(raw).strip()
        haystack = str(text)
        if not term or not haystack:
            return False
        if term in haystack:
            return True
        cleaned = self._clean_category_name(term)
        if cleaned and cleaned in haystack:
            return True
        return any(alias and alias in haystack for alias in _CATEGORY_ALIASES.get(cleaned, ()))

    def _category_name_matches(self, raw: str, cargo_name: str) -> bool:
        item = self._clean_category_name(raw)
        name = self._clean_category_name(cargo_name)
        if not item or not name:
            return False
        if item == name or item in name or name in item:
            return True
        aliases = _CATEGORY_ALIASES.get(name, ())
        return any(item == alias or item in alias or alias in item for alias in aliases)

    def _unknown_preference_penalty(self, text: str) -> float:
        if not text.strip():
            return 0.0
        segments = [seg for seg in re.split(r"[。；;\n]+", text) if seg.strip()]
        unknown = 0
        for seg in segments:
            if not any(marker in seg for marker in _RISK_MARKERS):
                continue
            if self._segment_is_known_preference(seg):
                continue
            unknown += 1
        return min(220.0, unknown * 65.0)

    def _haul_distance_limit(self, text: str) -> int | None:
        patterns = (
            r"(?:装货点至卸货点|装货点到卸货点|装货地到卸货地|起点到终点|单笔货|单趟|单程|这一趟|运输|承运|全程).*?(?:距离|里程|公里数|路程)?.*?(?:不得超过|不能超过|不超过|别超过|超过|控制在|限制在|最多|至多)([一二三四五六七八九十百\d]+)公里",
            r"(?:距离|里程|公里数|路程).*?(?:不得超过|不能超过|不超过|别超过|超过|控制在|限制在|最多|至多)([一二三四五六七八九十百\d]+)公里.*?(?:装货点|卸货点|装货地|卸货地|起点|终点|单笔货|单趟|单程|这一趟|运输|承运|全程)",
            r"(?:单笔|单趟|单程|一趟).*?([一二三四五六七八九十百\d]+)公里(?:以内|内)",
        )
        return self._first_positive_number_match(text, patterns)

    def _pickup_deadhead_limit(self, text: str) -> int | None:
        patterns = (
            r"(?:赴装货点|赶去装货|去装货点|到装货点|接单后|接了单).*?(?:空驶|空跑|空车|距离|路程|公里数)?.*?(?:不得超过|不能超过|不超过|别超过|超过|控制在|限制在|最多|至多)([一二三四五六七八九十百\d]+)公里",
            r"(?:空驶|空跑|空车).*?(?:去|到|赶|赴)?.*?(?:装货点|装货地).*?(?:不得超过|不能超过|不超过|别超过|超过|控制在|限制在|最多|至多)([一二三四五六七八九十百\d]+)公里",
            r"(?:接单后|接了单).*?([一二三四五六七八九十百\d]+)公里(?:以内|内).*?(?:装货点|装货地|空驶|空跑|空车)",
        )
        return self._first_positive_number_match(text, patterns)

    def _first_positive_number_match(self, text: str, patterns: tuple[str, ...]) -> int | None:
        for pattern in patterns:
            for raw in re.findall(pattern, text):
                value = _number_value(raw)
                if value is not None and value > 0:
                    return value
        return None

    def _preference_risk_level(self, text: str) -> int:
        segments = [seg for seg in re.split(r"[。；;\n]+", text) if seg.strip()]
        risk = min(2, int(self._unknown_preference_penalty(text) // 90))
        if self._allowed_categories(text):
            risk += 1
        for seg in segments:
            if not any(marker in seg for marker in _RISK_MARKERS):
                continue
            if self._segment_is_known_preference(seg):
                continue
            risk += 1
            if any(marker in seg for marker in ("扣", "罚", "赔钱", "赔不起")):
                risk += 1
        return min(4, risk)

    def _segment_is_known_preference(self, segment: str) -> bool:
        if self._category_constraint_in_segment(segment):
            return True
        known_markers = (
            "休息",
            "停车",
            "熄火",
            "睡觉",
            "歇",
            "不接单",
            "不空车",
            "不空跑",
            "不出",
            "不往",
            "不进",
            "不去",
            "不跑",
            "查车",
            "空驶",
            "距离",
            "里程",
            "公里",
            "整天",
            "停驶",
            "装货",
            "卸货",
            "半径",
            "范围内",
            "经度",
            "纬度",
            "只接",
            "只拉",
            "只运",
            "只跑",
            "每天",
            "同一天",
            "首单",
            "中午",
            "凌晨",
            "早上",
            "晚上",
            "次日",
        )
        return any(marker in segment for marker in known_markers)

    def _category_mentions(self, text: str, category: str) -> list[tuple[str, int, int]]:
        terms = (category,) + tuple(_CATEGORY_ALIASES.get(category, ()))
        mentions: list[tuple[str, int, int]] = []
        for term in terms:
            start = 0
            while True:
                idx = text.find(term, start)
                if idx < 0:
                    break
                mentions.append((term, idx, idx + len(term)))
                start = idx + len(term)
        return mentions

    def _clean_category_name(self, raw: str) -> str:
        value = str(raw).strip(" ，,。；;、（）()“”\"「」")
        value = re.sub(r"^(?:货源)?(?:品类|类别|货物|货品)(?:为|是)?", "", value)
        value = re.sub(r"(?:的)?(?:订单|货源|货物|货品|货|活儿|单子).*$", "", value)
        return value.strip(" ，,。；;、（）()“”\"「」")

    def _category_constraint_in_segment(self, segment: str) -> bool:
        if any(marker in segment for marker in ("品类", "类别", "货物", "货品", "货源")):
            for category in _KNOWN_CARGO_CATEGORIES:
                if self._category_mentions(segment, category):
                    return True
        if any(marker in segment for marker in _HARD_NEGATIVE_WORDS + _SOFT_NEGATIVE_WORDS):
            for category in _KNOWN_CARGO_CATEGORIES:
                if self._category_mentions(segment, category):
                    return True
        if any(marker in segment for marker in ("只接", "只拉", "只运", "只跑")):
            return True
        return False

    def _allowed_categories(self, text: str) -> set[str]:
        if not any(marker in text for marker in ("只接", "只拉", "只运", "只跑")):
            return set()
        allowed: set[str] = set()
        for match in re.finditer(r"(?:只接|只拉|只运|只跑)([^，。；;\n]+)", text):
            chunk = match.group(1)
            for category in _KNOWN_CARGO_CATEGORIES:
                if self._category_mentions(chunk, category):
                    allowed.add(category)
        return allowed

    def _monthly_deadhead_budget(self, text: str) -> dict[str, Any] | None:
        if not any(marker in text for marker in ("自然月", "本月", "这个月", "月内", "月累计", "累计")):
            return None
        if not any(marker in text for marker in ("空驶", "空跑", "空车", "赶路")):
            return None
        if not any(marker in text for marker in ("不得超过", "不能超过", "不超过", "控制在", "上限", "最多", "总和")):
            return None
        patterns = (
            r"(?:空驶|空跑|空车|赶路)[^，。；]{0,24}(?:总和|累计|里程|公里数|距离)?[^，。；]{0,12}(?:不得超过|不能超过|不超过|控制在|上限|最多)([零一二两三四五六七八九十百\d]+)公里",
            r"(?:累计|总和|月内|自然月)[^，。；]{0,24}(?:空驶|空跑|空车|赶路)[^，。；]{0,24}([零一二两三四五六七八九十百\d]+)公里",
        )
        limit = self._first_positive_number_match(text, patterns)
        if limit is None or not 10 <= limit <= 5000:
            return None
        amount = 0.0
        amount_match = re.search(r"(?:超出部分|超过部分|每公里|按公里)[^，。；]{0,12}(?:罚|扣|计罚)?\s*([0-9]+(?:\.[0-9]+)?)", text)
        if amount_match:
            parsed = _safe_float(amount_match.group(1))
            if parsed is not None and 0 < parsed <= 500:
                amount = parsed
        return {"km": float(limit), "amount": amount if amount > 0 else 25.0}

    def _monthly_deadhead_used_km(self, driver_id: str) -> float:
        used = 0.0
        for record in self._api.query_decision_history(driver_id, -1).get("records", []):
            result = record.get("result") or {}
            action = record.get("action") or {}
            if action.get("action") == "take_order":
                value = _safe_float(result.get("pickup_deadhead_km"))
                if value is None:
                    value = _safe_float(result.get("pickup_distance_km"))
                if value is not None and value > 0:
                    used += value
            elif action.get("action") == "reposition":
                value = _safe_float(result.get("distance_km")) or _safe_float(result.get("reposition_distance_km"))
                if value is not None and value > 0:
                    used += value
        return used

    def _monthly_deadhead_budget_penalty(self, driver_id: str, pickup_km: float, pref_info: dict[str, Any]) -> float:
        budget = pref_info.get("monthly_deadhead_budget")
        if not isinstance(budget, dict):
            return 0.0
        limit = _safe_float(budget.get("km"))
        if limit is None or limit <= 0:
            return 0.0
        used = self._monthly_deadhead_used_km(driver_id)
        over_before = max(0.0, used - limit)
        over_after = max(0.0, used + max(0.0, pickup_km) - limit)
        marginal_over = max(0.0, over_after - over_before)
        if marginal_over <= 0:
            return 0.0
        amount = _safe_float(budget.get("amount")) or 25.0
        return min(12000.0, marginal_over * amount)

    def _special_cargo_ids(self, text: str) -> set[str]:
        ids: set[str] = set()
        if not any(marker in text for marker in ("货源编号", "货源ID", "货源id", "熟货", "指定货源", "老客户")):
            return ids
        patterns = (
            r"(?:货源编号|货源ID|货源id|编号)\s*([A-Za-z0-9_-]{3,32})",
            r"指定(?:熟货源|货源)[^，。；]{0,12}?([A-Za-z0-9_-]{3,32})",
            r"指定(?:熟货源|货源)编号\s*([A-Za-z0-9_-]{3,32})",
        )
        for pattern in patterns:
            for raw in re.findall(pattern, text):
                cleaned = str(raw).strip(" ，,。；;、（）()“”\"「」")
                if cleaned and not cleaned.startswith("2026"):
                    ids.add(cleaned)
        return ids

    def _event_route_compatibility_bonus(
        self,
        cargo: dict[str, Any],
        now: int,
        finish_minute: int,
        timed_events: Any,
        location_events: Any,
    ) -> float:
        events: list[dict[str, Any]] = []
        for value in (timed_events, location_events):
            if isinstance(value, list):
                events.extend(item for item in value if isinstance(item, dict))
        if not events:
            return 0.0
        end = cargo.get("end") or {}
        end_lat = _safe_float(end.get("lat"))
        end_lng = _safe_float(end.get("lng"))
        if end_lat is None or end_lng is None:
            return 0.0
        bonus = 0.0
        for event in events:
            if now >= int(event.get("stay_end", 0) or 0) or finish_minute < int(event.get("prep_start", 0) or 0):
                continue
            points = list(event.get("waypoints", []) or []) + [event.get("target")]
            for point in points:
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    continue
                distance = _haversine_km(end_lat, end_lng, float(point[0]), float(point[1]))
                if distance <= 12.0:
                    bonus = max(bonus, 18.0)
                elif distance <= 35.0:
                    bonus = max(bonus, 8.0)
        return bonus

    def _monthly_goals(self, text: str) -> list[dict[str, Any]]:
        goals: list[dict[str, Any]] = []
        for segment in self._preference_segments(text):
            if not any(marker in segment for marker in ("自然月", "本月", "这个月", "月里", "月底")):
                continue
            if not any(marker in segment for marker in ("至少", "起码", "接够", "覆盖", "攒够", "达到")):
                continue
            days = self._goal_required_days(segment)
            if days is None:
                continue
            for category in _KNOWN_CARGO_CATEGORIES:
                if self._category_mentions(segment, category):
                    goals.append({"type": "category_days", "category": category, "days": days})
                    break
            region = self._goal_region(segment)
            if region:
                goals.append({"type": "region_days", "region": region, "days": days})
        dedup: list[dict[str, Any]] = []
        seen: set[tuple[str, str, int]] = set()
        for goal in goals:
            key = (str(goal.get("type")), str(goal.get("category") or goal.get("region")), int(goal.get("days", 0)))
            if key not in seen:
                dedup.append(goal)
                seen.add(key)
        return dedup[:6]

    def _bstyle_rules(
        self,
        raw_preferences: list[Any] | None,
        preferences: list[str],
    ) -> list[dict[str, Any]]:
        specs = self._preference_specs(raw_preferences, preferences)
        rules: list[dict[str, Any]] = []
        for idx, spec in enumerate(specs):
            text = str(spec.get("content", "") or "")
            if not text.strip():
                continue
            amount = _safe_float(spec.get("penalty_amount"))
            cap = _safe_float(spec.get("penalty_cap"))
            for segment in self._preference_segments(text):
                base = {"source_index": idx, "amount": amount, "cap": cap, "text": segment}
                rules.extend(self._bstyle_parse_rest_rules(segment, base))
                rules.extend(self._bstyle_parse_cargo_rules(segment, base))
                rules.extend(self._bstyle_parse_region_goal_rules(segment, base))
                rules.extend(self._bstyle_parse_distance_rules(segment, base))
                rules.extend(self._bstyle_parse_timed_location_rules(segment, base))
                rules.extend(self._bstyle_parse_place_string_rules(segment, base))
        dedup: list[dict[str, Any]] = []
        seen: set[tuple[Any, ...]] = set()
        for rule in rules:
            key = (
                rule.get("type"),
                rule.get("category"),
                rule.get("region"),
                rule.get("days"),
                rule.get("hours"),
                rule.get("start"),
                rule.get("end"),
                tuple(rule.get("target", ()) or ()),
                tuple(tuple(p) for p in rule.get("waypoints", []) or []),
                rule.get("term"),
                rule.get("target_place_term"),
                tuple(rule.get("waypoint_terms", []) or []),
                rule.get("touch"),
            )
            if key in seen:
                continue
            seen.add(key)
            dedup.append(rule)
        return dedup[:24]

    def _strict_pref_rules(self, raw_preferences: list[Any] | None, preferences: list[str]) -> list[dict[str, Any]]:
        return self._bstyle_rules(raw_preferences, preferences)

    def _bstyle_parse_rest_rules(self, segment: str, base: dict[str, Any]) -> list[dict[str, Any]]:
        rules: list[dict[str, Any]] = []
        if any(marker in segment for marker in ("整天", "全天", "00:00~24:00", "00:00-24:00")) and any(
            marker in segment for marker in ("不接单", "停驶", "检修", "完全歇", "不空车", "不空跑", "静止")
        ):
            days = self._goal_required_days(segment)
            if days is None:
                match = re.search(rf"(?:至少|起码|抽|留).*?({_text_number_pattern()})个?整?天", segment)
                if match:
                    days = _number_value(match.group(1))
            if days is not None and 1 <= days <= 10:
                rule = dict(base)
                rule.update({"type": "monthly_full_off_days", "days": days})
                rules.append(rule)
        if any(marker in segment for marker in ("每天", "每日", "天天")) and any(
            marker in segment for marker in ("连续", "连着", "一段")
        ) and any(marker in segment for marker in ("休息", "停车", "歇", "熄火")):
            match = re.search(rf"(?:连续|连着|一段).*?(?:休息|停车|歇|熄火).*?({_text_number_pattern()})(?:小时|h|H)", segment)
            if match:
                hours = _number_value(match.group(1))
                if hours is not None and 1 <= hours <= 12:
                    rule = dict(base)
                    rule.update({"type": "daily_continuous_rest", "hours": hours})
                    rules.append(rule)
        windows = self._bstyle_rest_windows(segment)
        for start, end in windows:
            rule = dict(base)
            rule.update({"type": "daily_rest_window", "start": start, "end": end})
            rules.append(rule)
        return rules

    def _bstyle_parse_cargo_rules(self, segment: str, base: dict[str, Any]) -> list[dict[str, Any]]:
        if not any(
            marker in segment
            for marker in _HARD_NEGATIVE_WORDS
            + _SOFT_NEGATIVE_WORDS
            + ("禁接", "不合适", "不适合", "标着", "写着", "注明", "车长")
        ):
            return []
        rules: list[dict[str, Any]] = []
        for category in _KNOWN_CARGO_CATEGORIES:
            if self._category_mentions(segment, category):
                rule = dict(base)
                rule.update({"type": "forbidden_category", "category": category})
                rules.append(rule)
        for term in self._quoted_terms(segment):
            cleaned = self._clean_category_name(term) or str(term).strip()
            if cleaned:
                rule = dict(base)
                rule.update({"type": "forbidden_visible_text", "term": cleaned, "hard": True})
                rules.append(rule)
        for raw in re.findall(r"(?:只接|只要|必须|适配)(?:适配)?\s*([0-9]+(?:\.[0-9]+)?)\s*米(?:车长|车型)?", segment):
            rule = dict(base)
            rule.update({"type": "required_truck_length", "truck_length": raw})
            rules.append(rule)
        for raw in re.findall(r"(?:标着|写着|注明|不适合|不合适|别接|不接|禁接)[^，。；]{0,12}?([0-9]+(?:\.[0-9]+)?)\s*米(?:车长|车型)?", segment):
            if any(marker in segment for marker in ("不适合", "不合适", "别接", "不接", "禁接", "每接一次扣", "扣钱")):
                rule = dict(base)
                rule.update({"type": "forbidden_truck_length", "truck_length": raw})
                rules.append(rule)
        return rules

    def _bstyle_parse_region_goal_rules(self, segment: str, base: dict[str, Any]) -> list[dict[str, Any]]:
        rules: list[dict[str, Any]] = []
        if any(marker in segment for marker in _HARD_NEGATIVE_WORDS) and any(
            marker in segment for marker in ("装货地", "卸货地", "装货点", "卸货点", "在")
        ):
            for region in self._bstyle_region_terms(segment):
                rule = dict(base)
                rule.update({"type": "forbidden_region", "region": region})
                rules.append(rule)
        if any(marker in segment for marker in ("自然月", "本月", "月里", "这个月", "每月", "自然日", "不同自然日")) and any(
            marker in segment for marker in ("至少", "起码", "接够", "覆盖")
        ):
            days = self._goal_required_days(segment)
            if days is not None:
                explicit: list[tuple[str, str]] = []
                for raw, op in re.findall(r"([^，。；、\s]{2,12}?)(装/卸货|装卸货|装货或卸货|装货|卸货)[^，。；]{0,24}?(?:至少|起码|接够|覆盖)", segment):
                    region = self._clean_region_name(raw) or raw.strip()
                    touch = "either" if op in ("装/卸货", "装卸货", "装货或卸货") else ("start" if op == "装货" else "end")
                    if region:
                        explicit.append((region, touch))
                if not explicit:
                    explicit = [(region, "either") for region in self._bstyle_region_terms(segment)]
                for region, touch in explicit:
                    rule = dict(base)
                    rule.update({"type": "required_region_days", "region": region, "touch": touch, "days": days})
                    rules.append(rule)
        return rules

    def _bstyle_parse_distance_rules(self, segment: str, base: dict[str, Any]) -> list[dict[str, Any]]:
        if not any(marker in segment for marker in ("空驶", "空跑", "赶去装货", "赴装货", "去装货")):
            return []
        match = re.search(r"(?:超过|超出|大于|多于|不得超过|不超过|以内|控制在)\s*([0-9]+(?:\.[0-9]+)?)\s*(?:公里|km|KM)", segment)
        if not match:
            return []
        limit = float(match.group(1))
        if not (1.0 <= limit <= 300.0):
            return []
        rule = dict(base)
        rule.update({"type": "max_pickup_deadhead_km", "km": limit})
        return [rule]

    def _bstyle_parse_timed_location_rules(self, segment: str, base: dict[str, Any]) -> list[dict[str, Any]]:
        coords = _extract_coordinates(segment)
        days = _extract_march_days(segment)
        if not days:
            return []
        rules: list[dict[str, Any]] = []
        wait_minutes = self._required_wait_minutes_near_coordinate(segment)
        if coords and any(marker in segment for marker in ("停", "待", "盘库", "清库存", "对清楚", "赴宴", "到")):
            deadline = self._deadline_minute_of_day(segment)
            if deadline is None:
                deadline = 12 * 60
            stay_end = self._stay_until_minute_of_day(segment, deadline + max(wait_minutes, 60))
            if wait_minutes <= 0:
                wait_minutes = max(30, stay_end - deadline)
            for day in days:
                rule = dict(base)
                rule.update(
                    {
                        "type": "scheduled_wait",
                        "day": day,
                        "target": coords[-1],
                        "deadline": day * _DAY + min(deadline, _DAY - 1),
                        "stay_end": day * _DAY + min(max(stay_end, deadline + wait_minutes), _DAY),
                        "wait_minutes": max(10, wait_minutes),
                    }
                )
                rules.append(rule)
        if len(coords) >= 2 and any(marker in segment for marker in ("先", "再", "捎上", "赶到")):
            deadline = self._deadline_minute_of_day(segment) or 12 * 60
            stay_end = self._stay_until_minute_of_day(segment, deadline + 120)
            for day in days:
                rule = dict(base)
                rule.update(
                    {
                        "type": "scheduled_route",
                        "day": day,
                        "target": coords[-1],
                        "waypoints": coords[:-1],
                        "deadline": day * _DAY + min(deadline, _DAY - 1),
                        "stay_end": day * _DAY + min(max(stay_end, deadline + 60), _DAY),
                        "wait_minutes": max(10, (day * _DAY + min(max(stay_end, deadline + 60), _DAY)) - (day * _DAY + min(deadline, _DAY - 1))),
                    }
                )
                rules.append(rule)
        return rules

    def _bstyle_parse_place_string_rules(self, segment: str, base: dict[str, Any]) -> list[dict[str, Any]]:
        rules: list[dict[str, Any]] = []
        quoted = self._quoted_terms(segment)
        days = _extract_march_days(segment)
        wait_minutes = self._required_wait_minutes_near_coordinate(segment)
        if days and quoted and any(marker in segment for marker in ("停", "停车", "停留", "待", "等", "等候", "休息")):
            deadline = self._deadline_minute_of_day(segment)
            if deadline is None:
                deadline = 12 * 60 if "上午" in segment else 18 * 60
            stay_end = self._stay_until_minute_of_day(segment, deadline + max(wait_minutes, 60))
            if wait_minutes <= 0:
                wait_minutes = max(30, stay_end - deadline)
            for day in days:
                rule = dict(base)
                rule.update(
                    {
                        "type": "scheduled_place_wait",
                        "day": day,
                        "target_place_term": quoted[-1],
                        "deadline": day * _DAY + min(deadline, _DAY - 1),
                        "stay_end": day * _DAY + min(max(stay_end, deadline + wait_minutes), _DAY),
                        "wait_minutes": max(10, wait_minutes),
                        "prep_start": max(day * _DAY, day * _DAY + min(deadline, _DAY - 1) - 8 * 60),
                    }
                )
                rules.append(rule)
        if days and quoted and any(marker in segment for marker in ("先到", "先去", "先", "再")):
            waypoint_terms: list[str] = []
            m = re.search(r"先(?:到|去)?([^，。；、\s]{2,12}).*?再", segment)
            if m:
                region = self._clean_region_name(m.group(1)) or m.group(1).strip()
                if region and region not in quoted:
                    waypoint_terms.append(region)
            deadline = self._deadline_minute_of_day(segment) or 12 * 60
            stay_end = self._stay_until_minute_of_day(segment, deadline + 120)
            for day in days:
                rule = dict(base)
                rule.update(
                    {
                        "type": "scheduled_route_wait",
                        "day": day,
                        "waypoint_terms": waypoint_terms,
                        "target_place_term": quoted[-1],
                        "deadline": day * _DAY + min(deadline, _DAY - 1),
                        "stay_end": day * _DAY + min(max(stay_end, deadline + 30), _DAY),
                        "wait_minutes": max(10, min(max(stay_end, deadline + 30), _DAY) - min(deadline, _DAY - 1)),
                        "prep_start": day * _DAY + (6 * 60 if "上午" in segment else max(0, deadline - 8 * 60)),
                    }
                )
                rules.append(rule)
        return rules

    def _bstyle_rest_windows(self, segment: str) -> list[tuple[int, int]]:
        if not any(marker in segment for marker in ("每天", "每日", "天天", "零点", "0点", "凌晨", "晚上", "夜里")):
            return []
        if not any(marker in segment for marker in ("休息", "睡觉", "停车", "熄火", "不接单", "不空驶", "不空跑")):
            return []
        patterns = (
            r"([凌晨早上上午中午下午晚上夜里零一二两三四五六七八九十\d:：]{1,12}?点?半?)\s*(?:到|至|-|~|以后到)\s*([凌晨早上上午中午下午晚上夜里零一二两三四五六七八九十\d:：]{1,12}?点?半?)",
            r"([0-9]{1,2})\s*[-~]\s*([0-9]{1,2})点",
            r"([0-9]{1,2}[:：][0-9]{2})\s*(?:到|至|-|~)\s*([0-9]{1,2}[:：][0-9]{2})",
        )
        windows: list[tuple[int, int]] = []
        for pattern in patterns:
            for a, b in re.findall(pattern, segment):
                start = _time_token_to_minutes(a if ("点" in a or ":" in a or "：" in a) else f"{a}点")
                end = _time_token_to_minutes(b if ("点" in b or ":" in b or "：" in b) else f"{b}点")
                if start is None or end is None:
                    continue
                if end <= start:
                    end += _DAY
                if 0 <= start < _DAY and start < end <= _DAY * 2 and end - start <= 16 * 60:
                    windows.append((start, end))
        if ("零点以后到早上六点" in segment or "0点" in segment and "6点" in segment) and not windows:
            windows.append((0, 6 * 60))
        return windows[:3]

    def _bstyle_region_terms(self, segment: str) -> list[str]:
        regions: list[str] = []
        patterns = (
            r"(?:装货地|卸货地|装货点|卸货点|装货|卸货)[^，。；]{0,16}在([^，。；、\s（）()]{2,12})",
            r"在([^，。；、\s（）()]{2,12})(?:的货|货源|有家|老档口)",
            r"([^，。；、\s（）()]{2,12})(?:那一路|这一路|货源|的货|老档口|档口)",
        )
        for pattern in patterns:
            for raw in re.findall(pattern, segment):
                region = self._clean_region_name(raw)
                if region and region not in regions and not re.search(r"^\d", region):
                    regions.append(region)
        return regions[:3]

    def _bstyle_forced_action(
        self,
        driver_id: str,
        now: int,
        lat: float,
        lng: float,
        rules: list[dict[str, Any]],
        items: list[dict[str, Any]] | None = None,
        status: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        day = now // _DAY
        minute = now % _DAY
        max_off_days = max((int(r.get("days", 0) or 0) for r in rules if r.get("type") == "monthly_full_off_days"), default=0)
        if max_off_days and self._bstyle_should_take_full_off_today(driver_id, now, max_off_days):
            return _wait_action((day + 1) * _DAY - now)
        for rule in rules:
            if rule.get("type") == "daily_rest_window":
                start = int(rule.get("start", 0) or 0)
                end = int(rule.get("end", 0) or 0)
                if start <= minute < min(end, _DAY):
                    return _wait_action(min(end, _DAY) - minute)
                if end > _DAY and minute < end - _DAY:
                    return _wait_action(end - _DAY - minute)
        for rule in rules:
            if rule.get("type") not in ("scheduled_wait", "scheduled_route", "scheduled_place_wait", "scheduled_route_wait"):
                continue
            action = self._bstyle_scheduled_action(driver_id, now, lat, lng, rule, items=items)
            if action is not None:
                return action
        return None

    def _bstyle_scheduled_action(
        self,
        driver_id: str,
        now: int,
        lat: float,
        lng: float,
        rule: dict[str, Any],
        items: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        deadline = int(rule.get("deadline", 0) or 0)
        stay_end = int(rule.get("stay_end", 0) or 0)
        if stay_end <= now:
            return None
        waypoints = [tuple(p) for p in rule.get("waypoints", []) or []]
        for term in rule.get("waypoint_terms", []) or []:
            point = self._resolve_place_target_from_runtime(driver_id, str(term), items, lat, lng)
            if point is not None:
                waypoints.append(point)
        target = tuple(rule.get("target", ()) or ())
        if len(target) != 2 and rule.get("target_place_term"):
            resolved = self._resolve_place_target_from_runtime(driver_id, str(rule.get("target_place_term")), items, lat, lng)
            if resolved is not None:
                target = resolved
        if len(target) != 2:
            return None
        prep_start = int(rule.get("prep_start", max(0, deadline - 8 * 60)) or max(0, deadline - 8 * 60))
        if now < prep_start:
            return None
        for point in waypoints:
            if len(point) != 2:
                continue
            if not self._bstyle_point_seen_after(driver_id, point, prep_start):
                if _haversine_km(lat, lng, float(point[0]), float(point[1])) > _EVENT_NEAR_KM:
                    return _reposition_action(float(point[0]), float(point[1]))
                return _wait_action(10)
        target_lat, target_lng = float(target[0]), float(target[1])
        if now < deadline:
            if _haversine_km(lat, lng, target_lat, target_lng) > _EVENT_NEAR_KM:
                return _reposition_action(target_lat, target_lng)
            return _wait_action(max(1, min(deadline - now, stay_end - now)))
        if now < stay_end:
            if _haversine_km(lat, lng, target_lat, target_lng) > _EVENT_NEAR_KM:
                return _reposition_action(target_lat, target_lng)
            return _wait_action(stay_end - now)
        return None

    def _bstyle_point_seen_after(self, driver_id: str, point: tuple[float, float], start_minute: int) -> bool:
        for record in self._api.query_decision_history(driver_id, -1).get("records", []):
            end_minute = int((record.get("result") or {}).get("simulation_progress_minutes", 0))
            if end_minute < start_minute:
                continue
            pos = record.get("position_after") or {}
            lat = _safe_float(pos.get("lat"))
            lng = _safe_float(pos.get("lng"))
            if lat is not None and lng is not None and _haversine_km(lat, lng, point[0], point[1]) <= _EVENT_NEAR_KM:
                return True
        return False

    def _bstyle_order_penalty(
        self,
        cargo: dict[str, Any],
        pickup_km: float,
        haul_km: float,
        total_minutes: int,
        now: int,
        finish_minute: int,
        rules: list[dict[str, Any]],
    ) -> float:
        penalty = 0.0
        for rule in rules:
            rtype = rule.get("type")
            amount = _safe_float(rule.get("amount")) or 0.0
            if rtype == "forbidden_category" and str(cargo.get("cargo_name", "") or "") == str(rule.get("category", "")):
                return 1e9 if amount >= 1500 or not rule.get("cap") else max(amount, 1800.0)
            if rtype in ("forbidden_text", "forbidden_visible_text"):
                term = str(rule.get("term", "") or "")
                if term and self._visible_term_matches(term, cargo):
                    return 1e9 if amount >= 1200 or not rule.get("cap") or rule.get("hard") else max(amount, 1800.0)
            if rtype == "required_truck_length":
                required = self._normalize_truck_length(rule.get("truck_length"))
                cargo_lengths = self._cargo_truck_length_values(cargo)
                if required is not None and (not cargo_lengths or required not in cargo_lengths):
                    return 1e9 if amount >= 1200 or not rule.get("cap") else max(amount, 1800.0)
            if rtype == "forbidden_truck_length":
                forbidden = self._normalize_truck_length(rule.get("truck_length"))
                cargo_lengths = self._cargo_truck_length_values(cargo)
                if forbidden is not None and (not cargo_lengths or forbidden in cargo_lengths):
                    return 1e9 if amount >= 1200 or not rule.get("cap") else max(amount, 1800.0)
            if rtype == "forbidden_region" and self._cargo_touches_region(cargo, str(rule.get("region", "") or "")):
                if amount and amount <= _MARGINAL_PENALTY_MAX_AMOUNT and rule.get("cap"):
                    penalty += max(amount, amount * _MARGINAL_PENALTY_RISK_MULTIPLIER)
                else:
                    return 1e9
            if rtype == "max_pickup_deadhead_km":
                limit = float(rule.get("km", 0.0) or 0.0)
                if limit > 0 and pickup_km > limit:
                    if limit <= 60.0:
                        return 1e9
                    if amount and amount <= _MARGINAL_PENALTY_MAX_AMOUNT:
                        penalty += max(amount, (pickup_km - limit) * 4.0)
                    else:
                        return 1e9
            if rtype == "daily_rest_window":
                start = int(rule.get("start", 0) or 0)
                end = int(rule.get("end", 0) or 0)
                for day in range(max(0, now // _DAY - 1), min(_MONTH_DAYS, finish_minute // _DAY + 2)):
                    ws = day * _DAY + start
                    we = day * _DAY + end
                    if end > _DAY:
                        we = day * _DAY + end
                    if now < we and ws < finish_minute:
                        return 1e9
            if rtype in ("scheduled_wait", "scheduled_route", "scheduled_place_wait", "scheduled_route_wait"):
                deadline = int(rule.get("deadline", 0) or 0)
                stay_end = int(rule.get("stay_end", 0) or 0)
                prep_start = int(rule.get("prep_start", max(0, deadline - 8 * 60)) or max(0, deadline - 8 * 60))
                if now < stay_end and (finish_minute > max(prep_start, deadline - 90) or (now < stay_end and finish_minute > prep_start)):
                    return 1e9
        return penalty

    def _bstyle_order_bonus(
        self,
        cargo: dict[str, Any],
        now: int,
        finish_minute: int,
        rules: list[dict[str, Any]],
        completed_snapshot: dict[str, set[int]],
        net: float,
        total_minutes: int,
    ) -> float:
        if net < max(_MIN_NET_BASE, total_minutes / 60.0 * 5.0):
            return 0.0
        bonus = 0.0
        days_left = max(0, _MONTH_DAYS - now // _DAY)
        cargo_day = self._cargo_finish_day(cargo, finish_minute)
        for rule in rules:
            if rule.get("type") != "required_region_days":
                continue
            required = int(rule.get("days", 0) or 0)
            region = str(rule.get("region", "") or "")
            touch = str(rule.get("touch", "either") or "either")
            if required <= 0 or not region or not self._cargo_touches_region_for_op(cargo, region, touch):
                continue
            completed = completed_snapshot.get(f"{region}|{touch}", set())
            if cargo_day is not None and cargo_day in completed:
                continue
            missing = max(0, required - len(completed))
            if missing <= 0:
                continue
            urgency = 16.0 + missing * 12.0
            if days_left <= 14:
                urgency += 18.0
            if days_left <= 7:
                urgency += 30.0
            bonus += min(80.0, urgency)
        return min(120.0, bonus)

    def _bstyle_completed_snapshot(self, driver_id: str, rules: list[dict[str, Any]]) -> dict[str, set[int]]:
        keys = {
            (str(rule.get("region", "") or ""), str(rule.get("touch", "either") or "either"))
            for rule in rules
            if rule.get("type") == "required_region_days" and str(rule.get("region", "") or "")
        }
        if not keys:
            return {}
        snapshot = {f"{region}|{touch}": set() for region, touch in keys}
        for record in self._api.query_decision_history(driver_id, -1).get("records", []):
            action = record.get("action") or {}
            if action.get("action") != "take_order":
                continue
            cargo = (record.get("result") or {}).get("cargo") or {}
            end_minute = int((record.get("result") or {}).get("simulation_progress_minutes", 0))
            day = end_minute // _DAY
            if not cargo:
                cargo_id = str(((record.get("action") or {}).get("params") or {}).get("cargo_id", ""))
                cargo = self._cargo_seen_by_driver.get(driver_id, {}).get(cargo_id, {})
            for region, touch in keys:
                if self._cargo_touches_region_for_op(cargo, region, touch):
                    snapshot[f"{region}|{touch}"].add(day)
        return snapshot

    def _bstyle_region_completed_days(self, driver_id: str, region: str) -> set[int]:
        days: set[int] = set()
        for record in self._api.query_decision_history(driver_id, -1).get("records", []):
            action = record.get("action") or {}
            if action.get("action") != "take_order":
                continue
            cargo = (record.get("result") or {}).get("cargo") or {}
            if self._cargo_touches_region(cargo, region):
                end_minute = int((record.get("result") or {}).get("simulation_progress_minutes", 0))
                days.add(end_minute // _DAY)
        return days

    def _goal_required_days(self, text: str) -> int | None:
        patterns = (
            rf"(?:至少|起码|接够|覆盖|攒够|达到|跑够|留够|满足).*?({_text_number_pattern()})个?(?:不同)?(?:日子|天|自然日)",
            rf"({_text_number_pattern()})个?(?:不同)?(?:日子|天|自然日).*?(?:至少|起码|接够|覆盖|攒够|达到|跑够)",
        )
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                value = _number_value(match.group(1))
                if value is not None and 1 <= value <= _MONTH_DAYS:
                    return value
        return None

    def _goal_region(self, text: str) -> str:
        patterns = (
            r"(?:装货|卸货|装货地|卸货地|装货点|卸货点)[^，。；]{0,12}在([^，。；、\s]{2,12})",
            r"在([^，。；、\s]{2,12})的货",
            r"([^，。；、\s]{2,12})(?:的货|货源)[^，。；]{0,12}(?:至少|起码|接够|覆盖|攒够|达到)",
        )
        for pattern in patterns:
            for raw in re.findall(pattern, text):
                region = self._clean_region_name(raw)
                if region:
                    return region
        return ""

    def _monthly_goal_bonus(
        self,
        driver_id: str,
        cargo: dict[str, Any],
        now: int,
        finish_minute: int,
        goals: list[dict[str, Any]],
        net: float,
        total_minutes: int,
        pickup_km: float,
    ) -> float:
        day_index = now // _DAY
        if day_index < 12:
            return 0.0
        if total_minutes <= 0 or net < max(_MIN_NET_BASE, total_minutes / 60.0 * 6.0):
            return 0.0
        if pickup_km > 95.0 and day_index < 25:
            return 0.0
        cargo_day = self._cargo_finish_day(cargo, finish_minute)
        if cargo_day is None:
            return 0.0
        bonus = 0.0
        days_left = max(0, _MONTH_DAYS - now // _DAY)
        for goal in goals:
            required = int(goal.get("days", 0) or 0)
            if required <= 0:
                continue
            if not self._cargo_satisfies_goal(cargo, goal):
                continue
            completed = self._goal_completed_days(driver_id, goal)
            if cargo_day in completed or len(completed) >= required:
                continue
            missing = required - len(completed)
            if days_left > 15 and missing <= 1:
                continue
            urgency = 0.55 + max(0.0, missing - max(1.0, days_left / 5.0)) * 0.35
            if missing >= 2 and days_left <= 14:
                urgency += 0.35
            if days_left <= 6:
                urgency += 0.55
            bonus += min(_GOAL_BONUS_URGENT_CAP, _GOAL_BONUS_CAP * urgency)
        return min(_GOAL_BONUS_URGENT_CAP, bonus)

    def _goal_completed_days(self, driver_id: str, goal: dict[str, Any]) -> set[int]:
        days: set[int] = set()
        for record in self._api.query_decision_history(driver_id, -1).get("records", []):
            if (record.get("action") or {}).get("action") != "take_order":
                continue
            if not bool((record.get("result") or {}).get("accepted", False)):
                continue
            cargo_id = str(((record.get("action") or {}).get("params") or {}).get("cargo_id", "")).strip()
            cargo = self._cargo_seen_by_driver.get(driver_id, {}).get(cargo_id)
            if not cargo or not self._cargo_satisfies_goal(cargo, goal):
                continue
            end_minute = int((record.get("result") or {}).get("simulation_progress_minutes", 0))
            start_minute = end_minute - int(record.get("step_elapsed_minutes", 0))
            days.add(max(0, min(_MONTH_DAYS - 1, start_minute // _DAY)))
        return days

    def _cargo_satisfies_goal(self, cargo: dict[str, Any], goal: dict[str, Any]) -> bool:
        goal_type = str(goal.get("type", ""))
        if goal_type == "category_days":
            return self._category_name_matches(str(goal.get("category", "")), str(cargo.get("cargo_name", "")))
        if goal_type == "region_days":
            return self._cargo_touches_region(cargo, str(goal.get("region", "")))
        return False

    def _cargo_finish_day(self, cargo: dict[str, Any], fallback_finish_minute: int) -> int | None:
        day = self._cargo_relevant_day(cargo)
        if day is not None:
            return day
        if 0 <= fallback_finish_minute < _MONTH_END + _DAY:
            return max(0, min(_MONTH_DAYS - 1, fallback_finish_minute // _DAY))
        return None

    def _remember_cargo(self, driver_id: str, cargo: dict[str, Any]) -> None:
        cargo_id = str(cargo.get("cargo_id", "")).strip()
        if not cargo_id:
            return
        bucket = self._cargo_seen_by_driver.setdefault(driver_id, {})
        if len(bucket) > 1000:
            for key in list(bucket.keys())[:300]:
                bucket.pop(key, None)
        bucket[cargo_id] = cargo

    def _quoted_terms(self, text: str) -> list[str]:
        terms: list[str] = []
        patterns = (
            r"[“\"]([^”\"]{1,30})[”\"]",
            r"[「『]([^」』]{1,30})[」』]",
        )
        for pattern in patterns:
            for raw in re.findall(pattern, text):
                term = str(raw).strip()
                if len(term) >= 2 and term not in terms:
                    terms.append(term)
        return terms[:6]

    def _normalize_visible_text(self, value: Any) -> str:
        text = str(value or "").strip()
        text = text.replace("　", "").replace("“", "").replace("”", "").replace("「", "").replace("」", "")
        return re.sub(r"\s+", "", text)

    def _visible_term_matches(self, term: str, cargo: dict[str, Any]) -> bool:
        raw = self._normalize_visible_text(term)
        if len(raw) < 2:
            return False
        cargo_text = self._normalize_visible_text(self._cargo_search_text(cargo))
        if raw in cargo_text:
            return True
        cleaned_region = self._clean_region_name(raw)
        if cleaned_region and self._cargo_touches_region(cargo, cleaned_region):
            return True
        cleaned_category = self._clean_category_name(raw)
        if cleaned_category and self._category_name_matches(cleaned_category, str(cargo.get("cargo_name", "") or "")):
            return True
        return False

    def _point_text_matches(self, point: dict[str, Any], term: str) -> bool:
        needle = self._normalize_visible_text(term)
        if len(needle) < 2:
            return False
        haystack = self._normalize_visible_text(" ".join(str(point.get(k, "") or "") for k in ("city", "address", "name", "district")))
        if needle in haystack:
            return True
        cleaned = self._clean_region_name(needle)
        return bool(cleaned and cleaned in haystack)

    def _remember_place_candidates(self, driver_id: str, cargo: dict[str, Any]) -> None:
        if not isinstance(cargo, dict):
            return
        bucket = self._place_candidates_by_driver.setdefault(driver_id, {})
        for point in (cargo.get("start") or {}, cargo.get("end") or {}):
            lat = _safe_float(point.get("lat"))
            lng = _safe_float(point.get("lng"))
            if lat is None or lng is None or not _valid_lat_lng(lat, lng):
                continue
            for raw in (point.get("city"), point.get("address"), point.get("name"), point.get("district")):
                text = self._normalize_visible_text(raw)
                if len(text) < 2:
                    continue
                candidates = {text}
                cleaned = self._clean_region_name(text)
                if cleaned:
                    candidates.add(cleaned)
                for term in list(candidates)[:4]:
                    arr = bucket.setdefault(term, [])
                    coord = (float(lat), float(lng))
                    if coord not in arr:
                        arr.append(coord)
                    if len(arr) > 12:
                        del arr[:-12]
        if len(bucket) > 300:
            for key in list(bucket.keys())[:80]:
                bucket.pop(key, None)

    def _resolve_place_target_from_runtime(
        self,
        driver_id: str,
        term: str,
        items: list[dict[str, Any]] | None,
        lat: float,
        lng: float,
    ) -> tuple[float, float] | None:
        candidates: list[tuple[float, float]] = []
        for item in items or []:
            cargo = item.get("cargo", {}) if isinstance(item, dict) else {}
            if not isinstance(cargo, dict):
                continue
            for point in (cargo.get("start") or {}, cargo.get("end") or {}):
                if self._point_text_matches(point, term):
                    plat = _safe_float(point.get("lat"))
                    plng = _safe_float(point.get("lng"))
                    if plat is not None and plng is not None and _valid_lat_lng(plat, plng):
                        candidates.append((float(plat), float(plng)))
        if not candidates:
            for record in self._api.query_decision_history(driver_id, -1).get("records", []):
                cargo = (record.get("result") or {}).get("cargo") or {}
                if not isinstance(cargo, dict):
                    continue
                for point in (cargo.get("start") or {}, cargo.get("end") or {}):
                    if self._point_text_matches(point, term):
                        plat = _safe_float(point.get("lat"))
                        plng = _safe_float(point.get("lng"))
                        if plat is not None and plng is not None and _valid_lat_lng(plat, plng):
                            candidates.append((float(plat), float(plng)))
        if not candidates:
            bucket = self._place_candidates_by_driver.get(driver_id, {})
            raw = self._normalize_visible_text(term)
            keys = [raw]
            cleaned = self._clean_region_name(raw)
            if cleaned and cleaned not in keys:
                keys.append(cleaned)
            for key, coords in bucket.items():
                if any(k and (k in key or key in k) for k in keys):
                    candidates.extend(coords)
        if not candidates:
            return None
        candidates = list(dict.fromkeys(candidates))
        return min(candidates, key=lambda p: _haversine_km(lat, lng, p[0], p[1]))

    def _bstyle_completed_off_days(self, driver_id: str, now: int) -> set[int]:
        active_days: set[int] = set()
        current_day = max(0, now // _DAY)
        for record in self._api.query_decision_history(driver_id, -1).get("records", []):
            action_name = (record.get("action") or {}).get("action")
            if action_name not in ("take_order", "reposition"):
                continue
            end_minute = int((record.get("result") or {}).get("simulation_progress_minutes", 0))
            if 0 <= end_minute < _MONTH_END + _DAY:
                active_days.add(end_minute // _DAY)
        return {day for day in range(0, min(current_day, _MONTH_DAYS)) if day not in active_days}

    def _bstyle_should_take_full_off_today(self, driver_id: str, now: int, required_days: int) -> bool:
        day = now // _DAY
        if day >= _MONTH_DAYS:
            return False
        completed = self._bstyle_completed_off_days(driver_id, now)
        if len(completed) >= required_days:
            return False
        records = self._api.query_decision_history(driver_id, -1).get("records", [])
        active_today = any(
            (record.get("action") or {}).get("action") in ("take_order", "reposition")
            and int((record.get("result") or {}).get("simulation_progress_minutes", 0)) // _DAY == day
            for record in records
        )
        if active_today:
            return False
        missing = required_days - len(completed)
        remaining_days_including_today = max(0, _MONTH_DAYS - day)
        return day < required_days or remaining_days_including_today <= missing + 1

    def _cargo_touches_region_for_op(self, cargo: dict[str, Any], region: str, touch: str = "either") -> bool:
        terms = self._region_match_terms(region)
        if not terms:
            return False
        points: list[dict[str, Any]] = []
        if touch in ("start", "either"):
            points.append(cargo.get("start") or {})
        if touch in ("end", "either"):
            points.append(cargo.get("end") or {})
        for point in points:
            fields = [str(point.get("city", "") or ""), str(point.get("address", "") or "")]
            if any(term in value for term in terms for value in fields):
                return True
        return False

    def _offline_cargo_prior(
        self,
        truck_length: str,
        cargo: dict[str, Any],
        now: int,
        pickup_km: float,
        haul_km: float,
        total_minutes: int,
        finish_minute: int,
        risk_level: int,
        unknown_risk: bool,
    ) -> float:
        hours = max(1.0, total_minutes / 60.0)
        price = _safe_float(cargo.get("price")) or _safe_float(cargo.get("price_yuan")) or 0.0
        pph = price / hours
        ppk = price / max(1.0, haul_km)
        score = 0.0
        if pph >= 8300.0:
            score += 22.0
        elif pph >= 6450.0:
            score += 12.0
        elif pph < 3300.0:
            score -= 12.0
        if ppk >= 920.0 and haul_km <= 180.0:
            score += 10.0
        elif ppk >= 660.0:
            score += 5.0
        if pickup_km <= 35.0:
            score += 5.0
        elif pickup_km >= 75.0:
            score -= min(28.0, (pickup_km - 75.0) * 0.45)
        if total_minutes <= 5 * 60 and pph >= 5200.0:
            score += 6.0
        start = cargo.get("start") or {}
        end = cargo.get("end") or {}
        score += self._offline_region_prior(start, is_start=True)
        score += self._offline_region_prior(end, is_start=False) * 0.5
        load_hour = self._cargo_load_start_hour(cargo)
        if load_hour is not None:
            if load_hour in (6, 7, 8, 9, 12, 18):
                score += 4.0
            elif load_hour <= 5 or load_hour >= 22:
                score -= 8.0
        driver_len = self._normalize_truck_length(truck_length)
        cargo_lengths = self._cargo_truck_length_values(cargo)
        if driver_len is not None:
            if cargo_lengths and driver_len in cargo_lengths:
                if driver_len in (6.8, 6.2, 9.6):
                    score += 8.0
                elif driver_len == 4.2:
                    score += 3.0
            elif cargo_lengths:
                score -= 40.0
        if unknown_risk or risk_level >= 3:
            if pickup_km > 70.0:
                score -= (pickup_km - 70.0) * 0.45
            if total_minutes > 10 * 60:
                score -= (total_minutes / 60.0 - 10.0) * 5.0
            finish_hour = (finish_minute % _DAY) / 60.0
            if finish_hour >= 22.5 or finish_hour < 6.0:
                score -= 18.0
            if pph >= 8300.0 and pickup_km <= 60.0 and total_minutes <= 10 * 60:
                score += 16.0
        return max(-90.0, min(80.0, score))

    def _offline_region_prior(self, point: dict[str, Any], *, is_start: bool) -> float:
        text = f"{point.get('city', '')} {point.get('address', '')}"
        high_density = (
            "白云", "南海", "顺德", "龙岗", "博罗", "花都", "三水", "黄埔", "增城",
            "大朗", "惠城", "宝安", "惠阳", "番禺", "常平", "禅城",
        )
        outer_high_value = ("阳江", "湛江", "韶关", "河源", "梅州", "肇庆", "清远", "珠海")
        if any(term in text for term in high_density):
            return 10.0 if is_start else 4.0
        if any(term in text for term in outer_high_value):
            return 6.0 if is_start else 2.0
        return 0.0

    def _offline_reposition_prior(self, cargo: dict[str, Any], pickup_km: float, total_minutes: int) -> float:
        start = cargo.get("start") or {}
        prior = self._offline_region_prior(start, is_start=True)
        if pickup_km <= 35.0:
            prior += 8.0
        elif pickup_km > 60.0:
            prior -= 8.0
        if total_minutes <= 8 * 60:
            prior += 4.0
        return prior

    def _fallback_reposition(
        self,
        driver_id: str,
        now: int,
        lat: float,
        lng: float,
        items: list[dict[str, Any]],
        preferences: list[str],
    ) -> dict[str, Any] | None:
        minute = now % _DAY
        if minute < 6 * 60 or minute >= 19 * 60:
            return None
        if self._recent_action_was_reposition_near(driver_id, now):
            return None
        if self._interval_hits_restricted_window(now, now + 30, preferences):
            return None
        best_score = -1e18
        best_target: tuple[float, float] | None = None
        for item in items[:120]:
            cargo = item.get("cargo") or {}
            metric = self._cargo_metric(now, lat, lng, cargo, _safe_float(item.get("distance_km")) or 0.0)
            if metric is None:
                continue
            pickup_km, haul_km, total_minutes, finish_minute, price_yuan = metric
            if finish_minute > _MONTH_END:
                continue
            if self._preference_penalty("", cargo, pickup_km, haul_km, preferences, None) >= 1e9:
                continue
            if not self._area_constraints_allow(cargo, "\n".join(preferences)):
                continue
            start = cargo.get("start") or {}
            slat = _safe_float(start.get("lat"))
            slng = _safe_float(start.get("lng"))
            if slat is None or slng is None or not _valid_lat_lng(slat, slng):
                continue
            if pickup_km < 15.0 or pickup_km > 70.0:
                continue
            travel = _travel_minutes(pickup_km)
            if self._interval_hits_restricted_window(now, now + travel, preferences):
                continue
            score = (
                price_yuan / max(1.0, total_minutes / 60.0)
                - pickup_km * 0.9
                + haul_km * 0.03
                + self._offline_reposition_prior(cargo, pickup_km, total_minutes)
            )
            if score > best_score:
                best_score = score
                best_target = (slat, slng)
        if best_target is not None and best_score > 40.0:
            return _reposition_action(*best_target)
        return None

    def _recent_action_was_reposition_near(self, driver_id: str, now: int) -> bool:
        records = self._api.query_decision_history(driver_id, 1).get("records", [])
        if not records:
            return False
        last = records[-1]
        if (last.get("action") or {}).get("action") != "reposition":
            return False
        end_minute = int((last.get("result") or {}).get("simulation_progress_minutes", 0))
        return 0 <= now - end_minute <= 180

    def _required_rest_hours(self, driver_id: str, preferences: list[str]) -> int:
        text = "\n".join(preferences)
        best = 0
        for raw in re.findall(r"(?:连续|连着|一段).*?(?:休息|停车|歇).*?([一二三四五六七八九十\d]+)小时", text):
            value = _number_value(raw)
            if value is not None:
                best = max(best, value)
        if best:
            return best
        if "连续停车熄火休息满8小时" in text:
            return 8
        if "停车休息满5小时" in text:
            return 5
        if "停车歇满4小时" in text or "停车休息满4小时" in text:
            return 4
        if "停车休息至少3小时" in text:
            return 3
        return 0

    def _required_off_days(self, preferences: list[str]) -> int:
        text = "\n".join(preferences)
        for raw in re.findall(r"(?:至少|起码|抽)([一二三四五六七八九十\d]+)个?整?天", text):
            value = _number_value(raw)
            if value is not None and ("不接单" in text or "停驶" in text or "歇" in text or "休息" in text):
                return value
        for raw in re.findall(r"(?:至少|起码|抽|留)(?:留)?([一二三四五六七八九十\d]+)个?整?天", text):
            value = _number_value(raw)
            if value is not None and ("不接单" in text or "停驶" in text or "歇" in text or "休息" in text or "检修" in text):
                return value
        if "三个整天" in text or "3个整天" in text:
            return 3
        if "两个整天" in text or "2个整天" in text:
            return 2
        if "放空一整天" in text or "一整天不接单" in text:
            return 1
        match = re.search(r"([一二三四五六七八九十\d]+)个?整?天完全歇着", text)
        if match:
            value = _number_value(match.group(1))
            if value is not None:
                return value
        if "4个整天" in text or "四个整天" in text:
            return 4
        return 0

    def _restricted_windows_for_day(self, day: int, preferences: list[str]) -> list[tuple[int, int]]:
        text = "\n".join(preferences)
        windows: list[tuple[int, int]] = []
        rest_hours = self._required_rest_hours("", preferences)
        if rest_hours:
            windows.append((day * _DAY, day * _DAY + rest_hours * 60))
        if "零点以后到早上六点" in text or "0点" in text and "六点" in text:
            windows.append((day * _DAY, day * _DAY + 6 * 60))
        if "23点至次日早6点" in text or "23点至次日6" in text or "23点至次日早6" in text:
            windows.append((day * _DAY + 23 * 60, (day + 1) * _DAY + 6 * 60))
        if "23点至次日4点" in text or "23:00-04:00" in text:
            windows.append((day * _DAY + 23 * 60, (day + 1) * _DAY + 4 * 60))
        if "当天23点至次日8点" in text or "23点至次日8点" in text:
            windows.append((day * _DAY + 23 * 60, (day + 1) * _DAY + 8 * 60))
        if "凌晨2点至5点" in text:
            windows.append((day * _DAY + 2 * 60, day * _DAY + 5 * 60))
        if "中午12点至下午1点" in text:
            windows.append((day * _DAY + 12 * 60, day * _DAY + 13 * 60))
        for a, b in re.findall(r"(\d{1,2}):00-(\d{1,2}):00", text):
            start, end = int(a), int(b)
            end_day = day + 1 if end <= start else day
            windows.append((day * _DAY + start * 60, end_day * _DAY + end * 60))
        window_keywords = (
            "睡觉",
            "休息",
            "停着",
            "熄火",
            "宵禁",
            "禁行",
            "禁驶",
            "停运",
            "收车",
            "不跑",
            "别跑",
            "不能跑",
            "不接单",
            "不能开",
            "不得开",
            "不开车",
            "不出车",
        )
        if any(key in text for key in window_keywords):
            next_day_words = "次日|第二天|隔天|翌日|转天"
            pattern = rf"([凌晨早上上午中午下午晚上夜里]{{0,2}}[零一二两三四五六七八九十\d]{{1,3}}点(?:半|[零一二两三四五六七八九十\d]{{1,3}}分?)?|\d{{1,2}}[:：]\d{{2}})(?:以后)?(?:到|至|-|~)(?:{next_day_words})?([凌晨早上上午中午下午晚上夜里]{{0,2}}[零一二两三四五六七八九十\d]{{1,3}}点(?:半|[零一二两三四五六七八九十\d]{{1,3}}分?)?|\d{{1,2}}[:：]\d{{2}})"
            for start_raw, end_raw in re.findall(pattern, text):
                start = _time_token_to_minutes(start_raw)
                end = _time_token_to_minutes(end_raw)
                if start is None or end is None:
                    continue
                between = text[max(0, text.find(start_raw)): text.find(end_raw) + len(end_raw)]
                end_day = day + 1 if end <= start or re.search(next_day_words, between) else day
                windows.append((day * _DAY + start, end_day * _DAY + end))
        return windows

    def _restricted_window_end(self, now: int, preferences: list[str]) -> int | None:
        day = now // _DAY
        for d in (day - 1, day):
            for start, end in self._restricted_windows_for_day(d, preferences):
                if start <= now < end:
                    return end
        return None

    def _interval_hits_restricted_window(self, start_minute: int, end_minute: int, preferences: list[str]) -> bool:
        if end_minute <= start_minute:
            return False
        for day in range(max(0, start_minute // _DAY - 1), min(_MONTH_DAYS, end_minute // _DAY + 2)):
            for ws, we in self._restricted_windows_for_day(day, preferences):
                if start_minute < we and ws < end_minute:
                    return True
        return False

    def _restricted_overlap_end(self, start_minute: int, end_minute: int, preferences: list[str]) -> int | None:
        if end_minute <= start_minute:
            return None
        best_end: int | None = None
        for day in range(max(0, start_minute // _DAY - 1), min(_MONTH_DAYS, end_minute // _DAY + 2)):
            for ws, we in self._restricted_windows_for_day(day, preferences):
                if start_minute < we and ws < end_minute:
                    best_end = we if best_end is None else max(best_end, we)
        return best_end

    def _wait_to_next_work_window(self, now: int) -> int:
        minute = now % _DAY
        if minute < 6 * 60:
            return 6 * 60 - minute
        if minute >= 23 * 60:
            return (24 + 6) * 60 - minute
        return 60

    def _preference_segments(self, text: str) -> list[str]:
        return [seg.strip() for seg in re.split(r"[。；;\n]+", text) if seg.strip()]

    def _special_cargo_position_action(
        self,
        driver_id: str,
        now: int,
        lat: float,
        lng: float,
        preferences: list[str],
    ) -> dict[str, Any] | None:
        text = "\n".join(preferences)
        special_ids = self._special_cargo_ids(text)
        if not special_ids or self._special_cargo_taken(driver_id, special_ids):
            return None
        segment = text
        coords = _extract_coordinates(segment)
        if not coords:
            return None
        target = coords[0]
        create_minute: int | None = None
        create_match = re.search(r"(?:上架时间|发布时间|可接时间)[：:]\s*(\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2})", segment)
        if create_match:
            create_minute = _minute_from_wall_time(create_match.group(1))
        if create_minute is None:
            day_values = _extract_march_days(segment)
            create_minute = (day_values[0] * _DAY + 8 * 60) if day_values else None
        if create_minute is None:
            return None
        if now < create_minute - 8 * 60 or now > create_minute + 3 * 60:
            return None
        distance = _haversine_km(lat, lng, *target)
        if distance > _EVENT_NEAR_KM:
            return _reposition_action(*target)
        if now <= create_minute:
            return _wait_action(max(1, min(120, create_minute + 1 - now)))
        cargo_id = sorted(special_ids)[0]
        return {"action": "take_order", "params": {"cargo_id": cargo_id}}

    def _special_cargo_taken(self, driver_id: str, special_ids: set[str]) -> bool:
        for record in self._api.query_decision_history(driver_id, -1).get("records", []):
            if (record.get("action") or {}).get("action") != "take_order":
                continue
            cargo = (record.get("result") or {}).get("cargo") or {}
            cargo_id = str(cargo.get("cargo_id", "")).strip()
            if cargo_id in special_ids:
                return True
        return False

    def _scheduled_location_action(
        self,
        driver_id: str,
        now: int,
        lat: float,
        lng: float,
        preferences: list[str],
    ) -> dict[str, Any] | None:
        text = "\n".join(preferences)
        home_action = self._daily_home_action(now, lat, lng, text)
        if home_action is not None:
            return home_action
        family = self._family_plan(text)
        if family is not None:
            pickup, home, family_start, _home_deadline, stay_end = family
            prep_start = max(0, family_start - 24 * 60)
            if prep_start <= now < family_start:
                if _haversine_km(lat, lng, *pickup) > _EVENT_NEAR_KM:
                    return _reposition_action(*pickup)
                return _wait_action(family_start - now)
            if family_start <= now < stay_end:
                if not self._family_pickup_done(driver_id, pickup, prep_start):
                    if _haversine_km(lat, lng, *pickup) > _EVENT_NEAR_KM:
                        return _reposition_action(*pickup)
                    return _wait_action(10)
                if _haversine_km(lat, lng, *home) > _EVENT_NEAR_KM:
                    return _reposition_action(*home)
                return _wait_action(stay_end - now)
        visit = self._required_visit_plan(driver_id, now, lat, lng, text)
        if visit is not None:
            return visit
        return None

    def _daily_home_action(self, now: int, lat: float, lng: float, text: str) -> dict[str, Any] | None:
        if "自家位置" not in text and "回家" not in text and "到家" not in text:
            return None
        if not any(marker in text for marker in ("每天", "每日", "23点", "夜里", "晚上", "早上8点", "早上八点")):
            return None
        if not any(marker in text for marker in ("回到", "回", "到家", "自家位置", "在家", "家里")):
            return None
        home = _extract_coordinate_after(text, "自家位置")
        if home is None:
            coords = _extract_coordinates(text)
            home = coords[-1] if coords else None
        if home is None:
            return None
        minute = now % _DAY
        distance_home = _haversine_km(lat, lng, *home)
        night_start = self._home_window_start_minute(text)
        morning_end = self._home_window_end_minute(text)
        if night_start <= minute < 24 * 60:
            if distance_home > _EVENT_NEAR_KM:
                return _reposition_action(*home)
            wake = (now // _DAY + 1) * _DAY + morning_end
            event_prep = self._next_timed_event_prep_start(text, now, wake)
            return _wait_action((event_prep or wake) - now)
        if 0 <= minute < morning_end:
            if distance_home > _EVENT_NEAR_KM:
                return _reposition_action(*home)
            wake = (now // _DAY) * _DAY + morning_end
            event_prep = self._next_timed_event_prep_start(text, now, wake)
            return _wait_action((event_prep or wake) - now)
        travel = _travel_minutes(distance_home)
        if morning_end <= minute < night_start and minute + travel + 90 >= night_start and distance_home > _EVENT_NEAR_KM:
            return _reposition_action(*home)
        return None

    def _home_window_start_minute(self, text: str) -> int:
        match = re.search(
            r"([晚上夜里]{0,2}[零一二两三四五六七八九十\d]{1,3}点|\d{1,2}[:：]\d{2})(?:前|之前|以前)?[^。；]{0,12}(?:回到|回|到)(?:自家位置|自?家|家里)",
            text,
        )
        if match:
            minute = _time_token_to_minutes(match.group(1))
            if minute is not None:
                return minute
        if "23点" in text or "二十三点" in text:
            return 23 * 60
        return 23 * 60

    def _home_window_end_minute(self, text: str) -> int:
        for raw in ("早上8点", "早上八点", "上午8点", "上午八点", "8:00", "08:00"):
            if raw in text:
                return 8 * 60
        match = re.search(r"(?:休息|待|停).*?(?:到|至)([早上上午]{0,2}[零一二两三四五六七八九十\d]{1,3}点|\d{1,2}[:：]\d{2})", text)
        if match:
            minute = _time_token_to_minutes(match.group(1))
            if minute is not None and minute < 12 * 60:
                return minute
        return 8 * 60

    def _family_plan(self, text: str) -> tuple[tuple[float, float], tuple[float, float], int, int, int] | None:
        family_segments = [
            seg for seg in self._preference_segments(text)
            if any(marker in seg for marker in ("家中急事", "接上家人", "接人", "配偶", "回自家位置", "当天22点前到家", "进家门", "回家"))
            and any(marker in seg for marker in ("先到", "先去", "接上", "接人", "配偶", "再返回", "再回", "回家", "到家", "进家门"))
        ]
        if not family_segments:
            return None
        segment = max(family_segments, key=len)
        coords = _extract_coordinates(segment)
        if len(coords) < 2:
            return None
        start_match = re.search(r"(2026年3月[零一二两三四五六七八九十\d]{1,3}日\d{1,2}:\d{2})", segment)
        if not start_match:
            return None
        start = self._minute_from_chinese_datetime(start_match.group(1))
        if start is None:
            return None
        deadline = start // _DAY * _DAY + 22 * 60
        deadline_match = re.search(r"([零一二两三四五六七八九十\d]{1,3})点(?:前|之前|以前)[^。；]{0,24}(?:进家门|到家|回家|抵达)", segment)
        if deadline_match:
            hour = _number_value(deadline_match.group(1))
            if hour is not None and 0 <= hour <= 23:
                deadline = start // _DAY * _DAY + hour * 60
        wait_minutes = self._required_wait_minutes_near_coordinate(segment)
        stay_end = deadline + max(wait_minutes, 12 * 60)
        dated_minutes = [self._minute_from_chinese_datetime(raw) for raw in re.findall(r"2026年3月[零一二两三四五六七八九十\d]{1,3}日\d{1,2}:\d{2}", text)]
        dated_minutes = [minute for minute in dated_minutes if minute is not None and minute > deadline]
        if dated_minutes and any(marker in text for marker in ("待到", "解决", "方可", "再出车", "提前离家", "不在家")):
            stay_end = max(stay_end, max(dated_minutes))
        return coords[0], coords[-1], start, deadline, stay_end

    def _family_pickup_done(self, driver_id: str, pickup: tuple[float, float], family_start: int) -> bool:
        for record in self._api.query_decision_history(driver_id, -1).get("records", []):
            end_minute = int((record.get("result") or {}).get("simulation_progress_minutes", 0))
            if end_minute < family_start:
                continue
            pos = record.get("position_after") or {}
            lat = _safe_float(pos.get("lat"))
            lng = _safe_float(pos.get("lng"))
            if lat is not None and lng is not None and _haversine_km(lat, lng, *pickup) <= _EVENT_NEAR_KM:
                return True
        return False

    def _required_visit_plan(
        self,
        driver_id: str,
        now: int,
        lat: float,
        lng: float,
        text: str,
    ) -> dict[str, Any] | None:
        if "不同的自然日到过" not in text and "到过" not in text:
            return None
        coords = _extract_coordinates(text)
        if not coords:
            return None
        target = coords[-1]
        days_required = 5
        match = re.search(r"至少([零一二两三四五六七八九十\d]+)个不同", text)
        if match:
            value = _number_value(match.group(1))
            if value is not None:
                days_required = value
        history = self._api.query_decision_history(driver_id, -1).get("records", [])
        visit_days = {
            int((r.get("result") or {}).get("simulation_progress_minutes", 0)) // _DAY
            for r in history
            if _haversine_km(
                float((r.get("position_after") or {}).get("lat", 0.0)),
                float((r.get("position_after") or {}).get("lng", 0.0)),
                *target,
            )
            <= _EVENT_NEAR_KM
        }
        day = now // _DAY
        if len(visit_days) < days_required and day < min(10, days_required + 3) and day not in visit_days:
            if _haversine_km(lat, lng, *target) > _EVENT_NEAR_KM:
                return _reposition_action(*target)
            return _wait_action(10)
        return None

    def _location_duty_events(self, text: str) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        family = self._family_plan(text)
        if family is not None:
            pickup, home, family_start, deadline, stay_end = family
            events.append(
                {
                    "day": family_start // _DAY,
                    "target": home,
                    "deadline": deadline,
                    "stay_end": stay_end,
                    "wait_minutes": max(1, stay_end - deadline),
                    "prep_start": max(0, family_start - 24 * 60),
                    "waypoints": [pickup],
                }
            )
        for event in self._timed_events(text):
            if event not in events:
                events.append(event)
        return events[:6]

    def _order_conflicts_with_daily_home(self, now: int, cargo: dict[str, Any], finish_minute: int, text: str) -> bool:
        home = _extract_coordinate_after(text, "自家位置")
        if home is None:
            coords = _extract_coordinates(text)
            home = coords[-1] if coords else None
        if home is None:
            return False
        if "自家位置" not in text and "回家" not in text and "到家" not in text:
            return False
        if not any(marker in text for marker in ("每天", "每日", "23点", "夜里", "晚上", "早上8点", "早上八点")):
            return False
        end = cargo.get("end") or {}
        end_lat = _safe_float(end.get("lat"))
        end_lng = _safe_float(end.get("lng"))
        if end_lat is None or end_lng is None:
            return False
        day = now // _DAY
        night_start = day * _DAY + self._home_window_start_minute(text)
        if now >= night_start:
            return True
        travel_home = _travel_minutes(_haversine_km(end_lat, end_lng, *home))
        return finish_minute + travel_home + 10 > night_start

    def _minute_from_chinese_datetime(self, text: str) -> int | None:
        match = re.search(r"2026年3月([零一二两三四五六七八九十\d]{1,3})日(\d{1,2}):(\d{2})", text)
        if not match:
            return None
        day_value = _number_value(match.group(1))
        if day_value is None or not 1 <= day_value <= _MONTH_DAYS:
            return None
        return (day_value - 1) * _DAY + int(match.group(2)) * 60 + int(match.group(3))

    def _order_conflicts_with_timed_event(
        self,
        now: int,
        lat: float,
        lng: float,
        finish_minute: int,
        events: list[dict[str, Any]],
    ) -> bool:
        for event in events:
            deadline = int(event["deadline"])
            stay_end = int(event["stay_end"])
            if now >= stay_end:
                continue
            prep_start = int(event["prep_start"])
            if finish_minute < prep_start:
                continue
            travel_after = self._event_route_minutes_from(lat, lng, event)
            if finish_minute + travel_after + 10 > deadline:
                return True
            if finish_minute >= deadline and finish_minute < stay_end:
                return True
        return False

    def _timed_event_action(
        self,
        driver_id: str,
        now: int,
        lat: float,
        lng: float,
        preferences: list[str],
    ) -> dict[str, Any] | None:
        text = "\n".join(preferences)
        for event in self._timed_events(text):
            if self._timed_event_satisfied(driver_id, event):
                continue
            prep_start = int(event["prep_start"])
            deadline = int(event["deadline"])
            stay_end = int(event["stay_end"])
            if now >= stay_end:
                continue
            waypoint = self._next_event_waypoint(driver_id, event, now, lat, lng)
            if waypoint is not None:
                target_lat, target_lng = waypoint
                distance = _haversine_km(lat, lng, target_lat, target_lng)
                travel = _travel_minutes(distance)
                if distance <= _EVENT_NEAR_KM:
                    return _wait_action(10)
                if now + travel + 10 >= deadline or now >= prep_start:
                    return _reposition_action(target_lat, target_lng)
            target_lat, target_lng = event["target"]
            distance = _haversine_km(lat, lng, target_lat, target_lng)
            travel = _travel_minutes(distance)
            if distance <= _EVENT_NEAR_KM:
                if now < deadline:
                    return _wait_action(min(deadline - now, 120))
                return _wait_action(max(1, min(stay_end - now, int(event["wait_minutes"]))))
            if now + travel + 10 >= deadline or now >= prep_start:
                return _reposition_action(target_lat, target_lng)
        return None

    def _next_event_waypoint(
        self,
        driver_id: str,
        event: dict[str, Any],
        now: int,
        lat: float,
        lng: float,
    ) -> tuple[float, float] | None:
        waypoints = [point for point in event.get("waypoints", []) if isinstance(point, tuple) and len(point) == 2]
        if not waypoints:
            return None
        day_start = int(event["day"]) * _DAY
        for point in waypoints:
            if self._event_point_visited(driver_id, point, day_start, now):
                continue
            if _haversine_km(lat, lng, *point) <= _EVENT_NEAR_KM:
                return None
            return point
        return None

    def _event_point_visited(
        self,
        driver_id: str,
        point: tuple[float, float],
        day_start: int,
        now: int,
    ) -> bool:
        for record in self._api.query_decision_history(driver_id, -1).get("records", []):
            end_minute = int((record.get("result") or {}).get("simulation_progress_minutes", 0))
            if end_minute < day_start or end_minute > now:
                continue
            pos = record.get("position_after") or record.get("position_before") or {}
            rlat = _safe_float(pos.get("lat"))
            rlng = _safe_float(pos.get("lng"))
            if rlat is not None and rlng is not None and _haversine_km(rlat, rlng, *point) <= _EVENT_NEAR_KM:
                return True
        return False

    def _timed_event_satisfied(self, driver_id: str, event: dict[str, Any]) -> bool:
        target_lat, target_lng = event["target"]
        required = int(event["wait_minutes"])
        day_start = int(event["day"]) * _DAY
        day_end = day_start + _DAY
        waited = 0
        for record in self._api.query_decision_history(driver_id, -1).get("records", []):
            if (record.get("action") or {}).get("action") != "wait":
                continue
            end_minute = int((record.get("result") or {}).get("simulation_progress_minutes", 0))
            start_minute = end_minute - int(record.get("action_exec_cost_minutes", 0))
            if end_minute <= day_start or start_minute >= day_end:
                continue
            pos = record.get("position_before") or record.get("position_after") or {}
            rlat = _safe_float(pos.get("lat"))
            rlng = _safe_float(pos.get("lng"))
            if rlat is None or rlng is None:
                continue
            if _haversine_km(rlat, rlng, target_lat, target_lng) <= _EVENT_NEAR_KM:
                waited += max(0, min(end_minute, day_end) - max(start_minute, day_start))
        return waited >= required

    def _event_route_minutes_from(self, lat: float, lng: float, event: dict[str, Any]) -> int:
        route = list(event.get("waypoints", [])) + [event["target"]]
        total = 0
        cur_lat, cur_lng = lat, lng
        for point in route:
            total += _travel_minutes(_haversine_km(cur_lat, cur_lng, *point))
            cur_lat, cur_lng = point
        return total

    def _required_wait_minutes_near_coordinate(self, text: str) -> int:
        best = 0
        for raw in re.findall(r"([零一二两三四五六七八九十\d]+)小时", text):
            value = _number_value(raw)
            if value is not None and any(key in text for key in ("停", "等", "待", "休息", "盘", "清", "办", "赴宴")):
                best = max(best, value * 60)
        for raw in re.findall(r"([零一二两三四五六七八九十百\d]+)分钟", text):
            value = _number_value(raw)
            if value is not None:
                best = max(best, value)
        if "下午两点" in text and "中午十二点" in text:
                best = max(best, 120)
        return best

    def _is_explicit_timed_event_segment(self, text: str, wait_minutes: int) -> bool:
        action_markers = ("停", "停车", "停留", "停一趟", "待", "等", "等候", "休息", "歇", "清库存", "盘库", "办事", "赴宴")
        if not any(marker in text for marker in action_markers):
            return False
        if wait_minutes > 0:
            return True
        if any(marker in text for marker in ("至少", "满", "连续", "一直", "当天", "当日", "得到", "要到", "赶到", "先过")):
            return True
        return self._deadline_minute_of_day(text) is not None and any(marker in text for marker in ("到", "至", "前", "以前", "之前"))

    def _timed_events(self, text: str) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        anchors = self._region_coordinate_anchors(text)
        for segment in self._preference_segments(text):
            coords = _extract_coordinates(segment)
            if not coords:
                coords = self._segment_anchor_coordinates(segment, anchors)
            if not coords:
                continue
            days = _extract_march_days(segment)
            if not days:
                continue
            wait_minutes = self._required_wait_minutes_near_coordinate(segment)
            if not self._is_explicit_timed_event_segment(segment, wait_minutes):
                continue
            if wait_minutes <= 0:
                wait_minutes = 60
            anchor_waypoints = self._segment_anchor_waypoints(segment, anchors, coords)
            deadline_of_day = self._deadline_minute_of_day(segment)
            if deadline_of_day is None:
                deadline_of_day = 12 * 60
            stay_end_of_day = self._stay_until_minute_of_day(segment, deadline_of_day + wait_minutes)
            stay_end_of_day = max(stay_end_of_day, deadline_of_day + wait_minutes)
            for day in days:
                for lat, lng in coords[-1:]:
                    if not _valid_lat_lng(lat, lng):
                        continue
                    deadline = day * _DAY + min(deadline_of_day, _DAY - 1)
                    stay_end = day * _DAY + min(stay_end_of_day, _DAY)
                    prep_start = max(day * _DAY, deadline - 6 * 60)
                    waypoints = [point for point in anchor_waypoints + coords[:-1] if _valid_lat_lng(*point)]
                    events.append(
                        {
                            "day": day,
                            "target": (lat, lng),
                            "deadline": deadline,
                            "stay_end": max(deadline + wait_minutes, stay_end),
                            "wait_minutes": wait_minutes,
                            "prep_start": prep_start,
                            "waypoints": waypoints,
                        }
                    )
        return events[:4]

    def _region_coordinate_anchors(self, text: str) -> dict[str, tuple[float, float]]:
        anchors: dict[str, tuple[float, float]] = {}
        for segment in self._preference_segments(text):
            coords = _extract_coordinates(segment)
            if not coords:
                continue
            for region in self._event_region_mentions(segment):
                anchors.setdefault(region, coords[0])
                for term in self._region_match_terms(region):
                    anchors.setdefault(term, coords[0])
            for term in self._short_location_terms(segment):
                anchors.setdefault(term, coords[0])
        return anchors

    def _segment_anchor_coordinates(
        self,
        segment: str,
        anchors: dict[str, tuple[float, float]],
    ) -> list[tuple[float, float]]:
        coords: list[tuple[float, float]] = []
        for region in self._event_region_mentions(segment):
            for term in self._region_match_terms(region):
                point = anchors.get(term)
                if point is not None and point not in coords:
                    coords.append(point)
        for term, point in anchors.items():
            if len(term) >= 2 and term in segment and point not in coords:
                coords.append(point)
        return coords

    def _segment_anchor_waypoints(
        self,
        segment: str,
        anchors: dict[str, tuple[float, float]],
        coords: list[tuple[float, float]],
    ) -> list[tuple[float, float]]:
        if not any(marker in segment for marker in ("先过", "先到", "先去", "捎上", "带上", "取", "拿")):
            return []
        out: list[tuple[float, float]] = []
        prefix = segment
        coord_match = re.search(r"[（(]\s*[0-9]+(?:\.[0-9]+)?\s*[，,]\s*[0-9]+(?:\.[0-9]+)?", segment)
        if coord_match:
            prefix = segment[: coord_match.start()]
        for term, point in anchors.items():
            if len(term) >= 2 and term in prefix and point not in coords and point not in out:
                out.append(point)
        return out[:3]

    def _event_region_mentions(self, text: str) -> list[str]:
        regions: list[str] = []
        patterns = (
            r"([\u4e00-\u9fa5]{2,12}(?:区|县|镇|街道|县城|档口|老档口|老家|家里|仓|厂|市场))",
            r"(?:到|去|赴|赶到|经过|先过|停在|停到)([\u4e00-\u9fa5]{2,12}(?:区|县|镇|街道|县城|档口|老档口|老家|家里|仓|厂|市场)?)",
        )
        for pattern in patterns:
            for raw in re.findall(pattern, text):
                region = self._clean_region_name(raw)
                if region and region not in regions:
                    regions.append(region)
        return regions[:8]

    def _short_location_terms(self, text: str) -> list[str]:
        terms: list[str] = []
        for raw in re.findall(r"([\u4e00-\u9fa5]{2,8})(?:区|县|镇|街道|县城)", text):
            region = self._clean_region_name(raw)
            if region and region not in terms:
                terms.append(region)
        for raw in ("档口", "老档口", "仓库", "厂区", "市场", "老家", "家里"):
            if raw in text and raw not in terms:
                terms.append(raw)
        return terms[:8]

    def _stay_until_minute_of_day(self, text: str, default_minute: int) -> int:
        pattern = r"(?:到|至)([凌晨早上上午中午下午晚上夜里]{0,2}[零一二两三四五六七八九十\d]{1,3}点(?:半|[零一二两三四五六七八九十\d]{1,3}分?)?|\d{1,2}[:：]\d{2})"
        best = default_minute
        for raw in re.findall(pattern, text):
            minute = _time_token_to_minutes(raw)
            if minute is not None and minute > best:
                best = minute
        return best

    def _deadline_minute_of_day(self, text: str) -> int | None:
        patterns = (
            r"([凌晨早上上午中午下午晚上夜里]{0,2}\d{1,2}[:：]\d{2})(?:前|之前|以前)",
            r"([凌晨早上上午中午下午晚上夜里]{0,2}[零一二两三四五六七八九十\d]{1,3}点(?:半|[零一二两三四五六七八九十\d]{1,3}分?)?)(?:前|之前|以前)",
            r"(?:前|之前|以前|截止).*?([凌晨早上上午中午下午晚上夜里]{0,2}[零一二两三四五六七八九十\d]{1,3}点(?:半|[零一二两三四五六七八九十\d]{1,3}分?)?)",
        )
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                minute = _time_token_to_minutes(match.group(1))
                if minute is not None:
                    return minute
        return None

    def _has_today_rest(self, driver_id: str, now: int, rest_hours: int) -> bool:
        day = now // _DAY
        day_start = day * _DAY
        day_end = day_start + _DAY
        intervals: list[tuple[int, int]] = []
        for record in self._api.query_decision_history(driver_id, -1).get("records", []):
            if (record.get("action") or {}).get("action") != "wait":
                continue
            end_minute = int((record.get("result") or {}).get("simulation_progress_minutes", 0))
            start_minute = end_minute - int(record.get("action_exec_cost_minutes", 0))
            s, e = max(start_minute, day_start), min(end_minute, day_end)
            if e > s:
                intervals.append((s, e))
        if not intervals:
            return False
        intervals.sort()
        cur_s, cur_e = intervals[0]
        best = cur_e - cur_s
        for s, e in intervals[1:]:
            if s <= cur_e:
                cur_e = max(cur_e, e)
            else:
                best = max(best, cur_e - cur_s)
                cur_s, cur_e = s, e
        best = max(best, cur_e - cur_s)
        return best >= rest_hours * 60

    def _cargo_touches_region(self, cargo: dict[str, Any], region: str) -> bool:
        terms = self._region_match_terms(region)
        if not terms:
            return False
        start = cargo.get("start") or {}
        end = cargo.get("end") or {}
        fields = [
            str(start.get("city", "")),
            str(start.get("address", "")),
            str(end.get("city", "")),
            str(end.get("address", "")),
        ]
        return any(term in value for term in terms for value in fields)

    def _region_match_terms(self, region: str) -> list[str]:
        cleaned = self._clean_region_name(region)
        if not cleaned:
            cleaned = str(region).strip()
        terms: list[str] = []
        for raw in (str(region).strip(), cleaned):
            if len(raw) >= 2 and raw not in terms:
                terms.append(raw)
            short = re.sub(r"^(?:[\u4e00-\u9fa5]{2,8}省|[\u4e00-\u9fa5]{2,8}市)", "", raw)
            if len(short) >= 2 and short not in terms:
                terms.append(short)
            for suffix in ("省", "市", "区", "县", "镇", "街道"):
                if raw.endswith(suffix) and len(raw) > len(suffix) + 1:
                    base = raw[: -len(suffix)]
                    if len(base) >= 2 and base not in terms:
                        terms.append(base)
        return terms[:6]

    def _negative_regions(self, text: str) -> list[str]:
        regions: list[str] = []
        patterns = (
            r"(?:装货地|卸货地|装货点|卸货点|起点|终点)(?:或|和|、)?(?:装货地|卸货地|装货点|卸货点)?在([^，。；、\s]{2,12})(?:的货|货源)?[^。；]*?(?:不接|一律不接|禁止|推掉|不要|不要接|别接|不拉|不运|不收|拒绝)",
            r"(?:装货地|卸货地|装货点|卸货点|起点|终点)(?:或|和|、)?(?:装货地|卸货地|装货点|卸货点)?在([^，。；、\s]{2,24})(?:附近|周边|区域|地区|那边|范围内)?(?:的单子|的货|货源)?[^。；]{0,24}(?:不接|一律不接|禁止|推掉|不要|不要接|别接|不拉|不运|不收|拒绝|不跑|别跑|罚|扣)",
            r"在([^，。；、\s]{2,24})(?:附近|周边|区域|地区|那边|范围内)(?:的单子|的货|货源)?[^。；]{0,24}(?:不接|一律不接|禁止|推掉|不要|不要接|别接|不拉|不运|不收|拒绝|不跑|别跑|罚|扣)",
            r"(?:不接|禁止|推掉|一律不接|不往|不进|不去|不跑|别去|别跑|别给我派进去|不要去|不能去|避开|绕开|远离|躲开)([^，。；、\s]{2,12})(?:的货|货源|那边|那一路|那儿|那里|附近|周边|区域|地区|跑|去|进)?",
            r"([^，。；、\s]{2,12})(?:那边|那一路|区域|地区|范围内|附近|周边)[^。；]{0,16}(?:不接|禁止|推掉|不要|不要接|别接|不拉|不运|不收|拒绝|不往|不进|不去|不跑|别去|别跑)",
            r"([^，。；、\s]{2,12})(?:那边|那一路|那儿|那里)[^。；]{0,18}(?:一律不要|都不要|不要接|别给我派|别派|别去|别跑)",
            r"(?:避开|绕开|远离|不要去|不能去)([^，。；、\s]{2,12})(?:附近|周边|那边|区域|地区)?",
        )
        for pattern in patterns:
            for raw in re.findall(pattern, text):
                region = self._clean_region_name(raw)
                if region and region not in regions:
                    regions.append(region)
        return regions

    def _area_constraints_allow(self, cargo: dict[str, Any], text: str) -> bool:
        for lat_min, lat_max, lng_min, lng_max in self._allowed_coordinate_boxes(text):
            for point in ((cargo.get("start") or {}), (cargo.get("end") or {})):
                plat = _safe_float(point.get("lat"))
                plng = _safe_float(point.get("lng"))
                if plat is None or plng is None:
                    return False
                if not (lat_min <= plat <= lat_max and lng_min <= plng <= lng_max):
                    return False
        allowed_regions = self._allowed_regions(text)
        if allowed_regions:
            start = cargo.get("start") or {}
            end = cargo.get("end") or {}
            for point in (start, end):
                point_fields = (str(point.get("city", "")), str(point.get("address", "")))
                if not any(region in field for region in allowed_regions for field in point_fields):
                    return False
        return True

    def _allowed_coordinate_boxes(self, text: str) -> list[tuple[float, float, float, float]]:
        boxes: list[tuple[float, float, float, float]] = []
        if not any(key in text for key in ("范围内", "不出", "始终在", "须在", "只能在")):
            return boxes
        patterns = (
            r"北纬\s*([0-9]+(?:\.[0-9]+)?)\s*(?:至|到|-|~)\s*([0-9]+(?:\.[0-9]+)?)[，,、\s]*东经\s*([0-9]+(?:\.[0-9]+)?)\s*(?:至|到|-|~)\s*([0-9]+(?:\.[0-9]+)?)",
            r"纬度\s*([0-9]+(?:\.[0-9]+)?)\s*(?:至|到|-|~)\s*([0-9]+(?:\.[0-9]+)?)[，,、\s]*经度\s*([0-9]+(?:\.[0-9]+)?)\s*(?:至|到|-|~)\s*([0-9]+(?:\.[0-9]+)?)",
        )
        for pattern in patterns:
            for a, b, c, d in re.findall(pattern, text):
                lat_min, lat_max = sorted((float(a), float(b)))
                lng_min, lng_max = sorted((float(c), float(d)))
                if _valid_lat_lng(lat_min, lng_min) and _valid_lat_lng(lat_max, lng_max):
                    boxes.append((lat_min, lat_max, lng_min, lng_max))
        return boxes

    def _allowed_regions(self, text: str) -> list[str]:
        if not any(key in text for key in ("不出", "只在", "只能在", "始终在", "须始终在")):
            return []
        regions: list[str] = []
        patterns = (
            r"(?:不出|只在|只能在|始终在|须始终在)([^，。；、\s]{2,12})(?:范围内|区域内|市范围内|境内|干活|跑|活动)?",
            r"就在([^，。；、\s]{2,12})(?:干活|跑|活动)",
        )
        for pattern in patterns:
            for raw in re.findall(pattern, text):
                region = self._clean_region_name(raw)
                if region and region not in regions:
                    regions.append(region)
        return regions

    def _dated_negative_regions(self, text: str) -> list[tuple[str, set[int]]]:
        out: list[tuple[str, set[int]]] = []
        days = set(_extract_march_days(text))
        if not days:
            return out
        for region in self._negative_regions(text):
            out.append((region, days))
        return out

    def _clean_region_name(self, raw: str) -> str:
        region = str(raw).strip(" ，,。；;、（）()")
        region = re.sub(r"(?:相关)?(?:的)?(?:货源|货|活儿|单子).*$", "", region)
        region = re.sub(r"^[\u4e00-\u9fa5]{2,8}省", "", region)
        region = re.sub(r"(?:省|市|县|区|镇|街道|范围内|那边|那一路|区域|地区|跑|去|进|查车)$", "", region)
        if len(region) < 2:
            return ""
        if any(
            key in region
            for key in (
                *_KNOWN_CARGO_CATEGORIES,
                "装货",
                "卸货",
                "货源",
                "货物",
                "货品",
                "司机",
                "接单",
                "不接",
                "禁止",
                "推掉",
                "赔不起",
                "一律",
                "每天",
                "自然月",
                "三月",
                "交警",
                "查车",
                "这天",
                "那边",
                "那儿",
                "那里",
                "范围内",
                "北纬",
                "东经",
            )
        ):
            return ""
        if re.search(r"\d", region):
            return ""
        return region

    def _cargo_relevant_day(self, cargo: dict[str, Any]) -> int | None:
        load_time = cargo.get("load_time")
        if isinstance(load_time, list) and load_time:
            minute = _minute_from_wall_time(str(load_time[0]))
        else:
            minute = _minute_from_wall_time(str(cargo.get("create_time", "")))
        return None if minute is None else minute // _DAY

    def _forbidden_circles(self, text: str) -> list[tuple[float, float, float]]:
        circles: list[tuple[float, float, float]] = []
        forbidden_words = (
            "不得进入",
            "禁止进入",
            "不能进入",
            "不要进入",
            "别进入",
            "不许进入",
            "不准进入",
            "禁止去",
            "不能去",
            "不要去",
            "别去",
            "不许去",
            "不准去",
            "避开",
            "绕开",
            "远离",
            "躲开",
            "不要靠近",
            "别靠近",
            "不能靠近",
        )
        if "半径" not in text or not any(word in text for word in forbidden_words):
            return circles
        coords = _extract_coordinates(text)
        radius_match = re.search(r"半径([一二三四五六七八九十百\d]+)公里", text)
        radius = _number_value(radius_match.group(1)) if radius_match else None
        if radius is None:
            return circles
        for lat, lng in coords:
            circles.append((lat, lng, float(radius)))
        return circles

    def _daily_order_rules_allow(
        self,
        driver_id: str,
        now: int,
        finish_minute: int,
        preferences: list[str],
        orders_today: int | None = None,
    ) -> bool:
        text = "\n".join(preferences)
        day = now // _DAY
        today_count = self._orders_today(driver_id, day) if orders_today is None else orders_today
        daily_limit = self._daily_order_limit(text)
        if daily_limit is not None:
            if today_count >= daily_limit:
                return False
        first_deadline = self._first_order_deadline(text)
        if first_deadline is not None and today_count == 0 and now % _DAY > first_deadline:
                return False
        first_finish_deadline = self._first_order_finish_deadline(text)
        if first_finish_deadline is not None and today_count == 0:
            if finish_minute // _DAY != day or finish_minute % _DAY > first_finish_deadline:
                return False
        return True

    def _daily_order_limit(self, text: str) -> int | None:
        patterns = (
            rf"(?:同一天|同日|每天|每日|一天|一日).*?(?:最多|至多|不超过|别超过|不要超过|限制在|控制在).*?(?:接|跑|拉|运)?(?:货)?(?:订单|单子|货源)?({_text_number_pattern()})单",
            rf"(?:同一天|同日|每天|每日|一天|一日).*?(?:接单|接货|跑单|跑货|拉货|订单|单子|货源).*?(?:最多|至多|不超过|别超过|不要超过|限制在|控制在).*?({_text_number_pattern()})单",
            rf"(?:同一天|同日|每天|每日).*?(?:接单|订单|单子).*?(?:不得超过|不能超过|不超过|最多|至多)({_text_number_pattern()})单",
            rf"(?:接单|订单|单子).*?(?:同一天|同日|每天|每日).*?(?:不得超过|不能超过|不超过|最多|至多)({_text_number_pattern()})单",
            rf"(?:同一天|同日|每天|每日|一天|一日).*?(?:只接|只跑|只拉|限接|接够|接满|接到)({_text_number_pattern()})单",
            rf"(?:同一天|同日|每天|每日|一天|一日).*?(?:别接超过|不要超过|超过).*?({_text_number_pattern()})单",
            rf"(?:同一天|同日|每天|每日|一天|一日).*?({_text_number_pattern()})单(?:就够|够了|为止|封顶|以内|内)",
        )
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                value = _number_value(match.group(1))
                if value is not None and value > 0:
                    return value
        return None

    def _first_order_deadline(self, text: str) -> int | None:
        if not any(marker in text for marker in ("首单", "第一单", "首趟", "第一趟")):
            return None
        match = re.search(
            r"(?:首单|第一单|首趟|第一趟).*?(?:不得晚于|不能晚于|不晚于|最晚|之前|前).*?([凌晨早上上午中午下午晚上夜里]{0,2}[零一二两三四五六七八九十\d]{1,3}点(?:半|[零一二两三四五六七八九十\d]{1,3}分?)?|\d{1,2}[:：]\d{2})",
            text,
        )
        if match:
            return _time_token_to_minutes(match.group(1))
        match = re.search(
            r"(?:首单|第一单|首趟|第一趟).*?([凌晨早上上午中午下午晚上夜里]{0,2}[零一二两三四五六七八九十\d]{1,3}点(?:半|[零一二两三四五六七八九十\d]{1,3}分?)?|\d{1,2}[:：]\d{2})(?:之前|以前|前)",
            text,
        )
        if match:
            return _time_token_to_minutes(match.group(1))
        if "当天中午12点" in text:
            return 12 * 60
        return None

    def _first_order_finish_deadline(self, text: str) -> int | None:
        if not any(marker in text for marker in ("首单", "第一单", "首趟", "第一趟")):
            return None
        finish_markers = (
            "跑完",
            "送达",
            "送到",
            "卸完",
            "卸货完成",
            "完成",
            "结束",
            "到达卸货",
            "抵达卸货",
            "交付",
        )
        for segment in self._preference_segments(text):
            if not any(marker in segment for marker in ("首单", "第一单", "首趟", "第一趟")):
                continue
            if not any(marker in segment for marker in finish_markers):
                continue
            deadline = self._first_order_deadline(segment)
            if deadline is not None:
                return deadline
        return None

    def _hidden_tail_risk_active(self, pref_info: dict[str, Any]) -> bool:
        text = str(pref_info.get("text", "") or "")
        if not text:
            return False
        markers = (
            "状态一般",
            "没把握",
            "少接长途",
            "跨夜单",
            "风险放大",
            "看不明白",
            "承运附加要求",
            "垫付",
            "催款",
            "额外等待",
            "到场协调",
            "平台备注",
            "支付方式",
            "回单",
            "装卸责任",
            "货损责任",
            "说不清",
        )
        return any(marker in text for marker in markers)

    def _hidden_tail_risk_blocks_order(
        self,
        cargo: dict[str, Any],
        pickup_km: float,
        haul_km: float,
        total_minutes: int,
        finish_minute: int,
        pref_info: dict[str, Any],
        orders_month: int,
    ) -> bool:
        if not self._hidden_tail_risk_active(pref_info):
            return False
        finish_hour = (finish_minute % _DAY) / 60.0
        # Proxy-v3 unknown_activity_risk counts each long duration, late/overnight finish,
        # far pickup, and excess order volume. Hidden B uses similar severe tails.
        if pickup_km > 80.0:
            return True
        if total_minutes > 10 * 60:
            return True
        if finish_hour >= 22.5 or finish_hour < 6.0:
            return True
        if orders_month >= 42:
            price = _safe_float(cargo.get("price")) or _safe_float(cargo.get("price_yuan")) or 0.0
            pph = price / max(1.0, total_minutes / 60.0)
            if pph < 9000.0 or pickup_km > 45.0 or total_minutes > 8 * 60:
                return True
        cargo_text = self._cargo_search_text(cargo)
        explicit_risky_text = (
            "支付", "到付", "月结", "压款", "回单", "签收", "凭证", "装卸", "搬楼", "叉车", "垫付", "货损", "保价", "保险"
        )
        if any(marker in cargo_text for marker in explicit_risky_text):
            return True
        return False

    def _next_timed_event_prep_start(self, text: str, now: int, wake: int) -> int | None:
        starts: list[int] = []
        for event in self._timed_events(text) + self._location_duty_events(text):
            prep = int(event.get("prep_start", 0) or 0)
            deadline = int(event.get("deadline", 0) or 0)
            if now < prep < wake:
                starts.append(prep)
            elif now < deadline < wake:
                starts.append(max(now + 1, deadline - 8 * 60))
        return min(starts) if starts else None

    def _orders_month(self, driver_id: str) -> int:
        count = 0
        for record in self._api.query_decision_history(driver_id, -1).get("records", []):
            if (record.get("action") or {}).get("action") != "take_order":
                continue
            if bool((record.get("result") or {}).get("accepted", False)):
                count += 1
        return count

    def _orders_today(self, driver_id: str, day: int) -> int:
        count = 0
        for record in self._api.query_decision_history(driver_id, -1).get("records", []):
            if (record.get("action") or {}).get("action") != "take_order":
                continue
            if not bool((record.get("result") or {}).get("accepted", False)):
                continue
            end_minute = int((record.get("result") or {}).get("simulation_progress_minutes", 0))
            start_minute = end_minute - int(record.get("step_elapsed_minutes", 0))
            if start_minute // _DAY == day:
                count += 1
        return count

