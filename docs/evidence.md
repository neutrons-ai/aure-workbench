# Comparing models: BIC and the evidence ln Z

When two models fit the same data, the one with more parameters almost always
reaches the lower χ². Whether the improvement is worth the extra parameters is
a question about the **evidence**: how probable the data are under each model,
with its free parameters integrated over their ranges. nrw gives two estimates
of it for every fit, and says how far to trust the better one.

## The numbers

| Shown as | What it is | Where |
|---|---|---|
| **ln Z** | AuRE's bridge-sampling estimate of the log-evidence, from the fit's own DREAM chain | `nrw assess`, for DREAM fits; then the fit page and the sample's Fits table |
| Laplace | AuRE's second estimate, from the chain's covariance; it assumes a Gaussian posterior | beside ln Z |
| **−BIC/2** | BIC's estimate of the same log-evidence | the fit page and the sample's Fits table, for every fit |
| BIC | χ²_total + k ln n, lower is better | `nrw assess`, and in brackets on the fit page |

All are in nats (natural logarithms). ln Z, Laplace and −BIC/2 are on one
scale, and higher is better. BIC is −2 × (−BIC/2).

### One fit, taken apart

A co-refinement of two runs of a copper oxide film, fit `0e2369e5`: 30 free
parameters, 1483 points, χ²_total = 1663.5.

| | nats | |
|---|---|---|
| ln L_max = −χ²_total/2 | −831.7 | the best fit, common to every estimate |
| −BIC/2 = ln L_max − (k/2) ln n | −941.3 | BIC charges each parameter ½ ln 1483 = 3.65 nats, 109.5 in all |
| ln Z (bridge) | −951.5 ± 0.05 | the penalty measured from the posterior is 119.7 nats, 4.0 per parameter |

Both estimates start from the same best fit and subtract a penalty for the
room the model's parameters had to move in, the **Occam factor**. They differ
only in that penalty. BIC's is a flat ½ ln n per parameter. The real one
depends, parameter by parameter, on how much of its range the data rule out: a
parameter pinned to a sliver of a wide range costs more than ½ ln n, and one
the data barely see costs less. So **ln Z − (−BIC/2) is BIC's error for that
fit**, here 10.2 nats.

Each value drops a constant, −Σ ln(√(2π)·dR), that depends only on the data's
error bars. A value on its own therefore means nothing, and fits of different
data cannot be compared.

## Comparing two fits

Compare fits **of the same data**, by the **difference** in ln Z. That
difference, ln B = ln Z₁ − ln Z₂, is the log of the Bayes factor between the
two models. On Kass and Raftery's scale, in nats:

| ln B | evidence for model 1 |
|---|---|
| below 1 | decides nothing |
| 1 to 3 | positive |
| 3 to 5 | strong |
| above 5 | very strong |

Two things can make a difference in ln Z mean less than it seems:

- **Both values must be trustworthy** (next section). A *provisional* ln Z
  should not decide a comparison.
- **The ranges are part of the model.** ln Z integrates over each parameter's
  range, so widening the range of a parameter the data pin down lowers ln Z by
  ln(w_new/w_old) even though the fit is the same. Compare fits whose shared
  parameters have the same ranges. A range that differs should be the thing
  you mean to test, such as a layer held in one fit and free in the other.
  AuRE corrects for this when it compares its own fits; nrw shows each fit's
  ln Z as computed.

BIC's errors cancel when two fits' Occam errors are alike, which is why −BIC/2
and ln Z agree on a decisive comparison. When the models differ in how well
the data constrain them, the errors do not cancel, and −ΔBIC/2 can point the
wrong way ([How well it works](#how-well-it-works)).

## Can this ln Z be trusted?

AuRE checks the chain before it trusts the number. **Two checks decide**
whether ln Z is *trusted* or *provisional*. The rest are reported as
*concerns*: the collapsible list on the fit page, and the Assessment block in
the fit's `NOTES.md`.

### Deciding: the chains mixed

> provisional: the chains did not mix (split-R-hat 1.31)

DREAM runs many Markov chains side by side: by default ten per free
parameter, so 300 for a 30-parameter model. Each chain wanders through
parameter space and spends time in each region in proportion to its
probability. The draw represents the posterior only once every chain has
explored all of it, and then any one chain looks like any other.

**split-R-hat** measures that. Each chain is cut in half, and the spread
between the halves' averages is compared with the spread within each half.
When the chains agree it is close to 1.0. Above 1.2, some chains still sit in
different places or are still drifting: climbing from where they started, or
stuck in a second minimum. The draw is then not yet the posterior, and
neither are the ±σ quoted from it, nor its ln Z. AuRE computes split-R-hat for
every parameter and for the log-likelihood, and its concern names the worst
("reaches 1.31 on run230546 Ti rho").

What to do: run DREAM longer, for example `nrw fit run model.py --samples
40000 --burn 2000`, or raise `[fit.dream]` in `nrw.toml`
([Fitting options](fitting.md)). DREAM accepts only 2–5 % of the moves it
proposes on reflectivity problems, so split-R-hat falls slowly. If it does not
fall, look at the parameter it names: chains in two places usually mean two
solutions, such as a thickness traded against an SLD.

The same check needs at least max(50, 10(k + 1)) distinct points in the draw,
which a very short run can miss even when split-R-hat passes. The badge then
says "provisional: too few distinct draws (120 of the 310 needed)", and the
remedy is the same: more samples. A run so short that fewer than four
generations remain after the burn-in has no split-R-hat at all, and the badge
says "provisional: no convergence diagnostic for this draw".

The draw that gets scored is the part of the chain bumps kept when the fit
finished: the burn-in trimmed, and chains bumps marked as stuck set aside. That is the same
draw the fit's quoted uncertainties came from.

### Deciding: the bridge estimate is precise

> provisional: the bridge error is +-0.80 nats

Bridge sampling fits a Gaussian to half of the chains, draws 2000 points from
it, and evaluates the likelihood at each. Weighing those against the other
half's chain points gives the integral. Its error comes from that sampling,
and above 0.5 nats the number is too uncertain to compare. A large error is
usually a symptom of chains that did not mix, otherwise of a posterior far
from Gaussian.

The quoted error covers the sampling only. Against nested sampling, the bridge
estimate of a difference between two fits was off by up to about 1 nat.

### Concerns

These are reported beside ln Z, and none of them makes it provisional on its
own.

- **"Laplace and bridge evidences differ by 2.4 nats"**: the posterior is not
  Gaussian. The Laplace estimate assumes a Gaussian posterior centred near the
  best fit. When it differs from bridge by more than 1 nat, the posterior is
  skewed, curved or has more than one peak, and BIC's picture, which assumes
  the same, does not hold either. `nrw assess` adds an
  `evidence-not-gaussian` warning. Believe the bridge value, and quote medians
  and intervals rather than the best value ± σ.
- **"The box truncates the posterior of …"**: more than 5 % of the draws sit
  within 1 % of the end of that parameter's range, so the data want to go past
  the bound. If the bound is not physical, widen it and refit. If it is (a
  roughness cannot be negative), leave it: the bridge estimate is unaffected,
  and the Laplace one overstates ln Z by 0.2–0.9 nats per such parameter.
- **"The data constrain about 22.2 of the 30 parameters (p_D = 22.2)"**: p_D,
  the effective number of parameters, is how many the data actually constrain,
  measured from the draw. BIC charges for all k, so when k − p_D is 2 or more
  its penalty is too large for this fit.
- **"Barely constrained (Occam < 1 nat …): all states Cu rho"**: the data
  narrow this parameter's range by less than a factor of about 3. BIC still
  charges it ½ ln n. Fix it at a value you know, or accept that the data say
  little about it.
- **"The best point is not where the posterior mass is"**: the best fit is
  farther from the centre of the posterior than a typical draw is, because
  the posterior is skewed, curved or has more than one peak. A best value in
  the outer 1 % of its own distribution, away from any bound, gets the same
  concern for that one parameter. Quote the median and interval, not the best
  value.

## How nrw computes it

- `nrw assess` computes ln Z for a DREAM fit with AuRE's
  `aure.tools.posterior_tools`. It reads the fit's chain
  (`fit/<model>-chain.mc.gz`) and evaluates the likelihood on the fit's own
  exported problem (`fit/<model>.json`), which holds the data the fit used. The
  frozen `model.py` is used only when that file cannot be loaded.
- It computes no ln Z, and says why under *Not checked*, when that problem
  does not give the chain's best log-likelihood (the model or the data changed
  since the fit), or names different parameters.
- It takes 3–15 s per fit, including 2000 extra likelihood evaluations. The
  random parts are seeded, so a fit gives the same number every time.
- The result is written to `assessment.json` beside the fit, which the pages
  read, and to the Assessment block of the fit's `NOTES.md`. A fit that was not
  a DREAM run has no ln Z.

## How well it works

Nested sampling (dynesty, 1000 live points, two seeds) integrates over the same
ranges, so it estimates the same ln Z directly. It was run on ten pairs of
co-refinements of the same copper oxide data:

| Pair, same data | dynesty | ln Z (bridge) | Laplace | −BIC/2 |
|---|---|---|---|---|
| oxide vs none, six pairs | +295 to +1133 | within 1.0 nat | within 3.4 | within 4.1 |
| Ti held vs free, with oxide | +1.3 | +1.8 | +0.5 | −1.1 |
| Ti held vs free, no oxide | +3.3 | +3.2 | +2.2 | +0.2 |
| co-refined, oxide in both runs: Ti held vs the final model (Ti free) | −0.5 | 0.0 | −2.1 | −3.7 |
| co-refined, oxide gone from one run: Ti held vs the final model (Ti free) | +1.4 | +2.5 | +1.1 | −0.4 |

Counting a difference as a verdict only above the larger of 1 nat and twice
its error, the bridge ln Z reached dynesty's verdict on all ten pairs, Laplace
on eight, and −BIC/2 on six. All the misses were among the four close pairs,
where −BIC/2 picked the other model or saw no difference.

## Further reading

AuRE's `docs/evidence.md`, in the AuRE repository, derives the estimators, the
checks and their thresholds, and validates them on synthetic reflectivity
against nested sampling.
