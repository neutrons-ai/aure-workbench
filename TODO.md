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

1. [x] Apply `posterior_tools` to recorded nrw DREAM fits: copper-oxide/sample1
   `reports/evidence_table_230546.py`, 12 fits (2026-11-19).
2. [x] Compare on copper-oxide/sample1 (2026-12-01; AuRE's estimates on the
   draw each fit reported, burn-in trimmed and outlier chains set aside). Six
   decisive pairs (oxide vs none, ln B 295-1133): bridge within 1.0 nat of
   dynesty, Laplace within 3.4, chi2_total + k ln n BIC within 4.1; nrw's
   n ln(chi2_red) + k ln n BIC understated ln B by 27-57%. Four marginal pairs
   (Ti held vs free; workaround vs final), dynesty / bridge / Laplace / BIC in
   ln Z units: +1.3 / +1.8 / +0.5 / -1.1, +3.3 / +3.2 / +2.2 / +0.2,
   -0.5 / 0.0 / -2.1 / -3.7, +1.4 / +2.5 / +1.1 / -0.4. With AuRE's rule
   (decide above max(1 nat, 2 sigma)) bridge reached dynesty's verdict on all
   ten, Laplace on two of the four marginal ones, BIC on none. Bridge's quoted
   error (0.03-0.07) understates its up-to-1.1-nat disagreement with dynesty.
   7 of the 12 fits are AuRE-provisional (split-R-hat 1.22-1.37); 6 have a
   Laplace-bridge gap above 1 nat.
3. [x] Reported in `nrw assess` beside BIC (`evidence` line, `assessment.json`,
   `evidence-not-gaussian` warning above a 1-nat Laplace-bridge gap), on the
   fit page and the sample's Fits table. BIC is now chi2_total + k ln n,
   AuRE's form.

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

## Retire nrw's watching: `nrw agent watch`, and settling in `nrw experiment`

The person's call (2026-11-19, narrowed 2026-11-30): watching for settled
measurements and starting sessions is done outside nrw, so nrw drops its own
watcher. Starting sessions left nrw as well (2026-12-14): `nrw agent brief`
says what a session is (prompt, task, limits, `--task-file`), agent-launcher
runs it, and `nrw agent guard` still refuses what a session may not do.
Arrival is not nrw's concern anywhere: `nrw experiment` stops judging
settling too, and copies a run whose segments do not fit together rather
than hold it back (2026-11-30). This takes in what was left over from the
settled-is-complete build.

1. [x] Remove `nrw agent watch` (`cli.py` `agent_watch_command`,
   `agent/watch.py`, `tests/test_agent_watch.py`) and its docs
   (`docs/agent.md`, the `nrw.toml` template's mention of it). This ends the
   watcher's HIGH finding from the settled-is-complete review -- it could fit
   a run's first segment alone and never refit the full run -- and the
   `docs/agent.md:278-284` promise that it cannot.
2. [x] Remove both checks `nrw agent run` borrows from `agent/watch.py`,
   rather than move them. The still-arriving warning
   (`session._observe_arrival`): arrival is not nrw's concern. The "DO NOT
   FIT these runs" quarantine list (`session._observe_quarantine`): a person
   may start a session over any data, including runs they want to check, so
   a session's prompt is the wrong place to forbid them. Then remove what in
   `arrival.py` only those served.
3. [x] `nrw experiment` stops judging settling: no `settle_seconds`
   (`[experiment.source]` in `nrw.toml`, `SETTLE_RANGE` in
   `project/experiment_schema.py`, the Settings page), no `arriving` /
   `settling` / `clock-skew` states (`experiment/status.py`, `views.py`,
   `live.py`, `apply.py`, `arrival.py`), and `tiled/data.py` stops dating
   pulled files back (`PULLED_AGE`). `arrival.py`'s docstring, which says a
   settled run needs evidence about the sequence of runs to count as
   complete, goes with it, and so does the unused `SourceRun.last_subrun`
   (`experiment/inventory.py`). Decide first: settling is what keeps `apply`
   from copying a file the reduction is still writing. Without it, such a
   copy is kept, and the finished file is later reported as SOURCE_CHANGED,
   "probably re-reduced" (`apply._already_copied`), with the partial copy
   kept until a person moves it away.
4. [ ] `apply` copies a run whose segments do not fit together -- a missing
   segment, a subrun mismatch, a run filed as both steady and time-resolved
   (`arrival.segment_problems`, `agent/watch.quarantine_reason`) -- and
   reports the problem as an attention item, rather than deferring the run
   (`experiment/apply.py:571` DEFERRED, `:129` `ATTENTION_ACTIONS`). The
   `quarantined` state goes.
5. [ ] `spec/resolve.py` stops refusing `segments: auto` when a header plans
   more segments than are on disk: copying a run before its last segment is
   now the normal case. Only `_autoreduction.dat` headers carry a plan.
6. [ ] `nrw check` flags a fit whose run has gained a segment since (a
   `run-gained-data` check): today it compares only the files the fit read,
   so a fit of segment 1 of 3 stays current after 2 and 3 arrive. A version
   was built once and dropped uncommitted (about 55 lines in
   `commands/provenance_cmd.py`); it has to be written again.
7. [ ] Review the web UI for decisions made for nrw-as-watcher that no
   longer make sense. Starting points: the Experiment page's `quarantined`
   state; the Settings page's "Watcher" choice (`templates/settings.html`);
   the session task box's "An unattended session needs this"
   (`templates/experiment.html`).
8. [x] Docstrings and comments that cite `nrw agent watch` (`arrival.py`,
   `experiment/apply.py`, `experiment/model.py`, `experiment/config.py`,
   `experiment/sources/local.py`, `session.py`) and
   `tests/test_experiment_render.py`, which imports `watch`.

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

## A quarantined run cannot be marked complete by hand

Found 2026-12-14. A run whose files fail a check is "quarantined"
(`experiment/status.py` `judge`, from `SourceRun.problems` in
`experiment/sources/local.py`), stays under "needs a look" on the Experiment
page, and is not copied. Nothing lets a person overrule that. A tNR run, for
one, is not expected to have a full set of segments, and the person knows it is
complete.

1. [ ] A recorded decision per run ("complete by hand", with who, when and the
   reason) that `judge` honours: state `complete`, reason saying it was a
   person's call and what the check had found.
2. [ ] Set and undo it from the Experiment page (an action on a quarantined
   row) and from the command line.
3. [ ] Decide what happens when the run's files change after the decision
   (re-reduced, a segment added): keep it, or quarantine again.
4. [ ] Tests: a decided run is copied and leaves "needs a look"; undoing it
   puts it back.

## Show when a run was measured

Found 2026-12-14. An experiment can span several beamtimes, so two runs can
carry the same sample name from different beamtimes. Telling them apart, to
make samples with better names, needs when each was acquired. The header's
start time is read (`SourceRun.start_time`) and `experiment/views.py` sends it,
but the Experiment page does not show it, and no end time is read at all.

1. [ ] Show a run's start time on the Experiment page, and its end time where a
   header or the source records one.
2. [ ] A way to see the rest of what is known about a run: title, IPTS,
   segments and their angles, files.
3. [ ] Sort or filter the runs by date.

## The Experiment page's action bar pushes the table down

Found 2026-12-14. Selecting a run shows the "N selected" bar (`#expt-bulk`,
shown and hidden with `d-none` in `renderBulk()`, `web/static/experiment.js`),
and the table moves down by its height. The next checkbox is no longer where it
was, so selecting several runs means finding the row again each time.

1. [ ] Keep the bar's space when nothing is selected (hide it with
   `visibility`, or a fixed-height slot), so the table does not move.

## Two fits of the same inputs share a short id

Found 2026-12-14, in an unattended session on aure-validation's
`cu_film__Cu_1__206915`. The session started a DREAM fit in the background; its
result directory looked empty and `nrw ls` did not list it, so the session took
it for dead and started it again. Both finished:
`20261214-144715Z-6b123a33` and `20261214-144829Z-6b123a33`, the same
computation twice. They share the short id by design (`make_fit_id`,
`provenance/record.py`: replicates are meant to be visible). But `6b123a33` alone
no longer names one fit: the lookups refuse it as ambiguous, and a report's
citations are reduced to the hash (`_cited_fits`, `commands/report.py`), so a
report citing either fit cites both. The session said a short id "silently
resolves to the earlier one"; the lookups in `provenance/lookup.py`,
`provenance/curation.py`, `provenance_cmd.py` and `web/project.py` refuse it, so
that claim is unconfirmed.

1. [ ] `nrw ls` shows a fit that is still running, so it is not taken for dead
   and started again.
2. [ ] Report citations and `nrw report --check` tell replicates apart when a
   report gives the full id, and say when a short id names several fits.
3. [ ] Decide whether `nrw ls` and the page mark replicates, since their short
   ids cannot tell them apart.
