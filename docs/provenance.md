# Provenance

Run any refl1d script -- including one you wrote by hand years ago -- and it
comes out with a complete, queryable record:

```bash
nrw fit run samples/Cu/models/cu-d2o.py --method dream --samples 5000
nrw ls                        # every fit, newest first, with freshness
nrw whence figures/fig3.svg   # what produced this?
nrw promote <fit_id> --as final --reason "converged; SLD band excludes null"
nrw check                     # CI-able: fails if a result went stale
nrw pack <fit_id>             # a zip a collaborator runs with only refl1d
```

Each fit writes an immutable directory holding the frozen script, every input
file with its sha256, the exact package versions and git state (with a patch if
the tree was dirty), and the bumps output. `nrw whence` traces a figure back to
that record even after it has been copied out of the project, because the
figures a fit writes are stamped with its id when it finishes.

**Its notes are the exception, and each change to them is logged.**
`nrw note` and `nrw assess` write a fit's `NOTES.md` and `assessment.json`
after it runs, and you edit `NOTES.md` by hand. Each change to the files a
fit's Tiled record carries is appended to `.nrw/index.jsonl`, with who, when
and how, and each file's sha256 before and after. A change nrw did not make is
found by its digest the next time `nrw check`, `nrw note`, `nrw assess` or
`nrw tiled push` looks, and logged as "edited outside nrw", with who found it
and when the file was written. Every version of `NOTES.md` and `model.md` is
kept beside the fit's results, in `samples/<sample>/history/<fit_id>/`, so any
two can be compared. `nrw whence <fit_id>` lists each change and where each
version is kept. On the fit's page in `nrw serve`, the **History** panel, below
Provenance, shows the same timeline, with what was decided about the fit and
each push to Tiled; each kept version opens to what changed from the one
before. **Show Tiled's versions** reads the fit's record on Tiled, version by
version, and marks a version's `NOTES.md` as yours, seen on a pull, or not seen
here: changed somewhere else. It is offered when the server is bound to this
machine, since it reads Tiled with your login.

**The catalog's changes are logged too.** Each save of the runs, samples or
experiment context appends a line per record it changed to
`experiment/changes.jsonl`: who, when, how, and each field before and after.
A push signs each record it writes on Tiled with who pushed it, and logs it;
a pull logs who pushed the values it took. `nrw tiled history samples/S1`
lists a catalog record's versions on Tiled. In `nrw serve`, the clock beside
a catalog record opens the same history in a new tab. See
[experiment.md](experiment.md), "Where it is stored".

Re-running an identical fit is recorded as a replicate of the first, and a
result whose data has changed underneath it is reported as `STALE` everywhere
it appears.

Fits are curated on the fit pages of `nrw serve` — star, finalize, discard,
restore and delete — or with `nrw fit star`, `unstar`, `discard`, `restore`
and `delete`; **Finalize** on a page is `nrw promote --as final`. A discarded
fit leaves the listings (`nrw ls --all` shows it) but keeps its files until you
delete them, which is refused while another fit reads them, and the record that it
ran is never lost. A sample's final fit is published to the ISAAC Portal from
its page, or with `nrw isaac export` and `nrw isaac push`, and each push is
recorded with the fit. See [experiment.md](experiment.md#curating-fits).

`nrw pack` closes the last gap. A result directory records the *hashes* of its
data, not the data, so it describes a fit nobody else can run. A bundle carries
the measurements themselves at the paths the frozen script expects, plus a
`verify.py` that applies the recorded best-fit parameters and checks
chi-squared against the value it should get. The recipient needs refl1d, bumps
and numpy.
