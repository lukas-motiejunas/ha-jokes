"""Pure statistics, no I/O. Every function is tested against hand-computed fixtures.

Rulebook (concept sections 3.2-3.4):
  * Joke score = shrunken mean (sum + k*mu) / (n + k), k = config.SHRINK_K.
  * 95% CI = mean +/- 1.96 * SD / sqrt(n) (normal approximation; SD is the sample SD).
  * Spearman rho = Pearson correlation of average ranks (ties share the mean rank).
  * Top-tier recall = |human top q  AND  critic top q| / |human top q|, top q by count
    ceil(q * N); ties at the cut are broken by joke id so the result is deterministic.
  * Self-preference = mean signed error (critic - human) on one source's jokes MINUS the
    mean signed error on all other jokes. A critic that is simply generous everywhere
    scores 0; one that is generous only to Claude-written jokes scores > 0.
  * Human ceiling = mean over random rater splits of Spearman(half-A means, half-B means),
    no Spearman-Brown correction (a critic is compared with the full-crowd mean, so this
    ceiling is conservative: a critic CAN exceed it).
"""

from __future__ import annotations

import math
import random
from statistics import fmean
from typing import Hashable, Sequence


def ranks(xs: Sequence[float]) -> list[float]:
    """Average ranks, 1-based. ranks([10, 20, 20, 30]) == [1, 2.5, 2.5, 4]."""
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = (i + j) / 2 + 1
        for k in range(i, j + 1):
            r[order[k]] = avg
        i = j + 1
    return r


def pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    """None when undefined (fewer than 3 pairs, or a constant side)."""
    if len(xs) != len(ys):
        raise ValueError("length mismatch")
    n = len(xs)
    if n < 3:
        return None
    mx, my = fmean(xs), fmean(ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    if len(xs) != len(ys):
        raise ValueError("length mismatch")
    return pearson(ranks(xs), ranks(ys))


def bootstrap_ci(xs: Sequence[float], ys: Sequence[float], iters: int = 1000, seed: int = 7,
                 alpha: float = 0.05) -> tuple[float, float] | None:
    """Percentile bootstrap CI for Spearman rho, resampling pairs. Deterministic (seeded)."""
    n = len(xs)
    if n < 5:
        return None
    rng = random.Random(seed)
    vals = []
    for _ in range(iters):
        idx = [rng.randrange(n) for _ in range(n)]
        r = spearman([xs[i] for i in idx], [ys[i] for i in idx])
        if r is not None:
            vals.append(r)
    if len(vals) < iters // 2:
        return None
    vals.sort()
    lo = vals[int(alpha / 2 * len(vals))]
    hi = vals[min(len(vals) - 1, int((1 - alpha / 2) * len(vals)))]
    return lo, hi


def shrunken_mean(scores: Sequence[float], prior_mean: float, k: float) -> float:
    return (sum(scores) + k * prior_mean) / (len(scores) + k)


def sample_sd(xs: Sequence[float]) -> float | None:
    n = len(xs)
    if n < 2:
        return None
    m = fmean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))


def mean_ci(xs: Sequence[float]) -> tuple[float, float, float] | None:
    """(mean, lower, upper) of the 95% normal-approximation CI. None below n = 2."""
    sd = sample_sd(xs)
    if sd is None:
        return None
    m = fmean(xs)
    half = 1.96 * sd / math.sqrt(len(xs))
    return m, m - half, m + half


def mae(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    if not xs:
        return None
    return fmean(abs(x - y) for x, y in zip(xs, ys))


def top_recall(ids: Sequence[Hashable], human: Sequence[float], critic: Sequence[float],
               q: float = 0.10) -> tuple[int, int]:
    """(hits, size): of the human top q, how many the critic also puts in its top q."""
    n = len(ids)
    if n == 0:
        return 0, 0
    size = max(1, math.ceil(q * n))

    def top(vals: Sequence[float]) -> set:
        order = sorted(range(n), key=lambda i: (-vals[i], str(ids[i])))
        return {ids[i] for i in order[:size]}

    return len(top(human) & top(critic)), size


def self_preference(errors_by_source: dict[str, list[float]], source: str) -> float | None:
    """Mean signed error on `source` minus mean signed error on everything else."""
    own = errors_by_source.get(source) or []
    rest = [e for s, es in errors_by_source.items() if s != source for e in es]
    if not own or not rest:
        return None
    return fmean(own) - fmean(rest)


def split_half_ceiling(ratings: dict[Hashable, dict[Hashable, float]], joke_ids: Sequence[Hashable],
                       splits: int = 50, seed: int = 11) -> float | None:
    """ratings[joke][rater] = score. Mean Spearman between random rater halves."""
    raters = sorted({r for j in joke_ids for r in ratings.get(j, {})}, key=str)
    if len(raters) < 2:
        return None
    rng = random.Random(seed)
    vals = []
    for _ in range(splits):
        shuffled = raters[:]
        rng.shuffle(shuffled)
        a = set(shuffled[: len(shuffled) // 2])
        xa, xb = [], []
        for j in joke_ids:
            sa = [s for r, s in ratings.get(j, {}).items() if r in a]
            sb = [s for r, s in ratings.get(j, {}).items() if r not in a]
            if sa and sb:
                xa.append(fmean(sa))
                xb.append(fmean(sb))
        r = spearman(xa, xb) if len(xa) >= 3 else None
        if r is not None:
            vals.append(r)
    return fmean(vals) if vals else None


def rho_wobble(n: int) -> float | None:
    """Rough 95% half-width of a correlation from n pairs (Fisher z at r = 0): 1.96/sqrt(n-3)."""
    if n <= 3:
        return None
    return 1.96 / math.sqrt(n - 3)
