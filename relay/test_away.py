"""Self-check for the away logic (no HA, no token): python test_away.py"""
from datetime import datetime, timedelta
import relay as r

NOW = datetime(2026, 11, 25, 14, 30, tzinfo=r.KST)


def f(d):
    return d.strftime(r.FMT)


def bad(a, b):
    try:
        r.validate_away(a, b, NOW)
    except ValueError:
        return True
    return False


s = NOW + timedelta(hours=1)
assert r.validate_away(f(s), f(s + timedelta(hours=71, minutes=59)), NOW)["type"] == "short"
assert r.validate_away(f(s), f(s + timedelta(hours=72)), NOW)["type"] == "long"
assert r.validate_away(f(s), f(NOW + timedelta(days=30)), NOW)
assert bad(f(s), f(NOW + timedelta(days=30, minutes=1)))
assert bad(f(s), f(s)) and bad(f(s), f(s - timedelta(minutes=1)))
assert bad("2026/11/25 15:00", f(s)) and bad(f(s), "tomorrow")
assert r.validate_away(f(NOW - timedelta(days=1)), f(s), NOW)["start"] == NOW

e = f(NOW + timedelta(hours=5))
r.PENDING.clear()
assert r.away_confirm_logic(NOW, 2, False)[0] is None  # no draft
r.away_draft_logic(f(NOW), e, NOW, 1)
assert r.away_confirm_logic(NOW, 1, False)[0] is None  # same request
assert r.away_confirm_logic(NOW + timedelta(seconds=601), 2, False)[0] is None  # expired
r.away_draft_logic(f(NOW), e, NOW, 1)
assert r.away_confirm_logic(NOW + timedelta(seconds=600), 2, True)[0] is None  # already armed
r.away_draft_logic(f(NOW), e, NOW, 1)
assert r.away_confirm_logic(NOW + timedelta(seconds=600), 2, False)[0]["type"] == "short"
assert not r.PENDING
r.away_draft_logic(f(NOW), e, NOW, 1)
r.away_draft_logic(f(NOW), f(NOW + timedelta(days=4)), NOW, 1)  # overwrites
assert r.PENDING["type"] == "long"
print("SELFTEST_OK")
