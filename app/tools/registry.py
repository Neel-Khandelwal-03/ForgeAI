"""Tool registry: the four tools the factory may attach to an agent.

Each tool declares *when it is needed* (used by the generator's selection
prompt), hard preconditions (e.g. CSV lookup needs a CSV document), and veto
keywords - a deterministic guard so a small model cannot attach, say, a weather
tool to an HR agent whose requirements never mention weather.
"""

from __future__ import annotations

import ast
import math
import operator
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
import pandas as pd

from app.retrieval.text import normalize, tokenize


@dataclass
class ToolResult:
    ok: bool
    output: str
    data: dict | list | None = None
    sources: list[str] = field(default_factory=list)


@dataclass
class ToolContext:
    tables: dict[str, pd.DataFrame] = field(default_factory=dict)
    http_timeout_s: float = 10.0


class Tool(ABC):
    name: str
    description: str
    when_needed: str
    args_schema: dict
    relevance_keywords: tuple[str, ...] = ()
    # Narrow pattern: a requirement matching it NEEDS this tool (stricter than relevance_keywords,
    # which only veto). Used to map requirements to tools however they are phrased.
    capability_pattern: str = ""

    def capability_matches(self, requirement: str) -> bool:
        return bool(self.capability_pattern) and bool(re.search(self.capability_pattern, normalize(requirement)))

    def preconditions(self, doc_types: list[str]) -> tuple[bool, str]:
        return True, ""

    def keyword_guard(self, requirement_text: str) -> bool:
        """True if the requirements mention anything this tool is for."""
        if not self.relevance_keywords:
            return True
        text = normalize(requirement_text)
        return any(re.search(rf"\b{re.escape(k)}", text) for k in self.relevance_keywords)

    @abstractmethod
    def run(self, args: dict, ctx: ToolContext) -> ToolResult: ...

    def spec(self) -> dict:
        return {"name": self.name, "description": self.description, "args": self.args_schema}


# ---------------------------------------------------------------------------------------------
class CSVLookupTool(Tool):
    name = "csv_lookup"
    description = "Look up rows in the agent's CSV tables by column filters and/or free-text search."
    capability_pattern = r"\b(look ?ups?|catalog(ue)?|inventory|stock (level|quantit)|part (number|no)s?|price list|records? for)\b"
    when_needed = "The agent must answer questions about records in a CSV/tabular document (catalogue, inventory, price list, roster)."
    args_schema = {
        "file": "optional CSV file name; defaults to the only/first table",
        "filters": "optional object {column: value} for exact (case-insensitive) matches",
        "query": "optional free-text search over all columns, e.g. a part name or number",
        "limit": "max rows to return (default 5)",
    }

    def preconditions(self, doc_types):
        return ("csv" in doc_types, "requires at least one CSV document")

    def run(self, args, ctx):
        if not ctx.tables:
            return ToolResult(False, "No CSV tables are attached to this agent.")
        fname = str(args.get("file") or "").strip()
        if fname and fname not in ctx.tables:
            matches = [k for k in ctx.tables if fname.lower() in k.lower()]
            fname = matches[0] if matches else ""
        name = fname or next(iter(ctx.tables))
        df = ctx.tables[name]
        limit = max(1, min(int(args.get("limit") or 5), 20))
        view = df
        filters = args.get("filters") or {}
        if isinstance(filters, dict):
            for col, val in filters.items():
                real = _match_column(df, str(col))
                if real is None:
                    return ToolResult(False, f"Column '{col}' not found. Columns: {', '.join(df.columns)}")
                v = str(val).strip().lower()
                exact = view[real].astype(str).str.strip().str.lower() == v
                view = view[exact] if exact.any() else view[view[real].astype(str).str.lower().str.contains(re.escape(v), na=False)]
        query = str(args.get("query") or "").strip()
        if query:
            q = set(tokenize(query))
            if q:
                rows_text = view.astype(str).agg(" ".join, axis=1)
                scores = rows_text.map(lambda t: len(q & set(tokenize(t))) / len(q))
                view = view.assign(_score=scores)
                view = view[view["_score"] > 0].sort_values("_score", ascending=False).drop(columns="_score")
        if view.empty:
            return ToolResult(True, f"No matching rows in {name}.", data=[], sources=[name])
        out = view.head(limit)
        records = out.to_dict(orient="records")
        lines = [f"{name} row {int(idx) + 1}: " + "; ".join(f"{k}={v}" for k, v in rec.items()) for idx, rec in zip(out.index, records)]
        more = f" ({len(view) - limit} more rows match)" if len(view) > limit else ""
        return ToolResult(True, "\n".join(lines) + more, data=records, sources=[name])


def _match_column(df: pd.DataFrame, col: str) -> str | None:
    norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())  # noqa: E731
    for c in df.columns:
        if norm(c) == norm(col):
            return c
    for c in df.columns:
        if norm(col) in norm(c):
            return c
    return None


# ---------------------------------------------------------------------------------------------
_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {"round": round, "min": min, "max": max, "abs": abs, "sum": lambda *a: sum(a), "sqrt": math.sqrt,
          "ceil": math.ceil, "floor": math.floor}


def safe_eval(expr: str) -> float:
    expr = expr.replace("^", "**").replace("×", "*").replace("÷", "/").replace("$", "")
    expr = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", expr)  # thousands separators only
    expr = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", expr)
    if len(expr) > 300:
        raise ValueError("expression too long")
    tree = ast.parse(expr, mode="eval")

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and (abs(right) > 12 or abs(left) > 1e6):
                raise ValueError("exponent too large")
            return _BIN[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            return _UNARY[type(node.op)](ev(node.operand))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
            return _FUNCS[node.func.id](*[ev(a) for a in node.args])
        raise ValueError(f"unsupported expression element: {type(node).__name__}")

    value = ev(tree)
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        raise ValueError("result is not a finite number")
    return value


def format_number(v: float) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, int):
        return str(v)
    return f"{v:.4f}".rstrip("0").rstrip(".")


class CalculatorTool(Tool):
    name = "calculator"
    description = "Evaluate an arithmetic expression exactly (+ - * / % ** round min max abs sqrt)."
    capability_pattern = r"\b(calculat\w*|comput\w*|work(ing)? out|totals? (cost|price|value|amount)s?|order totals?|cost for (a|the) (given|specified) quantit\w*|sum(s|ming)? up|multipl\w*|arithmetic|pro[- ]?rat\w*)\b"
    when_needed = "Answers require arithmetic on figures from the documents (totals, costs x quantity, pro-rata entitlements, percentages)."
    args_schema = {"expression": "arithmetic expression using numbers only, e.g. '4 * 120.5'"}
    relevance_keywords = ("total", "cost", "price", "calculat", "sum", "multipl", "percent", "%", "quantit", "pro-rata",
                          "pro rata", "prorat", "budget", "how much", "how many", "amount", "compute", "estimate", "arithmetic", "add up", "number of days")

    def run(self, args, ctx):
        expr = str(args.get("expression") or "").strip()
        if not expr:
            return ToolResult(False, "No expression given.")
        try:
            value = safe_eval(expr)
        except (ValueError, SyntaxError, ZeroDivisionError, TypeError, OverflowError) as exc:
            return ToolResult(False, f"Could not evaluate '{expr}': {exc}")
        return ToolResult(True, f"{expr} = {format_number(value)}", data={"expression": expr, "result": value})


# ---------------------------------------------------------------------------------------------
class WeatherTool(Tool):
    name = "weather"
    description = "Current weather and short forecast for a named place or coordinates (Open-Meteo, keyless)."
    capability_pattern = r"\b(weather|forecasts?|wind speed|sea state)\b"
    when_needed = "The agent must report live weather, forecasts or sea/wind conditions for locations."
    args_schema = {"location": "place name, e.g. 'Rotterdam'", "latitude": "optional", "longitude": "optional", "days": "forecast days 1-7"}
    relevance_keywords = ("weather", "forecast", "temperature", "wind speed", "windy", "gale", "rain", "storm", "precipitation", "climate", "sea state", "sea condition", "wave")

    def run(self, args, ctx):
        try:
            with httpx.Client(timeout=ctx.http_timeout_s) as client:
                lat, lon, label = args.get("latitude"), args.get("longitude"), str(args.get("location") or "").strip()
                if lat is None or lon is None:
                    if not label:
                        return ToolResult(False, "Provide a location name or coordinates.")
                    g = client.get("https://geocoding-api.open-meteo.com/v1/search", params={"name": label, "count": 1})
                    g.raise_for_status()
                    res = (g.json().get("results") or [])
                    if not res:
                        return ToolResult(False, f"Location '{label}' not found.")
                    lat, lon = res[0]["latitude"], res[0]["longitude"]
                    label = f"{res[0].get('name')}, {res[0].get('country', '')}".strip(", ")
                days = max(1, min(int(args.get("days") or 3), 7))
                r = client.get(
                    "https://api.open-meteo.com/v1/forecast",
                    params={"latitude": lat, "longitude": lon, "current": "temperature_2m,wind_speed_10m,weather_code",
                            "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,wind_speed_10m_max",
                            "forecast_days": days, "timezone": "auto"},
                )
                r.raise_for_status()
                data = r.json()
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            return ToolResult(False, f"Weather service unavailable ({type(exc).__name__}).")
        cur = data.get("current", {})
        daily = data.get("daily", {})
        lines = [f"Weather for {label or f'{lat},{lon}'} (Open-Meteo): now {cur.get('temperature_2m')}°C, wind {cur.get('wind_speed_10m')} km/h."]
        for i, day in enumerate(daily.get("time", [])):
            lines.append(f"{day}: {daily['temperature_2m_min'][i]}–{daily['temperature_2m_max'][i]}°C, precipitation {daily['precipitation_sum'][i]} mm, max wind {daily['wind_speed_10m_max'][i]} km/h")
        return ToolResult(True, "\n".join(lines), data=data, sources=["open-meteo.com"])


# ---------------------------------------------------------------------------------------------
class DateTimeTool(Tool):
    name = "current_datetime"
    description = "Return the current date, time and weekday, optionally in an IANA time zone."
    capability_pattern = r"\b(today'?s date|current (date|time)|days (until|left|remaining)|what day (is|it))\b"
    when_needed = "Answers depend on today's date or time (deadlines, 'how many days until', expiry, current day of week)."
    args_schema = {"timezone": "optional IANA zone, e.g. 'Asia/Kolkata' (default UTC)"}
    relevance_keywords = ("today", "date", "current time", "time zone", "timezone", "deadline", "days until", "days left",
                          "expir", "due", "this week", "this month", "weekday", "calendar", "schedule", "now")

    def run(self, args, ctx):
        tz_name = str(args.get("timezone") or "UTC")
        try:
            tz = ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, ValueError):
            tz, tz_name = ZoneInfo("UTC"), "UTC"
        now = datetime.now(tz)
        return ToolResult(True, f"Current date/time ({tz_name}): {now:%A %d %B %Y, %H:%M}", data={"iso": now.isoformat(), "timezone": tz_name})


REGISTRY: dict[str, Tool] = {t.name: t for t in (CSVLookupTool(), CalculatorTool(), WeatherTool(), DateTimeTool())}


def get_tool(name: str) -> Tool:
    if name not in REGISTRY:
        raise KeyError(f"tool '{name}' is not registered")
    return REGISTRY[name]


def registry_specs() -> list[dict]:
    return [{**t.spec(), "when_needed": t.when_needed} for t in REGISTRY.values()]
