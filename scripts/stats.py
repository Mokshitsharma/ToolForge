"""Small, dependency-free statistics helpers for the benchmark.

Every interval is a 95% interval. Bootstraps use 10,000 resamples and a fixed seed.
Grouped data (several builds of the same spec) use a cluster bootstrap: specs are
resampled, not individual builds.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence

N_BOOT = 10_000
SEED = 20261027


def mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else float("nan")


def quantile(xs: Sequence[float], q: float) -> float:
    """Linear-interpolation quantile (same as numpy's default)."""
    if not xs:
        return float("nan")
    s = sorted(xs)
    pos = (len(s) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def _ci(samples: list[float]) -> tuple[float, float]:
    samples = [s for s in samples if not math.isnan(s)]
    if not samples:
        return float("nan"), float("nan")
    return quantile(samples, 0.025), quantile(samples, 0.975)


def bootstrap(xs: Sequence[float], stat: Callable[[Sequence[float]], float] = mean, seed: int = SEED) -> dict:
    """Percentile bootstrap CI of `stat` over independent observations."""
    xs = list(xs)
    if not xs:
        return {"value": None, "ci_low": None, "ci_high": None, "n": 0}
    rng = random.Random(seed)
    boots = [stat([xs[rng.randrange(len(xs))] for _ in xs]) for _ in range(N_BOOT)]
    lo, hi = _ci(boots)
    return {"value": stat(xs), "ci_low": lo, "ci_high": hi, "n": len(xs)}


def cluster_bootstrap(groups: dict[str, list[float]], seed: int = SEED, ratio: bool = False,
                      denominators: dict[str, list[float]] | None = None) -> dict:
    """CI for the pooled mean (or pooled ratio sum(num)/sum(den)) resampling whole groups."""
    keys = [k for k, v in groups.items() if v]
    if not keys:
        return {"value": None, "ci_low": None, "ci_high": None, "n": 0, "clusters": 0}

    def pooled(ks: list[str]) -> float:
        if ratio and denominators is not None:
            num = sum(sum(groups[k]) for k in ks)
            den = sum(sum(denominators[k]) for k in ks)
            return num / den if den else float("nan")
        vals = [x for k in ks for x in groups[k]]
        return mean(vals)

    rng = random.Random(seed)
    boots = [pooled([keys[rng.randrange(len(keys))] for _ in keys]) for _ in range(N_BOOT)]
    lo, hi = _ci(boots)
    n = sum(len(groups[k]) for k in keys) if not ratio else int(sum(sum(denominators[k]) for k in keys))  # type: ignore[index]
    return {"value": pooled(keys), "ci_low": lo, "ci_high": hi, "n": n, "clusters": len(keys)}


def paired_bootstrap(a: dict[str, float], b: dict[str, float], seed: int = SEED) -> dict:
    """Mean of (a - b) over keys present in both, with a bootstrap CI and Cohen's dz."""
    keys = sorted(set(a) & set(b))
    diffs = [a[k] - b[k] for k in keys]
    out = bootstrap(diffs, seed=seed)
    if len(diffs) > 1:
        m = mean(diffs)
        sd = math.sqrt(sum((d - m) ** 2 for d in diffs) / (len(diffs) - 1))
        out["cohens_dz"] = m / sd if sd > 0 else None
    else:
        out["cohens_dz"] = None
    out["excludes_zero"] = out["ci_low"] is not None and (out["ci_low"] > 0 or out["ci_high"] < 0)
    return out


def _binom_cdf(k: int, n: int, p: float) -> float:
    return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k + 1))


def _bisect(f: Callable[[float], float], target: float, increasing: bool) -> float:
    lo, hi = 0.0, 1.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if (f(mid) < target) == increasing:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> dict:
    """Exact two-sided Clopper-Pearson interval. With k = 0 the upper bound is
    1 - (alpha/2)^(1/n) (never a bare 0%); with k = n the lower bound is (alpha/2)^(1/n)."""
    if n == 0:
        return {"value": None, "ci_low": None, "ci_high": None, "n": 0, "k": 0}
    # lower: P(X >= k | p) = alpha/2, increasing in p
    low = 0.0 if k == 0 else _bisect(lambda p: 1 - _binom_cdf(k - 1, n, p), alpha / 2, increasing=True)
    # upper: P(X <= k | p) = alpha/2, decreasing in p
    high = 1.0 if k == n else _bisect(lambda p: _binom_cdf(k, n, p), alpha / 2, increasing=False)
    return {"value": k / n, "ci_low": low, "ci_high": high, "n": n, "k": k}


def percentile_ci(xs: Sequence[float], q: float, seed: int = SEED) -> dict:
    return bootstrap(xs, stat=lambda s: quantile(s, q), seed=seed)
