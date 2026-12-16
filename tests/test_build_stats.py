import json

from tools import build_stats


def test_lines_of_code_totals():
    loc = build_stats.lines_of_code()
    assert loc["lines"] == sum(g["lines"] for g in loc["groups"]) > 0
    assert all(g["nonblank"] <= g["lines"] for g in loc["groups"])


def test_usage_sums_each_response_once(tmp_path):
    msg = {"type": "assistant", "timestamp": "2026-01-01T00:00:00Z",
           "message": {"id": "m1", "model": "claude-opus-5-5",
                       "usage": {"input_tokens": 1, "cache_creation_input_tokens": 2,
                                 "cache_read_input_tokens": 3, "output_tokens": 4},
                       "content": [{"type": "tool_use", "name": "Bash", "input": {}}]}}
    later = {**msg, "timestamp": "2026-01-01T00:30:00Z"}                       # same response, second content line
    (tmp_path / "s.jsonl").write_text(json.dumps(msg) + "\n" + json.dumps(later) + "\n")
    u = build_stats.usage(tmp_path)
    assert u["api_calls"] == 1 and u["tokens"]["total"] == 10 and u["tokens"]["input_total"] == 6
    assert u["minutes"] == 30 and u["tool_calls"] == {"Bash": 2}
