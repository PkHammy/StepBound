import pytest

from app.services.economy import coins_for_total


@pytest.mark.parametrize(
    ("total", "coins"),
    [
        (0, 0),
        (1, 0),  # floor(0.5)
        (2, 1),
        (3, 1),
        (6001, 3000),
        (14_999, 7499),
        (15_000, 7500),  # soft cap boundary: full rate up to and including 15,000
        (15_001, 7500),  # 7500.25 -> floor
        (15_003, 7500),  # 7500.75 -> floor
        (15_004, 7501),
        (20_000, 8750),
        (100_000, 7500 + 21_250),
    ],
)
def test_coins_for_total(total: int, coins: int) -> None:
    assert coins_for_total(total) == coins


def test_monotonic_non_decreasing() -> None:
    prev = 0
    for t in range(0, 16_000):
        c = coins_for_total(t)
        assert c >= prev
        prev = c


def test_negative_rejected() -> None:
    with pytest.raises(ValueError):
        coins_for_total(-1)


def test_large_totals_are_integer_exact() -> None:
    big = 10**12 + 1
    assert coins_for_total(big) == 7500 + (big - 15_000) // 4
