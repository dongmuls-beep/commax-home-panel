"""Leak watch: runs the real leak.yaml actions offline. Needs jinja2 + pyyaml.

python test_leak.py                 state sequence tests
python test_leak.py --replay FILE   CSV "ts,entity_id,state" (ts = epoch seconds, ordered)
                                    rc 0 no 60-minute alert, 1 some, 2 not enough data
"""
import ast
import csv
import datetime
import functools
import math
import pathlib
import re
import sys
import tempfile

import jinja2
import yaml

PKG = pathlib.Path(__file__).parents[1] / "ha-config/packages/leak.yaml"
KST = datetime.timezone(datetime.timedelta(hours=9))
T0 = int(datetime.datetime(2026, 1, 5, 10, 0, tzinfo=KST).timestamp())

FLOW = {"w": "sensor.water_flow", "h": "sensor.warm_water_flow"}
PHASE = "input_select.away_phase"
AWAY_START = "input_datetime.away_start"
WASHER = "sensor.setagsil_setaggi_current_status"
DISHWASHER = "sensor.jubang_siggiseceoggi_current_status"
APPLIANCES = [WASHER, "sensor.setagsil_weositaweo_current_status", DISHWASHER,
              "sensor.cimsil_seutailreo_current_status"]


class SendError(Exception):
    pass


def is_number(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def to_float(value, default=None):
    if is_number(value):
        return float(value)
    assert default is not None, f"float got {value!r} without default"
    return default


def to_int(value, default=None):
    if is_number(value):
        return int(float(value))
    assert default is not None, f"int got {value!r} without default"
    return default


@functools.lru_cache(maxsize=None)
def load_package():
    return yaml.safe_load(PKG.read_text(encoding="utf-8"))


class Sim:
    """HA stand-in: entity states, the helpers of leak.yaml and its one automation."""

    def __init__(self, start):
        pkg = load_package()
        (self.auto,) = pkg["automation"]
        assert self.auto["id"] == "leak_watch"
        assert "conditions" not in self.auto and "condition" not in self.auto
        self.now = start
        self.states = {}
        self.messages = []
        self.fail_sends = 0
        midnight = datetime.datetime.fromtimestamp(start, KST).replace(hour=0, minute=0, second=0)
        for name in pkg["input_datetime"]:
            self.states[f"input_datetime.{name}"] = int(midnight.timestamp())
        for name in pkg["input_boolean"]:
            self.states[f"input_boolean.{name}"] = "off"
        for name, cfg in pkg["input_number"].items():
            self.states[f"input_number.{name}"] = str(float(cfg["min"]))
        self.env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        self.env.globals.update(
            states=self.state, state_attr=self.state_attr, is_number=is_number,
            is_state=lambda e, s: self.state(e) == s,
            now=lambda: datetime.datetime.fromtimestamp(self.now, KST))
        self.env.filters.update(
            float=to_float, int=to_int, is_number=is_number,
            timestamp_custom=lambda ts, fmt: datetime.datetime.fromtimestamp(float(ts), KST).strftime(fmt))
        self.env.tests["is_number"] = is_number
        self.compiled = {}

    def state(self, entity):
        value = self.states.get(entity, "unknown")
        if entity.startswith("input_datetime.") and isinstance(value, int):
            return datetime.datetime.fromtimestamp(value, KST).strftime("%Y-%m-%d %H:%M:%S")
        return value

    def state_attr(self, entity, attr):
        value = self.states.get(entity)
        if attr == "timestamp" and isinstance(value, int):
            return float(value)
        return None

    def render(self, value, variables):
        if isinstance(value, dict):
            return {k: self.render(v, variables) for k, v in value.items()}
        if isinstance(value, list):
            return [self.render(v, variables) for v in value]
        if not isinstance(value, str) or "{" not in value:
            return value
        template = self.compiled.get(value)
        if template is None:
            template = self.compiled[value] = self.env.from_string(value)
        out = template.render(variables).strip()
        try:
            return ast.literal_eval(out)
        except (ValueError, SyntaxError):
            return out

    def true(self, conditions, variables):
        items = conditions if isinstance(conditions, list) else [conditions]
        for item in items:
            assert isinstance(item, str), f"only template conditions: {item}"
            if self.render(item, variables) is not True:
                return False
        return True

    def execute(self, steps, variables):
        for step in steps:
            keys = set(step)
            if keys == {"variables"}:
                for name, value in step["variables"].items():
                    variables[name] = self.render(value, variables)
            elif keys == {"repeat"}:
                assert set(step["repeat"]) == {"for_each", "sequence"}
                for item in step["repeat"]["for_each"]:
                    self.execute(step["repeat"]["sequence"], {**variables, "repeat": {"item": item}})
            elif "choose" in keys and keys <= {"choose", "default"}:
                for option in step["choose"]:
                    assert set(option) == {"conditions", "sequence"}
                    if self.true(option["conditions"], variables):
                        self.execute(option["sequence"], dict(variables))
                        break
                else:
                    self.execute(step.get("default", []), dict(variables))
            elif "if" in keys and keys <= {"if", "then", "else"}:
                branch = "then" if self.true(step["if"], variables) else "else"
                self.execute(step.get(branch, []), dict(variables))
            elif "action" in keys and keys <= {"action", "target", "data"}:
                self.call(step["action"], self.render(step.get("target", {}), variables),
                          self.render(step.get("data", {}), variables))
            else:
                raise AssertionError(f"unsupported step: {step}")

    def call(self, action, target, data):
        if action == "input_datetime.set_datetime":
            assert target["entity_id"] in self.states and set(data) == {"timestamp"}
            self.states[target["entity_id"]] = int(data["timestamp"])
        elif action in ("input_boolean.turn_on", "input_boolean.turn_off"):
            assert target["entity_id"] in self.states and not data
            self.states[target["entity_id"]] = "on" if action.endswith("on") else "off"
        elif action == "telegram_bot.send_message":
            assert not target and data["entity_id"] == "notify.telegram_owner"
            if self.fail_sends:
                self.fail_sends -= 1
                raise SendError
            self.messages.append((self.now, data["title"], data["message"], data["disable_notification"]))
        else:
            raise AssertionError(f"forbidden action: {action}")

    def run(self, trigger="tick"):
        try:
            self.execute(self.auto["actions"], {"trigger": {"id": trigger}})
        except SendError:
            pass  # HA stops the run at a failed action

    def play(self, events, end, down=None, on_run=None):
        """events: ordered (epoch, entity, state). Runs on every minute and flow change."""
        i = 0
        tick = math.ceil(self.now / 60) * 60
        boot = down[1] if down else None
        while True:
            event = events[i][0] if i < len(events) else math.inf
            t = min(event, tick, boot if boot is not None else math.inf)
            if t > end:
                return
            self.now = t
            flow_changed = False
            while i < len(events) and events[i][0] == t:
                _, entity, value = events[i]
                flow_changed |= entity in FLOW.values() and self.states.get(entity) != value
                self.states[entity] = value
                i += 1
            minute = t == tick
            if minute:
                tick += 60
            trigger = None
            if boot == t:
                trigger, boot = "boot", None
            elif not (down and down[0] <= t < down[1]) and (minute or flow_changed):
                trigger = "tick"
            if trigger:
                self.run(trigger)
                if on_run:
                    on_run(self)


def at(minute):
    return T0 + int(minute * 60)


def clock(minute):
    return datetime.datetime.fromtimestamp(at(minute), KST).strftime("%H:%M")


def use(meter, start, stop=None, value="0.1"):
    events = [(start, FLOW[meter], value)]
    if stop is not None:
        events.append((stop, FLOW[meter], "0.0"))
    return events


def run(events, until, down=None, fail=0, setup=None):
    """events: (minute, entity, state). Returns the finished Sim."""
    sim = Sim(T0)
    sim.states.update({FLOW["w"]: "0.0", FLOW["h"]: "0.0", PHASE: "idle"})
    sim.states.update(setup or {})
    sim.fail_sends = fail
    timeline = sorted(((at(m), e, v) for m, e, v in events), key=lambda x: x[0])
    sim.play(timeline, at(until), down=down and (at(down[0]), at(down[1])))
    for _, title, body, silent in sim.messages:
        assert title.startswith("💧"), title
        assert silent is False, silent
        assert not any(c == "_" or "a" <= c <= "z" for c in body), body
    return sim


def minutes(sim):
    return [(t - T0) / 60 for t, *_ in sim.messages]


AWAY = {PHASE: "away", AWAY_START: T0}


# --- 60-minute rule ---------------------------------------------------------

def test_constant_flow():
    events = use("w", 0)
    assert minutes(run(events, 59.9)) == []
    sim = run(events, 60)
    assert minutes(sim) == [60]
    _, title, body, _ = sim.messages[0]
    assert title == "💧 물이 멈추지 않음", title
    assert f"수도: 01-05 {clock(0)} 시작, 60분째" in body, body
    assert "온수:" not in body and "가전" not in body


def test_repeat_every_two_hours():
    sim = run(use("w", 0), 310)
    assert minutes(sim) == [60, 180, 300]
    assert [m[1].endswith("(계속)") for m in sim.messages] == [False, True, True]


def test_stop_message():
    sim = run(use("w", 0, 70), 400)
    assert minutes(sim) == [60, 74], minutes(sim)
    assert sim.messages[1][1:3] == ("💧 물 흐름 멈춤", "수도와 온수가 모두 5분 넘게 멈춤")
    assert minutes(run(use("w", 0, 30), 400)) == []


def test_both_meters_one_message():
    sim = run(use("w", 0) + use("h", 0), 100)
    assert minutes(sim) == [60]
    assert "수도:" in sim.messages[0][2] and "온수:" in sim.messages[0][2]


# --- gaps and restarts ------------------------------------------------------

def test_short_zero_keeps_start():
    for gap in (1.5, 3):
        events = use("w", 0, 20) + use("w", 20 + gap)
        sim = run(events, 100)
        assert minutes(sim) == [60], (gap, minutes(sim))
        assert clock(0) in sim.messages[0][2]


def test_long_zero_starts_over():
    assert minutes(run(use("w", 0, 40) + use("w", 46, 86), 300)) == []
    sim = run(use("w", 0, 20) + use("w", 26), 90)
    assert minutes(sim) == [86] and clock(26) in sim.messages[0][2]


def test_unavailable_holds_start():
    events = use("w", 0) + [(50, FLOW["w"], "unavailable")] + use("w", 70)
    assert minutes(run(events, 69.9)) == []
    sim = run(events, 100)
    assert minutes(sim) == [70] and clock(0) in sim.messages[0][2]


def test_zero_after_unavailable():
    cut = use("w", 0) + [(20, FLOW["w"], "unavailable")]
    sim = run(cut + use("w", 40, 40) + use("w", 41.5), 100)
    assert minutes(sim) == [60] and clock(0) in sim.messages[0][2]
    events = use("w", 0) + [(10, FLOW["w"], "unavailable")] + use("w", 30, 30) + use("w", 40)
    assert minutes(run(events, 99.9)) == []
    sim = run(events, 110)
    assert minutes(sim) == [100] and clock(40) in sim.messages[0][2]


def test_run_ends_by_time_not_by_next_event():
    events = use("w", 0, 40) + [(240, FLOW["w"], "unavailable")]
    sim = run(events, 239)
    assert sim.states["input_boolean.leak_water_running"] == "off" and not sim.messages
    sim = run(events + use("w", 250), 320)
    assert minutes(sim) == [310] and clock(250) in sim.messages[0][2]
    sim = run(use("w", 0, 70) + [(240, FLOW["w"], "unavailable")], 400)
    assert minutes(sim) == [60, 74]


def test_restart_keeps_start():
    events = use("w", 0, 35) + use("w", 41.5)
    sim = run(events, 170, down=(30, 40))
    assert minutes(sim) == [60], minutes(sim)
    assert clock(0) in sim.messages[0][2]


def test_long_gap_starts_over():
    # 8 h without readings (outage, then HA stopped): old start time must not count
    back = use("w", 480, 483)
    assert minutes(run(use("w", 0) + [(5, FLOW["w"], "unavailable")] + back, 700)) == []
    assert minutes(run(use("w", 0, 100) + back, 700, down=(5, 478))) == []
    sim = run(use("w", 0) + [(5, FLOW["w"], "unavailable")] + use("w", 480), 560)
    assert minutes(sim) == [540] and clock(480) in sim.messages[0][2], minutes(sim)
    # 0 after the gap ends the run at once
    sim = run(use("w", 0) + [(5, FLOW["w"], "unavailable"), (480, FLOW["w"], "0.0")], 481)
    assert sim.states["input_boolean.leak_water_running"] == "off"


def test_restart_after_alert():
    assert minutes(run(use("w", 0), 200, down=(70, 80))) == [60, 180]


def test_alternating_meters():
    events = []
    for n in range(13):
        events += use("wh"[n % 2], n * 7, (n + 1) * 7)
    assert minutes(run(events, 120)) == []


# --- away -------------------------------------------------------------------

def test_away_grace():
    assert minutes(run(use("w", 0), 29.9, setup=AWAY)) == []
    sim = run(use("w", 0), 40, setup=AWAY)
    assert minutes(sim) == [30]
    assert sim.messages[0][1] == "💧 부재 중 물이 흐름"


def test_away_short_and_twice():
    assert minutes(run(use("w", 40, 41.5), 90, setup=AWAY)) == []
    assert minutes(run(use("w", 40, 41.5) + use("w", 43.5, 45), 46, setup=AWAY)) == [43.5]


def test_not_away():
    for phase in ("preheat", "idle"):
        setup = {PHASE: phase, AWAY_START: T0}
        assert minutes(run(use("w", 40, 55), 90, setup=setup)) == [], phase


def test_away_start_missing_counts_as_away():
    assert minutes(run(use("w", 0), 10, setup={PHASE: "away"})) == [3]


def test_appliance_names():
    sim = run(use("w", 40), 45, setup={**AWAY, WASHER: "running", DISHWASHER: "rinsing"})
    assert "돌고 있는 가전: 세탁기, 식기세척기" in sim.messages[0][2], sim.messages[0][2]
    sim = run(use("w", 40), 45, setup={**AWAY, WASHER: "end"})
    assert sim.messages and "세탁기" not in sim.messages[0][2]


def test_away_alert_not_repeated_at_limit():
    assert minutes(run(use("w", 30), 140, setup=AWAY)) == [33]


# --- delivery and threshold -------------------------------------------------

def test_send_failure_retries_next_minute():
    sim = run(use("w", 0), 100, fail=1)
    assert minutes(sim) == [61], minutes(sim)


def test_leak_minutes():
    for value, want in (("0.0", 60), ("unknown", 60), ("90.0", 90)):
        sim = run(use("w", 0), 100, setup={"input_number.leak_minutes": value})
        assert minutes(sim) == [want], (value, minutes(sim))


# --- static -----------------------------------------------------------------

def walk(node):
    if isinstance(node, dict):
        for key, value in node.items():
            yield key, value
            yield from walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk(value)


def test_static():
    banned = {"initial", "for", "delay_on", "delay", "wait_template", "service"}
    allowed = {"input_datetime.set_datetime", "input_boolean.turn_on", "input_boolean.turn_off",
               "telegram_bot.send_message"}
    for key, value in walk(load_package()):
        assert key not in banned, key
        if key == "action":
            assert value in allowed, value
    assert not re.search(r"20\d\d-\d\d-\d\d", PKG.read_text(encoding="utf-8"))


# --- replay -----------------------------------------------------------------

def read_events(path):
    wanted = {*FLOW.values(), PHASE, AWAY_START, *APPLIANCES}
    events = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            entity, state = row["entity_id"], row["state"]
            if entity not in wanted:
                continue
            if entity == AWAY_START and state not in ("unknown", "unavailable"):
                parsed = datetime.datetime.fromisoformat(state)
                state = int(parsed.replace(tzinfo=parsed.tzinfo or KST).timestamp())
            events.append((float(row["ts"]), entity, state))
    return events


def replay(path, min_days=25):
    events = read_events(path)
    flow = [e for e in events if e[1] in FLOW.values()]
    days = (events[-1][0] - events[0][0]) / 86400 if events else 0
    if not flow or days < min_days:
        print(f"자료 부족: 유량 행 {len(flow)}개, 기간 {days:.1f}일 (필요 {min_days}일)")
        return 2

    longest = {"water": 0, "warm": 0}
    flowing = {"water": False, "warm": False}

    def measure(sim):
        for key, meter in (("water", "w"), ("warm", "h")):
            reading = sim.states.get(FLOW[meter])
            # a run lasts until the change to zero, or while the meter is not zero
            if sim.states[f"input_boolean.leak_{key}_running"] == "on":
                zero = is_number(reading) and float(reading) == 0
                if flowing[key] or not zero:
                    span = sim.now - sim.states[f"input_datetime.leak_{key}_since"]
                    longest[key] = max(longest[key], span)
                flowing[key] = not zero
            else:
                flowing[key] = False

    def first_alerts(rows, on_run=None):
        sim = Sim(int(events[0][0]))
        sim.play(rows, events[-1][0], on_run=on_run)
        return [(t, title) for t, title, _, _ in sim.messages
                if not title.endswith("(계속)") and title != "💧 물 흐름 멈춤"]

    # without the away rows, only the duration rule can fire
    long_alerts = first_alerts([e for e in events if e[1] != PHASE], measure)
    away_alerts = [a for a in first_alerts(events) if "부재" in a[1]]

    def when(t):
        return datetime.datetime.fromtimestamp(t, KST).strftime("%m-%d %H:%M")

    print(f"기간: {when(events[0][0])} ~ {when(events[-1][0])} ({days:.1f}일)")
    print(f"최장 흐름: 수도 {longest['water'] / 60:.0f}분, 온수 {longest['warm'] / 60:.0f}분")
    for label, alerts in (("60분 규칙", long_alerts), ("부재", away_alerts)):
        print(f"{label} 첫 알림: {len(alerts)}건")
        for t, _ in alerts:
            print(f"  {when(t)}")
    return 1 if long_alerts else 0


def test_replay():
    def check(rows, want):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "h.csv"
            path.write_text("ts,entity_id,state\n" + "".join(f"{at(m)},{e},{v}\n" for m, e, v in rows),
                            encoding="utf-8")
            assert replay(path, min_days=0.1) == want, (rows, want)

    head = [(0, FLOW["w"], "0.0"), (0, FLOW["h"], "0.0"), (0, PHASE, "idle")]
    tail = [(200, FLOW["h"], "0.0")]
    check(head + use("w", 10, 40) + tail, 0)
    check(head + use("w", 10, 100) + tail, 1)
    check(head + [(1, AWAY_START, "2026-01-05 10:00:00"), (2, PHASE, "away")] + use("w", 40, 50) + tail, 0)
    check(head, 2)
    check([(0, PHASE, "idle"), (200, PHASE, "idle")], 2)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:2] == ["--replay"]:
        sys.exit(replay(sys.argv[2]))
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("ok", name)
