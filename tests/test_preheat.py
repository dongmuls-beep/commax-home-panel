"""Preheat start time: run the real routines.yaml / preheat.yaml on a fake KST clock.

Needs jinja2 + pyyaml. The public edition moves the fixed times, so they are read
from the YAML and computed times are derived from arrival and deficit.
"""
import ast
import datetime as dt
import pathlib
import re
import statistics
import types

import yaml
from jinja2 import Environment

PKG = pathlib.Path(__file__).parents[1] / "ha-config/packages"
ROUTINES = yaml.safe_load((PKG / "routines.yaml").read_text(encoding="utf-8"))
RAW = (PKG / "preheat.yaml").read_text(encoding="utf-8")
PRE = yaml.safe_load(RAW)
AUTOS = {a["id"]: a for a in ROUTINES["automation"] + PRE.get("automation", [])}
SCHED, AWAY = AUTOS["r_winter_heat_schedule"], AUTOS["r_away_engine"]
SLOT = ROUTINES["script"]["heat_slot"]

KST = dt.timezone(dt.timedelta(hours=9))
MONDAY = dt.datetime(2026, 12, 14, tzinfo=KST)
ROOMS = ["climate.geosil", "climate.cimsil1", "climate.cimsil2", "climate.cimsil3"]
LIVING = ROOMS[0]
AUTO_ON = "input_boolean.preheat_auto_enabled"
START, RUN = "input_datetime.preheat_start", "input_datetime.preheat_run"
HELPERS = [f"{d}.{k}" for d, v in PRE.items() if d.startswith("input_") for k in v]
SLOTS = ["wake", "leave", "preheat", "home_day", "sleep"]


def trig_times():
    return {t["id"]: t["at"][:5] for t in SCHED["triggers"] if t["trigger"] == "time"}


FIXED = trig_times()["preheat"]


def mins(hm):
    return int(hm[:2]) * 60 + int(hm[3:5])


def hm_of(m):
    return "%02d:%02d" % (m // 60, m % 60)


# --- comparison base: copied verbatim from routines.yaml before this change ---
OLD_KEY = """{% if slot | default('') != '' %}{{ slot }}{% else %}
{% set t = as_datetime(at) if at | default('') != '' else now() %}
{% set slots = [('07:00', 'wake'), ('08:30', 'leave'), ('17:30', 'preheat'), ('23:00', 'sleep')]
               if t.weekday() < 5 else [('09:00', 'home_day'), ('23:00', 'sleep')] %}
{% set ns = namespace(k='sleep') %}
{% for hm, k in slots if hm <= t.strftime('%H:%M') %}{% set ns.k = k %}{% endfor %}
{{ ns.k }}{% endif %}
"""
OLD_COND = """{% set wd = now().weekday() < 5 %}
{{ now().month in [11, 12, 1, 2, 3]
   and (trigger.id == 'sleep'
        or (trigger.id == 'home_day' and not wd)
        or (trigger.id in ['wake', 'leave', 'preheat'] and wd)) }}
"""
LABELS = {"wake": "기상", "leave": "출근", "preheat": "귀가 예열", "home_day": "주말 낮", "sleep": "취침"}


COMPILED = {}


def is_number(value):
    try:
        x = float(value)
    except (TypeError, ValueError):
        return False
    return x == x and abs(x) != float("inf")


def parse(text):
    """Home Assistant strips the output and reads literals back as native types."""
    text = text.strip()
    try:
        value = ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return text
    return text if isinstance(value, str) else value


class Stop(Exception):
    def __init__(self, value):
        self.value = value


class World:
    def __init__(self, now=MONDAY, helpers=True, auto="off"):
        self.now = now
        self.states = {r: "heat" for r in ROOMS}
        self.states.update({"input_boolean.heat_schedule_enabled": "on", "input_boolean.away_armed": "off",
                            "input_select.away_phase": "idle", "input_select.away_type": "short",
                            "input_text.away_woken": "", "input_datetime.away_start": "unknown",
                            "input_datetime.away_end": "unknown"})
        self.attrs = {r: {"temperature": 19, "current_temperature": 20} for r in ROOMS}
        if helpers:
            today = now.strftime("%Y-%m-%d")
            for e in HELPERS:
                domain, key = e.split(".")
                conf = PRE[domain][key]
                if domain == "input_boolean":
                    self.states[e] = "off"
                elif domain == "input_datetime":
                    d = today if conf["has_date"] else ""
                    t = "00:00:00" if conf["has_time"] else ""
                    self.states[e] = f"{d} {t}".strip()
                else:
                    self.states[e] = "unknown"
            self.states[AUTO_ON] = auto
        self.calls = []  # (datetime, targets, label)
        self.calc = False  # schedule tests store preheat_start themselves
        self.env = Environment()
        self.env.filters["median"] = statistics.median
        self.env.globals.update(now=lambda: self.now, states=self.state, is_state=self.is_state,
                                state_attr=self.state_attr, is_number=is_number, median=statistics.median,
                                as_datetime=dt.datetime.fromisoformat)

    def state(self, entity):
        return self.states.get(entity, "unknown")

    def is_state(self, entity, value):
        return self.state(entity) == value

    def state_attr(self, entity, name):
        value = self.states.get(entity)
        if value in (None, "unknown", "unavailable"):
            return None
        if entity.startswith("input_datetime.") and name == "timestamp":
            return dt.datetime.fromisoformat(value).replace(tzinfo=KST).timestamp()
        return self.attrs.get(entity, {}).get(name)

    def template(self, source):
        """Compile once; the fake clock and states are bound per world."""
        if source not in COMPILED:
            COMPILED[source] = self.env.compile(source)
        return self.env.template_class.from_code(self.env, COMPILED[source], self.env.make_globals(None), None)

    def render(self, value, ctx):
        if isinstance(value, dict):
            return {k: self.render(v, ctx) for k, v in value.items()}
        if isinstance(value, list):
            return [self.render(v, ctx) for v in value]
        if isinstance(value, str) and ("{{" in value or "{%" in value):
            return parse(self.template(value).render(ctx))
        return value

    def check(self, conditions, ctx):
        for c in conditions:
            if isinstance(c, str):
                ok = self.render(c, ctx)
            elif c["condition"] == "template":
                ok = self.render(c["value_template"], ctx)
            elif c["condition"] == "state":
                ok = self.is_state(c["entity_id"], c["state"])
            elif c["condition"] == "not":
                ok = not self.check(c["conditions"], ctx)
            else:
                raise AssertionError(("unknown condition", c))
            assert isinstance(ok, bool), (c, ok)
            if not ok:
                return False
        return True

    def heat_slot(self, **data):
        try:
            self.run(SLOT["sequence"], dict(data))
        except Stop as s:
            return s.value
        raise AssertionError("heat_slot did not stop")

    def set_state(self, entity, value):
        old = self.states.get(entity)
        self.states[entity] = value
        if old != value:
            self.changed(entity, old)

    def changed(self, entity, old):
        """State triggers of the preheat automations (run at once, like HA)."""
        for auto in (SCHED, AUTOS.get("preheat_sample")):
            for t in auto["triggers"] if auto else []:
                if t["trigger"] != "state" or t.get("entity_id") != entity:
                    continue
                new = self.states[entity]
                if "from" in t and (old != t["from"] or new != t["to"]):
                    continue
                before = None if old is None else types.SimpleNamespace(state=old)
                self.fire(auto, t, from_state=before)

    def fire(self, auto, t, **extra):
        # without helpers preheat.yaml is not installed, so neither are its automations
        if auto["id"].startswith("preheat_") and START not in self.states:
            return
        ctx = {"trigger": types.SimpleNamespace(platform=t["trigger"], id=t.get("id"), **extra)}
        if self.check(auto.get("conditions", []), ctx):
            self.run(auto["actions"], ctx, auto["id"])

    def run(self, actions, ctx, auto=None):
        for a in actions:
            if auto in ("preheat_calc", "preheat_sample"):
                allowed = ("input_datetime.set_datetime", "input_number.set_value", "input_text.set_value",
                           "input_boolean.turn_on", "input_boolean.turn_off", "script.heat_slot")
                assert "variables" in a or "if" in a or "choose" in a or a.get("action") in allowed, a
            if "variables" in a:
                assert set(a) == {"variables"}, a
                for k, v in a["variables"].items():
                    ctx[k] = self.render(v, ctx)
            elif "if" in a:
                assert set(a) <= {"if", "then", "else"}, a
                cond = a["if"] if isinstance(a["if"], list) else [a["if"]]
                self.run(a["then"] if self.check(cond, ctx) else a.get("else", []), dict(ctx), auto)
            elif "choose" in a:
                assert set(a) <= {"choose", "default"}, a
                for branch in a["choose"]:
                    if self.check(branch["conditions"], ctx):
                        self.run(branch["sequence"], dict(ctx), auto)
                        break
                else:
                    self.run(a.get("default", []), dict(ctx), auto)
            elif "repeat" in a:
                assert set(a["repeat"]) == {"for_each", "sequence"}, a
                for item in self.render(a["repeat"]["for_each"], ctx):
                    self.run(a["repeat"]["sequence"], dict(ctx, repeat=types.SimpleNamespace(item=item)), auto)
            elif "wait_template" in a:
                assert set(a) == {"wait_template", "timeout", "continue_on_timeout"}, a
            elif "stop" in a:
                assert set(a) == {"stop", "response_variable"}, a
                raise Stop(ctx[a["response_variable"]])
            else:
                self.action(a, ctx)

    def action(self, a, ctx):
        assert set(a) <= {"action", "target", "data", "response_variable", "continue_on_error"}, a
        name = a.get("action")
        data = self.render(a.get("data", {}), ctx)
        if name == "script.heat_slot":
            result = self.heat_slot(**data)
            ctx[a["response_variable"]] = result
        elif name == "script.heat_set":
            targets = [list(t) for t in data["targets"]]
            self.calls.append((self.now, targets, data["label"]))
            for e, t in targets:
                if self.is_state(e, "heat"):
                    self.attrs[e]["temperature"] = t
            self.changed(LIVING, self.states[LIVING])
        elif name in ("script.commax_cmd", "notify.send_message"):
            pass
        else:
            entity = self.render(a["target"]["entity_id"], ctx)
            if entity not in self.states:
                assert a.get("continue_on_error") is True, ("missing helper", entity)
            elif name == "input_datetime.set_datetime":
                dt.datetime.fromisoformat(data["datetime"])
                self.set_state(entity, data["datetime"])
            elif name in ("input_text.set_value", "input_number.set_value"):
                v = data["value"]
                self.states[entity] = ",".join(map(str, v)) if isinstance(v, (list, tuple)) else str(v)
            elif name == "input_select.select_option":
                self.states[entity] = data["option"]
            elif name in ("input_boolean.turn_on", "input_boolean.turn_off"):
                self.set_state(entity, name.rsplit("_", 1)[1])
            else:
                raise AssertionError(("unknown action", a))

    def tick(self):
        """One 5-minute grid point: fixed time triggers first, then the patterns."""
        hm = self.now.strftime("%H:%M")
        for t in SCHED["triggers"]:
            if t["trigger"] == "time" and t["at"][:5] == hm:
                self.fire(SCHED, t)
        for key in ("preheat_calc", "r_winter_heat_schedule", "preheat_sample"):
            if key == "preheat_calc" and not self.calc:
                continue
            for t in AUTOS[key]["triggers"] if key in AUTOS else []:
                if t["trigger"] == "time_pattern":
                    assert t["minutes"] == "/5", t
                    if self.now.minute % 5 == 0:
                        self.fire(AUTOS[key], t)

    def at(self, hm, day=None):
        base = self.now if day is None else MONDAY + dt.timedelta(days=day)
        self.now = base.replace(hour=int(hm[:2]), minute=int(hm[3:5]))
        return self

    def play(self, start, end, events=None, down=()):
        """Tick every 5 minutes from start to end inclusive; events: {hm: fn(world)}."""
        events = events or {}
        for m in range(mins(start), mins(end) + 1, 5):
            self.at(hm_of(m))
            if hm_of(m) in events:
                events[hm_of(m)](self)
            if not any(a <= hm_of(m) < b for a, b in down):
                self.tick()
        return self

    def preheats(self):
        return [c[0].strftime("%H:%M") for c in self.calls if c[2] == LABELS["preheat"]]

    def stored(self, hm, days=0):
        day = (self.now + dt.timedelta(days=days)).strftime("%Y-%m-%d")
        self.states[START] = f"{day} {hm}:00"
        return self


def old_key(w, **data):
    return parse(w.template(OLD_KEY).render(data))


def old_week(helpers=True):
    """heat_set calls of the schedule as it was: (datetime, targets, label)."""
    w, out = World(helpers=helpers), []
    plan = SLOT["sequence"][0]["variables"]["plan"]
    for day in range(7):
        for slot, hm in sorted(trig_times().items(), key=lambda kv: kv[1]):
            w.at(hm, day)
            if w.render(OLD_COND, {"trigger": types.SimpleNamespace(id=slot)}):
                out.append((w.now, plan[slot], LABELS[slot]))
    return out


# --- Task 1: one preheat time for heat_slot, schedule and away engine ---

def test_slot_key_unchanged_when_off():
    today = MONDAY.strftime("%Y-%m-%d")
    values = [f"{today} 14:30:00", f"{today} 17:30:00", f"{today} 00:00:00", "unknown", "2026-12-13 15:00:00"]
    for value in values:
        w = World()
        w.states[START] = value
        for day in range(7):
            for m in range(0, 1440, 5):
                w.at(hm_of(m), day)
                if value.startswith(today):
                    w.states[START] = w.now.strftime("%Y-%m-%d") + value[10:]
                at = (MONDAY + dt.timedelta(days=day, minutes=m)).strftime("%Y-%m-%d %H:%M:%S")
                for data in ({}, {"at": at}):
                    assert w.heat_slot(**data)["key"] == old_key(w, **data), (value, day, m, data)
        for slot in SLOTS:
            assert w.heat_slot(slot=slot)["key"] == old_key(w, slot=slot) == slot


def week(w):
    for day in range(7):
        w.at("00:00", day).play("00:00", "23:55")
    return w.calls


def test_week_unchanged_when_off():
    want = old_week()
    assert len(want) == 5 * 4 + 2 * 2
    for value in ("14:30", "17:30", "00:00"):
        w = World()
        orig = w.tick

        def tick(w=w, orig=orig, value=value):
            w.stored(value)
            orig()
        w.tick = tick
        assert week(w) == want, value
    assert week(World()) == want  # deploy day: run is today 00:00
    w = World()
    w.states[START] = "2026-12-13 15:00:00"
    assert week(w) == want
    assert week(World(helpers=False)) == want


def test_on_fires_once_at_computed_time():
    for hm in ("14:30", "15:10", "17:30"):
        w = World(auto="on").stored(hm).play("13:00", "22:55")
        assert w.preheats() == [hm], (hm, w.preheats())


def test_on_bad_value_uses_fixed_time():
    bad = ["unknown", "unavailable", "2026-12-13 15:00:00"]
    bad += [f"{MONDAY:%Y-%m-%d} {hm}:00" for hm in ("14:25", "17:35", "00:00")]
    for value in bad:
        w = World(auto="on")
        w.states[START] = value
        w.play("13:00", "22:55")
        assert w.preheats() == [FIXED], (value, w.preheats())


def test_on_schedule_and_slot_agree():
    for hm in ("14:30", "15:10", "16:45", "17:30", "00:00"):
        w = World(auto="on").stored(hm)
        t = next(t for t in SCHED["triggers"] if t.get("id") == "preheat_auto" and t["trigger"] == "time_pattern")
        for m in range(0, mins("19:00"), 5):
            w.at(hm_of(m))
            w.states[RUN] = f"{MONDAY:%Y-%m-%d} 00:00:00"
            due = w.check(SCHED["conditions"], {"trigger": types.SimpleNamespace(platform=t["trigger"], id=t["id"])})
            assert due == (w.heat_slot()["key"] == "preheat"), (hm, hm_of(m))


def test_restart_and_unavailable():
    w = World(auto="on").stored("15:10").play("13:00", "22:55", down=[("15:10", "15:30")])
    assert w.preheats() == ["15:30"], w.preheats()

    def room(state):
        return lambda w: w.states.__setitem__(LIVING, state)
    w = World(auto="on").stored("15:10")
    w.play("13:00", "22:55", {"15:00": room("unavailable"), "15:40": room("heat")})
    assert w.preheats() == ["15:40"], w.preheats()
    # heat_set skips unavailable rooms, so wait for the room (until 19:00) instead of using up the day
    w = World(auto="on").stored("15:10")
    w.play("13:00", "22:55", {"13:00": room("unavailable"), "17:40": room("heat")})
    assert w.preheats() == ["17:40"], w.preheats()
    w = World(auto="on").stored("15:10").play("13:00", "22:55", {"13:00": room("unavailable")})
    assert w.preheats() == [], w.preheats()


def test_once_per_day():
    def manual(w):
        w.attrs[LIVING]["temperature"] = 24

    def toggle(value):
        return lambda w: w.set_state(AUTO_ON, value)
    w = World(auto="on").stored("15:10")
    w.play("13:00", "22:55", {"16:00": manual, "18:00": toggle("off"), "18:30": toggle("on")})
    assert w.preheats() == ["15:10"], w.preheats()
    assert [c[2] for c in w.calls if c[0].strftime("%H:%M") > "15:10"] == []
    w = World(auto="on").stored("14:30").play("13:00", "22:55", {"14:40": toggle("off"), "14:50": toggle("on")})
    assert w.preheats() == ["14:30"], w.preheats()

    off_at = hm_of(mins(FIXED) + 15)
    if off_at < "17:30":
        w = World(auto="on").stored("17:30").play("13:00", "22:55", {off_at: toggle("off")})
        assert w.preheats() == [off_at], w.preheats()
    # switched off before the fixed time: the fixed time applies
    w = World(auto="on").stored("17:30").play("13:00", "22:55", {"15:00": toggle("off")})
    assert w.preheats() == [FIXED], w.preheats()


def test_no_preheat_outside_season_or_when_disabled():
    for day, entity, value in ((5, None, None), (6, None, None),
                               (0, "input_boolean.heat_schedule_enabled", "off"),
                               (0, "input_select.away_phase", "away")):
        w = World(auto="on").at("00:00", day).stored("15:10")
        if entity:
            w.states[entity] = value
        w.play("13:00", "22:55")
        assert w.preheats() == [], (day, entity, w.preheats())
    for month in range(4, 11):
        w = World(now=dt.datetime(2026, month, 1, tzinfo=KST), auto="on")
        w.now += dt.timedelta(days=(7 - w.now.weekday()) % 7)
        w.stored("15:10").play("13:00", "22:55")
        assert w.preheats() == [], (month, w.preheats())


# --- away engine ---

def away_run(w, hm):
    w.at(hm)
    w.fire(AWAY, {"trigger": "time"})


def away_world(kind, auto, helpers=True):
    w = World(helpers=helpers, auto=auto)
    if helpers:
        w.stored("17:30")
    w.states.update({"input_boolean.away_armed": "on", "input_select.away_type": kind,
                     "input_select.away_phase": "away",
                     "input_datetime.away_start": f"{MONDAY:%Y-%m-%d} 08:00:00",
                     "input_datetime.away_end": f"{MONDAY:%Y-%m-%d} 19:00:00"})
    return w


def away_case(case, auto, helpers=True):
    """PREHEAT of a short (-2 h), long (-4 h) or cancelled (13:00) absence."""
    w = away_world("long" if case == "long" else "short", auto, helpers)
    hm = {"short": "17:00", "long": "15:00", "cancel": "13:00"}[case]
    if case == "cancel":
        w.states["input_boolean.away_armed"] = "off"
    away_run(w, hm)
    return w


def test_away_off_unchanged():
    plan = SLOT["sequence"][0]["variables"]["plan"]
    for helpers in (True, False):
        for case in ("short", "long", "cancel"):
            w = away_case(case, "off", helpers)
            key = old_key(w)
            assert [c[1:] for c in w.calls] == [(plan[key], "부재 예열")], (helpers, case, w.calls)


def test_away_on_never_leave_values():
    plan = SLOT["sequence"][0]["variables"]["plan"]
    for case in ("short", "long", "cancel"):
        w = away_case(case, "on")
        assert [c[1:] for c in w.calls] == [(plan["preheat"], "부재 예열")], (case, w.calls)
        assert w.state(RUN) == w.now.strftime("%Y-%m-%d %H:%M:%S"), (case, w.state(RUN))
        w.play(w.now.strftime("%H:%M"), "22:55")
        assert w.preheats() == [] and len(w.calls) == 1, (case, w.calls)


# --- Task 2: calculation, samples, reached time ---

SAMPLES, SAMPLING = "input_text.preheat_samples", "input_boolean.preheat_sampling"
ARRIVAL, REACHED = "input_datetime.preheat_arrival", "input_datetime.preheat_reached"
ROOM0 = "input_number.preheat_room0"
MEDIAN = 150


def goal():
    return dict(SLOT["sequence"][0]["variables"]["plan"]["preheat"])[LIVING]


def room(value, state="heat"):
    def set_(w):
        w.attrs[LIVING]["current_temperature"] = value
        w.set_state(LIVING, state)
    return set_


def calc_world(temp=None, samples="140,150,160", auto="off", arrival="19:00:00"):
    w = World(auto=auto)
    w.states[SAMPLES] = samples
    w.states[ARRIVAL] = arrival
    w.attrs[LIVING]["current_temperature"] = goal() - 1 if temp is None else temp
    return w


def computed(deficit, per=MEDIAN, arrival="19:00"):
    """arrival - deficit x minutes, on the 5-minute grid, inside 14:30-17:30."""
    if deficit <= 0:
        return "17:30"
    m = round((mins(arrival) - deficit * per) / 5) * 5
    return hm_of(min(max(m, mins("14:30")), mins("17:30")))


def calc_at(w, hm="14:00"):
    w.at(hm)
    w.fire(AUTOS["preheat_calc"], AUTOS["preheat_calc"]["triggers"][0])
    day, t = w.states[START].split()
    assert day == w.now.strftime("%Y-%m-%d")
    return t[:5]


def test_calc_times():
    for auto in ("off", "on"):
        for deficit in (-1, 0, 1, 2, 3):
            assert calc_at(calc_world(goal() - deficit, auto=auto)) == computed(deficit), (auto, deficit)
    assert computed(1) == hm_of(mins("19:00") - MEDIAN)
    assert calc_at(calc_world(samples="147,149")) == "00:00"
    assert calc_at(calc_world(samples="150,151,152")) == computed(1, 151)  # 5-minute result
    assert calc_at(calc_world(goal() - 0.5, samples="100,100,100")) == computed(0.5, 100)


def test_calc_fallbacks():
    for samples in ("unknown", "", "150,160", "a,b,c", "150,160,29,301,x"):
        assert calc_at(calc_world(samples=samples)) == "00:00", samples
    for temp in (None, 4, 36, "x"):
        w = calc_world()
        w.attrs[LIVING]["current_temperature"] = temp
        assert calc_at(w) == "00:00", temp
    for state in ("unavailable", "off"):
        w = calc_world()
        w.states[LIVING] = state
        assert calc_at(w) == "00:00", state


def test_calc_median_and_arrival():
    assert calc_at(calc_world(samples="30,30,60,70,80,90,100,110,120")) == computed(1, 90)
    assert calc_at(calc_world(samples="300,300,100,100,100,100,100,100,100")) == computed(1, 100)
    assert calc_at(calc_world(samples="120,140,160,200")) == computed(1, 150)
    for arrival in ("00:00:00", "unknown", "16:55:00", "22:05:00"):
        assert calc_at(calc_world(arrival=arrival)) == computed(1), arrival
    assert calc_at(calc_world(arrival="18:30:00")) == computed(1, arrival="18:30")
    assert mins(computed(1)) - mins(computed(1, arrival="18:30")) == 30


def test_calc_conditions():
    def untouched(w, hm, day=0):
        before = w.states[START]
        w.at(hm, day)
        w.fire(AUTOS["preheat_calc"], AUTOS["preheat_calc"]["triggers"][0])
        assert w.states[START] == before, (hm, day, w.states[START])
    for hm in ("13:55", "17:30", "20:00"):
        untouched(calc_world(), hm)
    untouched(calc_world(), "14:00", day=5)
    w = calc_world()
    w.states["input_select.away_phase"] = "away"
    untouched(w, "14:00")
    w = calc_world()
    w.states[RUN] = f"{MONDAY:%Y-%m-%d} 14:30:00"
    untouched(w, "15:00")
    untouched(calc_world().stored("15:00"), "15:00")


def test_temperature_drop_fires_next_grid_point():
    w = calc_world(goal() - 1, auto="on")
    w.calc = True
    w.play("14:00", "22:55", {"15:30": room(goal() - 2),
                              "16:00": room(goal() - 3)})
    assert w.states[START][11:16] == "15:35", w.states[START]
    assert w.preheats() == ["15:35"], w.preheats()


def test_earlier_when_room_cools():
    w = calc_world(goal(), auto="on")
    assert calc_at(w) == "17:30"
    w.attrs[LIVING]["current_temperature"] = goal() - 1
    assert calc_at(w, "15:00") == computed(1) < "17:30"


def sample_world(temp=None, samples="", auto="off", start="16:00", setpoint=19):
    """The preheat starts at `start`, as the schedule writes it."""
    w = calc_world(goal() - 1 if temp is None else temp, samples, auto)
    w.attrs[LIVING]["temperature"] = setpoint
    w.at(start)
    w.set_state(RUN, w.now.strftime("%Y-%m-%d %H:%M:%S"))
    w.attrs[LIVING]["temperature"] = goal()
    return w


def after(w, minutes, events=None, down=()):
    """Tick the sample automation every 5 minutes, then once at exactly `minutes`."""
    start = w.now
    events = events or {}
    steps = sorted(set(range(5, minutes + 1, 5)) | {minutes} | set(events))
    tick = next(t for t in AUTOS["preheat_sample"]["triggers"] if t["trigger"] == "time_pattern")
    for m in steps:
        w.now = start + dt.timedelta(minutes=m)
        silent = any(a <= m < b for a, b in down)
        if m in events:
            if silent:
                events[m](types.SimpleNamespace(attrs=w.attrs, set_state=w.states.__setitem__))
            else:
                events[m](w)
        if not silent:
            w.fire(AUTOS["preheat_sample"], tick)
    return w


def test_sample_appended():
    for auto in ("off", "on"):
        w = sample_world(samples="101,102,103,104,105,106,107", auto=auto)
        assert w.states[SAMPLING] == "on" and float(w.states[ROOM0]) == goal() - 1
        after(w, 137, {137: room(goal())})
        assert w.states[SAMPLES] == "102,103,104,105,106,107,137", w.states[SAMPLES]
        assert w.states[SAMPLING] == "off"
        assert w.states[REACHED] == w.now.strftime("%Y-%m-%d %H:%M:%S")
    for first in ("unknown", ""):
        w = sample_world()
        w.states[SAMPLES] = first
        assert after(w, 150, {150: room(goal())}).states[SAMPLES] == "150"


def test_sample_length_limits():
    for minutes, want in ((29, ""), (30, "30"), (300, "300"), (301, "")):
        w = after(sample_world(), minutes, {minutes: room(goal())})
        assert (w.states[SAMPLES], w.states[SAMPLING]) == (want, "off"), (minutes, w.states[SAMPLES])


def test_sample_gaps():
    w = after(sample_world(), 150, {150: room(goal())}, down=[(60, 70)])
    assert w.states[SAMPLES] == "150", w.states[SAMPLES]
    w = after(sample_world(), 100, {70: room(goal())}, down=[(65, 85)])
    assert (w.states[SAMPLES], w.states[SAMPLING]) == ("", "off")
    # unreadable room: nothing is decided, a short outage keeps the run
    w = after(sample_world(), 150, {60: room(None, "unavailable"), 70: room(goal() - 1), 150: room(goal())})
    assert w.states[SAMPLES] == "150", w.states[SAMPLES]
    # the helper is restored after a restart: not a new start, the run survives
    w = sample_world()
    for before in (None, types.SimpleNamespace(state="unavailable")):
        w.now += dt.timedelta(minutes=5)
        trig = next(t for t in AUTOS["preheat_sample"]["triggers"] if t.get("id") == "run")
        w.fire(AUTOS["preheat_sample"], trig, from_state=before)
        assert w.states[SAMPLING] == "on", before


def test_sample_discarded():
    def setpoint(w):
        w.attrs[LIVING]["temperature"] = goal() + 1

    def away(w):
        w.states["input_select.away_phase"] = "away"
    for minute, event in ((20, setpoint), (60, setpoint), (60, away), (60, room(goal() - 1, "off"))):
        w = after(sample_world(), 150, {minute: event, 150: room(goal())})
        assert (w.states[SAMPLES], w.states[SAMPLING]) == ("", "off"), (minute, w.states[SAMPLES])
    # before 20 minutes a different setpoint is the command still on its way
    w = after(sample_world(), 150, {10: setpoint, 15: lambda w: w.attrs[LIVING].update(temperature=goal()),
                                    150: room(goal())})
    assert w.states[SAMPLES] == "150"
    assert sample_world(setpoint=goal()).states[SAMPLING] == "off"
    w = sample_world()
    assert w.states[SAMPLING] == "on"
    w.states["input_select.away_phase"] = "preheat"
    w.states[RUN] = f"{MONDAY:%Y-%m-%d} 00:00:00"
    w.at("17:00").set_state(RUN, w.now.strftime("%Y-%m-%d %H:%M:%S"))
    assert w.states[SAMPLING] == "off"


def test_reached():
    w = after(sample_world(), 200, {150: room(goal()), 160: room(goal() - 1), 170: room(goal() + 1)})
    assert w.states[REACHED] == f"{MONDAY:%Y-%m-%d} 18:30:00", w.states[REACHED]
    w = sample_world(goal())  # already warm: reached at the start
    assert w.states[REACHED] == w.states[RUN] and w.states[SAMPLING] == "off"
    w = sample_world(goal() - 2)
    after(w, 250, {120: room(goal() - 1), 230: room(goal())})
    assert w.states[SAMPLES] == "120", w.states[SAMPLES]
    assert w.states[REACHED] == f"{MONDAY:%Y-%m-%d} 19:50:00", w.states[REACHED]
    # recorded even when the sample was thrown away, but not after 23:00
    w = after(sample_world(), 330, {320: room(goal())})
    assert w.states[REACHED] == f"{MONDAY:%Y-%m-%d} 21:20:00" and w.states[SAMPLES] == ""
    w = after(sample_world(), 425, {420: room(goal())})
    assert w.states[REACHED].endswith("00:00:00"), w.states[REACHED]


def test_outdoor_sensor_and_shape():
    sensor = PRE["template"][0]["sensor"][0]
    assert sensor["default_entity_id"] == "sensor.outdoor_temp" and sensor["name"] == "바깥 온도"
    assert sensor["unique_id"] and sensor["device_class"] == "temperature"
    assert sensor["unit_of_measurement"] == "°C" and sensor["state_class"] == "measurement"
    w = World()
    for value, ok in ((3.5, True), (None, False)):
        w.states["weather.jib"] = "sunny"
        w.attrs["weather.jib"] = {"temperature": value}
        assert w.render(sensor["availability"], {}) is ok
    w.attrs["weather.jib"] = {"temperature": -2.5}
    assert w.render(sensor["state"], {}) == -2.5
    calc, sample = AUTOS["preheat_calc"], AUTOS["preheat_sample"]
    assert (calc["alias"], calc["mode"]) == ("예열 시각 계산", "single")
    assert (sample["alias"], sample["mode"], sample["max"]) == ("예열 속도 기록", "queued", 20)
    assert "conditions" not in sample

    def keys(node):
        if isinstance(node, dict):
            for k, v in node.items():
                yield k
                yield from keys(v)
        elif isinstance(node, list):
            for v in node:
                yield from keys(v)
    assert not {"initial", "for", "delay"} & set(keys(PRE))
    assert not re.search(r"\d{4}-\d\d-\d\d", RAW)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("PREHEAT_OK")
