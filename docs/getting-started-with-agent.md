# Getting started with the agent

Setting up nr-workbench to analyse one sample's data by itself.

Every command and every output below was produced by running it, on real
REF_L data, in a project built from scratch. The one exception is marked.

> **Before you start.** Read the first section of
> [docs/agent.md](agent.md) — the one that says what is and is not automated.
> This page is the how; that page is the why, and the why is short.

---

## The minimal setup

Three things. Nothing else is required.

1. **`nrw init`** — gives the project `.claude/settings.json`, which is where
   the limits live.
2. **Write `## Fits to perform`** in the sample's `sample.md`. Without it the
   agent refuses to start.
3. **`nrw agent brief <sample>`** — prints what the session is told. Give it
   to your assistant, or give the whole brief (`--json`) to a program that
   runs sessions.

You also need a coding harness: Claude Code's command line, `claude`, or
OpenCode. That is the whole list. nr-workbench says what a session is for and
what it may not do; it does not start one, and it does not mind who does.

No Claude Code subscription? You may not need one. It runs on an
`ANTHROPIC_API_KEY`, or on your institution's own Azure, AWS or GCP account.
Claude Code reads that from environment variables, so nothing needs configuring
on this side: [docs/agent.md](agent.md#you-may-not-need-a-subscription) says
where they are listed. Ask it one question before you leave it alone for a
night: a deployment that was never created looks exactly like a working setup
until something calls it. What will *not* work is substituting an
`LLM_BASE_URL` completions endpoint — that is a text API, and the agent needs a
tool-using loop.

**You do not need an LLM endpoint.** `nrw doctor` reports one if you have it
configured, and `nrw assess`, `nrw model new --from-notes` and `nrw isaac
export` will use it when you are working by hand. While an agent is driving
they do not: the harness is already a language model and the better one, so
sending the same question to a second, weaker one would replace the judgement
you wanted rather than double-check it. A blank `llm` line in `nrw doctor`
costs the agent nothing.

Everything after this point is the same three steps, slowly, with the checks
worth doing in between.

---

## One sample, once

### 1. Make the project

```bash
nrw init cu-thf --beamtime apr2025 --ipts IPTS-34347
cd cu-thf
nrw sample new Cu1 --title "Cu film in dTHF"
```

Then copy your reduced data into `samples/Cu1/data/steady/`:

```
REFL_218386_1_218386_partial.txt
REFL_218386_2_218387_partial.txt
REFL_218386_3_218388_partial.txt
```

`nrw init` is safe on a project that already exists and never overwrites a
file you have edited — so if your project predates this feature, run it again
to pick up `.claude/settings.json`.

### 2. Check the setup

```bash
nrw doctor
claude --version      # or: opencode --version
```

```
  ✓ project       ~/beamtime/cu-thf
  ✓ skills        19 installed: analysis-provenance, analyst-handoff, …
```

A session needs the harness on `PATH`, where whatever starts it can find it.

### 3. Say what you want fitted

Open `samples/Cu1/sample.md` and fill in **`## Fits to perform`**. In words,
not spec syntax:

```markdown
## Fits to perform

Fit run 218386 on its own. I expect ~500 A of copper on ~3 nm of titanium,
measured in dTHF through the silicon. There is probably a thin copper oxide
on the copper surface -- try it with and without and tell me which the data
supports.
```

Skip this and you get:

```
$ nrw agent brief Cu1
Error: samples/Cu1/sample.md declares no task under '## Fits to perform'.
An unattended session needs to be told what to fit; deciding that for itself
is exactly what it must not do.
Write what you want out of this sample there, then run again.
```

That refusal is the most important line in the design. An agent that picks its
own problem is the failure everything else is arranged against, and before it
starts is the only reliable place to stop it.

**Also fill in the measurement table** while you are there. The scaffold leaves
it empty, and it is what the header checks compare against:

```markdown
| Run    | Type   | Condition |
|--------|--------|-----------|
| 218386 | full Q | OCV       |
```

### 4. Read the prompt before you trust it

```bash
nrw agent brief Cu1
```

This composes the whole session and prints its prompt without starting
anything. It is
five minutes well spent exactly once — after that you will know what the agent
sees. The interesting part is the middle:

```
## What the offline checks already found

Run before you started, from the file headers, the specs and the recorded
fits. Read these before deciding anything --- most of them are the kind of
thing that is cheap to see now and expensive to discover after five fits.

Data vs sample.md (`nrw data reconcile`):
  [warn] run 218386: Run 218386 has reduced data but no row in sample.md's
         measurement table. A run nobody wrote up is a run whose conditions
         are not recorded anywhere.

No fits recorded for this sample yet.
```

That is worth acting on before you start, and it went away once the table row
was filled in. That is reading the prompt doing its job.

### 5. Run it

**With your own assistant.** Start it in the project folder, and give it the
prompt from step 4:

```bash
NRW_AGENT=1 claude
```

`NRW_AGENT=1` tells nrw an assistant is driving it. The limits hold either way:
they are in the project.

**With a program that runs sessions.** Give it the brief, which holds the
prompt, the limits and what the session must produce
([its fields](agent.md#the-brief-for-a-program-that-runs-sessions)):

```bash
nrw agent brief Cu1 --json > brief.json
```

Either way, the session works with the commands you would type. This one took
49 turns and 15 minutes:

```
Read      samples/Cu1/sample.md
Read      skills/reflectometry/nrw-model-spec/SKILL.md
Bash      nrw data features samples/Cu1/data/steady/REFL_218386_1_218386_par…
Write     samples/Cu1/models/cu-thf-backrefl.yaml
Bash      nrw model validate samples/Cu1/models/cu-thf-backrefl.yaml
Bash      nrw model generate samples/Cu1/models/cu-thf-backrefl.yaml
Bash      nrw fit run samples/Cu1/models/cu-thf-backrefl.py --method amoeba
Bash      nrw assess 20260810-211523Z-43667719
Bash      nrw note 20260810-211523Z-43667719 -m "What I tested: a minimal 3-…
```

One session, one sample. It does not wait for anything. To have a whole
experiment planned and fitted session by session, see
[docs/agent.md](agent.md#the-whole-experiment-assessment-then-fits).

### What it leaves behind

The same places you would have written to yourself. There is no separate path
— the agent produces a fit by running `nrw fit run`, the command you type, so
the record is the record:

```
samples/Cu1/models/cu-thf-backrefl.{yaml,md,py}   spec, model card, script
samples/Cu1/results/20260810-211523Z-43667719/    the immutable record
    manifest.json  inputs.json  spec.yaml  model.py  NOTES.md
    env/{requirements.txt,versions.json}
    fit/…{-expt.json,-profile.dat,-slabs.dat,.par,.out}
samples/Cu1/reports/cu1-what-the-fits-show-technical.md   the full record
samples/Cu1/reports/cu1-what-the-fits-show-si.md          for a peer
samples/Cu1/reports/cu1-what-the-fits-show-plain.md       for a non-fitter
ESCALATIONS.md
```

Three reports rather than one, because a beamtime result is read by a mixed
team: someone who will argue with the model, someone writing it up, and someone
who owns the chemistry and does not fit reflectivity. They are one analysis at
three altitudes and must agree on the answer — `nrw check` fails the sample if
a tier is missing or if they give different one-line answers.

The plain tier names the ideas the analysis actually ran into — a correlated
pair, a skewed posterior, a parameter on its bound — selected from what
`nrw assess` recorded rather than from a fixed syllabus, and gives a brief for
each saying what the explanation has to cover. The explanation itself is
written by whoever writes the report, about this sample and its numbers.
`nrw report Cu1 --concepts` shows which fired and why.

`nrw ls`, `nrw whence`, `nrw diff`, `nrw check` and `nrw pack` all work on it
unchanged, and `nrw check` will hold the agent's own spec to the same
standard as yours. There is no badge marking a fit as an agent's:
`provenance.command` already records the exact command line, and a flag saying
`agent: true` would only invite trusting one record more than another. Judge
the fit by the fit.

For a second session, `nrw agent brief` takes `--again`, to describe one even
though the sample already has a written report, and `--task-file`, to give it a
task other than the one in `sample.md`. Which model runs, and for how long, is
set where the session is started.

### 6. Read what it did

In this order, and it should take five minutes:

```bash
cat ESCALATIONS.md            # what it could not decide
nrw ls --sample Cu1           # every fit, with what changed between them
ls samples/Cu1/reports/       # what it concluded
```

Then, if you agree, promote by hand:

```bash
nrw promote 20260810-231402Z-4f2a8c1e --as final \
    --reason "oxide is real; excluding it costs 0.4 in chisq and leaves a residual at 0.08"
```

The agent cannot do this, and the reason string is why. In a year, that
sentence is what a reader needs, and it is not recoverable from the artifacts.

### 7. Take over interactively

Most sessions do not end here. The agent does the systematic work overnight and
you carry on with an assistant in the morning — and that handover used to be
the most expensive part of the loop. Measured on a real beamtime project, an
assistant told *"pick up where the agent left off"* spent 28 tool calls
rebuilding a picture of the project before doing anything, ten of them
searching the filesystem for the `nrw` binary.

All of it was derivable, so it is now one command:

```bash
nrw handoff Cu1
```

It prints how to invoke `nrw` in this shell, the declared task, `ESCALATIONS.md`
in full, how the last session ended and whether it was cut off, the integrity
check, any fits with nothing written down, the offline checks recomputed now,
who is reading, and the order to read things in.

Then start your assistant and give it one instruction: *"take over from the
overnight agent"*. Do not paste context. The `analyst-handoff` skill is
installed in the project and says what to do with that output; the short
version is that it reads the escalations before writing a spec, and does not
re-derive a conclusion a report already records.

If `nrw handoff` says `nrw` is not on your PATH, that is the ten-call search
being prevented. `nrw init` writes `.nrw/bin/nrw` and `$NRW_BIN` for exactly
this, and `nrw doctor --fix-path` makes a bare `nrw` work in assistant sessions
if you want that too.

---

## What the agent cannot do

These are refused by a `PreToolUse` hook:

- `nrw promote`, and curating fits: `nrw fit star`, `unstar`, `discard`,
  `restore` and `delete`
- publishing to ISAAC: `nrw isaac push` (even `--validate-only`) and
  `nrw isaac export --upload`
- `nrw aure run`, except with `--dry-run`
- organizing the experiment: `nrw experiment assign` and `release`, and
  `apply`, `adopt` or `settings` with `--write`
- `nrw sample reset`, except with `--dry-run`
- `nrw init --nested`
- any `--force`

[docs/agent.md](agent.md#the-limits) says why
each is a person's call, and what stays allowed.

You can check any command without running it:

```bash
$ nrw agent guard --command "nrw promote abc123 --as final --reason 'best chisq'"
Refused by nr-workbench (promote): Marking a fit as the answer is a person's
decision, and the reason recorded with it is the part that matters in a year.
Write what you would have said in ESCALATIONS.md, with the fit id and the
evidence, and stop.
$ echo $?
2
```

Exit 2 is what blocks the call. Every refusal names `ESCALATIONS.md`, because
an agent told only "no" retries.

---

## If something looks wrong

| Symptom | Look at |
|---|---|
| It refuses to start | `## Fits to perform` is empty. That is the design, not a bug. |
| It refuses: the sample already holds a written report | the task looks answered. Say what is left under `## Fits to perform`, or pass `--again` to `nrw agent brief` for a deliberate second pass |
| A session in OpenCode runs on and on | OpenCode has no turn cap, so the brief's `turns` does nothing there: give it a time limit where you start it |
| A session fails as soon as it starts | Start the harness by hand in the project (`claude`): it says whether it is installed and can reach its model |
| The prompt is missing a check | run the command it names (`nrw data reconcile`, `nrw check`) directly and compare |

The transcripts of sessions a program ran are under `.nrw/agent/`, one prompt
and one `.jsonl` per session. They are gitignored, because a transcript contains everything the session saw.

---

## Where to go next

- [docs/agent.md](agent.md) — what is enforced versus merely asked for, and
  the evidence behind the split
- [docs/getting-started.md](getting-started.md) — the same analysis done by
  hand, end to end, which is worth doing once before delegating it
- `nrw agent --help` and `nrw experiment --help`
