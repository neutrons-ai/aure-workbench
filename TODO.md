# TODO

## Path-to-path ties (`same_as:`)

Lower priority. A parameter cannot be tied to a different path (`CuOx.rho` to
`Cu.rho`). Per-state stacks cover a layer present in only some states; this is
for the cases they do not.

## Model-selection evidence: BIC vs AuRE's posterior evidence vs nested sampling

`nrw assess` reports BIC only. AuRE's posterior evidence (Laplace + bridge
sampling from the DREAM chains, `aure.tools.posterior_tools`, in the AuRE nrw
installs) should be cheap to apply to an nrw fit, since nrw already keeps the
chain (`fit/<model>-chain.mc.gz`) and the prior box. Before deciding whether nrw reports it, compare it against BIC and
against dynesty on real fits:

1. [ ] Apply `posterior_tools` to recorded nrw DREAM fits.
2. [ ] Compare on copper-oxide/sample1, which has dynesty evidence for both a
   decisive and a marginal comparison (sample report "To do: per-state
   stacks, then refit the final models", item 5).
3. [ ] If it tracks dynesty where BIC does not, report it in `nrw assess`
   beside BIC, with its Laplace-bridge gap as the warning that the posterior
   is not Gaussian.

## `nrw report-figure` loses outputs that did not change

Found 2026-11-18 on copper-oxide/sample1. `run_report_figure`
(`commands/report.py`) records as outputs only the files under `reports/` whose
digest changed during the run, and rewrites the manifest each time. So a re-run
that produces byte-identical figures drops them from the manifest (`nrw whence`
then says "Nothing recorded"), and a file edited by hand in `reports/` while a
long script runs is recorded as the script's output.

1. [ ] Keep outputs from the previous manifest that still exist with the digest
   recorded there, or record "written this run" by mtime rather than by digest.
2. [ ] Exclude files the script cannot have written: changed before the script
   started, or a report `.md` that a person edits. Also `__pycache__/`: a
   report script that imports a sibling (`import final_figures`) writes its
   `.pyc` under `reports/`, which `_tree_state` then records as an output --
   of that run, or of any other report-figure running there at the time.
3. [ ] Test: run twice with identical output; `whence` still resolves.

## Left over from the settled-is-complete build (branch `settled-is-complete`)

Settled data is always used and later data just adds to the sample (the
person's decision, 2026-11-19). Noticed by the builder, outside that plan:

1. [ ] `spec/resolve.py` still refuses `segments: auto` when a header plans
   more segments than are on disk -- `apply` copies a partial run that specs
   then cannot use. Only `_autoreduction.dat` headers carry a plan. Removing
   the refusal is consistent with the new rule, and less code.
2. [ ] `SourceRun.last_subrun` (`experiment/inventory.py`) is no longer used.
3. [ ] Known, by choice: a fit made before its run gained a segment is not
   flagged (`nrw check` compares only the files the fit read). A
   `run-gained-data` check was built and dropped for simplicity; it is ~55
   lines in `commands/provenance_cmd.py` if it is ever wanted.

Security review of that branch (2026-11-19), logged rather than fixed by the
person's choice:

4. [ ] HIGH (real use, not a vulnerability): `nrw agent watch` can fit a run's
   first segment alone and never refit the full run. It judges a run ready on
   settle alone (`agent/watch.py:51-53`) and marks it fitted by run number
   (`_runs_already_fitted`, `watch.py:344`, `:427`); `apply` now copies segment 1
   as soon as it settles. `docs/agent.md:278-284` still promises this cannot
   happen. Moot once `nrw agent watch` is retired (next section).
5. [ ] LOW: a run quarantined at the source after part of it was copied is not
   an attention item (`experiment/apply.py:571` DEFERRED, `:129`
   `ATTENTION_ACTIONS`): its clean earlier segments stay in the sample and
   `apply` exits 0. Add an attention action naming the reason when a
   quarantined or clock-skew run already has recorded copies.
6. [ ] INFO: `arrival.py:9-11` and `:136-139` still say a settled run needs
   evidence about the sequence of runs to count as complete.

## Retire nrw's watching: `nrw agent watch`, and settling in `nrw experiment`

The person's call (2026-11-19, narrowed 2026-11-30): nr-watcher now watches
for settled measurements and starts the sessions, so nrw drops its own
watcher. `nrw agent run` and its harness options (`--harness claude|opencode`,
limits, `--task-file`) stay -- nr-watcher calls `nrw agent run` -- and so do
`status` and `stop`, which manage the sessions `run` starts, and `guard`.
Arrival is not nrw's concern anywhere: `nrw experiment` stops judging
settling too (2026-11-30).

1. [ ] Remove `nrw agent watch` (`cli.py` `agent_watch_command`,
   `agent/watch.py`, `tests/test_agent_watch.py`) and its docs
   (`docs/agent.md`, the `nrw.toml` template's mention of it).
2. [ ] Remove both checks `nrw agent run` borrows from `agent/watch.py`,
   rather than move them. The still-arriving warning
   (`session._observe_arrival`): arrival is not nrw's concern. The "DO NOT
   FIT these runs" quarantine list (`session._observe_quarantine`): a person
   may start a session over any data, including runs they want to check, so
   a session's prompt is the wrong place to forbid them. Then remove what in
   `arrival.py` only those served.
3. [ ] `nrw experiment` stops judging settling: no `settle_seconds`
   (`[experiment.source]` in `nrw.toml`, `SETTLE_RANGE` in
   `project/experiment_schema.py`, the Settings page), no `arriving` /
   `settling` / `clock-skew` states (`experiment/status.py`, `views.py`,
   `live.py`, `apply.py`, `arrival.py`), and `tiled/data.py` stops dating
   pulled files back (`PULLED_AGE`). Decide first: settling is what keeps
   `apply` from copying a file the reduction is still writing. Without it,
   such a copy is kept, and the finished file is later reported as
   SOURCE_CHANGED, "probably re-reduced" (`apply._already_copied`), with the
   partial copy kept until a person moves it away.
4. [ ] Review the web UI for decisions made for nrw-as-watcher that no
   longer make sense. Starting points: the Experiment page's `arriving` /
   `settling` / `quarantined` states and its `arriving` filter
   (`static/experiment.js:21-24`, `:200-203`; `templates/experiment.html:36`);
   the Settings page's settle time and "Watcher" choice
   (`templates/settings.html:71-87`); the session task box's "An unattended
   session needs this" (`templates/experiment.html:254`).
5. [ ] Docstrings and comments that cite `nrw agent watch` (`arrival.py`,
   `experiment/apply.py`, `experiment/model.py`, `experiment/config.py`,
   `experiment/sources/local.py`, `session.py`) and
   `tests/test_experiment_render.py`, which imports `watch`.
6. [ ] Moots the watcher's partial-run HIGH finding (item 4 of the
   settled-is-complete section); item 3 bears on items 1 and 6 there.

## Two `nrw fit run` at once can crash on the hash cache

Found 2026-11-20 on copper-oxide/sample3: two fits started together in one
project; one died before fitting with `FileNotFoundError: .nrw/cache/hashes.json.tmp
-> hashes.json` (`commands/fit.py:362` -> `provenance/hashing.py:169`). `HashCache.save`
writes a fixed temporary name and renames it, so the second process's rename finds
the file already moved. No result was written, so nothing was corrupted, but a batch
of fits launched in parallel loses some of them.

1. [ ] Write the temporary file under a unique name (`tempfile.NamedTemporaryFile`
   in the same directory, or the PID in the name) and rename that.
2. [ ] Treat a lost race as harmless: the cache is a cache -- catch the rename
   failure, keep going, and let the next run rebuild the entry.
3. [ ] Test: two concurrent `save()` calls on one path both succeed.

## The agent guard refuses commands that only mention a guarded command

Found 2026-11-19: `nrw agent guard` (the PreToolUse hook) refused a shell
command that appended Markdown to this file with a heredoc, because the text
contained the words of a person-only AuRE command. Nothing was being run. The
match is on the command line's text, so a heredoc, an `echo`, or a `-m "..."`
note that quotes the command is refused too.

1. [ ] Match the command words that will execute (shell-split the line; skip
   heredoc bodies and quoted arguments to other programs), not substrings.
2. [ ] Test: a `nrw note -m` whose message names the guarded command is allowed.
