# Running the harness unattended

Overnight during a beamtime, data keeps arriving and nobody is watching. This
is how to set nr-workbench up so a coding harness works the queue by itself,
and how to decide whether you want that.

Read the first section even if you skip the rest. It is the part that explains
why this looks the way it does.

---

## What is and is not automated

nr-workbench does not contain a decision policy, and that is deliberate. We
measured. The reference experiment — `apr2025/cu-thf-expt11`, one week of
expert analysis, 25 fits, 17 findings written down as they happened — was
replayed against every automatic check in this package. Of the 17 findings:

| | Count | Meaning |
|---|---|---|
| Reachable by arithmetic | 1 | A program can find it and say what it means |
| Signal detectable, conclusion not | 5 | A program can point at it; a person says what it is |
| Needs judgement | 11 | No artifact on disk distinguishes the right answer |

Two results from that corpus say the same thing from the other side:

- **χ² ranks it backwards.** Both promoted fits are *worse* in χ² than the best
  fit in their arm (1.285 against 1.193; 1.698 against 1.411). A loop that
  optimises χ² gets both of the decisions that produced the paper wrong.
- **A pinned parameter implies three different correct actions.** In one fit,
  three parameters sat on their bounds. `Ti.rho` at −2.0 is bulk titanium and
  widening it would have destroyed the result — it *was* the result.
  `CuOx.rho` on its floor meant the material assignment was wrong.
  `Cu.roughness` carried no information at all. Nothing in the artifacts tells
  them apart.

So the checks report; the harness decides; you promote. What this package adds
around the harness is three things: **observations** it reads before it starts,
**limits** it cannot talk past, and a **brief** that says what one session is
for.

nr-workbench does not start the session. Its commands answer whoever asks, a
person or a program, and everything a session needs to be told, and held to, is
in what they print.

---

> **Want the walkthrough instead?**
> [docs/getting-started-with-agent.md](getting-started-with-agent.md) does the
> setup step by step on real data, for one sample.
> This page is the reference.

## Setting it up

### 1. Scaffold or upgrade the project

```bash
nrw init            # in an existing project, this is safe and idempotent
```

That writes `.claude/settings.json`, which is where the limits live. A project
scaffolded before this existed will not have it; `nrw init` adds it without
touching anything you have edited. To see that the limits answer:

```bash
nrw agent guard --command "nrw promote abc123 --reason test"     # refused
```

The session itself needs a coding harness: Claude Code or OpenCode (see
[Choosing an assistant](#choosing-an-assistant)).

### 2. Say what you want fitted

An unattended session reads `## Fits to perform` in the sample's `sample.md`
and does that and nothing else. **With that section empty, `nrw agent brief`
refuses to describe a session, so none starts.** This is the most important line in the design: an agent
that chooses for itself what is interesting is the failure everything else is
arranged against, and the only reliable place to stop it is before it begins.

Write it in words, not in spec syntax:

```markdown
## Fits to perform

Co-refine the two OCV states with the tNR run measured between them. The Cu
layer should thicken monotonically — a linear-in-time constraint on
Cu.thickness. I do not know whether the oxide is real; try it both ways and
tell me which the data supports.
```

Whoever starts a session can give it its task instead, with `nrw agent brief
<sample> --task-file <file>`; the session is told it takes the place of `##
Fits to perform`. Whoever plans the whole experiment does this, since they
have a task for each sample whether or not its `sample.md` holds it yet. The
task is still words a person or a planner wrote,
never one the session chooses. A task file in the project must be a file there,
not a link; and none is read that is, or leads to, a file the session may not
read.

Everything in `sample.md` matters here, not just this section — the
measurement table is what the header checks are compared against, and the
alignment notes are what decide whether `probe.theta_offset` is `per: model` or
`per: state`.

### 3. Look at the prompt before you trust it

```bash
nrw agent brief Sample4
```

This composes the session and prints its prompt without running anything. You get the
experiment's context (when one is written on the Experiment page), the
declared task, the offline observations, the skills it will read, and the
limits — the whole of what the harness will see. Reading it once is worth more
than any amount of configuration. [agent-run-llm.svg](agent-run-llm.svg) shows
where each part of it comes from.

### 4. Run one session

A session covers one sample, once. Start it yourself, or have a program do it.

**Yourself:** start your assistant in the project folder, with `NRW_AGENT` set,
and give it the prompt that `nrw agent brief Sample4` prints:

```bash
NRW_AGENT=1 claude
```

`NRW_AGENT` tells nrw that an assistant is driving it: the judging is left to
the assistant ([below](#the-agent-does-not-need-an-llm-endpoint)), and a fit is
held to the project's [fit limits](#compute-during-a-beamtime).

**A program:** give it the whole brief.

```bash
nrw agent brief Sample4 --json > brief.json
```

`nrw agent brief` takes:

| | |
|---|---|
| `--json` | Print the whole brief; without it, the prompt alone |
| `--again` | Describe a session even though the sample already has a written report |
| `--task-file FILE` | The session's task, in place of `## Fits to perform` |

Deciding when to start a session, and over which sample, is left to whoever
runs it. `nrw experiment tasks` says what to run next (see
[the whole experiment](#the-whole-experiment-assessment-then-fits)).

### The brief, for a program that runs sessions

The brief is one JSON object. It says everything a program needs to run the
session and to hold it to its limits, so the program needs to know nothing else
about nr-workbench:

| Field | What it says |
|---|---|
| `brief` | The version of this form: 2 |
| `tool` | The nrw that wrote it |
| `name` | What the session is called: the sample, or `experiment.assessment`. Run one session of a name at a time |
| `task` | What was asked for, in the words of whoever asked |
| `prompt` | Everything the session is told, to be given to the harness as it is |
| `root` | The project, where the session works |
| `records` | Where to keep the session's prompt and transcript: `.nrw/agent/` in the project. `nrw handoff` reads them there, as `<time>-<name>-prompt.md` and `<time>-<name>.jsonl` |
| `harnesses` | The harnesses it can run in, the preferred one first |
| `turns`, `timeout` | Where to stop it: a cap on turns, and seconds (`null`: nrw sets none) |
| `env` | Variables to `set`, such as `NRW_AGENT`; to `drop`, the ones nrw's settings files name and its keys; and `empty_dirs`, each to be set to a new, empty folder |
| `unreadable` | The `files` and `folders` the session may not read |
| `guard` | What must be in the project for each harness to be held to [the limits](#the-limits), and the command that puts it back |
| `result` | What the session must write (`written`, `what`), and for an assessment the command that `take`s it |

A program that runs a brief is expected to start nothing when the guard is
missing, to keep the session from the variables and paths named, to stop it at
its limits, and to run `take` when the session has written its result.

---

## The whole experiment: assessment, then fits

A session fits one sample, with a task a person or a planner wrote. The planner
is a session too: an **assessment** reads the whole experiment and says which
measurement belongs to which sample, what each sample is, what the next session
on each does, and in which order the samples are fitted. That is judgement, like
a fit, so a harness makes it. nr-workbench says when one is due, holds its
answer to the catalog's rules, and writes it in.

### An assessment session

```bash
nrw experiment brief            # its prompt
nrw experiment brief --json     # the whole brief, for a program
```

The prompt carries what a sandboxed session cannot get for itself: every steady
measurement the data source, the catalog or a sample knows (and why any is not
complete), the measurements each sample's fits used, and the catalog fields
people set. It is told where to find the rest — `context/`, the samples' notes,
fits and reports, `ESCALATIONS.md` — and reads them. It writes one file,
`.nrw/assessment/answer-<time>.json`, to the JSON schema in its prompt, and
changes nothing else. A later assessment revises the last one
(`.nrw/assessment/current.json`) and returns only the samples it changes.

`--finished` tells it all of the experiment's data is in; without it, it is
told the experiment is still being measured. There is no brief while the data
source cannot be listed: without the measurements to place, an answer would
remove samples for want of their runs.

### Taking its answer

Once the session has written its answer, `nrw experiment answer <file> --write`
takes it. The brief gives that command as `result.take`, with `{result}` for
the answer file, so a program that runs the session can take the answer itself.
By hand:

```bash
nrw experiment answer .nrw/assessment/answer-20261214-031500Z.json          # what it would change
nrw experiment answer .nrw/assessment/answer-20261214-031500Z.json --write  # take it
```

- The answer is held to the rules for what goes into `sample.md` — sample ids,
  one-line fields, no headings or second run table. Text is repaired where the
  repair is mechanical and dropped otherwise, and each repair is listed under
  *Checks*. A sequence id that is not a measurement is dropped; one placed in
  two samples stays in the first.
- A measurement fitted in a sample stays there unless the answer moves it and
  says why. One a person placed stays where they put it. One the answer leaves
  out stays where it was.
- **People's edits win.** A sample's field whose last change in
  `experiment/changes.jsonl` was not an assessment's is a person's, and is
  written only while it is empty. A run a person placed (set its sample, type,
  condition or note) is left as it is; a segment count, a name or a title set
  by a person or a program (`nrw experiment assign --segments`) does not stop
  an assessment placing it. Only a sample an assessment made is removed when no
  measurement is left in it: its folder goes too when it holds only the
  untouched scaffold, and is otherwise kept and released to you.
- With `--write` the catalog is written, logged as `nrw experiment answer`, and
  applied as `nrw experiment apply --write` does. The assessment is written to
  `ASSESSMENT.md` at the project root for you to read, and kept in
  `.nrw/assessment/current.json` for the next one.
- An answer that places none of the measurements is refused, and nothing is
  written.
- So is one taken into a project with a link where it writes, in `samples/`,
  `experiment/` or `.nrw/`, or at `ASSESSMENT.md`. It is run with your rights,
  after a session that could write anything in the project, and a link the
  session left would carry the write out of it. A sample id in `current.json`
  that nrw would not have written stops it the same way.

A session may run `nrw experiment answer FILE` without `--write` to check its
answer. The guard refuses `--write` to it, as it refuses `nrw experiment apply
--write`.

### What to run next

```bash
nrw experiment tasks --json
```

lists what to do next, and changes nothing:

- **An assessment, when one is due**, and nothing else. One is due when there
  is none yet, or when, since its session was briefed, there are new
  measurements or new data for one, a fit, a written report, a change to
  `ESCALATIONS.md`, or a file added, changed or removed in `context/`.
- **Otherwise a fitting session for each sample in the fitting plan**, in its
  order. Its task is the one in its `sample.md` — the assessment's, unless a
  person wrote it — or, when `sample.md` declares none, the assessment's,
  given with `--task-file`. A sample with no data copied into it yet waits,
  and is listed under `waiting` with why.

Each task gives `brief`, the command line that prints its session's brief, and
an assessment also `take`, the one that takes its answer, where `{result}`
stands for the answer file. They are run in the project, `root`. The
assessment's brief carries the same `take`, which is run once.

Whoever runs the first task and asks again after each session, a person or a
program, gets the whole loop: assess, fit the first sample in the plan, assess
again with what that fit found, and so on until the plan has nothing more to
fit. nrw keeps no record of which sessions ran. Whether to retry one that
failed, how many to allow, and waiting out a usage limit are for whoever runs
them.

---

## The limits

These are refused, and the preview beside each is not:

| Refused | Still allowed |
|---|---|
| `nrw promote` — marking a fit as the answer | `nrw ls`, `nrw assess`, `nrw diff` |
| Curating fits: `nrw fit star`, `unstar`, `discard`, `restore` and `delete` | |
| `nrw isaac push`, even with `--validate-only`, and `nrw isaac export --upload` | `nrw isaac export`, which writes the records on disk |
| `nrw aure run` | `nrw aure run --dry-run`, which validates the setup |
| Organizing the experiment: `nrw experiment assign` and `release`, and `apply`, `adopt` or `settings` with `--write` | `nrw experiment status`, and the same three without `--write` |
| `nrw sample reset` | `nrw sample reset --dry-run` |
| `nrw init --nested` | `nrw sample new <ID>` in the existing project |
| Every `nrw tiled` command, and Tiled's own command line (`tiled login`, `tree`, ...) | Saying in `ESCALATIONS.md` what to push or fetch: each acts with the person's login |
| Any `--force` | |

Most are plain. Which fit is the answer, which are good and which are set
aside, which sample a run belongs to and under what condition are a person's
judgements, and a reset deletes the record of what was tried. A push publishes
outside the project, and a validate-only push is refused too because it sends
the records and the key off the machine. An AuRE run makes billed
language-model calls for as long as it takes. The last is the one worth
explaining: **every forcing flag in nr-workbench exists because a check said
no** — drifted inputs, a hand-edited script, a directory somebody else
wrote. An agent reaching for `--force` has arrived at exactly the situation a
person is meant to see.

**A `PreToolUse` hook** in `.claude/settings.json` enforces them, running
`nrw agent guard` (for OpenCode, a plugin that calls the same command; see
[OpenCode](#opencode)). It exits 2, which blocks the call before it runs and
shows the model why. It splits the command line on newlines, `;`, `&`, `|`,
parentheses and backticks first, so neither `nrw ls && nrw promote abc` nor
`$(nrw promote abc)` slips past.

It is not a sandbox — a determined process can do anything the user can. It
stops the plausible mistake, which is the one that actually happens.

The guard reads the whole command line, not its first few words. These are all
refused, and every one of them was allowed by the first version:

```bash
if true; then nrw promote abc --reason x; fi
for f in *.py; do nrw fit run $f --force; done
cd samples/S1; ls; nrw fit run m.py --force
A=1 nrw promote abc
python -m nr_workbench.cli promote abc
bash -c 'nrw promote abc'
```

None of those is obfuscation — they are how batched shell work looks when an
agent writes it. Things that only *mention* a refused word still run:
`grep promote src/`, `echo 'do not promote this'`, `nrw ls --sample
promotion-study`.

Every refusal names `ESCALATIONS.md`, at the project root. An agent that is
only told "no" retries; one that is told where to write the decision has
somewhere to put it. Read that file first in the morning.

To check any command without running it:

```bash
nrw agent guard --command "nrw promote abc123 --reason 'best chisq'"
```

### Giving it more room

`.claude/settings.json` is yours to edit: removing the hook entry removes the
limit. The workflow this is built for is to promote by hand, after reading what
the session did.

---

## What the session reads before it starts

Every check below is deterministic, offline, and needs no model. They run
when `nrw agent brief` composes the session, and their output goes into the
prompt. You can run each
one yourself:

| Check | Command | Catches |
|---|---|---|
| Headers against `sample.md` | `nrw data reconcile <sample>` | A run mislabelled in the notes; a different direct beam; a time-resolved reduction filed as a steady state |
| Spec self-consistency | `nrw check` | A constraint whose `form` contradicts the measured trajectory; roughness ranges that permit σ > t/4; parameters silently held at scaffold defaults |
| Fit assessment | `nrw assess <fit-id>` | Parameters on bounds, unconstrained posteriors, ρ–t correlations above 0.8, a layer swallowed by its own interfaces |

This is where automation earns the most. In the reference experiment, the
errors that cost the most time were visible in the file headers **before the
first fit ran** — a run written up as OCV that was not, which sent five fits
down the wrong path, and a 27.6% segment normalisation difference. Nothing was
looking at them. These checks help whoever is driving, agent or not.

The prompt also quotes the sample's `sample.md` and its reports, and what the
checks find in its models. It is composed outside the session's sandbox, from
files an earlier session could have written, so no session is briefed over a
sample whose `sample.md`, report or model is a link leading out of the project
or to a file a session may not read: the brief says which, and stops.

---

## The agent does not need an LLM endpoint

nr-workbench can be pointed at a language-model endpoint (`LLM_PROVIDER`,
`LLM_API_KEY`; `nrw doctor` reports what it sees). Four commands use it: `nrw
assess` asks whether fitted values look physically sensible, `nrw model new
--from-notes` proposes a stack, `nrw isaac export` writes condition
sentences, and `nrw aure run` hands AuRE the whole fit.

**None of them consults it while an agent is driving.** The hook refuses
`nrw aure run` (see [the limits](#the-limits)), and under `NRW_AGENT=1` the
other three hand the work to the harness instead:

| Command | Endpoint configured, no agent | Agent driving |
|---|---|---|
| `nrw assess` | the endpoint judges | reports the measurable findings and says the judgement is yours |
| `nrw model new --from-notes` | the endpoint proposes a stack | scaffolds the spec and prints the instruction, as `--print-prompt` does |
| `nrw isaac export` | the endpoint writes condition sentences | uses the measurement table; write the conditions there |

This is not caution about the endpoint. It is that **the harness is already a
language model, and the better one.** Sending the same question to a second,
weaker model and handing its answer back does not add a check — it replaces
the judgement you wanted with a worse one, and then presents it as evidence
inside the harness's own context.

The consequence worth stating plainly: **you do not need an endpoint
configured to run the agent.** The three commands in the table work; they simply
route the judgement to the thing already doing the judging. An endpoint is
still useful when nobody has a harness open.

This does not change when the endpoint happens to be Claude Code itself (see
[The harness can be the endpoint](#the-harness-can-be-the-endpoint)). The
argument above has two halves, and being the same model only answers one of
them. The other is that the harness has *this conversation* — the files it has
read, the fits it has run, what it already ruled out — and a fresh `claude -p`
subprocess has none of it. Its verdict still arrives back inside the harness's
own context as evidence, and it is now evidence produced with less to go on,
at the cost of a second inference. So the gate stays where it is.

---

## Without a Claude Code subscription

Two different things get called "bringing your own model", and only one of
them substitutes for the harness.

### An endpoint is not a harness

The `LLM_BASE_URL` / `LLM_API_KEY` endpoint nr-workbench can use is a
completions API: you send text, you get text back. A harness is a tool-using
loop — it reads a file, runs `nrw fit run`, looks at what came out, and
decides what to do next. You cannot substitute the first for the second
without writing the loop in between, and writing that loop is precisely what
this package does not do, because the measurement says a good harness beats
one we would write.

So an unattended session needs a harness. `LLM_BASE_URL` will not stand in
for it.

### The harness can be the endpoint

The substitution fails in one direction and works in the other. A completions
API cannot be a harness, because the loop is missing. But a harness can answer
a completions call — you just ask it one question and take the text back,
using none of the loop.

AuRE does exactly that with its `claude_code` provider, which runs
`claude -p` as a subprocess:

```bash
LLM_PROVIDER=claude_code
```

No key, no base URL. Whatever `claude` is already authenticated with — a
subscription, `ANTHROPIC_API_KEY`, or your organisation's cloud account
(below) — is what the endpoint uses, so a machine set up for unattended sessions
needs nothing further.

**What this is for.** `nrw aure run` drives AuRE's own state machine, which
consults a model at every node and therefore refuses to start without an
endpoint. Until this existed, a person whose only model was Claude Code had to
configure a second, weaker one purely to get past that check — which is the
exact trade the section above argues against, made unavoidable by an install
detail.

**What it costs.** Each call carries Claude Code's own system prompt and tool
definitions: about 12k input tokens AuRE did not send. Measured on Sonnet 5,
roughly $0.08 for a run's first call and $0.017 for each one after, since the
prompt cache is reused across processes for an hour. Expect $0.2–0.4 per
analysed curve of pure overhead, plus about a second of process startup per
call. A plain endpoint is cheaper and faster; this one is simply already
configured.

**What it does not change.** `nrw assess`, `nrw model new --from-notes` and
`nrw isaac export` still stand down under `NRW_AGENT=1`, for the reason given
above: same model, less context, and a second inference to produce it.

### You may not need a subscription

Claude Code is not subscription-only. It authenticates with an
`ANTHROPIC_API_KEY` (billed per token), and it runs against **Microsoft
Foundry**, **Amazon Bedrock** and **Google Cloud's Agent Platform (Vertex)**
using your organisation's own cloud credentials and billing. If your
institution already has an Azure, AWS or GCP account with Claude models
enabled, that is enough.

All of it is selected by environment variables that Claude Code reads, so there
is nothing to configure in nr-workbench: set them where the session is started.
Claude Code's documentation lists them, for
[Microsoft Foundry](https://code.claude.com/docs/en/microsoft-foundry),
[Amazon Bedrock](https://code.claude.com/docs/en/amazon-bedrock),
[Vertex](https://code.claude.com/docs/en/google-vertex-ai) and
[LLM gateways](https://code.claude.com/docs/en/llm-gateway). A brief never asks
for them to be dropped, unless `.env`, `~/.nrw` or `~/.aure` names them.

`/status`, typed in an interactive Claude Code session, reports the provider in
use without making a call. `nrw check-llm` calls the other language model, the
endpoint. Nothing an unattended session does needs that one.

### Choosing an assistant

A scaffolded project carries the instructions, subagent stubs and limits for
each assistant it is set up for. Claude Code and GitHub Copilot are the default;
`--harness` names the set explicitly and it is remembered in `nrw.toml`:

```bash
nrw init --harness claude --harness opencode   # both
nrw init --harness opencode                    # OpenCode alone
```

Sites that cannot install Claude Code, or that need to point an assistant at a
locally hosted model, want OpenCode: it takes a provider and model in its own
`opencode.json` rather than being tied to one vendor.

Three things to know.

- **A session can run in Claude Code or OpenCode**, and its brief names both.
  Each is limited by its own guard: Claude Code's `PreToolUse` hook, or
  OpenCode's guard plugin and deny rules. Any other harness must provide its
  own equivalent; without one, nothing refuses these commands to it.
- **OpenCode holds a session less tightly.** It has no turn cap, so the brief's
  `turns` does nothing there and the session needs a time limit. It has no
  sandbox, so nothing enforces the brief's `unreadable`.
- **Narrowing the set never deletes anything**: files for an assistant you drop
  stay on disk, and nrw stops updating them, because a scientist may have
  edited them.

### OpenCode

`nrw init --harness opencode` scaffolds a project OpenCode can work in: an
`AGENTS.md` it reads directly, an `opencode.json` naming the shared workflow
file and denying `nrw promote`, a dispatcher per skill in `.opencode/agents/`,
and the guard plugin below.

**The limits are two.** `.opencode/plugins/nrw-guard.js` hooks
`tool.execute.before` and shells out to `nrw agent guard`, so every bash command
is judged before it runs by the same code the Claude Code hook calls — no
refusal logic is duplicated in JavaScript. The deny rules in `opencode.json` are
the second: `--auto` auto-approves only what is *not* explicitly denied.
OpenCode has no sandbox, so neither limit stops a line of Python reading a
file or reaching the network, as Claude Code's does.

Measured against opencode 1.18.18, not assumed: a `--force` command that the
deny rules do **not** match was refused by the plugin under `--auto`, and with
the plugin disabled via `--pure` the deny rules refused `nrw promote` on their
own.

**OpenCode 2 needs its own plugin file** (measured on 2.0.22). It refuses to
load `nrw-guard.js`, and says so only in its own log, so a project with that
file alone has no plugin guard at all under OpenCode 2.
`.opencode/plugins/nrw-guard-opencode2.js` is the same guard in the form
OpenCode 2 loads: a default export with an `id` and a `setup`, hooking the
tool's `execute.before`. The tool that runs a command is `shell` there, not
`bash`. The two files cannot be merged into one, because OpenCode 1 calls every
export as a function. Each version therefore warns about the other's file in
its log, which is expected. `nrw init` writes both, and the brief names both as
OpenCode's guard.

One sharp edge: **`opencode --pure` skips external plugins**, and therefore
skips the guard. Do not start a session with it.

### If you only have an endpoint

(If what you have is Claude Code and no endpoint, the reverse also works —
see [The harness can be the endpoint](#the-harness-can-be-the-endpoint).)

Everything except an unattended session works exactly as
documented, by hand — and the endpoint powers `nrw assess`'s judgement,
`nrw model new --from-notes`, and `nrw isaac export`'s condition sentences,
since those only step aside when a harness is driving.
[docs/getting-started.md](getting-started.md) is that workflow end to end.

---

## Permissions and the sandbox

A brief says what its session may not have. Enforcing it is the part of
whatever runs the session, with the harness's sandbox where it has one.

- **Files it may not read:** `~/.nrw`, `~/.aure`, the project's `.env`, and a
  Tiled login (`~/.cache/tiled`, `~/Library/Caches/tiled`).
- **Variables it does not get:** every variable `.env`, `~/.nrw` or `~/.aure`
  names, and nrw's own keys, wherever their values came from. A site's proxy is
  never among them. Nothing a session does needs nrw's keys: nrw steps aside
  from its language model when a harness drives it.
- **A Tiled login:** `TILED_CACHE_DIR` is to be a new, empty folder, so that a
  Tiled client in the session finds no login to act with.

Nothing a session does needs the network, so it can run with none. It can also
run where a command may write only inside the project. This is what nrw does in
Claude Code's sandbox:

- **A fit runs on one CPU.** bumps' worker pool cannot start inside the
  sandbox, and `nrw fit run` falls back, saying so. Allowing the pool's Unix
  socket is not enough, measured: each worker then fails to lower its own
  priority, and a DREAM fit waits forever.
- **Caches go in the project.** The brief sets numba's compile cache, otherwise
  kept beside bumps' installed source, to `.nrw/cache/numba`, and matplotlib's
  to `.nrw/cache/matplotlib`.
- **Skills come without their dispatchers.** The sandbox keeps a command from
  writing `.claude/agents/`, so `nrw skills add` installs each skill without
  them and says so. The session reads the `SKILL.md`; the same command run by
  you adds the dispatchers.

The project's own `.claude/settings.json` holds beside the sandbox: its `deny`
list and the `nrw agent guard` hook still refuse what they refuse.

```
CALL:   Bash {"command": "nrw promote abc123 --reason test"}
RESULT: PreToolUse:Bash hook error: Refused by nr-workbench (promote): …
```

---

## Compute, during a beamtime

The session is told to explore with `--method amoeba` while the beam is
running and the model is still moving, and to switch to `--method dream`
before quoting any uncertainty, claiming two fits differ, or writing the note
that settles on a model — amoeba has no posterior, so none of those are
answerable from it. That matches how this is done by hand and by AuRE, and the
reason amoeba leads is throughput: it keeps pace with arriving data, DREAM does
not. One fit at a time.

By default nothing enforces this. It is guidance in the prompt, not a limit,
because a harness that decides a long DREAM run is the right call at 2am is
probably right.

A project that wants a ceiling anyway sets one in `nrw.toml`:

```toml
[agent.limits.dream]
samples = 100000
burn = 1000
steps = 300
pop = 10
```

`nrw agent limits` shows the DREAM table, and `--samples`, `--burn`,
`--steps` and `--pop` with `--write` set it (`--clear` takes it out), through
nrw's own editor, so another program can set them without editing `nrw.toml`
itself. Without `--write` it shows the
change and writes nothing; `--json` prints the limits and the change.

Under `NRW_AGENT`, `nrw fit run` then refuses a fit that asks for more, before
it starts, and names the limits and where each value came from, so the session
can run it again within them. The comparison is with what the fit would
actually run with, which is the command line, then `[fit]`, then bumps'
defaults. A fit that names no setting at all is checked too, unlike the
command line a hook sees. Each fitter has its own table
(`[agent.limits.de]`, `[agent.limits.amoeba]`), holding that fitter's own
settings. A setting with no limit is not limited, and a person's own fits
never are. The check is inside `nrw`, so it holds whichever harness is
driving.

`nrw init` keeps the table, and `[fit]` with it. It never re-renders a file a
person has edited, and it renders the values back into a file that another
program wrote through nrw's own editor.

---

## When it goes wrong at 3am

A session runs with nobody watching, so decide beforehand how it ends:

- **Give it a time limit.** The brief caps its turns, not its hours.
- **Stop it as a process group**, so the `refl1d` fit it started dies with it
  rather than carrying on writing into the project.
- **Keep its transcript** where the brief's `records` says, `.nrw/agent/`. It
  says what a session that failed did up to then, and `nrw handoff` reads it.

---

## Reading it in the morning

The output rule is one report per sample under `samples/<id>/reports/`,
rewritten rather than appended, plus `ESCALATIONS.md` at the root. The report
is one analysis at three altitudes, in three files that `nrw report --check`
holds to the same answer: `-technical.md` (every branch, and what abandoned
it), `-si.md` (for a peer reading the paper) and `-plain.md` (for a colleague
who does not fit reflectivity). This is a property of
the design, not a preference. Forty individually defensible records are
collectively unreadable, and once you stop reading them, every other safety
property here is a formality.

The order to read in:

1. `ESCALATIONS.md` — what it could not decide.
2. `ASSESSMENT.md` — what the last assessment made of the experiment, and what
   it plans to fit next.
3. `nrw ls --sample <id>` — every fit, newest first, with what changed between
   each and the one before.
4. `samples/<id>/reports/` — what it concluded.
5. `nrw whence`, `nrw diff`, `nrw assess` — anything you want to check.

Then promote by hand, with a reason — here, or with **Finalize** on the fit's
page in `nrw serve`:

```bash
nrw promote 20260810-231402Z-4f2a8c1e --as final \
    --reason "oxide layer is real; excluding it costs 0.4 in chisq and leaves a residual at 0.08"
```

The reason is the part that matters in a year, which is most of why this step
is still yours.

---

## Attribution

There is no agent badge on a fit record, on purpose. `provenance.command`
already records the exact command line that produced every fit, so the record
answers "what produced this" without a new field — and a flag saying
`agent: true` would invite exactly the wrong habit of trusting a record more
because a person's name is on it. Judge the fit by the fit.

---

## What this deliberately does not do

- **Decide anything.** No Python scoring loop. The evidence above says a
  harness is better at this, and a worse copy of it inside nr-workbench would
  be used instead of the good one.
- **Promote or upload.** Both refused, twice.
- **Rewrite `sample.yaml`.** `nrw sample scan` stays a human gesture — it is
  the one that removes a mis-filed run from the register, which is a curation
  decision.
- **Offer an MCP surface.** The CLI is the tool surface and the harness already
  drives it; a second surface is drift with no new capability.
