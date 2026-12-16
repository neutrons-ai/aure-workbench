# Experiment sources, feeds and stores: how the pieces plug in

The Experiment page (see [experiment.md](experiment.md)) answers three questions,
each behind its own small interface in `nr_workbench.experiment`, so each can be
replaced without touching the others or the page:

| Question | Interface | Built | Planned |
|---|---|---|---|
| Where does the reduced data come from? | `DataSource` (`experiment/sources/`) | a local folder | none: `nrw tiled pull --data` copies Tiled's files into it |
| How do we learn that a run exists? | `RunFeed` (`experiment/feeds/`) | files appearing in that folder | the SNS web monitor |
| Where is the organization kept? | `CatalogStore` (`experiment/store.py`) | parquet in the project | none: `nrw tiled push` publishes a copy |

They are configured independently in `nrw.toml` (`[experiment.source]`,
`[experiment.feed]`, `[experiment.catalog]`), on the Settings page of
`nrw serve`, or with `nrw experiment settings`. A planned kind is refused by
name, never replaced by the local folder: falling back would quietly watch a
path nobody chose.

**How a new kind reaches the page.** The Settings page and `nrw experiment
settings` list every kind from one registry, `SOURCE_OPTIONS`, `FEED_OPTIONS`
and `CATALOG_OPTIONS` in `project/experiment_schema.py`: the built ones to
choose from, the planned ones shown as coming. Adding a kind means building
it, registering it in `open_source`, `open_feed` or `open_store`, and setting
`available=True` on its `Option`. The kind lists the registries check, and
every surface, follow from that one flag.

## A measurement, and what a source lists

A **measurement** is what the catalog calls a run: it is keyed by its first run
number, and it is made of N angle segments, each reduced from its own subrun,
plus other **artifacts**. Today the one other artifact nrw reads is the
combined curve, every segment stitched into one file.

A source lists every artifact of a measurement it can see (`SourceRun.files`,
each with its `role`). It does not decide which ones matter. That is one rule,
in `instrument/reduced.py` beside the file-name grammar: `fitting_names` gives
the segments, or the combined curve when there are no segments. The
`_autoreduction.dat` reduction's combined curve
(`REFL_<run>_combined_autoreduction.dat`) is listed and never fitted, since
AuRE reads every `_autoreduction.dat` file as a segment. This is the
rule `nrw model new` fits by. Apply copies exactly those files
(`SourceRun.fitting_files`), so a sample holds what a fit of it reads, and the
quick look plots the same ones. A new artifact kind, such as tNR slices or a
reduction sidecar, gets a role there first.

## `DataSource`: files and their bytes, nothing else

```python
class DataSource(Protocol):
    kind: str
    def describe(self) -> dict: ...
    def inventory(self) -> Inventory: ...        # every run it can see, now
    def read_bytes(self, file: SourceFile) -> bytes: ...
```

A source never decides anything. Two decisions are made once, outside the
sources, so that every source is held to the same rules:

- **Whether a run is complete**: `experiment/status.py`.
- **How a copy is made safely**: `experiment/apply.py` (staged, whole-run,
  never overwriting).

Rules a source must keep:

- **Hand back the original bytes under the original name.** The header carries
  the incident angle (in radians) and the dQ convention (FWHM or sigma, a 2.355×
  difference). The `new_reduction` dialect records the segment number *only* in
  the filename. A source that re-encodes the data, or renames it, changes fits.
- **Name files exactly as the reduction does.** Apply accepts only names that
  `instrument/reduced.canonical_name` reproduces byte for byte.
- **`SourceFile.version` must change when the bytes do.** It is how "the facility
  re-reduced this after we copied it" is noticed. It may change when the bytes
  do not; apply then compares digests.
- **Never raise for missing data.** An unreachable source is an `Inventory` with
  `reachable=False` and a problem saying why.
- **`read_bytes` raises `SourceChangedError`** if the file is no longer the
  version listed. It is called under a deadline (`nr_workbench.bounded.Bounded`,
  with `SOURCE_TIMEOUT` from `experiment/sources`), so a slow source costs a
  request a timeout, not a thread.
- **`probe()` is optional, and cheap.** It backs the Settings page's **Check
  folder** and `nrw experiment settings --check`: a look at a source *before*
  it is chosen. It lists once and reads only the newest few runs, never the full
  inventory, and returns a `Probe`. A source without it is refused as "cannot be
  checked yet". The check builds the source exactly as the watcher would
  (`experiment.workspace.check_source`), so it reads the place that would be
  watched and no other.

**Where Tiled keeps an experiment.** On the facility server an experiment is
a container another process makes: the facility's `neutrons/REF_L/IPTS-<n>/`,
or a project's `projects/isaac/IPTS-<n>/` (`TILED_EXPERIMENT_PATH` names the
node it is under, `neutrons/REF_L` when none is named). The facility's keeps
the reduced files in `reduced/<run>/`: a node per reduction of the run, named
for its time, and `latest`, the newest, each holding that reduction's files
as `bytes` nodes, sometimes in a folder (`new_reduction/`); nrw reads each
run's newest. A project's keeps them in `autoreduction/`, as flat `bytes`
nodes named as the files. A Tiled *source* is not
planned: the folder stays the source, and away from the mount `nrw tiled pull
--data` copies those files into it ([Tiled](#tiled-kept-in-step-by-nrw-serve-and-by-nrw-tiled),
below). Nor is a Tiled feed: nothing the poller runs talks to Tiled.

The in-memory source in `tests/experiment_fixtures.py` is the second
implementation that keeps this interface from quietly becoming folder-shaped.

## `RunFeed`: "run N exists"

```python
class RunFeed(Protocol):
    kind: str
    def describe(self) -> dict: ...
    def poll(self, inventory: Inventory) -> FeedUpdate: ...   # a snapshot, not a delta
```

The feed is separate from the source because other feeds know different things,
and know them sooner:

- **The folder feed** (`feeds/directory.py`) learns of a run when its files
  appear. It is built on the source's own listing, so the folder is read once
  per poll.
- **The SNS web monitor** (`monitor.sns.gov`) reports each run as it is
  *acquired*, before any reduction exists. The page shows such a run as
  **awaiting reduction**, a state the folder can never show. The monitor's run
  lists need an ORNL login, so a monitor feed needs credentials. They belong
  where ISAAC's key does, in the project's `.env`, `~/.nrw` or the shell:
  never in `nrw.toml`, which is committed.

A feed returns every run it currently knows. `experiment/live.py` works out
what changed, so a feed never keeps state about what it has already said. If a
remote API only offers deltas, keep the accumulated set inside the feed.

**Acquisition is not reduction.** Each angle's `.dat` file is written once
*that angle* has been measured, so a run's segments arrive one by one. A run is
complete as soon as its files are listed, and a segment that lands later is
more data for the same run (`status.judge`). How many segments it has, as
recorded with `nrw experiment assign --segments`, or else as its reduced files
plan, only says how many are still to come. A feed's announcements play no
part in that: a monitor feed announces the run being measured with
`state="acquiring"`, and the page shows it as awaiting until its files appear.

## `CatalogStore`: the organization

```python
class CatalogStore(Protocol):
    def describe(self) -> dict: ...
    def load(self) -> Catalog: ...
    def load_report(self) -> tuple[Catalog, tuple[Problem, ...]]: ...  # and what it recovered from
    def update(self, *, runs=(), samples=(), now=None) -> Catalog: ...
```

`update` takes **edits**, not a whole catalog. Each edit carries the revision of
the record it was based on:

- a concurrent edit to a *different* record is merged;
- an edit made against a *stale* record raises `RecordConflict`.

A facility service holding the same tables should keep those semantics.
Otherwise two people editing one experiment overwrite each other.

### Sharing it: a copy, not a store everyone writes

The catalog is kept in the project, and committed with it. It is shared the
way the project is, through git, and with everyone on the experiment and other
programs by `nrw tiled push`, which publishes a copy that `nrw tiled pull
--context` brings into a colleague's project (see
[Tiled](#tiled-kept-in-step-by-nrw-serve-and-by-nrw-tiled), below). No other kind of store
is planned: one that every member's project read and wrote as it went was
built and withdrawn twice, on 2026-09-28 and 2026-10-27.

Should one be built again, it implements `CatalogStore` above, and must:

- **Keep revisions.** Every record carries one, and an edit made against an
  older one is refused with `RecordConflict`, never applied over the newer.
- **Check what it is given.** Records written by other programs arrive
  unchecked. Before a value is used, it must meet the rules `experiment/model.py`
  applies to the page's own edits: sample ids that are safe as folder names,
  one-line values without `|` or line breaks, and prose without headings or
  comment markers. Every one of these is written into `sample.md`, which people
  and the unattended agent read as the sample's truth. A measurement's name is
  written into no file: it is one line, and may hold `|`.
- **Answer within a deadline.** A page or command that waits for a service that
  stopped answering must fail after a timeout, and say which service.
- **Never fall back to the project's files.** An edit meant for everyone must not
  land where nobody else looks.

Sharing one set of parquet files between projects was built and withdrawn:
files on a network mount do not make a database. See the branch
`shared-catalog-attempt`.

The parquet store's schema follows data-assembler's lakehouse split: run rows
carry a nullable `sample_id`, and samples are their own table. Columns a store
does not know must survive a save. A newer schema version must be refused, not
read partially.

## Tiled: kept in step by `nrw serve`, and by `nrw tiled`

Tiled is reached through the official client, which is installed with nrw,
with the person's own login: by the `nrw tiled` commands a person runs, and by
`nrw serve` on a server bound to this machine, which keeps the catalog in step
(below). Nothing the poller or an agent runs talks to Tiled, and the guard
refuses every `nrw tiled` command, and Tiled's own command line, to an agent.

**`nrw serve` keeps the catalog in step.** With a Tiled server and an IPTS
set, and the server bound to this machine, `nrw serve` checks the
experiment's `context/` every minute while a page is open, soon after each
save, and when a page comes back into view. An experiment whose catalog
Tiled does not hold yet is shared only when asked: **Share on Tiled**, on the
Experiment page, makes every record readable by everyone on the experiment.
After that, what was changed here only is pushed at once, signed and logged,
as `nrw tiled push` would, unless the record changed on Tiled in the moment
since it was read: the next check then shows it as a conflict. What was
changed on Tiled is offered, not taken: the nav bar says how many updates or
conflicts there are (and how many measurements on Tiled are new here, which
the **On Tiled** panel lists: below), the Experiment page's **Tiled** panel
lists them, and
marks each such sample and run. **Pull updates** takes every update; a record
changed on both sides in different fields is written with both changes, here
and on Tiled. A conflict -- one field changed on both sides -- waits for
**Resolve…**, which shows the two values, and the one both last had, field by
field; the value chosen is written here and pushed, for that record alone, and
only if Tiled's value is still the one shown. A record that went back here,
by `git` or a restore, is a conflict too: nothing older is pushed over Tiled
unasked. What a pull changes in a
sample is written into `samples/` as a save writes it. When Tiled cannot be
reached, or the login has lapsed (`nrw tiled login`), the nav bar says so,
and what is saved here is pushed once it can be. `nrw tiled sync` does the
same from the command line, and stops on a conflict.

**Starred and final fits are kept in step the same way.** After a fit has
run, only what is said and written of it can change: its star, its labels
with their reasons, whether it is set aside or its files deleted, its
`NOTES.md` and `model.md`, and its assessment. A fit starred or finalized here
is pushed whole by the next check; a change to one already on Tiled is pushed
as it is made. A fit no longer starred or final is compared, and pushed, by
its curation alone, as a push writes it. The fits that were starred or final,
and not on Tiled, when the project began to sync wait for **Share fits** on
the Tiled panel (or `nrw tiled push --only fits`). A change made on Tiled is
offered as an update: taken, its notes and assessment are written over this
project's, each version they replace kept in the sample's `history/` and
logged; a star is given; a fit is set aside; a label is taken as it was given
there, with its reason, who gave it and when, from the fit of the same sample
that held it -- unless the fit's inputs changed here since it ran, when a
person decides. Nothing is taken away here: not a file Tiled's copy lacks,
not a label Tiled no longer gives, not the files of a fit deleted there. Parts
changed on each side merge; one part changed on both is a conflict. A fit only
Tiled holds is listed, not pulled: **Rebuild here**, on the Tiled panel, or
`nrw tiled pull --fits`, rebuilds it, with its data and its model.

**A note's HTML is shown, not run.** A note, a report or a `sample.md` is
rendered from its markdown alone: HTML written into it, here or taken from
Tiled, shows as the text it is. Every page of `nrw serve` also says, by its
Content-Security-Policy, that only its own scripts run. Other commands that change the catalog, such as
`nrw experiment assign`, only save: the next sync, from `nrw serve` or
`nrw tiled sync`, pushes what they saved.

| Command | What it does |
|---|---|
| `nrw join ADDRESS` | from the experiment's address, such as `https://tiled.example.org/neutrons/REF_L/IPTS-37602` or `https://tiled.example.org/projects/isaac/IPTS-37740`: finds the experiment on that server, logging in when no login is kept; then writes `TILED_URL` into `~/.nrw` and `TILED_EXPERIMENT_PATH` into the project's `.env`, pulls the catalog and the fits as `nrw tiled pull --ipts --context --fits` does (reduced files are copied by `nrw tiled pull --data`), and serves the project, opening its Experiment page |
| `nrw tiled login`, `logout` | Tiled's device-code login through Globus (the facility's server first asks which login: choose `globus`); the client keeps the login, and renews it, in its own token cache |
| `nrw tiled status` | whose the login is, whether the experiment is on Tiled, each record there, the experiment's context and each fit, against this project's, each record not the same on both sides marked with the side that changed it since both last agreed (↑ here, ↓ on Tiled, ⇅ both, merged, ! a conflict), whether each fit there is here, and which reduced files there the data folder lacks; last, the `nrw join` line to send a collaborator |
| `nrw tiled history RECORD` | each version of a record on Tiled, newest first: who pushed it and when, when Tiled replaced it, and which parts changed from the version before. RECORD is a fit (its id, or its end), whose parts are `NOTES.md`, the assessment, the curation, …; or a catalog record, `experiment`, `samples/<id>` or `runs/<run>-<kind>` (`measurements/<run>-<kind>` on the facility's node, where either name works), whose parts are its fields. `--diff NOTES.md`, or `--diff notes` for a catalog record, also prints the text differences. Reads only |
| `nrw tiled sync` | pushes each catalog record changed here only, takes each changed on Tiled only, writes one changed on both sides in different fields with both changes, then applies the catalog to `samples/`; a conflict (one field changed on both sides) is left, said with both values, and ends with exit code 1, as does a merge it could not push back; what it says after is what it did, read again from Tiled; `--dry-run` says what it would do. The command form of what `nrw serve` does, starred and final fits included; a fit only on Tiled is listed for `pull --fits` |
| `nrw tiled push` | writes the project's catalog to the experiment's `context/`, and its starred and final fits to `analysis/`; on the facility's node, a measurement's segment count goes into the facility's record of each of its runs; `--only context` or `--only fits` writes one. A record whose copy on Tiled changed since the two sides last agreed is held back and named, for `nrw tiled sync`; `--overwrite` writes it too |
| `nrw tiled pull` | all three of `--context`, `--data` and `--fits`, in that order |
| `nrw tiled pull --context` | writes Tiled's runs, samples and experiment context into the catalog, then applies it to `samples/` |
| `nrw tiled data` | the experiment's reduced files on Tiled, by measurement: the reduction listed, its segments, and its state against the data folder (new, partly here, here, re-reduced, rebuilt here, differs here), and whether Tiled has fewer segments than the catalog says it has; `--reduction`, `--combined` and `--json`. Reads only |
| `nrw tiled pull --data` | copies the experiment's reduced files the data folder lacks, replaces each it holds of an earlier reduction than Tiled's newest, then applies the catalog to `samples/` |
| `nrw tiled pull --data --run RUN` | the same for the measurement a run is of, whichever of its runs it is: its segment files of one reduction (`--reduction`), its combined file with `--combined`; `--run` repeats, and is also spelled `--runs` |
| `nrw tiled pull --data --replace-rebuilt` | also moves each file nr-watcher rebuilt from the monitor's report to `.rebuilt/` in the data folder, and copies Tiled's in its place |
| `nrw tiled pull --fits` | rebuilds each fit here as it was recorded, with the reduced files it read and its log of changes, and writes its spec and script into its sample's `models/`; a fit here already is left, and the pull says which of its files Tiled holds differently, who pushed them and when, keeping Tiled's `NOTES.md` and `model.md` in the fit's `history/` beside yours |
| `nrw tiled pull --ipts IPTS-37740` | outside a project, makes the experiment's project in `IPTS-37740/` once it is found on Tiled, and pulls into it |

`nrw tiled pull` with none of `--context`, `--data` and `--fits` pulls all
three. Reduced files that cannot be copied, because Tiled has no
`reduced/` or `autoreduction/` for the experiment yet or the data folder is not one nrw
can write (the facility's mount, for one), are then said, and the catalog and
the fits are still pulled. With `--data`, either stops the pull.

The server is `TILED_URL`, which has no default: until it is set, every
`nrw tiled` command says so. The experiments are under
`TILED_EXPERIMENT_PATH`, `neutrons/REF_L` by default. `TILED_API_KEY` is sent
instead of a login when set. All three are read as nrw's other settings are,
from the shell, the project's `.env`, `~/.nrw`, then `~/.aure`.

`nrw join` writes the server into `~/.nrw`, which every project reads, and
the node into the project's own `.env`, so each project names the node its
experiment is under and joining one changes no other project's. It writes
nothing until each check has passed. It stops when the shell names another
server or node, or a project's `.env` another server, which would win over
what it writes. It asks, once, when `~/.nrw` or `~/.aure` names another
server, which the person's other projects use whatever the shell or this
project's `.env` names; when a `TILED_API_KEY` would reach the address's
server, sent by this join or, once `~/.nrw` names it, by the other projects;
and when a project made already is under another node, which joining moves it
from. Last, it finds the experiment on the address's server.

**What a push writes.** In the experiment's node, `context/` holds `runs/`
and `samples/`, with one container per record: nrw's fields are its metadata,
and one spec names it (`context-run` 2 and `context-sample` 2 under
`projects/isaac`). On the facility's node, `neutrons/`, nrw's records of
measurements are in `context/measurements/<run>-<kind>` (`context-measurement`
1), named for the measurement's first run, beside `context/samples/`
(`context-sample` 3); `context/runs/<run>` holds the facility's own record of
each run (`context-run` 4): its title, its start time and its place in its
measurement, written by the facility's programs; its place in its measurement
and how many runs that has, any program may correct. nrw reads those, and
writes only a measurement's segment count into them (see below). Each
record links what it is joined to, as paths on the server: a run its sample
and its files in `reduced/` (of the run's newest reduction) or
`autoreduction/`, and on the facility's node the facility's record of each of
its runs; a sample its fits, a fit its sample, its
runs and each reduced file it read; `ipts`, `sample_id`, `run`, `runs`,
`labels` and `starred` are top-level fields, for search. `context/` and
`analysis/` each carry a header (`ipts`, `written_by`, `server`, `node`,
a `guide` naming each tree, its fields and the query that answers each
usual question, and `schemas`, the JSON Schema of each spec in the tree, by
name and version) and their spec, and `context/`, once it is
written on the Experiment page, the experiment's own context under
`experiment`: its summary and notes, written first and merged over what is
there. Samples are written before their runs. Other programs may read and
write there too.

**The schemas.** Each spec nrw writes has a JSON Schema, in
`src/nr_workbench/tiled/schemas/<set>/<name>-<version>.json`: what the node
is, what each field means, and how to write it. A writer replaces the fields
it writes and keeps every other field on the node, so another program may add
its own beside nrw's; of the fields both write, the last writer's stay. The
node an experiment is under picks its set: `isaac` under `projects/isaac`
(and any node nrw does not know), `neutrons` under the facility's
`neutrons/`. A push checks each node it would write, as it would write it,
against its schema, and writes nothing when one breaks it.

Each field of a `neutrons` schema says who may write it, in `x-writers`:
`nr-workbench`, `facility` (the facility's own programs) or `*` (any program,
the last writer's value staying). One marked `x-fixed` is written once, when
its record is made, and never changed: a run's number is the facility's, and
a measurement's first run, kind and IPTS, and a sample's id and IPTS, are
fixed when nrw makes them. A field no
schema names is the program's that adds it. A push writes only the fields nrw
may write, and writes nothing when it would change one it may not, naming
it. Of a measurement, any program may write its sample, whether it is used,
its type, condition, note and name; its links and nrw's bookkeeping are
nrw's. A measurement's segment count, recorded with `nrw experiment assign
--segments` or on the page, has no place in nrw's own record of it. On the
facility's node, a push, and a sync that pushes, write it as
`measurement.segments` into the facility's record of each of the measurement's
runs that says which measurement it is of, with `written_by`, and leave every
other field as the facility wrote it; a record that says no measurement is the
facility's to make. A sync that has no record to push does not write it:
`nrw tiled push` does. Nothing takes the count back from those records into
the project. A fit, its curation included, is nrw's alone. A line any program may
write says in its schema, with a `pattern`, what nrw would refuse in it when
pulled: a line break, and in a type, a condition or a sample's title, `|`.

The two sets describe the same records. `neutrons` keeps at the top level
the fields another program reads, named as the facility names them, and
nrw's own bookkeeping apart, under `nr_workbench`:

| Record | `isaac` | `neutrons` |
|---|---|---|
| run | `context/runs/<run>-<kind>` | `context/measurements/<run>-<kind>` |
| run | `measurement` | `measurement_type` |
| run | `title`, `start_time` | none: the facility's record of the measurement's first run, `context/runs/<run>`, holds them; `links.runs` links the record of each of its runs |
| run | none | `name`, the measurement's name; empty, it reads as its first run's title |
| sample | `fits_to_perform` | `analysis_plan` |
| run, sample | `rev`, `updated_at` | `nr_workbench.rev`, `nr_workbench.updated_at`; and `written_by`, the program that wrote it |
| fit | `index`, `sample`, `run_key`, `inputs_digest`, `data_digest`, `script_sha256`, `stack`, `changes`, `manifest` | the same names, under `nr_workbench` |
| fit | `nr_workbench`, nrw's version | `nr_workbench.version` |

So a record names its own version in each set: `context-run` 2 in `isaac`,
`context-measurement` 1 in `neutrons`; `context-sample` 2 and 3;
`analysis-fit` 3 and 4. nrw
reads a record by the spec it names (`tiled/schema.py`), so pull, sync and
history work the same on either node. A write merges `nr_workbench` with what
is there field by field, as it does the node's other fields: a fit's curation
pushed alone leaves the rest of it as it was.

**Fits.** `analysis/` holds a container per sample, and one per fit in it:
`analysis/<sample>/<fit_id>/`, for each starred fit and each sample's final
one. Tiled 0.2.18 takes no file from a project member, so a fit's record is
its metadata (spec `analysis-fit`, version 3, or 4 under `neutrons/`). It is the fit as analysed
data, in four parts, each file as text with its sha256:

- **The model**: bumps' own file of the fitted problem, `fit/<model>.json`.
  It holds the stack, every parameter at the fit's value with its bounds,
  the instrument's settings and the measured data. refl1d loads it as it is
  (`bumps.serialize.deserialize`), and computes R(q) and the SLD profile from
  it.
- **The intent**: `spec.yaml` and `model.py`, with `model.md` and `NOTES.md`.
- **The result**: each parameter with DREAM's statistics (std, median, 68%
  and 95% intervals), bumps' `.par` and `-err.json`, the chi-squared, points,
  free parameters and convergence, the assessment, and each segment's
  `-refl.dat` (Q, the data and the theory), `-slabs.dat` and SLD profile,
  thinned to at most 400 points.
- **The provenance**: the reduced files as the fit read them, with the
  headers that name their reduction, by their paths in `inputs.json`; the
  fit's index line, `inputs.json`, `manifest.json` (without the keys of its
  `ndip-tool-result/1` envelope) and `env/versions.json`;
  the fitter, its settings and the seed; the curation, with each promotion's
  reason, who and when; and who pushed it, when: the computer login
  (`pushed_by`) and the identity Tiled took the login to be (`pushed_as`); and
  each change to its files since it ran, as this project logged it
  ([provenance.md](provenance.md)). A reduced file changed since
  the fit read it is named, with why, and not carried.

A record is about 250 kB for a fit of three segments. The chains and the
figures stay here: `nrw fit run --from` makes them again. A fit unstarred,
discarded or deleted here keeps its record on Tiled, and the next push writes
its curation over Tiled's copy, with who pushed it and when. Nothing is
removed there.

**A push holds back what changed on Tiled.** A push writes each record that
differs over Tiled's copy, keeping the fields another program keeps on it,
and leaves the rest alone, so a push of what Tiled holds writes nothing. A
record, a fit or the experiment's context whose copy on Tiled changed since
the two sides last agreed (see below), or that differs when nothing says they
agreed, is held back: the push names it, marked as `status` marks it, and
points to `nrw tiled sync`, which takes Tiled's change and keeps this
project's. Each record is looked at again as it is written: one changed on
Tiled while the push asked whether to write is held back too, and named
after the write. `--overwrite` writes it over Tiled's copy all the same. A
record deleted on Tiled since the two sides last agreed is not held back: the
push writes it again, listed as new (`+`) before it asks, and `--yes` writes
it without asking. A record only Tiled holds is left, and `status` names it.
A record's revision and the time of its last edit are this project's own,
and are left out when it is compared: a record pulled from Tiled matches
Tiled's copy. `--dry-run` says what would be written, and Tiled keeps each
version a write replaced: `nrw tiled history` lists a record's versions, and
what changed between them. Each record a push
writes says who wrote it: `pushed_by` (the login), `pushed_at`, and
`pushed_as`, the identity the push authenticated as; for the experiment's
context they are inside `context/`'s `experiment`.

**What each side last agreed.** Each push and each `pull --context` keeps,
for every record the two sides then hold alike, its fields as both have them:
this checkout's *base*, in `.nrw/cache/tiled-base.json`, for this experiment
on this server. Against it, a record is *the same* on both sides, *yours*
(changed here since), *theirs* (changed on Tiled since), changed on *both*
in different fields, which merge, or a *conflict*: one field changed on both
sides to different values, for a person to choose. A record with no base yet
that the two sides hold differently is a conflict too. A record both last
held that is gone from one side since is *deleted* here or *gone* from Tiled:
`nrw tiled sync` leaves it, and `status` names it, while a push writes one
gone from Tiled again and a pull takes back one deleted here, each listed as
new before it asks. A value the catalog's
rules tidied as a pull took it (spaces trimmed, say) is not noted as agreed.

**Nothing untagged.** Whatever a push makes takes its parent's access tags,
and a parent with none is refused: under Tiled's tag policy, a node made
without them is its maker's alone, invisible to everyone else on the
experiment. A server keeps only tags sent as its own version of Tiled sends
them, so nrw requires the client of the facility server's version, 0.2.18: a
0.2.19 or later client sends them as `access_tags`, which a 0.2.18 server
ignores. A push reads back the first node it makes, and stops when the server
did not keep its tags.

**Pulling data.** `pull --data` copies each reduced file the data folder
lacks. Each lands under a hidden name of its own first and is renamed whole;
the folder watcher does the rest. Only names the reduction writes are copied.
It copies into the data folder `nrw.toml` names (the project's own
`incoming/` by default), or `--into DIR`, and checks it can write there
before anything is pulled.

A file the folder holds is compared by its bytes with each reduction Tiled
holds of it, by the sha256 each reduction's metadata names. One whose bytes
are an earlier reduction's is replaced with the newest; one like none of them
(edited here, or reduced elsewhere) is left, and deleting it is how Tiled's
is copied. A file that appears or changes while the pull runs is left too.
A file nr-watcher rebuilt from the monitor's report (its `# Reduction
nr-watcher … (rebuilt from the monitor's reduction report)` line, or
`"source": "nr-watcher"` in its `# Meta:`) is left, unless
`--replace-rebuilt`: it is then moved to `.rebuilt/` in the data folder and
Tiled's copied in its place. When a file is replaced, each sample's copy of
it follows, when the copy is unchanged since nrw copied it; the pull names
each. A project's node (`autoreduction/`) keeps no hashes: a file it holds is
here or missing.

`nrw tiled data` lists the measurements Tiled holds and the state of each,
and `--run RUN` pulls one: the measurement a run is of, its segments being
spread over the runs that measured them. A measurement is pulled in one
reduction, `_partial.txt` or `_autoreduction.dat`: the one named with
`--reduction partial` or `autoreduction`, else the one whose files are
here, else `[tiled.pull]`'s in `nrw.toml`, else the one Tiled has. Its
combined file, which may be stale on the facility's node (registered with
its first segment, and not again), comes only with `--combined`. Pulling a
measurement's second reduction asks first (`--yes` for a script): the folder
then holds both, and the Experiment page asks which to use.

```toml
[tiled.pull]
reduction = "partial"      # or "autoreduction"
combined = false
```

What was read of Tiled is kept in `.nrw/cache/tiled-reduced.json`, never
pushed: each run's reductions, the newest one's files with their sha256 and
those of the earlier reductions, and each measurement as compared with the
data folder at that read. Each `nrw tiled data` and `pull --data` reads again
only the runs whose `latest` moved, and so does each check `nrw serve` makes
while a page is open. `nrw tiled status` says which files a pull would copy,
before it is run.

**On the Experiment page.** The nav bar's Tiled badge also counts the
measurements on Tiled none of whose files are here yet, an excluded one not
counted. The **On Tiled** panel lists each measurement that is new here,
partly here, rebuilt here from the monitor's report, or re-reduced since it
was pulled, with its runs, its reduction and how many of its segments Tiled
holds; the reduction and the combined file are chosen above the list, as
`--reduction` and `--combined` choose them. Tick measurements, then **Pull**
copies their files as `nrw tiled pull --data --run` does, and **Replace**
moves a measurement's rebuilt files to `.rebuilt/` and copies Tiled's, as
`--replace-rebuilt` does; what the pull did is shown under the list. A
second reduction is copied only after **Copy the second reduction too**. The
files land in the data folder; the page lists them, and applies those of a
measurement already in a sample to `samples/` as it notices them there. **Exclude** and **Include** set the measurement's
`include` in the catalog, whether its files are here or not: a measurement
excluded may still be pulled, by a person or by nr-watcher, and is kept out
of the samples. The panel is shown on a server bound to this machine, which
reads Tiled with your login.

**Pulling the catalog.** `pull --context` writes Tiled's runs, samples and
experiment context into this project's catalog: a record the catalog lacks is
added, and one that says something else in it is replaced by Tiled's, after
one question (`--yes` skips it). A record only the catalog holds is left.
Each edit is held to the catalog's own rules, and a record they refuse is
named and nothing is written; a save made on the Experiment page meanwhile is
not written over either: pull again.

On the facility's node, a run's title and start time are the facility's: a
pull and a sync take them from its record of the measurement's first run,
for a run only the catalog holds too, and a difference in either is never
pushed, nor a conflict. Without such a record, a run's title comes from its
reduced file's header. A measurement's name is the catalog's own, and goes
both ways.

**Applying what was pulled.** After `--context` or `--data`, the pull applies
the catalog to `samples/`, as `nrw experiment apply --write` does: each
sample's `sample.md`, and the data of each complete run. The question the
catalog pull asks covers it. What needs a person, a conflict say, is listed
and left alone, and the pull still succeeds. `--dry-run` applies nothing.

**Pulling fits.** `pull --fits` rebuilds each fit as Tiled records it, in
`samples/<sample>/results/<fit_id>/`: its files, its curves at the thinned
profile, and its own copy of each reduced file it read, under its `data/` at
the path it read it from. Each of those files is also written where the fit
read it, in the sample's `data/`, when nothing is there: the fit's inputs are
then this project's, and its model in `models/` reads the data it was fitted
to. Its index line is then appended, as a fit line for the fit where the
record sits on Tiled, then its star and its labels, each promotion with its
reason, who and when. It is on the Fits page as it was.

Nothing is overwritten. A reduced file of the same name there already, such
as the facility's reduction applied first, is left, and the pull names it:
the fit then reads as stale, its own copy kept in its `data/`. A
`nrw experiment apply --write` afterwards leaves the pulled files alone too,
and lists each as a conflict to look at. A label another fit holds here, such
as the sample's `final`, stays that fit's, and the pull says so. A file in
the fit's directory there already is left, so a pull stopped partway is
finished by the next one, and a fit the index holds already is left whole. A
fit discarded or deleted is listed, and not pulled. So is a record that would
put a file outside its place: its sample, its id, its model and each of its
files must each be one name, and each reduced file's path must stay inside
the project, with no `..`. Anyone with write access to the experiment's node
can write a record there, so the pull holds each one to this before it writes
any of it.

Its `spec.yaml`, `model.py` and `model.md` also go into its sample's
`models/`, as `<model>.yaml`, `.py` and `.md`, to go on from. A model of that
name holding the same files is here already, and is left; one holding other
files is kept, and the fit's are written as `<model>-2`, as are a second
fit's of the same model, the final one taking the plain name. A push from the
project afterwards finds each pulled fit as Tiled holds it, and writes
nothing for it.

**Running a fit again.** `nrw fit run --from <fit_id>`, run in the project,
runs a recorded fit again from its own problem file, for a posterior of this
project's own. Its fitter, that fitter's settings and its seed are the fit's
own, but for those given on the command line; another fitter takes none of
them, and how many CPUs is this machine's to say. The new fit's inputs are
that file, with the role `problem`, and the measurements the fit recorded,
which the file holds: `nrw diff` of the two says the data are the same.
Bumps builds each class a problem file names and unpickles each function in
it, so a file that holds a pickled function, or names a class outside
refl1d's and bumps' own model classes, is refused before it loads; the fit's
script in `models/` still runs it, as code to read first. Its
settings name the fit as `regenerated_from`. It is this project's own fit,
with results of its own, to look at before going on, finalizing it or
exporting it to ISAAC. The pull prints this command for each fit with a
problem file, and the `nrw fit run` line of its script in `models/` for one
without.

**Starting from Tiled.** A colleague who joins an experiment starts a project
of their own, from the folder that is to hold it:

1. `nrw tiled login`.
2. `nrw tiled pull --ipts IPTS-37740`. Once the
   experiment is found on Tiled, it makes the project in `IPTS-37740/`, as
   `nrw init IPTS-37740 --ipts IPTS-37740` does, with its data folder,
   `incoming/`. It then pulls the catalog, the reduced files and the fits,
   in that order, and applies the catalog: it
   writes each sample's `sample.md` and copies its data. It leaves the
   reduced files the fits pull wrote, and lists as a conflict each one the
   facility's reduction holds otherwise.
3. `cd IPTS-37740`. Each fit is on the Fits page, as it was recorded. `nrw
   fit run --from <fit_id>`, the line the pull prints for it, runs one again.

`--ipts` takes the IPTS as `IPTS-37740` or `37740`. The project is `--root`
when given, else the project the command runs in, else `IPTS-37740/` in the
working directory. A project there already is pulled into when it is the
experiment's own, so the same command can be run again; one of another
experiment is refused, and nothing is written. No folder is made when the
login is missing or the experiment is not on Tiled, nor by `--dry-run`, which
is refused while the project is still to make. The experiment is looked up
with the settings the project's own commands read: a `.env` in the folder
that becomes the project counts, and one in a folder above it does not.

Without `--ipts`, `nrw tiled pull` runs in a project, and its experiment is
`[beamtime] ipts` in `nrw.toml`. `nrw init DIR --ipts IPTS-37740` makes such a
project, with the IPTS written in full: `nrw tiled` looks the experiment up
as written.

A push and a status run against a real Tiled 0.2.18, started with uvx apart
from nrw's environment, in `pytest -m tiled_server`, whose policy keeps each
node's tags as it is sent them: what a push makes is read back there with the
experiment's tags. So do a fit's record of a three-segment fit's size, read
back as it was written, and a colleague's pull of the catalog and the fit,
whose problem file bumps loads at the chi-squared recorded. A Globus login
and `pull --data` are tested against a fake of the client alone, and were
each checked once against the facility's server (2026-10-27). A node's tags are read
as a 0.2.18 server sends them (`access_blob`) and as a 0.2.23 server does
(`access_tags`). Which tags the facility server's policy allows is not among the
tests.

## tNR, later

Sliced time-resolved series are not handled yet. The unsliced tNR run arrives
in the same folder as an ordinary reduced file and is treated as one. Adding
series means:

- `RunKey.kind = "series"`, which the page already lists for a series a
  sample holds, and which an edit of the catalog refuses.
- The source listing slices (`r<run>_*.txt`) and their `*_eis_reduction.json`
  sidecar. The sidecar's interval labels define the slice names; validate them
  as strictly as segment names.
- Apply copying a series into `samples/<id>/data/tnr/<run>/` as one staged
  directory.
- Tying a series to its unsliced run, which is where `theta_for_run` reads the
  angle. A sample must never include both, because co-refining them counts the
  same neutrons twice.

## Not planned

**ONCat**, the facility's data catalog, is deliberately not used. The reduced
files and the run feed already carry what the page needs, and adding it would
mean a dependency and an account for no new information.
