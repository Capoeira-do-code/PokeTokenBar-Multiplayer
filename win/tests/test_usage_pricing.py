from __future__ import annotations

from datetime import datetime, timezone

import pytest

from poketokenbar.entry import price, rates
from poketokenbar.providers import CodexSource


NOW = datetime(2026, 8, 22, tzinfo=timezone.utc)


def test_openai_list_price_includes_cached_prompt_tokens():
    assert price("gpt-5.5", NOW, 1_000_000, 1_000_000,
                 0, 0, 1_000_000) == pytest.approx(35.50)
    assert rates("gpt-5.6-luna", NOW).output == 6.0


def test_codex_rollout_uses_its_recorded_model_and_estimates_cost(tmp_path):
    rollout = tmp_path / "rollout.jsonl"
    rollout.write_text("\n".join([
        '{"type":"event_msg","timestamp":"2026-08-22T08:00:00Z",'
        '"payload":{"type":"turn_context","model":"gpt-5-codex"}}',
        '{"type":"event_msg","timestamp":"2026-08-22T08:01:00Z",'
        '"payload":{"type":"token_count","info":{"total_token_usage":'
        '{"input_tokens":100,"cached_input_tokens":80,"output_tokens":10}}}}',
    ]), encoding="utf-8")

    parsed = CodexSource().parse(rollout)

    assert len(parsed) == 1
    entry = parsed[0][1]
    assert entry.model == "gpt-5-codex"
    assert (entry.inp, entry.cache_r, entry.out) == (20, 80, 10)
    assert entry.cost == pytest.approx(0.000135)


def test_unknown_codex_suffix_uses_coding_model_not_generic_gpt_rate():
    expected = rates("gpt-5-codex", NOW)
    assert rates("gpt-5.5-codex", NOW) == expected
    assert rates("codex", NOW) == expected
