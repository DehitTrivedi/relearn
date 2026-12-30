from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone

import pytest

from relearn.model_store import ModelStore, OverLimitError

JANUARY = datetime(2026, 1, 31, 23, 59, tzinfo=UTC)
FEBRUARY = datetime(2026, 2, 1, tzinfo=UTC)


class Clock:
    def __init__(self, now=JANUARY):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(clock):
    with ModelStore(":memory:", 10, clock) as store:
        yield store


def test_reserved_amount_counts_until_settled(store):
    call = store.reserve("m", 5)
    assert store.spent() == 5
    store.settle(call, 2)
    assert store.spent() == 2


def test_limit_is_exact(store):
    store.reserve("m", 10)
    with pytest.raises(OverLimitError):
        store.reserve("m", 1)


def test_refused_call_is_not_recorded(store):
    store.reserve("m", 4)
    with pytest.raises(OverLimitError):
        store.reserve("m", 7)
    assert store.spent() == 4
    store.reserve("m", 6)


def test_unsettled_call_still_counts_after_reopening(tmp_path, clock):
    path = tmp_path / "new" / "models.db"
    with ModelStore(path, 10, clock) as store:
        store.reserve("m", 7)
    with ModelStore(path, 10, clock) as store:
        assert store.spent() == 7


def test_new_month_starts_at_zero(store, clock):
    call = store.reserve("m", 9)
    clock.now = FEBRUARY
    assert store.spent() == 0
    store.settle(call, 3)
    assert store.spent() == 0
    clock.now = JANUARY
    assert store.spent() == 3


def test_month_uses_utc(store, clock):
    store.reserve("m", 4)
    # Still 31 January in New York, but already February in UTC.
    clock.now = datetime(2026, 1, 31, 20, 0, tzinfo=timezone(timedelta(hours=-5)))
    assert store.spent() == 0


def test_two_stores_share_the_limit(tmp_path, clock):
    path = tmp_path / "models.db"

    def reserve(_):
        with ModelStore(path, 10, clock) as store:
            try:
                store.reserve("m", 3)
            except OverLimitError:
                return False
            return True

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(reserve, range(8))) == 3
    with ModelStore(path, 10, clock) as store:
        assert store.spent() == 9


def test_saved_response(store):
    assert store.saved("k") is None
    store.save("k", "m", "one")
    store.save("k", "m", "two")
    assert store.saved("k") == "two"


def test_negative_amounts_are_refused(store):
    with pytest.raises(ValueError):
        store.reserve("m", -1)
    call = store.reserve("m", 5)
    with pytest.raises(ValueError):
        store.settle(call, -1)
    assert store.spent() == 5
