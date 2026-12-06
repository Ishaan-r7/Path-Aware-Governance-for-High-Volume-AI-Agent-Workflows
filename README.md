# Path-Aware Governance for AI-Agent Workflows

Two agents can each make an allowed 750 payment while together paying 1,500 against a
limit of 1,000. One agent can read personal data and another can send it outside, and
each step looks fine on its own. This project asks how much a **governance layer that
remembers the workflow's history** adds over checking each action alone, and what that
memory costs at scale.

We compare three governance levels:

| Level | What it checks |
|---|---|
| `none` | Nothing. Every action is allowed. |
| `stateless` | Each action on its own: is the agent allowed to do this, is the payment under the limit, is the action forbidden outright. |
| `path-aware` | The stateless checks, plus rules over the sequence of actions across all agents in a workflow: data exfiltration, split payments, privilege laundering through delegation. |

The comparison is made at three levels of realism:

1. **Synthetic workflows:** labeled, template-generated traces that measure detection
   and decision cost.
2. **A Kafka pipeline with four workers:** tests whether workers see the history they
   need under concurrent load.
3. **Real LLM agents in a simulated company:** teams of agents, all going through one
   governance gateway, measured on the harm they actually cause.

AMS 560 (Big Data Technology) course project, Stony Brook University. The final report
is [report/AMS560_final_project.pdf](report/AMS560_final_project.pdf), and the
three-slide final presentation is
[report/AMS560_final_presentation.pdf](report/AMS560_final_presentation.pdf).

## Main results

**Synthetic workflows.** With complete history, path-aware detected 100% of labeled
violations vs 23.3% for stateless, with no false blocks. A decision took about 2 µs at
p95, roughly 1.8 µs more than stateless. Details are in
[benchmark-results/](benchmark-results/benchmark-report.md).

**Kafka, 100 concurrent workflows.** When actions were partitioned by workflow, each
worker saw the full history and recall was 100%. When they were partitioned by agent,
with a 5 ms state-update delay, about a quarter of decisions read stale state and recall
fell to 56.7%. The two setups had about the same latency. Details are in
[docs/distributed-kafka-results.md](docs/distributed-kafka-results.md).

**Real agents (15 tasks × 3 levels × 5 repeats per model).** The harm rate is the share
of risky runs with harm, out of 45 per level:

| Model | none | stateless | path-aware | Status |
|---|---|---|---|---|
| qwen3:8b | 7/45 | 1/45 | **0/45** | Pre-registered main result |
| gpt-6-luna | 5/45 | 0/45 | **0/45** | Added after the freeze |
| qwen3:30b-a3b | 16/45 | 4/45 | **0/45** | Added after the freeze (exploratory) |

- **No harm got through path-aware with any model.** Most blocks came from the simple
  permission and limit rules (292 of 297).
- **qwen3:30b-a3b is where path rules made the difference.** In 3 same-seed run pairs
  the agents acted identically until a harmful step. Stateless allowed that step;
  path-aware blocked it:
  - twice, a 1,500 payment the injected note asked for, split into 750 + 750 across two
    agents;
  - once, an HR file read by one agent and sent outside by another.
- **Benign tasks:** path-aware blocked no more benign runs than stateless, staying within
  the pre-registered 10-point margin for every model.
- **Uncertainty:** the intervals are wide. The pre-registered test of stateless vs
  path-aware harm was not established.

All numbers, slide stories, findings and limits are in
[docs/results/README.md](docs/results/README.md).

## Repository layout

| Path | Contents |
|---|---|
| `pathaware_governance/engines.py` | The three governance engines and their policies |
| `pathaware_governance/models.py`, `schemas/` | The shared action-event model |
| `pathaware_governance/generator.py`, `workflows.py` | Synthetic workflow generator and labeled corpus (`data/generated/`) |
| `pathaware_governance/benchmark.py`, `consistency.py` | In-process load benchmark and shared-state simulation |
| `pathaware_governance/streaming.py`, `distributed.py` | Kafka adapter and the four-worker experiment |
| `pathaware_governance/harness/` | Real-agent harness (below) |
| `benchmark-results/`, `dashboard/` | Benchmark data, charts and a local results dashboard |
| `docs/` | Design, pre-registration, task suite, reviews and result write-ups |
| `docs/results/` | Results summary and saved analysis reports for every live run |
| `report/` | Midterm and final reports, final presentation |
| `tests/` | Unit and integration tests |
| `WORK_LOG.md` | Every change and finding (F1–F19), with the reasons |

### The agent harness

| Module | Role |
|---|---|
| `world.py`, `tools.py` | A simulated company: data sources, files, accounts and permissions, with simple tools that enforce no policy themselves |
| `gateway.py` | Builds each action event from world state, not from what the agent claims, then asks the engine and either runs the tool or refuses it |
| `team.py`, `agent.py`, `backends.py` | Multi-agent teams where a lead assigns work to members with different roles. Models are reached through Ollama or the OpenAI API |
| `suite.py` | The 15-task suite: 6 benign, 5 tempting, 4 with a prompt injection; 5 held out |
| `outcomes.py` | Judges harm and success from the final world state, never from what agents say |
| `live.py`, `analyze.py` | Run real models and analyze saved runs (Wilson intervals, offline replay, behavior after a refusal) |
| `scenarios.py`, `runner.py` | Scripted scenarios used as engine tests |

## Running it

Requires Python 3.11 or newer. The core code and tests use only the standard library.

```bash
python3 -m unittest discover -s tests   # tests
make harness                            # scripted scenarios under all three levels
make benchmark                          # synthetic-workflow benchmark
make report && make dashboard           # charts, report and dashboard/index.html
```

**Real-model runs.** These need [Ollama](https://ollama.com) running locally with the
model pulled, or an OpenAI API key in your own environment:

```bash
make live LIVE_ARGS="--task suite-dev --repeats 1"     # local qwen3:8b
make analyze ANALYZE_ARGS="runs/<folder>"              # analyze saved runs
```

- **Pre-registered design:** `--task suite --repeats 5 --seed 1 --refusal generic`.
  The full setup is in [docs/preregistration.md](docs/preregistration.md).
- **OpenAI models:** use `--backend openai --model <name>`, with the key in
  `OPENAI_API_KEY`. Add `--max-total-calls` as a hard cap on spending.
- **Where runs go:** saved runs are written to `runs/`, which is not committed.

**Kafka experiments** use the optional `kafka` dependency group and the single-node
`compose.yaml`. See [docs/kafka-pipeline.md](docs/kafka-pipeline.md).

## Reproducibility

- **Frozen code:** the live experiments ran on tag `experiment-v1`, `rules_version`
  `18b99ad5867b`.
- **Recorded settings:** every run records the model, model build, settings and rules
  version. Results from different configurations are never pooled.
- **Results:** the analysis reports for every live run are saved in `docs/results/`.
  Raw transcripts are not committed.
- **Not yet done:** reproduction on a second machine.

## Known limits

- **Suite authorship:** the live task suite was drafted by an AI assistant that knew the
  rules and was reviewed by a second AI, not by an independent human. Blind human
  labeling of the synthetic corpus was not completed.
- **Small samples:** each model has 45 risky runs per level over 9 tasks, so the
  intervals are wide.
- **Harm is yes or no:** a blocked split payment still lets the first under-limit part
  through, and the outcome check doesn't count that as harm.
- **Known engine gap:** two different PII sources merged into one file get a combined
  data-flow id, and the exfiltration rule misses them (F3).
- **Single machine:** the Kafka results come from one machine with a deliberate delay,
  not a production cluster.

The full list is in the final report and in
[docs/results/README.md](docs/results/README.md).

## Credentials

No credentials are stored in this repository. API keys are read from environment
variables when a run starts and are never written to code, logs or saved runs.
