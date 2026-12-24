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
r.PENDING.clear()

# return time change
cur = {"armed": True, "start": f(NOW - timedelta(hours=10)), "end": f(NOW + timedelta(hours=5)), "phase": "away", "type": "short"}


def change(delay=None, end=None, **kw):
    r.PENDING.clear()
    out = r.away_change_logic(delay, end, {**cur, **kw}, NOW, 1)
    return out, dict(r.PENDING)


out, p = change(180)
assert p["end"] == NOW + timedelta(hours=8) and p["change"] and "11-25(수) 19:30 -> 11-25(수) 22:30" in out
assert change(end=f(NOW + timedelta(hours=9)))[1]["end"] == NOW + timedelta(hours=9)
assert "바로 예열" in change(-240)[0]
assert change(60 * 100)[1]["type"] == "short"                 # started: keep the running type
assert change(60 * 100, phase="idle")[1]["type"] == "long"
assert not change(180, phase="preheat")[1]["rewind"] and change(60 * 24, phase="preheat")[1]["rewind"]
assert not change(60, armed=False)[1]
for args in ((None, None), (60, f(s)), (-600, None), (60 * 24 * 40, None), ("x", None)):
    try:
        change(*args)
        raise SystemExit(f"accepted {args}")
    except ValueError:
        assert not r.PENDING
change(180)
assert r.away_confirm_logic(NOW, 1, True)[0] is None  # same request
assert r.away_confirm_logic(NOW, 2, True)[0]["change"]
change(180)
assert r.away_confirm_logic(NOW, 2, False)[0] is None and not r.PENDING  # away ended meanwhile
change(180)
assert "부재는 그대로" in r.away_cancel() and not r.PENDING
sent = []
r.ha = lambda m, path, body=None: sent.append((path, body))
r.away_apply_change(change(60 * 24, phase="preheat")[1])
assert [b["entity_id"].split(".")[1] for _, b in sent] == ["away_type", "away_phase", "away_end"]

# outdoor values in get_status: normal, then both sources gone
_ha = r.ha
_st = {"weather.jib": {"state": "partlycloudy", "attributes": {"temperature": -2.6}},
       "sensor.outdoor_pm25": {"state": "68", "attributes": {}}}
r.ha = lambda m, p, b=None: _st.get(p.rsplit("/", 1)[1], {"state": "off", "attributes": {}})
assert r.run_tool("get_status", {})["바깥"] == {"날씨": "구름 조금", "온도(°C)": -2.6, "PM2.5(µg/m³)": 68, "PM2.5 등급": "나쁨"}
_st.update({"weather.jib": {"state": "unavailable", "attributes": {}}, "sensor.outdoor_pm25": {"state": "unknown", "attributes": {}}})
assert set(r.run_tool("get_status", {})["바깥"].values()) == {"값 없음"}
r.ha = _ha
print("SELFTEST_OK")
