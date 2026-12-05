# Reliable Agents for Multi-Step Scientific Analysis: BioMysteryBench

Can hypothesis-driven investigation make AI agents accurate and consistent on scientific
analyses that take many dependent steps, from raw data to a final answer? This project studies
that question on [BioMysteryBench](https://www.anthropic.com/research/Evaluating-Claude-For-Bioinformatics-With-BioMysteryBench)
by adapting [SHELDON](https://github.com/stanford-oval/sheldon), a hypothesis-driven scientific
reasoning agent, to multi-step bioinformatics analysis in a sandboxed computing environment.

In these analyses, early errors carry into later steps, and several analysis paths are often
plausible at each step. General coding agents follow a single line of analysis in a growing
context, and rarely revisit alternatives once an early choice is made. SHELDON instead keeps a
set of competing hypotheses, gathers observations that tell them apart, and records which
observations support or refute each one.

The repository has two parts:

- **Adapted SHELDON**, the main contribution: SHELDON with four adaptations for multi-step
  analysis, switched on together with `agent.adaptations: [all]` (see [Adapted SHELDON](#adapted-sheldon)).
  - `early_stop`: end the run once the case is closed.
  - `coordinated_tests`: a round's tests build on shared findings and stay out of each other's way.
  - `routed_calls`: a stronger model writes the first hypotheses and the final answer; a
    cheaper model does the testing.
  - `plan_keeps_question`: every stage works on the question that was asked.
- **`bmbench`**, the evaluation harness the experiments are built on. It runs the coding-agent
  baselines (the Claude Code and Codex CLIs), SHELDON unmodified, and adapted SHELDON under the
  same sandbox, prompt, judge and metrics. It makes several attempts at each problem and
  measures **accuracy** and **consistency** across attempts.

BioMysteryBench problems are written by bioinformatics experts. Metadata was removed from real
datasets, and the agent must recover it through analysis, e.g. "Which gene was knocked out in
these RNA-seq samples?". The answers are short, but reaching them takes many analysis steps.

| Dataset | Problems | Access |
|---|---|---|
| preview | 5 | public |
| mini | 10: the 5 preview problems and 5 more from full; 5 human-solvable, 5 human-hard | gated (drawn from full) |
| heldout | 6 more from full, none of them in mini; 3 human-solvable, 3 human-hard | gated (drawn from full) |
| full | 90 (155 GB zipped) | gated on Hugging Face |

`mini` and `heldout` are our own selections (listed in `bmbench/dataset.py`). We developed the
adaptations and ran our experiments on `mini`; `heldout` is a held-out set, for checking that the
adaptations carry over to problems they were not developed on.

**Terms:** a *problem* is one BioMysteryBench item (its question plus its data); an *attempt* is
one independent run of an agent on a problem, in a fresh sandbox.

## Setup

| Part | Setting |
|---|---|
| Agents | Each runs headless and unchanged (except adapted SHELDON), with its own tools, context management and subagents, and web search off (internet only through the agents' own commands). **Claude Code:** `claude-opus-5-5`, effort `high`, on a Claude subscription. **Codex:** `gpt-6.1-sol`, effort `high`, through the LiteLLM proxy. **SHELDON:** `gpt-6-luna`, effort `high`, through the LiteLLM proxy, 3 rounds (details in [SHELDON](#sheldon)). **Adapted SHELDON:** the same, with the adaptations on ([Adapted SHELDON](#adapted-sheldon)). |
| Sandbox | A fresh Docker container per attempt, with standard bioinformatics tools (samtools, BLAST+, HOMER, DESeq2, scanpy, …). The agent can install more with conda or pip. Only the problem's data is mounted; the answer key never is. |
| Network | Through a proxy that only allows the problem's listed sites (NCBI, Ensembl, UCSC, conda, PyPI, …) and the model API. |
| Limits | 1 hour, 4 CPUs and 3.5 GB RAM per attempt, on every dataset. At the time limit the agent's running work is stopped, and it then has up to 5 minutes to give its best answer (one resumed turn for Claude Code and Codex; SHELDON's own finalize stage). A command that runs out of memory is killed, not the agent, which sees the error and carries on. If the agent process itself is killed for memory, the attempt ends there and is scored incorrect (*out of memory*). |
| Attempts | 3 per problem, and 2 attempts run at a time (`concurrency: 2`). Attempts run problem by problem: each problem's data is downloaded before its first attempt and deleted after its last. |
| Grading | One judge for every agent: Opus 5.5 at effort `medium`, run as `claude -p` on the Claude subscription. It checks (1) the answer against the answer key and (2) the trajectory for cheating, i.e. looking up the source dataset (GEO/SRA accessions, the original paper). An attempt scores 1 only if it is correct and did not cheat. |

## Metrics

Each problem weighs the same. With *n* attempts per problem (default 3):

| | Metric | Meaning |
|---|---|---|
| Accuracy | **accuracy** | share of correct attempts, averaged over problems |
| | **pass@n** | share of problems solved in at least one attempt |
| Consistency | **pass^n** | share of problems solved in every attempt |
| | **answer agreement** | share of a problem's attempts that give its most common answer, right or wrong |
| | **correct-attempts histogram** | how many problems were solved 3/3, 2/3, 1/3, 0/3 |
| Cost | **mean cost, mean time** | per attempt; cost is an API-price estimate |

The report also lists the attempts that timed out, ran out of memory, or were flagged for cheating. All metrics are
given overall and split into human-solvable and human-hard problems.

## Usage

### Install

You need Docker (Docker Desktop on macOS) and [uv](https://docs.astral.sh/uv/), and these keys
in `.env`:

- `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`) or `ANTHROPIC_API_KEY`, for Claude Code and the judge
- `LITELLM_BASE_URL` and `LITELLM_API_KEY`, for Codex and SHELDON
- `HF_TOKEN`, for `mini`, `heldout` and `full` (accept the full set's terms on Hugging Face first)

```bash
uv sync                    # install
cp .env.example .env       # then fill in the keys
uv run bmbench build       # build the sandbox and proxy images (once)

uv run bmbench doctor --auth-check -c configs/claude_code.yaml   # check Docker, keys, judge, data, network for Claude Code
uv run bmbench doctor --auth-check -c configs/codex.yaml         # the same for Codex
uv run bmbench doctor --auth-check -c configs/sheldon.yaml       # the same for SHELDON (+ an offline selftest)
```

### Run

```bash
# each agent on dataset mini (10 problems × 3 attempts)
uv run bmbench run -c configs/claude_code.yaml                               # Claude Code
uv run bmbench run -c configs/codex.yaml                                     # Codex
uv run bmbench run -c configs/sheldon.yaml                                   # SHELDON
uv run bmbench run -c configs/sheldon.yaml --set 'agent.adaptations=[all]'   # adapted SHELDON

# adapted SHELDON on dataset heldout (6 problems × 3 attempts)
uv run bmbench run -c configs/sheldon.yaml --set 'agent.adaptations=[all]' --set dataset.name=heldout

# adapted SHELDON, one attempt at one question (e.g., hb002)
uv run bmbench run -c configs/sheldon.yaml --set 'agent.adaptations=[all]' --set 'dataset.problem_ids=[hb002]' --set n_attempts=1

uv run bmbench grade -r runs/<run_name> --regrade --set grader.model=<model>   # re-grade a finished run
```

Each attempt is graded as soon as it finishes. Re-running the same command skips finished
attempts, so a run stopped by a usage limit resumes when run again later.

### Configs

`<config>` is any file in `configs/`, one per agent: `claude_code.yaml`, `codex.yaml`,
`sheldon.yaml`. Each is a YAML file that controls the settings of the experiments on that
agent; a field it leaves out takes its default from `bmbench/config.py`. Any field can be set
on the command line with `--set key=value`, which wins over the file. Some of the keys:

| Key | Sets | In the configs |
|---|---|---|
| `dataset.name` | the dataset: `preview`, `mini`, `heldout` or `full` | `mini` |
| `dataset.problem_ids` | the problems to run, e.g. `[hb002,hb024]` | every problem in the dataset |
| `n_attempts` | attempts per problem | 3 |
| `concurrency` | attempts run at once; raise it only if Docker has CPUs and memory for that many × the per-attempt limits | 2 |
| `agent.model`, `agent.effort` | the agent's model and reasoning effort | see [Setup](#setup) |
| `agent.adaptations` | SHELDON only: our changes by name, or `[all]` (see [Adapted SHELDON](#adapted-sheldon)) | `[]` |
| `sandbox.timeout_s` | the time limit per attempt, in seconds | 3600 |
| `grader.model`, `grader.effort` | the judge's model and effort | `claude-opus-5-5`, `medium` |
| `run_name` | the run folder's name | built from the settings ([Read a run](#read-a-run)) |

```bash
uv run bmbench run -c <config> --set agent.model=<model> --set agent.effort=<effort>             # another agent model / effort
uv run bmbench run -c <config> --set dataset.name=full                                           # another dataset
uv run bmbench run -c <config> --set grader.model=<model>                                        # another judge
uv run bmbench run -c <config> --set 'dataset.problem_ids=[hb024]' --set sandbox.timeout_s=7200  # hb024 with a 2-hour limit
```

The agent model must be one its CLI can use: Claude models for Claude Code, models served by
the LiteLLM proxy for Codex and SHELDON. A `claude-*` judge runs on the Claude subscription; any
other judge goes through LiteLLM. The judge is not part of the run name, so the report's setup
line states which judge graded the run.

### Read a run

A run writes to `runs/<run_name>/`. The run name is built from the settings,
`<dataset>_<agent>_<model>_<effort>_timeout-<limit>_<n>-attempts`, e.g.
`mini_codex_gpt-6-1-sol_high_timeout-1h_3-attempts`. SHELDON's names add its round budget and
any adaptations after it: `mini_sheldon_gpt-6-luna_high_3-rounds_early-stop_timeout-1h_3-attempts`.

```bash
uv run bmbench report -r runs/<run_name>                 # print the report
uv run bmbench show   -r runs/<run_name> <problem> <k>   # one attempt (--full: whole transcript)
```

| File | Content |
|---|---|
| `report.md` | setup, summary table, one row per problem |
| `metrics.json`, `attempts.csv` | all metrics; one row per attempt |
| `problems/<problem>/prompt.md` | the prompt, shared by all attempts at the problem |
| `problems/<problem>/attempt-<k>/` | one attempt: transcript, raw agent output, the agent's own session log, result, grade, network log, `workspace_files.tsv` |

**Storage.** To analyze the data, agents often download large files, such as reference genomes
and databases (several GB in some attempts). These only serve to reach the answer, so each
attempt's workspace is deleted when the attempt ends; `workspace_files.tsv` keeps the name and
size of every file it held. Every command the agent ran and every output it saw stay in the
transcript. To keep the complete workspace, add `--set sandbox.keep_workspace=true`.

## SHELDON

[SHELDON](https://github.com/stanford-oval/sheldon) keeps a set of competing hypotheses, gathers
observations that tell them apart, and records which observations support or refute each. It runs
here **unmodified**: the sandbox image installs it verbatim, with the dependency
versions of its own `uv.lock`, in a venv the agent cannot edit. No SHELDON file is changed; three pieces sit around it, in
`bmbench/agents/sheldon_runtime/bmb_sheldon/`:

| Piece | What it does |
|---|---|
| `benchmark.py` | BioMysteryBench as a SHELDON benchmark. The task statement is `prompts/problem.md`, the same text the other agents get; the answer key never enters the sandbox. No benchmark tools: SHELDON's generic `run_shell`, opening in `/workspace`, is the only tool. |
| `transport.py` | SHELDON's model calls over the OpenAI **Responses API**. Its built-in backend uses Chat Completions and sends no reasoning effort, and the proxy refuses GPT-6 tool calls with a reasoning effort on that route. Every call streams, sends `reasoning.effort`, and replays the previous turns' reasoning items. Only the transport changes. |
| `driver.py` | What the sandbox runs (`python -m bmb_sheldon.driver`): one attempt through SHELDON's own `run_experiment`, the time limit, and a result line. |

SHELDON runs **inside the per-attempt container** like the CLI agents, so it gets the same files,
proxy allowlist (its own model calls too), CPU and memory limits, and out-of-memory protection.

**Settings** (`agent.sheldon` in `configs/sheldon.yaml`, SHELDON's own config fields):

| Setting | Value | Why |
|---|---|---|
| model, effort | `gpt-6-luna`, `high` | every stage, reasoning and coding |
| mode | `session` | one conversation per round for the deciding stages; what SHELDON's own experiment configs use |
| rounds | 3 (`max_rounds`, `rounds`) | the round budget; no call or cost cap (SHELDON's default 40 calls / $1 would end it in round 1) |
| hypotheses tested at once | ≤ 3 (`candidate_analysis_concurrent: true`, `n_initial: 3`, `select_k: 3`) | parallel tests in one container, as SHELDON is designed, capped |
| tools | `run_shell` in `/workspace` (600 s per command) | SHELDON's web tools are Anthropic-only; web search is off for every agent |
| output tokens | 16,000 per call (SHELDON's default; includes reasoning) | |
| cache | off | repeated attempts must be independent |

**At the time limit** SHELDON's own budget stops new stages, the driver kills the commands it has
running (and any it starts after), and SHELDON's finalize stage gives the answer from what it has
gathered, within the 5-minute closing window. Its answer is finalize's structured `answer` field (the text in
answer tags if it has them).

**Outputs:** `transcript.md` is organised by round and stage (plan; per round the hypotheses
proposed, each hypothesis's tests with their commands and outputs, the comparative analysis, the
keep/refine/shelve decisions; finalize; the final hypotheses and observations). `trajectory.json`
holds every shell command with its output, for the cheating audit. `result.json` adds a `sheldon`
block: rounds, stop reason, hypotheses and observations, whether the time limit was hit, how many
commands repeated earlier work, and what each adaptation did. SHELDON's own records (trace with every prompt, retrievals) are in
`agent_session/sheldon/runs/`, the trace gzipped.

### Adapted SHELDON

Our changes to SHELDON, each switched on by name in `agent.adaptations`. With none on (`[]`,
as in `configs/sheldon.yaml`) SHELDON runs unmodified, as above. With any on, the driver runs
`bmb_sheldon/adapted/`: SHELDON's own run loop with a marked hook for `early_stop` and
`plan_keeps_question` (a test keeps the copy equal to SHELDON's), plus wrappers for
`coordinated_tests` and `routed_calls`. `[all]` turns on every adaptation, which is the adapted
SHELDON. The run name lists what is on.

```bash
uv run bmbench run -c configs/sheldon.yaml --set 'agent.adaptations=[early_stop]'  # one adaptation
uv run bmbench run -c configs/sheldon.yaml --set 'agent.adaptations=[all]'         # the adapted SHELDON
```

| Adaptation | What it does |
|---|---|
| `early_stop` | Ends the run after a round early, before the round cap, once the case is closed; SHELDON's finalize then writes the answer as usual (stop reason `settled`). After each round but the last, one tool-less call reads the record, and fixed rules decide from SHELDON's own verdicts. The run stops only if: **1.** the lead gives a specific answer to the whole question; **2.** it has at least one supporting and no refuting observation; **3.** there is at least one rival hypothesis, and each rival has more refuting than supporting observations; **4.** no untested rival answer or open issue is left. Two kinds of issue do not count: a further check of a rival that condition 3 already rules out, and a caveat, a general limit of the evidence that points to no other answer. |
| `coordinated_tests` | The tests of a round build on what the attempt already has and work around each other, instead of each rereading SHELDON's raw log, downloading again what another test already has, and holding up the round. **Brief:** each test's prompt ends with the observations so far (with retrieval ids and verdicts), the downloads and lookups already made (retrieval id, URL, outcome, files written), the input files, and the files earlier stages and tests wrote. **Ids:** each command's result starts with its retrieval id (`[r57]`), so a test can cite it directly. **Folders:** each test's shell opens in its own folder (`/workspace/tests/r<round>-<hypothesis>`). **Grace window:** once every other test of the round has finished and 7 minutes have passed, each new command result the last test receives reminds it that the round is waiting and asks it to finish its current check and submit. It is a reminder only; nothing is stopped. |
| `routed_calls` | Sends the calls where model knowledge matters most to a stronger model (`routed_model`, default `gpt-6.1-sol`); every other call, including all testing, stays on `agent.model`. **Round 1's explore** writes the first hypotheses, which set what the whole run tests, so a stronger model there starts the run from better candidates. **Finalize** weighs all the evidence into one answer, where a stronger model judges better between rival readings. A wrapper on the run's LLM sets `model=` on calls tagged `session.explore` in the routed rounds and on calls tagged `finalize`. SHELDON `params`: `routed_model`; `routed_explore_rounds` (default `[1]`), the rounds whose explore is routed; `routed_finalize` (default true), whether finalize is routed. When a conversation moves to another model, earlier replies are replayed without their encrypted reasoning. |
| `plan_keeps_question` | SHELDON's plan splits the statement into `situation`, which every stage before finalize sees, and `deliverable`, which only finalize sees. It accepts any split with a long enough `situation`, so the question itself can end up in `deliverable`, and the run then investigates without knowing what was asked. After plan, a fixed check (no model call) looks for each question sentence of the statement's `## Question` section in `situation`. If one is missing, `situation` becomes the whole statement and `deliverable` is emptied, SHELDON's own fallback for a rejected plan. |

## Repository layout

```
bmbench/            the harness
  cli.py              commands: prepare, problems, build, doctor, run, grade, report, show, clean
  config.py           run configuration (YAML + --set overrides)
  dataset.py          download and load BioMysteryBench (preview, mini, heldout, full)
  sandbox.py          Docker container, network and proxy per attempt
  agents/             agent adapters (claude_code.py, codex.py, sheldon.py)
    sheldon_runtime/    bmb_sheldon: SHELDON's benchmark adapter, transport and driver (runs in the sandbox);
                        adapted/: the adaptations
  runner.py           runs the attempts
  trajectory.py       parses the agent's output into steps and transcripts
  grader.py           the judge: answer check and cheating audit
  metrics.py, report.py
configs/            run settings, one file per agent (claude_code.yaml, codex.yaml, sheldon.yaml)
prompts/            problem prompt, timeout and nudge messages, judge prompts
docker/             sandbox image (tools, Claude Code, Codex, SHELDON) and proxy image
tests/              unit tests (uv run --group dev --group sheldon pytest)
data/, runs/        downloaded benchmark and run outputs (not in git)
```

## Data terms

BioMysteryBench is CC-BY-4.0 and for **evaluation only**: do not use it to train, fine-tune or
distill models. The answer key stays in `data/` on the host and is never given to an agent.
