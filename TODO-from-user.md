# nrw-model/1: no way to share a parameter across a subset of states, and the obvious attempt silently merges

**Version:** nr-workbench 0.2.1
**Area:** `spec/resolve.py` (`_add_free_parameters`, `_create_free`), `spec/validate.py`
**Severity:** high. The failure mode is a plausible wrong answer, not an error.

## Summary

Many experiments compare one condition with another, and measure each
condition in more than one contrast. A typical case is an electrode in pure
H2O and pure D2O before a reaction, then in two liquids after it. The analysis
needs four groups of parameters:

| Shared by | Example |
|---|---|
| all four states | buried adhesion layer, substrate-side film SLD |
| the two **pre** states only | surface layer thickness / SLD before the reaction |
| the two **post** states only | the same quantities after the reaction |
| each state alone | solvent SLD, intensity, background |

The third and fourth rows are the measurement: pre and post must be free to
differ, while the two contrasts of one condition must share a structure.
That sharing is what makes contrast variation constrain anything.

nrw-model/1 has no scope for "shared within a named subset of states". The
natural way to write it, `per: model` with `in:`, is accepted, validates `ok`,
and **silently produces one parameter shared by every state**. The spec reads
as a pre/post comparison, and the fit forces pre and post to be identical.

## Reproduction

Any four steady states will do. This spec declares one film thickness for
`a1, a2` and a different one for `b1, b2`, with deliberately non-overlapping
ranges:

```yaml
schema: nrw-model/1
name: repro_subset_sharing
sample: S1
materials:
  Solvent: {rho: 0.0}
  Film: {rho: 8.0}
  Si: {rho: 2.07}
stack:
  - {name: Solvent, material: Solvent, thickness: 0, roughness: 10}
  - {name: Film, material: Film, thickness: 600, roughness: 10}
  - {name: Si, material: Si}
probe: {resolution: angular_only, dq_is_fwhm: true, back_reflection: true}
states:
  - {name: a1, run: 1001, segments: auto, data_dir: samples/S1/data/steady}
  - {name: a2, run: 1002, segments: auto, data_dir: samples/S1/data/steady}
  - {name: b1, run: 1003, segments: auto, data_dir: samples/S1/data/steady}
  - {name: b2, run: 1004, segments: auto, data_dir: samples/S1/data/steady}
parameters:
  - {path: Film.thickness, range: [300, 900], per: model, in: [a1, a2], name: thickness_a}
  - {path: Film.thickness, range: [100, 200], per: model, in: [b1, b2], name: thickness_b}
```

### Expected

Two free parameters, `thickness_a` in [300, 900] read by `a1, a2`, and
`thickness_b` in [100, 200] read by `b1, b2`. Failing that, an error saying
the construct is not supported.

### Actual

```
$ nrw model validate repro.yaml
  info     12 experiment(s), 1 free parameter(s), 0 constrained value(s)
  ok

$ nrw model preview repro.yaml
  1 free parameter(s), 0 constrained
    Film.thickness@model         600   [300, 900]
```

The generated script:

```python
P['Film.thickness@model'] = Parameter(value=600.0, name='thickness_a')
P['Film.thickness@model'].range(300.0, 900.0)
SAMPLES['a1'][0]['Film'].thickness = P['Film.thickness@model']
...
SAMPLES['b2'][2]['Film'].thickness = P['Film.thickness@model']
```

One parameter, read by all four states. The second declaration's `name` and
`range` are discarded without a message, even though its range does not
overlap the first's.

## Root cause

In `_add_free_parameters`, the key for a `per: model` declaration is built
from the path alone:

```python
if parameter.per == "model":
    key = f"{path.render()}@model"
```

- `in:` only selects which states *read* the key; it does not enter the key.
- `name:` is used only as the refl1d display name (`_create_free`), not as
  the key.
- `_create_free` returns early when the key already exists
  (`if table.free_by_key(key) is not None: return`), so the second
  declaration's range and starting value are dropped.
- The duplicate-declaration guard compares `(measurement, path)` claims at
  the same rank. Here every measurement is claimed only once, by one
  declaration or the other, so the guard never fires, although the two
  declarations map to the same key.

`constraints:` cannot be used instead: they apply only to a `series`.

## How it was found

By counting. The fit was expected to have 35 free parameters, and
`nrw model preview` reported 30. Nothing else in validate, preview, generate,
the fit record or `nrw assess` indicates that anything is wrong. A user who
did not predict the count would have fitted it, and could have reported "no
change between pre and post" from a model that cannot represent one.

## Proposed changes

### 1. Make the silent merge an error (minimum fix, ship first)

Reject two declarations of the same path that resolve to the same key with
different `in:` lists, different ranges, or different names:

```
ERROR  Film.thickness is declared twice with per: model (in: [a1, a2] and
       in: [b1, b2]). per: model is one value for every state, so these
       would merge into a single parameter and the second declaration's
       range [100, 200] would be ignored. To share a value within a subset
       of states, use per: group (see `groups:`).
```

A `per: model` declaration that carries `in:` at all should at least warn:
"one value, read only by these states" is legal but rarely what is meant.

### 2. Add a named sharing scope

Option A: explicit groups (preferred, because it is declarative and
checkable):

```yaml
groups:
  pre:  [h2o_pre, d2o_pre]
  post: [dno3rr_post, h2o_post]

parameters:
  - {path: Ti.thickness,  range: [10, 70],  per: model}            # all states
  - {path: Top.thickness, range: [5, 300],  per: group, in: [pre, post]}
  - {path: Solvent.rho,   range: [-0.6, 1.5], per: state, in: [h2o_pre, h2o_post]}
```

- `per: group` gives one parameter per named group: keys `Top.thickness@pre`
  and `Top.thickness@post`.
- `in:` takes group names, and omitting it means every group.
- Validation: groups must not overlap for a given path, every state reading
  the path must belong to a group, and names must be distinct from state
  names.
- `nrw model preview` already prints `@scope`, so `@pre` / `@post` make the
  grouping visible where users already look.
- `_check_links()` can assert object identity within each group and
  non-identity across groups, which is the generated script's existing
  safety net.

Option B: honour `name:` as the parameter identity, so that declarations
sharing a `name` share a parameter and different names are different
parameters. This is smaller to implement but less discoverable, and it turns
a display field into a semantic one.

### 3. Allow states measured from opposite sides in one spec (related)

A sample measured dry from the air side and then in a liquid cell through the
substrate cannot be co-refined in one spec today:

```
ERROR  the stacks disagree about which side the beam enters: the stack of
       h2o puts Si last (through the substrate), while the stack of dry puts
       Air last (from the ambient side). One cell is measured from one side,
       so one of these stacks is upside down.
```

The check rests on the premise that one cell is measured from one side. That
holds within one mounting, but not for a dry front-reflection measurement
followed by mounting in a cell. Refl1d handles it without difficulty: each
experiment has its own stack. Suggested change: keep the check as the default,
and let a state that declares its own `stack:` also declare
`back_reflection:` explicitly. The validator would then check each stack
against its own state's declaration and against that state's data (the
existing critical-edge test). Shared layers would still be identified by
name, so `Ti.thickness@model` would tie the same physical layer across both
geometries. Note that roughness belongs to "the interface with the next
entry", so a shared interface has a different owning layer in the two orders.
The spec would need to tie interfaces by the pair of layers they join, or
document that shared roughnesses must be declared per geometry.

## Acceptance tests

1. The reproduction above fails validation with an error naming both `in:`
   lists, or (with change 2) yields two parameters.
2. A pre/post × two-contrast spec under `per: group` previews as
   `X@pre`, `X@post`, and `_check_links()` passes, with pre and post
   parameters being distinct objects.
3. Existing specs that use `per: model` without `in:` are unaffected
   (byte-identical generated scripts).
4. With change 3: a spec with a front-reflection dry state and
   back-reflection liquid states validates, each state's stack is checked
   against its own data, and an upside-down stack in either is still
   reported.

## Current workaround

Fit each subset as its own spec (one spec per contrast pair), and compare the
fits afterwards. This loses the joint constraint on the parameters that really
are common to every state, for example the buried adhesion layer. The other
option is `nrw model fork` to hand-tie a joint problem, which gives up the
spec's link checking for exactly the kind of tying where errors are hardest
to see.
