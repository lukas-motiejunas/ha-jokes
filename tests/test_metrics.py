"""Metrics against hand-computed values (worked out on paper, shown in comments)."""

import math

import pytest

from ha import metrics


def test_ranks_average_ties():
    assert metrics.ranks([10, 20, 20, 30]) == [1, 2.5, 2.5, 4]
    assert metrics.ranks([3, 1, 2]) == [3, 1, 2]


def test_spearman_perfect_and_reversed():
    assert metrics.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert metrics.spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)


def test_spearman_hand_computed_no_ties():
    # x ranks 1..5, y = [2, 1, 4, 3, 5] -> d = [-1, 1, -1, 1, 0], sum d^2 = 4
    # rho = 1 - 6*4 / (5*(25-1)) = 1 - 24/120 = 0.8
    assert metrics.spearman([1, 2, 3, 4, 5], [2, 1, 4, 3, 5]) == pytest.approx(0.8)


def test_spearman_hand_computed_with_ties():
    # x = [1,2,3,4], y = [1,2,2,3] -> y ranks [1, 2.5, 2.5, 4]
    # Pearson of [1,2,3,4] and [1,2.5,2.5,4]: means 2.5 and 2.5
    # dx = [-1.5,-.5,.5,1.5], dy = [-1.5,0,0,1.5]; sxy = 2.25+0+0+2.25 = 4.5
    # sxx = 5, syy = 4.5 -> 4.5 / sqrt(22.5) = 0.948683
    assert metrics.spearman([1, 2, 3, 4], [1, 2, 2, 3]) == pytest.approx(4.5 / math.sqrt(22.5))


def test_spearman_undefined():
    assert metrics.spearman([1, 2], [1, 2]) is None
    assert metrics.spearman([1, 2, 3], [5, 5, 5]) is None


def test_shrunken_mean():
    # two 5s, pool mean 3, k 3 -> (10 + 9) / 5 = 3.8: "a joke with two 5s does not top the chart"
    assert metrics.shrunken_mean([5, 5], 3.0, 3) == pytest.approx(3.8)


def test_mean_ci():
    # [2, 4]: mean 3, SD sqrt(2), half = 1.96*sqrt(2)/sqrt(2) = 1.96
    m, lo, hi = metrics.mean_ci([2, 4])
    assert (m, lo, hi) == pytest.approx((3, 1.04, 4.96))
    assert metrics.mean_ci([3]) is None


def test_mae():
    assert metrics.mae([1, 2, 3], [2, 2, 5]) == pytest.approx(1.0)


def test_top_recall():
    ids = list("abcdefghij")  # 10 jokes, top 10% = 1 joke
    human = [5, 1, 1, 1, 1, 1, 1, 1, 1, 1]
    assert metrics.top_recall(ids, human, [5, 1, 1, 1, 1, 1, 1, 1, 1, 1]) == (1, 1)
    assert metrics.top_recall(ids, human, [1, 5, 1, 1, 1, 1, 1, 1, 1, 1]) == (0, 1)
    # 20 jokes -> top 2
    ids = list(range(20))
    h = list(range(20))
    c = list(range(20))
    c[19], c[0] = c[0], c[19]  # the critic buries the human favourite
    assert metrics.top_recall(ids, h, c) == (1, 2)


def test_self_preference_differential():
    # generous to everything by +1: no self-preference
    assert metrics.self_preference({"claude": [1, 1], "human": [1, 1]}, "claude") == pytest.approx(0)
    # +1 on claude, 0 elsewhere -> +1
    assert metrics.self_preference({"claude": [1, 1], "human": [0], "local": [0]}, "claude") == pytest.approx(1)
    assert metrics.self_preference({"human": [0]}, "claude") is None


def test_split_half_ceiling_perfect_agreement():
    # every rater gives the same ranking -> any split agrees perfectly
    ratings = {j: {f"r{i}": j for i in range(6)} for j in range(1, 6)}
    assert metrics.split_half_ceiling(ratings, list(ratings)) == pytest.approx(1.0)


def test_split_half_ceiling_needs_two_raters():
    assert metrics.split_half_ceiling({1: {"a": 3}}, [1]) is None


def test_bootstrap_ci_contains_estimate_and_is_deterministic():
    x = [1, 2, 3, 4, 5, 6, 7, 8]
    y = [2, 1, 4, 3, 6, 5, 8, 7]
    a = metrics.bootstrap_ci(x, y)
    b = metrics.bootstrap_ci(x, y)
    assert a == b
    rho = metrics.spearman(x, y)
    assert a[0] <= rho <= a[1]


def test_rho_wobble():
    assert metrics.rho_wobble(20) == pytest.approx(1.96 / math.sqrt(17))
    assert metrics.rho_wobble(3) is None
