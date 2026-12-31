"""A public price book, refreshed independently of local session data."""
from __future__ import annotations

import json
import math
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import requests

from .entry import Rate

URL = "https://models.dev/api.json"
PROVIDERS = ("openai", "anthropic", "google", "xai", "moonshotai", "deepseek", "mistral", "zai")
LIMIT = 24 * 1024 * 1024


@dataclass(frozen=True)
class Schedule:
    base: Rate
    tiers: tuple[tuple[int, Rate], ...]

    def at(self, prompt: int) -> Rate:
        for threshold, rate in self.tiers:
            if prompt > threshold:
                return rate
        return self.base


def _rate(raw):
    if not isinstance(raw, dict):
        return None
    values = (raw.get("input"), raw.get("output"),
              raw.get("cache_write", 0), raw.get("cache_read", 0))
    if not all(type(v) in (int, float) and 0 <= v <= 10000 and math.isfinite(v)
               for v in values):
        return None
    inp, out, write, read = values
    if not inp or not out:
        return None
    return Rate(inp, out, write, 0, read)


def parse_prices(data: bytes) -> dict[str, Schedule]:
    if len(data) > LIMIT:
        raise ValueError("Catalog too large")
    catalog = json.loads(data)
    if not isinstance(catalog, dict):
        raise ValueError("Invalid catalog")
    result = {}
    for provider in PROVIDERS:
        section = catalog.get(provider)
        if not isinstance(section, dict) or not isinstance(section.get("models"), dict):
            continue
        for model, record in section["models"].items():
            if not isinstance(record, dict) or not 0 < len(model) < 150:
                continue
            modes = record.get("modalities")
            if isinstance(modes, dict) and "text" not in modes.get("output", ["text"]):
                continue
            cost = record.get("cost")
            rate = _rate(cost)
            if rate is None:
                continue
            tiers = {}
            for row in cost.get("tiers", []):
                info = row.get("tier") if isinstance(row, dict) else None
                if isinstance(info, dict) and info.get("type") == "context":
                    size = info.get("size")
                    if type(size) is int and size > 0 and (tier := _rate(row)):
                        tiers[size] = tier
            plan = Schedule(rate, tuple(sorted(tiers.items(), reverse=True)))
            result[model.lower()] = result[provider + "/" + model.lower()] = plan
    if not all(any(k.startswith(prefix) for k in result)
               for prefix in ("openai/gpt-", "anthropic/claude-")):
        raise ValueError("Incomplete price catalog")
    return result


def download() -> bytes:
    with requests.get(URL, stream=True, timeout=(6, 25), allow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError("Pricing service unavailable")
        body = bytearray()
        for block in response.iter_content(65536):
            if len(body) + len(block) > LIMIT:
                raise ValueError("Catalog too large")
            body.extend(block)
        return bytes(body)


class PriceBook:
    def __init__(self, directory: Path):
        self.path = directory / "cache" / "model-rates-v1.json"
        self.rates: dict[str, Schedule] = {}
        self.date: datetime | None = None
        self.offline = False
        self._lock = threading.Lock()
        self._last_attempt = 0.0

    @property
    def fetching(self):
        return self._lock.locked()

    def refresh(self, notify, *, force=False, fetch=download):
        if not self._lock.acquire(blocking=False):
            return
        try:
            now = time.time()
            if not force and now - self._last_attempt < 3600:
                return
            self._last_attempt = now
            if self.date is None and self.path.is_file():
                try:
                    stat = self.path.stat()
                    if stat.st_size <= LIMIT:
                        self.rates = parse_prices(self.path.read_bytes())
                        # On Windows the filesystem clock can lead time.time()
                        # by a tick. Preserve the offline data even after a
                        # clock reset, but refresh large discrepancies.
                        self.date = datetime.fromtimestamp(min(stat.st_mtime, now))
                        force = force or stat.st_mtime > now + 60
                        notify()
                except (OSError, ValueError, TypeError):
                    pass
            if not force and self.date and now - self.date.timestamp() < 86400:
                return
            try:
                raw = fetch()
                rates = parse_prices(raw)
            except (OSError, ValueError, TypeError, requests.RequestException):
                self.offline = True
                return
            self.rates, self.date, self.offline = rates, datetime.now(), False
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as f:
                    temp = Path(f.name)
                    f.write(raw)
                try:
                    os.replace(temp, self.path)
                finally:
                    temp.unlink(missing_ok=True)
            except OSError:
                pass  # Still use the verified in-memory copy.
        finally:
            self._lock.release()
            notify()


def estimate(entry, index: dict[str, Schedule]) -> float | None:
    from .entry import rates

    key = entry.model.lower().strip()
    bare = key.split("/", 1)[1] if key.startswith(("openai/", "anthropic/", "google/", "models/")) else key
    plan = index.get(key) or index.get(bare)
    prompt = entry.inp + entry.cache_r + entry.cache_w5 + entry.cache_w1h
    base = rates(bare, entry.ts)
    rate = plan.at(prompt) if plan else base
    if not rate:
        return None
    if not plan and bare in {"gpt-5.4", "gpt-5.5", "gpt-5.6-sol", "gpt-5.6-terra",
                             "gpt-5.6-luna", "gpt-6-astra", "gpt-6-sol", "gpt-6-luna",
                             "gpt-6.1-sol", "gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.1-terra"} and prompt > 272000:
        rate = Rate(rate.input * 2, rate.output * 1.5, rate.cache_write_5m * 2,
                    rate.cache_write_1h * 2, rate.cache_read * 2)
    if entry.cache_r and not rate.cache_read or entry.cache_w5 and not rate.cache_write_5m:
        return None
    # The catalog has the standard short write price. A 1h Anthropic
    # write uses its separate rate, even when both durations appear.
    hour = rate.cache_write_1h
    if not hour and bare.startswith("claude-"):
        hour = rate.input * 2
    if entry.cache_w1h and not hour:
        return None
    return (entry.inp * rate.input + entry.out * rate.output
            + entry.cache_w5 * rate.cache_write_5m + entry.cache_w1h * hour
            + entry.cache_r * rate.cache_read) / 1_000_000
