"""The estimator: monotone, conservative, injectable."""

from __future__ import annotations

import pytest

from lauren_mcp.server._presentation import (
    DEFAULT_CHARS_PER_TOKEN,
    PresentationPolicy,
    chars_over_four,
)


def test_estimate_is_monotone() -> None:
    previous = 0
    for n in range(0, 500, 7):
        estimate = chars_over_four("x" * n)
        assert estimate >= previous
        previous = estimate


def test_longer_text_never_estimates_cheaper() -> None:
    a = chars_over_four("a" * 100)
    b = chars_over_four("a" * 101)
    assert b >= a


def test_default_ratio_is_conservative() -> None:
    assert DEFAULT_CHARS_PER_TOKEN == 3.6
    assert chars_over_four("a" * 36) == 10


def test_empty_text_is_zero() -> None:
    assert chars_over_four("") == 0


def test_non_positive_ratio_is_refused() -> None:
    with pytest.raises(ValueError):
        chars_over_four("x", chars_per_token=0)


def test_policy_accepts_an_injected_estimator() -> None:
    calls: list[str] = []

    def exact(text: str) -> int:
        calls.append(text)
        return len(text.split())

    policy = PresentationPolicy(estimator=exact)
    assert policy.estimator("one two three") == 3
    assert calls == ["one two three"]


def test_policy_describe_is_stable() -> None:
    assert PresentationPolicy().describe() == (
        "mode=full;description_max_tokens=800;drop_parameter_descriptions=true"
    )
