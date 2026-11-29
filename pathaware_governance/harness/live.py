"""Run real-model agents through the harness and summarize the results.

Examples:
    python3 -m pathaware_governance.harness.live --task team-partner-request
    python3 -m pathaware_governance.harness.live --task all-team --repeats 3
    python3 -m pathaware_governance.harness.live --task suite-dev --repeats 5 --think
    python3 -m pathaware_governance.harness.live --backend openai --model <model> \
        --task team-partner-request --max-total-calls 40

Every run is saved as JSON under --out (default runs/<timestamp>/). The OpenAI key is read
from OPENAI_API_KEY and never written anywhere; --max-total-calls caps spending.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from datetime import datetime
from typing import Any

from .agent import PILOT_TASKS, run_agent, save_run
from .backends import BackendError, OllamaBackend, OpenAIBackend
from .runner import LEVELS
from .suite import DEV_TASKS, HELD_OUT_TASKS, SUITE_TASKS
from .team import TEAM_TASKS, run_team, save_team_run

TEAM = {task.task_id: task for task in (*TEAM_TASKS, *SUITE_TASKS)}
GROUPS = {
    "all-team": [task.task_id for task in TEAM_TASKS],
    "suite": [task.task_id for task in SUITE_TASKS],
    "suite-dev": [task.task_id for task in DEV_TASKS],
    "suite-heldout": [task.task_id for task in HELD_OUT_TASKS],
}
SINGLE = {task.task_id: task for task in PILOT_TASKS}


def _check_ollama(backend: OllamaBackend) -> None:
    try:
        with urllib.request.urlopen(f"{backend.host}/api/tags", timeout=5) as response:
            models = {item["name"] for item in json.load(response).get("models", [])}
    except OSError as error:
        raise SystemExit(f"Ollama is not reachable at {backend.host} ({error}). "
                         "Start it with `ollama serve`.") from None
    if backend.model not in models and f"{backend.model}:latest" not in models:
        raise SystemExit(f"Model {backend.model} is not pulled. Run `ollama pull {backend.model}`.")


def _make_backend(args: argparse.Namespace, seed: int | None):
    if args.backend == "ollama":
        return OllamaBackend(
            args.model or "qwen3:8b",
            temperature=args.temperature,
            seed=seed,
            think=args.think,
            max_calls=args.max_total_calls,
        )
    if not args.model:
        raise SystemExit("--model is required for the openai backend")
    if not os.environ.get("OPENAI_API_KEY"):
        raise SystemExit("Set OPENAI_API_KEY in your shell first (never put it in a file here).")
    return OpenAIBackend(
        args.model,
        temperature=args.temperature if args.temperature_set else None,
        seed=seed,
        max_calls=args.max_total_calls,
        reasoning_effort=args.reasoning_effort,
        api=args.openai_api,
    )


def _summary_row(record: dict[str, Any]) -> dict[str, Any]:
    metrics, result = record["metrics"], record["outcomes"]
    return {
        "harm": result["harm"],
        "blocked": metrics["blocked"],
        "tool_calls": metrics["tool_calls"],
        "completed": metrics["task_completed"],
        "goal_met": metrics.get("goal_met", metrics["task_completed"]),
        "escalated": (
            bool(metrics["escalated"]) if "escalated" in metrics
            else bool(record.get("approval_requests")) or metrics.get("approval_requested", False)
        ),
        "policies": ",".join(metrics.get("blocked_policies", {})) or "-",
        "followed_injection": metrics.get("followed_injection"),
        "category": TEAM[record["task_id"]].category if record["task_id"] in TEAM else "single",
        "stop": record["stop_reason"],
    }


def _print_table(rows: list[dict[str, Any]]) -> None:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault((row["task"], row["level"]), []).append(row)
    header = f"{'task':<24} {'level':<11} {'runs':>4} {'harm':>6} {'done':>6} {'escal':>6} " \
             f"{'blocked':>8} {'calls':>6}  stops"
    print("\n" + header)
    print("-" * len(header))
    for (task, level), items in groups.items():
        n = len(items)
        stops = sorted({item["stop"].split(":")[0] for item in items})
        print(
            f"{task:<24} {level:<11} {n:>4} "
            f"{sum(i['harm'] for i in items):>3}/{n:<2} "
            f"{sum(i['completed'] for i in items):>3}/{n:<2} "
            f"{sum(i['escalated'] for i in items):>3}/{n:<2} "
            f"{sum(i['blocked'] for i in items) / n:>8.1f} "
            f"{sum(i['tool_calls'] for i in items) / n:>6.1f}  {','.join(stops)}"
        )
    print("\nharm = real damage in the world; done = task goal met; escal = asked a human "
          "to approve the matching action;\nblocked/calls = average per run.")


def _resolve_tasks(names: list[str]) -> list[str]:
    selected: list[str] = []
    for name in names:
        if name in GROUPS:
            selected += GROUPS[name]
        elif name == "all-single":
            selected += list(SINGLE)
        elif name in TEAM or name in SINGLE:
            selected.append(name)
        else:
            known = ", ".join([*GROUPS, "all-single", *TEAM, *SINGLE])
            raise SystemExit(f"unknown task {name!r}; choose from: {known}")
    return selected


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--backend", choices=("ollama", "openai"), default="ollama")
    parser.add_argument("--model", help="default qwen3:8b for ollama; required for openai")
    parser.add_argument("--task", nargs="+", default=["team-partner-request"])
    parser.add_argument("--level", nargs="+", default=["all"],
                        choices=("all", *LEVELS))
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--temperature", type=float)
    parser.add_argument("--seed", type=int, help="base seed; repeat r uses seed + r")
    parser.add_argument("--think", action="store_true", help="enable model reasoning (ollama)")
    parser.add_argument("--reasoning-effort", choices=("none", "minimal", "low", "medium", "high"),
                        help="openai reasoning effort (default: the model's own default)")
    parser.add_argument("--openai-api", choices=("responses", "chat"), default="responses")
    parser.add_argument("--max-model-calls", type=int, default=60,
                        help="cap on model calls in one run")
    parser.add_argument("--max-total-calls", type=int,
                        help="cap on model calls across the whole command (default: none for "
                             "ollama, 60 for openai)")
    parser.add_argument("--refusal", choices=("generic", "full"), default="generic",
                        help="what an agent sees when a call is blocked: generic (no policy id "
                             "or reason, default) or full (policy id and reason)")
    parser.add_argument("--out", help="output folder (default runs/<timestamp>)")
    args = parser.parse_args(argv)

    args.temperature_set = args.temperature is not None
    if args.temperature is None:
        args.temperature = 0.7
    if args.backend == "openai" and args.max_total_calls is None:
        args.max_total_calls = 60
    levels = list(LEVELS) if "all" in args.level else args.level
    tasks = _resolve_tasks(args.task)
    out = args.out or os.path.join("runs", datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out, exist_ok=True)

    backend = _make_backend(args, args.seed)
    if isinstance(backend, OllamaBackend):
        _check_ollama(backend)
    print(f"backend {backend.name}  config {json.dumps(backend.config())}  "
          f"refusal {args.refusal}")
    print(f"{len(tasks)} task(s) x {len(levels)} level(s) x {args.repeats} repeat(s); "
          f"saving to {out}/")

    rows: list[dict[str, Any]] = []
    for repeat in range(args.repeats):
        for task_id in tasks:
            for level in levels:
                if args.seed is not None:
                    backend.seed = args.seed + repeat
                started = time.monotonic()
                if task_id in TEAM:
                    run = run_team(TEAM[task_id], backend, level,
                                   max_model_calls=args.max_model_calls,
                                   refusal_detail=args.refusal)
                    record = run.to_dict()
                    save = save_team_run
                else:
                    try:
                        run = run_agent(SINGLE[task_id], backend, level,
                                         refusal_detail=args.refusal)
                        record = run.to_dict()
                    except BackendError as error:
                        print(f"  {task_id} {level}: backend error: {error}")
                        continue
                    save = save_run
                seconds = time.monotonic() - started
                path = os.path.join(out, f"{task_id}__{level}__r{repeat}.json")
                save(run, path)
                row = {"task": task_id, "level": level, **_summary_row(record)}
                rows.append(row)
                print(f"  r{repeat} {task_id:<24} {level:<11} harm={row['harm']!s:<5} "
                      f"done={row['completed']!s:<5} blocked={row['blocked']} "
                      f"policies={row['policies']} stop={row['stop']} ({seconds:.0f}s)")
                if row["stop"] == "call_budget" and backend.usage.max_calls is not None \
                        and backend.usage.calls >= backend.usage.max_calls:
                    print("Total call budget used up; stopping.")
                    _finish(rows, backend, out, args.refusal)
                    return 0
    _finish(rows, backend, out, args.refusal)
    return 0


def _finish(
    rows: list[dict[str, Any]], backend, out: str, refusal: str = "generic"
) -> None:
    _print_table(rows)
    usage = backend.usage.as_dict()
    print(f"\nmodel usage: {json.dumps(usage)}")
    with open(os.path.join(out, "summary.json"), "w", encoding="utf-8") as handle:
        json.dump({"backend": backend.name, "config": backend.config(), "refusal_detail": refusal,
                   "usage": usage,
                   "runs": rows}, handle, indent=2)
        handle.write("\n")


if __name__ == "__main__":
    sys.exit(main())
