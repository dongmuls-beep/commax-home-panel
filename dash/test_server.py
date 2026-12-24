from datetime import datetime, timedelta, timezone

import server as s

K = s.KST


def d(y, mo, da, h=0, mi=0):
    return datetime(y, mo, da, h, mi, tzinfo=K)


# fmt_kst: 2026-11-25 is a Wednesday; UTC input converts to KST
assert s.fmt_kst(d(2026, 11, 25, 16, 5)) == "11-25(수) 16:05"
assert s.fmt_kst(datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)) == "11-25(수) 00:00"
assert s.fmt_kst(d(2026, 11, 29, 23, 59)) == "11-29(일) 23:59"

# slot_at: weekday (Wed 11-25)
assert s.slot_at(d(2026, 11, 25, 0, 0)) == "sleep"
assert s.slot_at(d(2026, 11, 25, 6, 59)) == "sleep"
assert s.slot_at(d(2026, 11, 25, 7, 0)) == "wake"
assert s.slot_at(d(2026, 11, 25, 8, 29)) == "wake"
assert s.slot_at(d(2026, 11, 25, 8, 30)) == "leave"
assert s.slot_at(d(2026, 11, 25, 17, 29)) == "leave"
assert s.slot_at(d(2026, 11, 25, 17, 30)) == "preheat"
assert s.slot_at(d(2026, 11, 25, 23, 0)) == "sleep"
# weekend (Sat 11-28): no 07:00/08:30/17:30 slots
assert s.slot_at(d(2026, 11, 28, 8, 30)) == "sleep"
assert s.slot_at(d(2026, 11, 28, 8, 59)) == "sleep"
assert s.slot_at(d(2026, 11, 28, 9, 0)) == "home_day"
assert s.slot_at(d(2026, 11, 28, 22, 59)) == "home_day"

# next_slot, including the midnight rollover and Fri -> Sat
assert s.next_slot(d(2026, 11, 25, 16, 5)) == (d(2026, 11, 25, 17, 30), "preheat")
assert s.next_slot(d(2026, 11, 25, 23, 30)) == (d(2026, 11, 26, 7, 0), "wake")
assert s.next_slot(d(2026, 11, 27, 23, 30)) == (d(2026, 11, 28, 9, 0), "home_day")

# hourly_means: step hold across a 30 min change, a gap bin, and carry-in from before start
t0 = d(2026, 11, 25, 0, 0)
pts = [(d(2026, 11, 24, 23, 0), 20.0), (d(2026, 11, 25, 0, 30), 22.0), (d(2026, 11, 25, 2, 0), 18.0)]
m = s.hourly_means(pts, t0, 4)
assert m == [21.0, 22.0, 18.0, 18.0], m
# no value before start -> that bin is None, later bins fine
assert s.hourly_means([(d(2026, 11, 25, 1, 0), 5.0)], t0, 2) == [None, 5.0]
# end cuts the last partial bin: only 15 min known, mean is still the held value
assert s.hourly_means(pts, t0, 3, end=d(2026, 11, 25, 2, 15)) == [21.0, 22.0, 18.0]
assert s.hourly_means(pts, t0, 4, end=d(2026, 11, 25, 2, 15))[3] is None

# hourly_increase: normal, counter reset counts 0, midnight boundary
c = [(d(2026, 11, 24, 23, 30), 100.0), (d(2026, 11, 25, 0, 20), 101.0), (d(2026, 11, 25, 1, 40), 103.5),
     (d(2026, 11, 25, 2, 10), 0.4), (d(2026, 11, 25, 3, 30), 1.0)]
inc = s.hourly_increase(c, t0, 4)
assert inc == [1.0, 2.5, 0.0, 0.6], inc  # 00h: 100->101 ; 02h: reset -> 0
assert s.hourly_increase([], t0, 2) == [None, None]

# grades
assert s.grade_co2(411) == "좋음" and s.grade_co2(900) == "보통" and s.grade_co2(1200) == "나쁨"
assert s.grade_pm25(11) == "좋음" and s.grade_pm25(36) == "나쁨" and s.grade_pm25(None) is None

# ---- control validation ----
ST = {"climate.geosil": "heat", "climate.cimsil2": "off", "switch.geosildeung": "on", "switch.tongrodeung": "off",
      "number.geosil_geosildeung_balggi": "3", "switch.cimsil_gonggiceongjeonggi_power": "on",
      "select.cimsil_gonggiceongjeonggi_speed": "low"}
FANS = {"state": "on", "attributes": {"percentage": 67}}


def look(e):
    if e == "fan.hwangi01":
        return FANS
    return {"state": ST[e]} if e in ST else None


def err(body, code, lk=look):
    try:
        s.validate_control(body, lk)
    except s.ControlError as e:
        assert e.code == code, (body, e.code)
        return
    raise AssertionError(("no error", body))


v = s.validate_control
svc, data = v({"kind": "heat_temp", "room": "geosil", "temp": 19}, look)
assert svc == "script/turn_on" and data["entity_id"] == "script.heat_set"
assert data["variables"] == {"targets": [["climate.geosil", 19.0]], "label": "대시보드"}
err({"kind": "heat_temp", "room": "geosil", "temp": 26.5}, 400)
err({"kind": "heat_temp", "room": "geosil", "temp": 19.5}, 400)  # device keeps whole degrees
err({"kind": "heat_temp", "room": "geosil", "temp": 14.5}, 400)
err({"kind": "heat_temp", "room": "geosil", "temp": 19.3}, 400)
err({"kind": "heat_temp", "room": "geosil", "temp": "20"}, 400)
err({"kind": "heat_temp", "room": "geosil", "temp": True}, 400)
err({"kind": "heat_temp", "room": "climate.geosil", "temp": 20}, 400)   # client cannot send entity ids
err({"kind": "heat_temp", "room": "cimsil2", "temp": 20}, 409)          # heating is off
err({"kind": "gas_valve", "on": False}, 400)
err({"kind": "doorlock", "on": True}, 400)
err("x", 400)
err({"kind": "light", "name": "switch.tongrodeung", "on": True}, 400)
err({"kind": "light", "name": "tongrodeung", "on": "yes"}, 400)
assert v({"kind": "heat_mode", "room": "geosil", "on": True}, look) == (None, s.SAME)
svc, data = v({"kind": "heat_mode", "room": "cimsil2", "on": True}, look)
assert data["variables"] == {"cmd_action": "climate.set_hvac_mode", "target_entity": "climate.cimsil2",
                             "service_data": {"hvac_mode": "heat"}}
assert v({"kind": "light", "name": "tongrodeung", "on": False}, look) == (None, s.SAME)
assert v({"kind": "light", "name": "tongrodeung", "on": True}, look)[1]["variables"]["cmd_action"] == "switch.turn_on"
assert v({"kind": "brightness", "level": 3}, look) == (None, s.SAME)
assert v({"kind": "brightness", "level": 5}, look)[1]["variables"]["service_data"] == {"value": 5}
err({"kind": "brightness", "level": 6}, 400)
err({"kind": "brightness", "level": 2.5}, 400)
ST["switch.geosildeung"] = "off"
err({"kind": "brightness", "level": 2}, 409)
assert v({"kind": "vent", "level": "mid"}, look) == (None, s.SAME)   # 67 shown == mid
assert v({"kind": "vent", "level": "high"}, look)[1]["variables"]["service_data"] == {"percentage": 100}
assert v({"kind": "vent", "level": "off"}, look)[1]["variables"]["cmd_action"] == "fan.turn_off"
err({"kind": "vent", "level": "turbo"}, 400)
FANS = {"state": "off", "attributes": {}}
assert v({"kind": "vent", "level": "off"}, look) == (None, s.SAME)
assert v({"kind": "vent", "level": "low"}, look)[1]["variables"]["service_data"] == {"percentage": 33}
assert v({"kind": "purifier_power", "on": True}, look) == (None, s.SAME)
assert v({"kind": "purifier_power", "on": False}, look) == ("switch/turn_off", {"entity_id": "switch.cimsil_gonggiceongjeonggi_power"})
assert v({"kind": "purifier_speed", "speed": "high"}, look) == ("select/select_option", {"entity_id": "select.cimsil_gonggiceongjeonggi_speed", "option": "high"})
assert v({"kind": "purifier_speed", "speed": "low"}, look) == (None, s.SAME)
err({"kind": "purifier_speed", "speed": "max"}, 400)
ST["switch.cimsil_gonggiceongjeonggi_power"] = "off"
err({"kind": "purifier_speed", "speed": "high"}, 409)
assert s.fan_key("on", 33) == "low" and s.fan_key("on", 100) == "high" and s.fan_key("off", 33) == "off"
# vacuum
ST["vacuum.canggobang_ggalggeumi"] = "docked"
assert v({"kind": "vacuum", "action": "start"}, look) == ("vacuum/start", {"entity_id": "vacuum.canggobang_ggalggeumi"})
err({"kind": "vacuum", "action": "dock"}, 409)
ST["vacuum.canggobang_ggalggeumi"] = "cleaning"
err({"kind": "vacuum", "action": "start"}, 409)
assert v({"kind": "vacuum", "action": "dock"}, look) == ("vacuum/return_to_base", {"entity_id": "vacuum.canggobang_ggalggeumi"})
err({"kind": "vacuum", "action": "stop"}, 400)
err({"kind": "vacuum"}, 400)
# next_mop: Wed 11-25 -> Thu 13:00, Thu 14:00 -> Mon 13:00, Mon 12:00 -> Mon 13:00, Mon 13:00 -> Thu
assert s.next_mop(d(2026, 11, 25, 9, 0)) == d(2026, 11, 26, 13, 0)
assert s.next_mop(d(2026, 11, 26, 14, 0)) == d(2026, 11, 30, 13, 0)
assert s.next_mop(d(2026, 11, 30, 12, 0)) == d(2026, 11, 30, 13, 0)
assert s.next_mop(d(2026, 11, 30, 13, 0)) == d(2026, 12, 3, 13, 0)
# CSRF guard
assert s.control_headers_ok("application/json", "1")
assert s.control_headers_ok("application/json; charset=utf-8", "1")
assert not s.control_headers_ok("application/json", None)
assert not s.control_headers_ok("text/plain", "1")
assert not s.control_headers_ok(None, "1")

# air chart helpers
def iso(h, m=0): return d(2026, 11, 25, h, m).isoformat()
_now = d(2026, 11, 25, 12, 0)
_pts = [(d(2026, 11, 25, 10, 0), 500.0), (d(2026, 11, 25, 11, 0), 900.0)]
_b = s.bin_hold(_pts, d(2026, 11, 25, 9, 40), 12, timedelta(minutes=10), _now)
assert _b[:2] == [None, None] and _b[2] == 500.0 and _b[8] == 900.0 and _b[-1] == 900.0   # gap before first sample
assert s.bin_hold(_pts, d(2026, 11, 25, 11, 30), 6, timedelta(minutes=10), _now)[4:] == [None, None]   # after now
assert s.fan_level("off", None) == 0 and s.fan_level("on", 33) == 1 and s.fan_level("on", 67) == 2 and s.fan_level("on", 100) == 3
assert s.fan_level("unavailable", None) is None and s.fan_level("on", None) == 1
_fr = s.parse_fan_points([{"state": "on", "attributes": {"percentage": 67}, "last_changed": iso(10)},
                          {"state": "off", "attributes": {}, "last_changed": iso(11)}])
assert [v for _, v in _fr] == [2, 0]
assert s.purifier_key(None, "low") is None and s.purifier_key("off", "high") == "off"
assert s.purifier_key("on", "power") == "power" and s.purifier_key("on", "auto") == "auto" and s.purifier_key("on", None) is None
_ac = s.air_chart_from_rows(_now, {
    "sensor.gonggijil_senseo01_co2": [{"entity_id": "sensor.gonggijil_senseo01_co2", "state": "700", "last_changed": iso(6)},
                                      {"state": "unavailable", "last_changed": iso(8)}, {"state": "950", "last_changed": iso(9)}],
    "switch.cimsil_gonggiceongjeonggi_power": [{"state": "on", "last_changed": iso(0)}, {"state": "off", "last_changed": iso(11)}],
    "select.cimsil_gonggiceongjeonggi_speed": [{"state": "mid", "last_changed": iso(0)}]},
    [{"state": "on", "attributes": {"percentage": 100}, "last_changed": iso(0)}])
assert len(_ac["labels"]) == 144 and _ac["labels"][0] == "12:00" and _ac["labels"][-1] == "11:50"
_i = lambda h, m=0: ((h - 12) % 24) * 6 + m // 10
assert _ac["co2"][_i(7)] == 700.0 and _ac["co2"][_i(9, 30)] == 950.0
assert _ac["vent"][_i(5)] == 3 and _ac["purifier"][_i(5)] == "mid" and _ac["purifier"][_i(11, 30)] == "off"
assert _ac["pm_living"] == [None] * 144          # entity missing -> all gaps, no error
assert s.air_chart_from_rows(_now, {}, [])["vent"] == [None] * 144

_a72 = s.air_chart_from_rows(_now, {}, [], 72)
assert len(_a72["labels"]) == 144 and _a72["step_min"] == 30 and _a72["hours"] == 72
assert len(s.air_chart_from_rows(_now, {}, [], 6)["co2"]) == 36
assert s.parse_hours("hours=6") == 6 and s.parse_hours("hours=72") == 72
assert all(s.parse_hours(q) is None for q in ("", "hours=12", "hours=abc", "hours=6&hours=24", "hours=-6", "hours=024"))
assert s.air_chart_response("hours=5")[0] == 400

# D-07 / D-14 bin_max, D-10 end, D-13 mock
_fan = lambda h, m, st, pct=100: {"state": st, "attributes": {"percentage": pct}, "last_changed": iso(h, m)}
_v = s.air_chart_from_rows(_now, {}, [_fan(8, 3, "on"), _fan(8, 20, "off")])["vent"]
assert _v[_i(8)] == 3 and _v[_i(8, 10)] == 3 and _v[_i(8, 20)] == 0
_v = s.air_chart_from_rows(_now, {}, [_fan(8, 3, "on"), _fan(8, 7, "off")])["vent"]
assert _v[_i(8)] == 3
_v = s.air_chart_from_rows(_now, {}, [_fan(7, 0, "on"), _fan(8, 5, "off")])["vent"]
assert _v[_i(8)] == 3 and _v[_i(8, 10)] == 0
_r = lambda e, rows: {e: [{"state": st, "last_changed": iso(h, m)} for h, m, st in rows]}
_sw, _sp = "switch.cimsil_gonggiceongjeonggi_power", "select.cimsil_gonggiceongjeonggi_speed"
_p = s.air_chart_from_rows(_now, {**_r(_sw, [(0, 0, "off")]), **_r(_sp, [(0, 0, "power")])}, [])["purifier"]
assert _p[_i(5)] == "off"
_p = s.air_chart_from_rows(_now, {**_r(_sw, [(0, 0, "off"), (8, 2, "on")]), **_r(_sp, [(0, 0, "low"), (8, 6, "high")])}, [])["purifier"]
assert _p[_i(8)] == "high" and _p[_i(8, 10)] == "high"
assert s.air_chart_from_rows(_now, {}, [])["purifier"] == [None] * 144
_p = s.air_chart_from_rows(_now, {**_r(_sw, [(0, 0, "on"), (8, 5, "unavailable")]), **_r(_sp, [(0, 0, "mid")])}, [])["purifier"]
assert _p[_i(8)] == "mid"
assert s.air_chart_from_rows(_now, {}, [])["end"] == _now.isoformat()
for _h, _n in ((6, 36), (24, 144), (72, 144)):
    _m = s.mock_air_chart(_h)
    assert len(_m["labels"]) == _n and set(_m) == set(s.air_chart_from_rows(_now, {}, [], _h)) and "end" in _m
    for _k in ("co2", "pm_living", "pm_bedroom", "vent", "purifier"):
        assert len(_m[_k]) == _n and None in _m[_k]
    assert set(_m["vent"]) <= {0, 1, 2, 3, None}
    assert set(_m["purifier"]) <= {"off", "auto", "low", "mid", "high", "power", None}

# D-02 static whitelist
assert s.static_lookup("/vendor/Recharts.js") == ("vendor/Recharts.js", "public, max-age=86400")
assert s.static_lookup("/air-island.js") == ("air-island.js", "no-cache")
assert s.static_lookup("/home-charts.js") == ("home-charts.js", "no-cache")
assert all(s.static_lookup(x) is None for x in ("/vendor/../server.py", "/vendor/", "/server.py",
           "/vendor/%2e%2e/server.py", "//vendor/Recharts.js", "/mock.json"))

# appliance states: every known one has a Korean name
APPL_STATES = """power_off power_on initial initializing standby stay sleep reserved pause paused charging charging_complete
running detecting display_loadsize checking_turbidity add_drain dispensing detergent_amount soaking prewash rinsing
rinse_hold spinning softening drying cooling cool_down end_cooling steam steam_softening presteam preheat refreshing
sterilize shoes_module smart_grid_run night_dry wrinkle_care end complete done running_end cancel error as_pop_up
power_fail diagnosis firmware fota frozen_prevent_initial frozen_prevent_running frozen_prevent_pause preference
change_condition lock unavailable""".split()
for _st in APPL_STATES:
    _ko = s.appliance_ko(_st)
    assert _ko != "알 수 없음" and not any(c.isascii() and c.isalpha() for c in _ko), (_st, _ko)
assert s.appliance_ko("end") == s.appliance_ko("complete") == "완료" and s.appliance_ko("unavailable") == "끊김"
assert all(s.appliance_ko(x) == "알 수 없음" for x in (None, "unknown", "some_new_state"))

# electricity cost estimate: values come from the HA package sensors, nothing is recomputed
def _cost(status="ok", bill="57890", rates_ok=True, **over):
    v = {"elec_used": "210.4", "elec_tier": "2", "elec_forecast": "340", "elec_forecast_tier": "2", "elec_bill": bill,
         "elec_status": status, **over}
    a = {"contract": "고압", "period_start": "2026-12-01", "period_end": "2026-12-31", "rates_ok": rates_ok}
    return s.cost_view(lambda e: v.get(e.split(".")[1]), lambda e, k: a.get(k) if e == "sensor.elec_status" else None)


assert _cost() == {"status": "ok", "contract": "고압", "start": "12-01", "end": "12-31", "used": 210.4, "tier": 2,
                   "forecast": 340, "forecast_tier": 2, "bill": 57900, "rates_ok": True}
assert _cost(bill="57850")["bill"] == 57900 and _cost(bill="57840")["bill"] == 57800
_c = _cost("early", elec_forecast="unavailable", elec_forecast_tier="unavailable", elec_bill="unavailable")
assert (_c["used"], _c["tier"], _c["forecast"], _c["forecast_tier"], _c["bill"]) == (210.4, 2, None, None, None)
for _x in ("no_data", "input"):
    _c = _cost(_x)
    assert [_c[k] for k in ("used", "tier", "forecast", "forecast_tier", "bill")] == [None] * 5
assert _cost(rates_ok=False)["rates_ok"] is False
assert _cost(None) is None and _cost("unavailable") is None

# preheat: calculated start time of the HA package (phase 20). The fixed time is read from the server
FIXED = s.PREHEAT_FIXED
_wed, _sat = d(2026, 11, 25, 15, 0), d(2026, 11, 28, 15, 0)
assert s.slot_at(d(2026, 11, 25, 15, 9), "15:10") == "leave"
assert s.slot_at(d(2026, 11, 25, 15, 10), "15:10") == "preheat"
assert s.next_slot(_wed, "15:10") == (d(2026, 11, 25, 15, 10), "preheat")
assert s.slots_for(_sat, "15:10") == s.slots_for(_sat)
# tomorrow keeps the fixed time
assert s.next_slot(d(2026, 11, 25, 23, 30), "15:10") == s.next_slot(d(2026, 11, 25, 23, 30))
_at, _k = s.next_slot(d(2026, 11, 26, 9, 0), "15:10")
assert (_at, _k) == (d(2026, 11, 26, 15, 10), "preheat")


def _pre(now=_wed, **over):
    v = {"input_boolean.preheat_auto_enabled": "off", "input_datetime.preheat_start": "2026-11-25 15:10:00",
         "input_datetime.preheat_run": "2026-11-24 15:00:00", "input_datetime.preheat_reached": "2026-11-24 18:00:00"}
    for k, x in over.items():
        v[("input_boolean." if k == "preheat_auto_enabled" else "input_datetime.") + k] = x
    return s.preheat_view(v.get, now)


assert _pre() == {"calc": "15:10", "fixed": FIXED, "auto": False, "actual": None, "reached": None, "effective": FIXED}
assert _pre(preheat_auto_enabled="on")["effective"] == "15:10" and _pre(preheat_auto_enabled="on")["auto"] is True
for _x in ("2026-11-24 15:10:00", "2026-11-25 00:00:00", "2026-11-25 14:25:00", "2026-11-25 17:35:00",
           "unknown", "unavailable", "2026-11-25 1x:10:00"):
    _p = _pre(preheat_auto_enabled="on", preheat_start=_x)
    assert _p["calc"] is None and _p["effective"] == FIXED, _x
for _x in ("14:30", "17:30"):
    assert _pre(preheat_start="2026-11-25 %s:00" % _x)["calc"] == _x
_p = _pre(preheat_run="2026-11-25 15:10:04", preheat_reached="2026-11-25 18:55:00")
assert (_p["actual"], _p["reached"]) == ("15:10", "18:55")
assert _pre(preheat_run="2026-11-25 15:10:04", preheat_reached="2026-11-25 15:00:00")["reached"] is None
assert _pre(preheat_run="2026-11-25 15:10:04")["reached"] is None          # reached yesterday
assert _pre(preheat_reached="2026-11-25 18:55:00")["reached"] is None      # no run today
_p = _pre(preheat_run="2026-11-25 00:00:00", preheat_reached="2026-11-25 00:00:00")
assert (_p["actual"], _p["reached"]) == (None, None)
assert _pre(now=_sat) is None
assert _pre(now=d(2026, 4, 1, 15, 0)) is None and _pre(now=d(2026, 10, 30, 15, 0)) is None
assert _pre(now=d(2026, 3, 31, 15, 0)) is not None
assert s.preheat_view({}.get, _wed) is None

# heat_slot is called by slot name, never by time (a calculated time would cache another slot's values)
_calls, _ha = [], s.ha
s.ha = lambda method, path, body=None: _calls.append(body) or {"service_response": {"targets": []}}
s.SLOT_CACHE.clear()
s.SLOT_CALL[0] = None
assert s.slot_targets(_wed, "15:10")[:2] == (d(2026, 11, 25, 15, 10), "preheat")
s.SLOT_CACHE.clear()
s.fill_today_slots(_wed, "15:10")
s.ha = _ha
s.SLOT_CACHE.clear()
s.SLOT_CALL[0] = None
assert _calls == [{"slot": "preheat"}] + [{"slot": k} for _, k in s.slots_for(_wed)], _calls

print("DASH_SELFTEST_OK")
