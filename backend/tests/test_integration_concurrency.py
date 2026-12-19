"""Real concurrent syncs against PostgreSQL: the ledger must mint each step exactly once.

SQLite has no row locks (SELECT ... FOR UPDATE is ignored) and is only the fast unit-test
database, so these tests are skipped there. Run them with STEPBOUND_TEST_DATABASE_URL pointing at
Postgres (see docs/TESTING.md).
"""
import os
import threading
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.models import StepLedger, User
from app.providers.base import DailySteps
from app.services.economy import coins_for_total
from app.services.ledger import apply_daily_totals, utc_today

TEST_URL = os.environ.get("STEPBOUND_TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not TEST_URL.startswith("postgresql"),
                                reason="needs PostgreSQL row locking (set STEPBOUND_TEST_DATABASE_URL)")

TODAY = utc_today()
ROUNDS = 15


@pytest.fixture()
def Session(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)


def _new_user(Session, email) -> int:
    with Session() as s:
        u = User(email=email)
        s.add(u)
        s.commit()
        return u.id


def _race(Session, user_id, totals_per_thread, provider="fitbit"):
    """Run apply_daily_totals in one thread per entry, each with its own session/connection,
    released together by a barrier. Returns the SyncResults (or raises the first error)."""
    barrier = threading.Barrier(len(totals_per_thread))
    results, errors = [None] * len(totals_per_thread), []

    def worker(i, totals):
        session = Session()
        try:
            # Open the transaction and load the user first, like a real request does in
            # get_current_user, so both threads are mid-transaction when they race.
            session.get(User, user_id)
            barrier.wait(timeout=10)
            results[i] = apply_daily_totals(session, user_id, provider, totals)
        except BaseException as exc:  # noqa: BLE001 - surface in the main thread
            errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=worker, args=(i, t))
               for i, t in enumerate(totals_per_thread)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads), "deadlock: sync threads did not finish"
    if errors:
        raise errors[0]
    return results


def _state(Session, user_id):
    with Session() as s:
        coins = s.get(User, user_id).coins
        rows = s.execute(select(StepLedger).where(StepLedger.user_id == user_id)).scalars().all()
        return coins, rows


@pytest.mark.parametrize("seed_existing_bucket", [False, True], ids=["insert", "update"])
def test_same_new_total_from_two_threads_mints_once(Session, seed_existing_bucket):
    for n in range(ROUNDS):
        uid = _new_user(Session, f"race{n}-{seed_existing_bucket}@example.com")
        base = 0
        if seed_existing_bucket:
            base = 4000
            with Session() as s:
                apply_daily_totals(s, uid, "fitbit", [DailySteps(TODAY, base)])
        total = 17_345
        results = _race(Session, uid, [[DailySteps(TODAY, total)]] * 2)

        expected_new = coins_for_total(total) - coins_for_total(base)
        awarded = sorted(r.coins_awarded for r in results)
        assert awarded == [0, expected_new], f"round {n}: {awarded}"
        assert sorted(r.delta_steps for r in results) == [0, total - base]
        coins, rows = _state(Session, uid)
        assert coins == coins_for_total(total)
        [row] = rows
        assert row.raw_steps_total == row.delta_steps_applied == total
        assert row.coins_awarded == coins_for_total(total)


def test_different_totals_race_ends_at_the_highest_total(Session):
    for n in range(ROUNDS):
        uid = _new_user(Session, f"mixed{n}@example.com")
        results = _race(Session, uid, [[DailySteps(TODAY, 9000)], [DailySteps(TODAY, 16_001)]])
        coins, [row] = _state(Session, uid)
        # Whatever order they ran in, the wallet equals one sync of the highest total.
        assert coins == sum(r.coins_awarded for r in results) == coins_for_total(16_001)
        assert row.raw_steps_total == row.delta_steps_applied == 16_001


def test_many_threads_multi_day_window(Session):
    uid = _new_user(Session, "window@example.com")
    window = [DailySteps(TODAY - timedelta(days=i), 3000 + 1111 * i) for i in range(7)]
    results = _race(Session, uid, [window] * 6)
    expected = sum(coins_for_total(d.steps) for d in window)
    assert sum(r.coins_awarded for r in results) == expected
    assert sorted(r.buckets_changed for r in results) == [0, 0, 0, 0, 0, 7]
    coins, rows = _state(Session, uid)
    assert coins == expected and len(rows) == 7


def test_concurrent_syncs_for_different_users_do_not_block_each_other(Session):
    a, b = _new_user(Session, "a@example.com"), _new_user(Session, "b@example.com")
    barrier = threading.Barrier(2)
    out = {}

    def worker(uid):
        with Session() as s:
            barrier.wait(timeout=10)
            out[uid] = apply_daily_totals(s, uid, "fitbit", [DailySteps(TODAY, 2000)])

    threads = [threading.Thread(target=worker, args=(u,)) for u in (a, b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert out[a].coins_awarded == out[b].coins_awarded == 1000
