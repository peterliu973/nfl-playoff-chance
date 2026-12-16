"""Measure how this version of the app was built: lines of code, plus model / token / tool
usage summed from a Claude Code session transcript. Writes aggregate numbers only (no
conversation text) to build_info.json, which the About dialog's "AI build" tab shows.

    python tools/build_stats.py                                  # lines of code only
    python tools/build_stats.py --transcripts <Claude Code project folder>   # plus usage

The project folder is ~/.claude/projects/<encoded working directory>; every *.jsonl in it
(subagent transcripts included) is read.
"""
from __future__ import annotations

import argparse
import collections
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GROUPS = {                     # label -> glob patterns, relative to the repo root
    "Python: model & data (nfl_odds/)": ["nfl_odds/*.py"],
    "Python: web server (app.py)": ["app.py"],
    "Python: tests (tests/)": ["tests/*.py"],
    "Python: tooling (tools/)": ["tools/*.py"],
    "JavaScript (static/app.js)": ["static/*.js"],
    "HTML (static/index.html)": ["static/*.html"],
    "CSS (static/style.css)": ["static/*.css"],
    "Deployment (gunicorn.conf.py, render.yaml)": ["gunicorn.conf.py", "render.yaml"],
}
DOCS = ["README.md"]


def count_lines(paths) -> tuple[int, int]:
    total = nonblank = 0
    for p in paths:
        for line in p.read_text(encoding="utf-8").splitlines():
            total += 1
            nonblank += bool(line.strip())
    return total, nonblank


def lines_of_code() -> dict:
    rows = []
    for label, globs in GROUPS.items():
        files = sorted({p for g in globs for p in ROOT.glob(g)})
        total, nonblank = count_lines(files)
        rows.append({"group": label, "files": len(files), "lines": total, "nonblank": nonblank})
    doc_total, _ = count_lines([ROOT / d for d in DOCS if (ROOT / d).exists()])
    return {
        "groups": rows,
        "files": sum(r["files"] for r in rows),
        "lines": sum(r["lines"] for r in rows),
        "nonblank": sum(r["nonblank"] for r in rows),
        "docs_lines": doc_total,
    }


def usage(folder: Path) -> dict:
    tokens = collections.Counter()
    models = collections.Counter()
    tools = collections.Counter()
    skills = collections.Counter()
    agents: dict[str, list[str]] = collections.defaultdict(list)    # type -> task descriptions
    seen: set[str] = set()
    stamps: list[str] = []
    compactions = 0
    for f in sorted(folder.rglob("*.jsonl")):
        for line in f.open(encoding="utf-8"):
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if d.get("timestamp") and d.get("type") in ("user", "assistant"):
                stamps.append(d["timestamp"])
            if d.get("type") == "system" and d.get("subtype") == "compact_boundary":
                compactions += 1
            if d.get("type") != "assistant":
                continue
            m = d.get("message") or {}
            mid = m.get("id")
            if m.get("usage") and mid not in seen:            # one API response may span several lines
                seen.add(mid)
                for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"):
                    tokens[k] += m["usage"].get(k) or 0
                models[m.get("model", "unknown")] += 1
            for c in m.get("content") or []:
                if isinstance(c, dict) and c.get("type") == "tool_use":
                    tools[c["name"]] += 1
                    if c["name"] == "Skill":
                        skills[c["input"].get("skill", "?")] += 1
                    if c["name"] == "Agent":
                        agents[c["input"].get("subagent_type") or "general-purpose"].append(c["input"].get("description", ""))
    stamps.sort()
    start = datetime.fromisoformat(stamps[0].replace("Z", "+00:00")) if stamps else None
    end = datetime.fromisoformat(stamps[-1].replace("Z", "+00:00")) if stamps else None
    input_total = tokens["input_tokens"] + tokens["cache_creation_input_tokens"] + tokens["cache_read_input_tokens"]
    return {
        "api_calls": len(seen),
        "models": dict(models.most_common()),
        "tokens": {**tokens, "input_total": input_total, "total": input_total + tokens["output_tokens"]},
        "tool_calls": dict(tools.most_common()),
        "skills": dict(skills),
        "subagents": dict(agents),
        "compactions": compactions,
        "session_start": start.isoformat() if start else None,
        "session_end": end.isoformat() if end else None,
        "minutes": round((end - start).total_seconds() / 60) if start else None,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--transcripts", type=Path, help="Claude Code project folder holding the session *.jsonl files")
    ap.add_argument("--version", default="1.0 (initial version)")
    ap.add_argument("--out", type=Path, default=ROOT / "build_info.json")
    args = ap.parse_args()
    old = json.loads(args.out.read_text()) if args.out.exists() else {}
    info = {
        "version": args.version,
        "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tool": "Claude Code (VS Code extension)",
        "model": "Claude Opus 5.5 (claude-opus-5-5)",
        "effort": "High",
        "loc": lines_of_code(),
        "usage": usage(args.transcripts) if args.transcripts else old.get("usage"),
    }
    args.out.write_text(json.dumps(info, indent=2) + "\n")
    print(json.dumps({k: info[k] for k in ("version", "measured_at", "loc")}, indent=2))
    if info["usage"]:
        print(json.dumps({k: info["usage"][k] for k in ("api_calls", "models", "tokens", "minutes")}, indent=2))


if __name__ == "__main__":
    main()
