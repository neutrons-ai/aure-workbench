# AuRE Workbench
A project workbench for neutron reflectometry analysis at the SNS Liquids
Reflectometer (REF_L / BL-4B).

This project is a companion to the AuRE - Automated Reflectivity Evaluator repository.

`nr-workbench init` scaffolds an analysis project: one directory layout for
every sample, a curated `skills/` folder that Claude Code, GitHub Copilot and
OpenCode all read, and a provenance ledger that keeps every result linked to the
script, data, and environment that produced it.

## Quick start: join an experiment

Two pasted lines bring an experiment that is shared on Tiled to your own
machine: its runs, its samples and its fits.

1. **Install nrw.** On macOS and Linux:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/neutrons-ai/aure-workbench/main/install.sh | sh
   ```

   On Windows, in PowerShell:

   ```powershell
   irm https://raw.githubusercontent.com/neutrons-ai/aure-workbench/main/install.ps1 | iex
   ```

   It needs `git`, and brings its own Python. Open a new terminal if `nrw` is
   not found afterwards. [docs/install.md](docs/install.md) explains what the
   script does, and its options.

2. **Paste the `nrw join` line you were sent.** It names the experiment:

   ```bash
   nrw join https://tiled.example.org/neutrons/REF_L/IPTS-34567
   ```

   It logs you in to Tiled: answer `globus` when it asks which login, then
   enter the code it prints in the browser page that opens. It then makes the
   project in a new folder, `IPTS-34567/`, holding the experiment's samples
   and its fits, and opens its Experiment page in your browser. Reduced data
   is copied when you choose it: on the Experiment page's **On Tiled** panel, or with `nrw tiled pull --data --runs RUN`. `Ctrl-C` in the terminal stops the server.

3. **Open the folder in VS Code** when you want to work on the analysis with
   Claude Code or GitHub Copilot: **File → Open Folder…**, or from the project
   folder:

   ```bash
   code .
   ```

   For Claude, install the
   [Claude Code extension for VS Code](https://code.claude.com/docs/en/vs-code);
   it needs a Claude account. To use Claude for **Quick fit with AuRE** and for
   the unattended agent, also install the
   [Claude Code command line](https://code.claude.com/docs/en/setup), `claude`:
   neither can use the copy inside the extension. The unattended agent also
   needs agent-launcher, which runs its sessions. Fitting itself needs none of
   these.

To get what others have pushed since, paste the same line again, or run
`nrw tiled pull` inside the project.

**Inviting a collaborator.** In the experiment's project, `nrw tiled status`
ends with its `invite` line: the `nrw join` line to send, with the install
line above.

## Starting a project of your own

```bash
mkdir my-beamtime && cd my-beamtime
nrw init --beamtime june2026 --ipts IPTS-34567
nrw doctor
nrw sample new Sample4 --title "ionomer on copper"
```

Then copy reduced data into `samples/Sample4/data/steady/` and
`samples/Sample4/data/tnr/`, open the folder in VS Code, and work with Claude
Code. `nrw init` is idempotent and safe to run on top of an existing beamtime
folder — it never overwrites a file you have edited.

Run `nrw --help` for the full command surface.

## Why

The previous way of working was a directory per beamtime, each with its own
layout, and fitting scripts named `…-corefine-tNR-test.py`, `…-t0.py`,
`… copy.py`. It became impossible to say which script produced a published
figure. Writing a time-resolved co-refinement by hand made it worse: the
reference model is 341 lines, ~200 of them copy-pasted parameter tying, with
absolute paths belonging to a different user baked in.

nr-workbench replaces that with:

- **One layout.** `samples/<id>/` for everything; beamtime is metadata.
- **Immutable, attributed results.** Every fit writes a new directory recording
  the spec, the script, every input hash, and the environment.
- **A declarative model spec.** Steady-state co-refinement *and* time-resolved
  series with functional constraints in one schema, generating a readable,
  standalone refl1d script.
- **Skills the agent actually reads**, in the tool-neutral repo-root layout.

## Documentation

| Guide | What it covers |
|---|---|
| [Install](docs/install.md) | What the installer does, its options, upgrading, uninstalling, and installing by hand |
| [Fitting with Claude, no coding](docs/with-claude.md) | For a newcomer using the Claude app: install, a first fit, curating fits, and contributing a skill, in six steps |
| [Getting started](docs/getting-started.md) | One analysis end to end on real data, from an empty folder to a promoted fit |
| [The Experiment page](docs/experiment.md) | Organizing a beamtime's runs into samples, then fitting and curating fits in `nrw serve` |
| [Sharing through Tiled](docs/experiment-sources.md#tiled-kept-in-step-by-nrw-serve-and-by-nrw-tiled) | `nrw tiled push`, `status`, `sync`, `data` and `pull`; the catalog kept in step by `nrw serve` |
| [Linking an existing project to Tiled](docs/tiled-existing-project.md) | A project started before its data was on Tiled, joined to the experiment's node |
| [Your first fit](docs/first-fit.md) | A first model from AuRE, when you have data and no layer stack yet |
| [Fitting options](docs/fitting.md) | Choosing a fitter and its settings, for nrw's fits and for AuRE's |
| [Comparing models](docs/evidence.md) | BIC and the evidence ln Z: what each number is, and when ln Z can be trusted |
| [Settings](docs/settings.md) | Which file holds which setting, and what is sent to a language model |
| [Provenance](docs/provenance.md) | What each fit records, tracing a figure to its fit, and packing a fit for a collaborator |
| [Running unattended](docs/getting-started-with-agent.md) | Letting an assistant analyse a sample by itself |
| [The unattended agent, in full](docs/agent.md) | Its limits, what it reads, and [choosing an assistant](docs/agent.md#choosing-an-assistant) |
| [Contributing](CONTRIBUTING.md) | The development setup |

## Status

Working. The scaffold and skills, the provenance spine, the tNR assessment
tools, the model spec and generator, the web UI — its Experiment page, fit
curation and ISAAC publishing included — and the data tools are all
implemented, along with `nrw pack`, `nrw note`, `nrw assess`, `nrw isaac
export` and `push`, and `nrw tiled`. For the unattended agent, `nrw agent
brief` and `nrw experiment brief` describe a session over a sample and an
assessment of the whole experiment for agent-launcher to run, `nrw experiment
answer` takes an assessment's answer into the catalog, and `nrw experiment
tasks` says what to run next.

## Development

```bash
pytest                          # tests
ruff check src tests            # lint (ruff lints and formats; no black)
ruff format --check src tests   # format
pre-commit run --all-files      # exactly what CI runs
```

`pre-commit` only checks files git tracks, so stage a new file before running
it.

The workflow, code standards, and review process are in
[.github/copilot-instructions.md](.github/copilot-instructions.md), imported by
[CLAUDE.md](CLAUDE.md). Shared standards live once in [skills/](skills/).

## License

BSD 3-Clause. See [LICENSE](LICENSE).

## Installing from a clone, editable

To work on nr-workbench itself, install `nrw` from your clone as an editable
uv tool. The `nrw` on your PATH then runs the code in the clone, so an edit
takes effect the next time you run it, with nothing to reinstall:

```bash
git clone https://github.com/neutrons-ai/aure-workbench.git
cd aure-workbench
uv tool install --force --editable --python 3.13 .
```

`--force` replaces an `nrw` the installer put there. Run the command again
after changing the dependencies in `pyproject.toml`; edits to the source need
nothing. To go back to the released install, re-run the
[installer](docs/install.md).

AuRE comes from its git `main`, and uv keeps serving the checkout it cached.
To take AuRE's latest `main`, from any directory:

```bash
uv tool upgrade nr-workbench --reinstall-package aure
```

It ends with "Nothing to upgrade", which is about nr-workbench, still running
from your clone; the lines above it show AuRE fetched and reinstalled.
`nrw doctor` shows the AuRE version and commit now installed.

To run a local AuRE clone the same way, name it in an overrides file:

```bash
git clone https://github.com/neutrons-ai/aure.git ../aure
echo "-e $(cd ../aure && pwd)" > ../aure-editable.txt
uv tool install --force --editable --python 3.13 . --overrides ../aure-editable.txt
```

`--with-editable ../aure` does not work here: nr-workbench requires AuRE from
git, and uv refuses two sources for one package, while an override replaces
the requirement. A fit run against an editable AuRE records the clone's
location as its AuRE, not a commit, so the record does not say which AuRE code
ran: make the fits you mean to keep with AuRE installed from git. To go back to
it, run the first `uv tool install` again, without `--overrides`.
