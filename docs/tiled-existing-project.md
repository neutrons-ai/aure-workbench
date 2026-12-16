# Linking an existing project to Tiled

You analysed data in an nrw project before the data was on Tiled, and the
project's folder is not named after the experiment. The reduced files have
since been registered on Tiled, in the experiment's node: the facility's
(`neutrons/REF_L/IPTS-<n>/reduced/`), where the facility registers each
reduction itself, or a project's (`projects/isaac/IPTS-<n>/autoreduction/`),
for example with `tools/tiled_register_reduced.py`. This is how to link the
project to that experiment.

The folder's name does not matter. What ties a project to an experiment on
Tiled is `[beamtime] ipts` in its `nrw.toml`. Run everything below from inside
the project.

## 1. Name the IPTS

```bash
nrw experiment settings --ipts IPTS-37740 --write
```

The Settings page in `nrw serve` sets the same thing.

## 2. Name the server and log in

Skip this if you have done it before. Put the server in `~/.nrw`:

```
TILED_URL=https://tiled.example.org
```

When the experiment is on a project's node, also put the node in the
project's `.env`, in the project's folder (a project names none, and is
under the facility's `neutrons/REF_L`, otherwise):

```
TILED_EXPERIMENT_PATH=projects/isaac
```

then log in, choosing `globus` when asked which login:

```bash
nrw tiled login
```

Do not use `nrw join` for this: it makes a new project, in a folder named
after the IPTS, rather than linking this one.

## 3. See where things stand

```bash
nrw tiled status
```

It says whether the experiment is on Tiled, compares each record and fit
there with this project's, and lists the reduced files on Tiled that the data
folder lacks.

## 4. Push the project's work

```bash
nrw tiled push --dry-run   # what would be written
nrw tiled push
```

This writes the project's catalog (runs, samples, the experiment's context) to
the experiment's `context/`, and its starred and final fits to `analysis/`.
Now that the files are on Tiled, each run's record links to its files in
`reduced/<run>/<version>/` (the run's newest reduction) or `autoreduction/`,
and each fit to every reduced file it read. Links match by
file name, so a file links only when its name here is the name it was
registered under.

## There is no need to pull the data

The project already has the files. `nrw tiled pull --data` copies only what
the data folder (`incoming/` by default) lacks, and applying the catalog then
records a file already in a sample with the same bytes and leaves it as it
is.

## When colleagues push too

`nrw tiled pull --context` replaces a record here with Tiled's wherever the
two differ. While the experiment on Tiled holds only its reduced files, there
is nothing to replace. Once colleagues push to the same experiment, `nrw tiled
sync` keeps both sides' work: it pushes your changes, takes theirs, and stops
on a field both changed, for you to choose. A push holds back each record
they changed since you last pushed or pulled, and says so.

See [Tiled: kept in step](experiment-sources.md#tiled-kept-in-step-by-nrw-serve-and-by-nrw-tiled)
for everything `nrw tiled` does.
