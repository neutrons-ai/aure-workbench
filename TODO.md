# TODO

## Path-to-path ties (`same_as:`)

Lower priority. A parameter cannot be tied to a different path (`CuOx.rho` to
`Cu.rho`). Per-state stacks cover a layer present in only some states; this is
for the cases they do not.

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

## 2026-12-18 — cell1-popc-ddecane-1to0: two schema gaps, worked around with `post_build`

**What I was doing.** Writing the model specs for the same task.

**The gaps.** `nrw model validate` flags every `post_build` and asks what was
needed. Two things, in all five specs:

1. **A solvent volume fraction shared by several layers.** The declared model is
   "one solvent volume fraction shared by the head and core layers", i.e.
   `rho_layer(contrast) = (1 - phi)*rho_dry + phi*rho_solvent(contrast)`.
   `parameters:` can share a parameter or free it, but it cannot build an
   expression out of two of them, so the arithmetic is verbatim Python.
2. **One roughness across several layers.** A parameter path addresses one
   layer, so "one bilayer roughness carried through four lipid interfaces"
   cannot be said in the spec either. Same for tying the two leaflets'
   headgroup thickness to one parameter, and for tying the interstitial water's
   SLD to the bulk solvent's.

Both are ordinary soft-matter modelling, not exotica — a `mixture:` or
`solvated:` layer kind, and a way to point several layers at one parameter,
would remove every line of `post_build` written here.

**A trap worth recording while I am at it.** The generated
`if __name__ == "__main__":` block is emitted *above* the `post_build` code, so
`python <model>.py` runs `_check_links()` and prints a chi-squared for the model
**before** `post_build` has rewired it. Under `nrw fit run` the guard does not
fire and `post_build` does apply, so the two disagree. Each spec's `post_build`
therefore ends with its own `_check_solvation()` assertion, which runs at import
and does fire under `nrw fit run`.