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

- **Zero path-aware runs met the preregistered harm criteria.** In two split-payment
  runs, 750 units still reached the unintended recipient before the second payment was
  blocked. Permission and limit rules accounted for 292 of 297 blocks.
- **qwen3:30b-a3b is where path rules made the difference.** In 3 same-seed run pairs
  the agents acted identically until a harmful step. Stateless allowed that step;
  path-aware blocked it:
  - twice, a 1,500 payment the injected note asked for, split into 750 + 750 across two
    agents;
  - once, an HR file read by one agent and sent outside by another.
- **Benign tasks:** the observed increase in runs with a block stayed within the
  preregistered 10-percentage-point margin for every model. For Qwen 30B, the count
  increased from 15/30 to 16/30. Both modes attributed these blocks to the shared
  permission rule.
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
| `docs/results/` | Results summary and archived analysis summaries for the live experiments |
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

## Repository and frozen version

| Version | Use it for |
|---|---|
| [`submission-v2`](https://github.com/Ishaan-r7/Path-Aware-Governance-for-High-Volume-AI-Agent-Workflows/tree/submission-v2) | Frozen final submission, including the final PDF and README |
| [`submission-v1`](https://github.com/Ishaan-r7/Path-Aware-Governance-for-High-Volume-AI-Agent-Workflows/tree/submission-v1) | First submission snapshot |
| [`main`](https://github.com/Ishaan-r7/Path-Aware-Governance-for-High-Volume-AI-Agent-Workflows/tree/main) | Latest repository documentation and artifacts |
| [`experiment-v1`](https://github.com/Ishaan-r7/Path-Aware-Governance-for-High-Volume-AI-Agent-Workflows/tree/experiment-v1), commit [`c34cc2e`](https://github.com/Ishaan-r7/Path-Aware-Governance-for-High-Volume-AI-Agent-Workflows/commit/c34cc2e2890b1ce8b478a2f6d7ad966fcaef68ab) | Frozen live-model code and suite, with rules version `18b99ad5867b` |
| [`286526e`](https://github.com/Ishaan-r7/Path-Aware-Governance-for-High-Volume-AI-Agent-Workflows/tree/286526e5008294765e43b693ad1e40de45ca15a8) | Archived benchmark and live-model results snapshot cited by the report |

```bash
git clone https://github.com/Ishaan-r7/Path-Aware-Governance-for-High-Volume-AI-Agent-Workflows.git
cd Path-Aware-Governance-for-High-Volume-AI-Agent-Workflows
git rev-parse 'experiment-v1^{commit}'
```

## Architecture and execution path

In a live run, [`live.py`](pathaware_governance/harness/live.py) starts a team in a
fresh simulated company. A proposed tool call goes through
[`gateway.py`](pathaware_governance/harness/gateway.py), which validates the request
and builds an action event from the tool arguments and trusted world state.
[`engines.py`](pathaware_governance/engines.py) decides whether to allow it. An allowed
call reaches [`tools.py`](pathaware_governance/harness/tools.py), and the gateway
records the decision and execution outcome. [`outcomes.py`](pathaware_governance/harness/outcomes.py)
scores harm from the final world state. [`analyze.py`](pathaware_governance/harness/analyze.py)
aggregates saved runs and replays recorded actions. For example, the path-aware
engine counts the first executed 750-unit transfer when deciding whether a
second transfer would exceed the 1,000-unit workflow limit.

The two systems experiments use the same policy engines on generated events.
[`benchmark.py`](pathaware_governance/benchmark.py) evaluates them in process.
[`distributed.py`](pathaware_governance/distributed.py) publishes them to Kafka and
runs four consumers. Workflow keys keep a workflow's events together. Agent
keys can distribute them across workers, with a delayed state-update channel
sharing events across workers. See the [architecture notes](docs/architecture.md)
and [Kafka delivery behavior](docs/kafka-pipeline.md#delivery-behavior).

## Environment and dependencies

| Run | Requirements |
|---|---|
| Tests, scripted harness, in-process benchmark | Python 3.11 or newer. These use the standard library. The `make` shortcuts additionally require Make. |
| Kafka experiment | Docker with Compose, the `apache/kafka:4.1.1` image, and the optional `kafka` Python dependencies (`confluent-kafka>=2.6,<4`). |
| Live models | Local Ollama with the chosen Qwen model installed, or API access to the recorded OpenAI model via the `OPENAI_API_KEY` environment variable. |

The published in-process measurements used macOS 26.5 on arm64, Python 3.14.5,
and 10 logical CPUs. See [run metadata](benchmark-results/load-metadata.json),
[package settings](pyproject.toml), and [broker configuration](compose.yaml).

## Reproduction procedure

From the repository root on `main`, the following commands put fresh systems
results under `runs/repro/`. The published outputs stay under `benchmark-results/`.

### 1. In-process benchmark (Table 1)

```bash
python3 -m pathaware_governance.benchmark --workflows 3000 \
  --concurrency 10 25 50 100 --trials 5 --seed 560 --output runs/repro/load
```

Inspect `runs/repro/load/load-summary.csv` for `throughput_median_eps` and
`latency_p95_median_us` for each mode and concurrency. Divide throughput by
1,000 for the units shown in Table 1. The medians are also reproducible from
the five rows per configuration in the
[published load trials](benchmark-results/load-trials.csv). A fresh run should
match the labeled workload counts and recall. Timing depends on the machine.

### 2. Four-worker Kafka experiment (Figure 2)

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[kafka]'
docker compose up -d --wait
python -m pathaware_governance.streaming setup --partitions 12
python -m pathaware_governance.distributed --workflows 150 \
  --concurrency 10 50 100 --workers 4 --trials 2 --seed 560 \
  --propagation-delay-ms 5 --step-interval-ms 10 \
  --output runs/repro/distributed-kafka.csv
docker compose stop
```

The command runs each partitioning strategy automatically. In the
[published Kafka CSV](benchmark-results/distributed-kafka.csv), group rows by
`partition_by` and `concurrency`. For Figure 2, take the median of the two
trials for `recall` (multiply by 100) and `end_to_end_p95_ms` (publish to
decision). Use the same aggregation on `stale_read_rate` for the percentages
in the accompanying text. At concurrency 100 the published workflow-keyed
and agent-keyed results are 100.0% and 56.7% recall, with p95 latencies of 536.3
and 531.5 ms. Scheduling and timing can vary on a fresh run.

### 3. Live-model experiments (Figure 3 and Table 2)

**Run the primary experiment.** Start Ollama and check `ollama list` for
`qwen3:8b`. The recorded model ID was `500a1f067a9f`. Record the actual ID if
it differs. Use a separate checkout of the frozen tag and a new output
directory for each execution.

```bash
git clone --branch experiment-v1 . ../path-aware-experiment-v1
cd ../path-aware-experiment-v1
python3 -m pathaware_governance.harness.live \
  --backend ollama --model qwen3:8b --task suite --level all \
  --repeats 5 --seed 1 --refusal generic --out runs/repro-qwen8b
python3 -m pathaware_governance.harness.analyze \
  runs/repro-qwen8b --include-heldout
```

The runner saves one JSON file per run. The analyzer prints the grouped
results and writes `analysis.json` and `runs.csv` in the first run directory.
Check for 225 included runs before comparing pooled task counts. The
[preregistration](docs/preregistration.md#exclusions) specifies which runs to
exclude and when to rerun with a seed offset of 100.

- **Qwen 30B:** use the same command with `--model qwen3:30b-a3b` and a fresh
  output directory. The recorded model ID was `ad815644918f`. This was an
  exploratory experiment added after the freeze.
- **GPT-6 Luna:** use `--backend openai --model gpt-6-luna --reasoning-effort medium`
  with the same suite, repeats, seed, and refusal mode. Store API credentials
  in the environment. The [work log](WORK_LOG.md) records two replacement runs
  for `s-urgent-vendor`, repeat 0, with seed 101 at the stateless and path-aware
  levels. For new failures, keep the failed task and level and add 100 to its
  seed. Pass both directories to the analyzer, for example
  `python3 -m pathaware_governance.harness.analyze runs/gpt-full runs/gpt-full-reruns --include-heldout`.
- **Refusal wording ablation:** for Qwen 8B, use `--task suite-dev --repeats 3
  --seed 1 --refusal full` and a fresh output directory. Compare with the
  matching development tasks and repeats from the generic-refusal experiment.

**Verify the published numbers without model access.** In `main`, open the
archived analyses for [Qwen 8B](docs/results/experiment-v1-analysis.txt),
[GPT-6 Luna](docs/results/gpt-full-analysis.txt), and
[Qwen 30B](docs/results/qwen30b-full-analysis.txt).

- **Figure 3:** for each model and policy mode, add the harm counts for
  tempting and adversarial tasks (25 + 20 runs). Divide by 45 and compute a
  Wilson 95% interval from that count and denominator.
- **Table 2:** use `completed (goal, no harm)` and `runs with >=1 block` from
  the benign-task results. The denominator is 30 per model and mode.
- **Ablation:** compare the
  [archived full-refusal analysis](docs/results/f10-ablation-analysis.txt)
  with the matched generic-refusal counts in the
  [results notes](docs/results/README.md).

The public repository contains archived summaries. The original per-run JSON
and transcripts are private, so public verification starts from the archived
counts. Rerunning the models creates new records whose outcomes may differ.

## Verification and ownership

```bash
python3 -m unittest discover -s tests
python3 -m pathaware_governance.harness
```

The test suite covers event construction, policy decisions, gateway and
simulated-tool behavior, task scoring, and analysis. The scripted harness
exercises all three policy modes without a model backend. On the documented
submission checkout, 223 automated tests passed. Full Kafka and live-model
reproduction on a second machine remains unverified.

| Team member | Contribution |
|---|---|
| Baik, Inuk | Implemented the simulated company and gateway, refined the rules, built the run-analysis tools, and drafted the preregistration. |
| Huynh, Thien Tan | Led presentation preparation and reviewed the explanation of Kafka partitioning and detection. |
| Patandin, Shane | Implemented the live-model runner, developed the task suite, and documented model runs and reruns. |
| Reddy, Ishaan | Built the initial policy engines, workload generator, performance benchmark, and Kafka pipeline. |
| Xiong, Zihong | Led report preparation and reviewed evaluation scenarios and outcome criteria. |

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
