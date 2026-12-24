"""Appliance done alert: replay state sequences through the real YAML. Needs jinja2 + pyyaml."""
import datetime
import pathlib
import types

import yaml
from jinja2.nativetypes import NativeEnvironment

PKG = pathlib.Path(__file__).parents[1] / "ha-config/packages/appliance.yaml"
DOC = yaml.safe_load(PKG.read_text(encoding="utf-8"))
AUTO = DOC["automation"][0]

WASHER = "sensor.setagsil_setaggi_current_status"
TOWER = "sensor.setagsil_weositaweo_current_status"
DISH = "sensor.jubang_siggiseceoggi_current_status"
STYLER = "sensor.cimsil_seutailreo_current_status"


class Replay:
    def __init__(self, hm="12:00"):
        self.helpers = {f"input_boolean.{k}": "off" for k in DOC["input_boolean"]}
        self.sensors = {}
        self.sent = []
        now = datetime.datetime.strptime("2026-12-23 " + hm, "%Y-%m-%d %H:%M")
        self.env = NativeEnvironment()
        self.env.filters["as_local"] = lambda v: v
        # No states(): the appliance sensor must not be read back.
        self.env.globals.update(now=lambda: now, as_local=lambda v: v, is_state=self.is_state)

    def is_state(self, entity, state):
        return self.helpers[entity] == state

    def render(self, value, ctx):
        if isinstance(value, dict):
            return {k: self.render(v, ctx) for k, v in value.items()}
        if isinstance(value, list):
            return [self.render(v, ctx) for v in value]
        if isinstance(value, str) and ("{{" in value or "{%" in value):
            return self.env.from_string(value).render(ctx)
        return value

    def check(self, conditions, ctx):
        for c in conditions:
            assert c["condition"] == "template" and set(c) == {"condition", "value_template"}, c
            result = self.render(c["value_template"], ctx)
            assert isinstance(result, bool), (c, result)
            if not result:
                return False
        return True

    def fire(self, entity, state, attr_only=False):
        """Trigger filter, variables and conditions. Returns the run's context or None."""
        old = self.sensors.get(entity)
        self.sensors[entity] = state
        assert len(AUTO["triggers"]) == 1
        trig = AUTO["triggers"][0]
        assert set(trig) == {"trigger", "entity_id", "not_to"} and trig["trigger"] == "state", trig
        if entity not in trig["entity_id"] or state in trig["not_to"]:
            return None
        if attr_only:
            assert old == state
        if old == state:  # with not_to set, HA ignores attribute-only changes
            return None
        changed = datetime.datetime(2026, 12, 23, 11, 58)
        ctx = {"trigger": types.SimpleNamespace(
            entity_id=entity, from_state=None if old is None else types.SimpleNamespace(state=old),
            to_state=types.SimpleNamespace(state=state, last_changed=changed))}
        for key, value in AUTO.get("variables", {}).items():
            ctx[key] = self.render(value, ctx)
        return ctx if self.check(AUTO.get("conditions", []), ctx) else None

    def run(self, actions, ctx):
        for a in actions:
            if "choose" in a:
                assert set(a) == {"choose"}, a
                for branch in a["choose"]:
                    assert set(branch) == {"conditions", "sequence"}, branch
                    if self.check(branch["conditions"], ctx):
                        self.run(branch["sequence"], ctx)
                        break
            elif a.get("action") in ("input_boolean.turn_on", "input_boolean.turn_off"):
                assert set(a) == {"action", "target"}, a
                entity = self.render(a["target"]["entity_id"], ctx)
                assert entity in self.helpers, entity
                self.helpers[entity] = a["action"].rsplit("_", 1)[1]
            elif a.get("action") == "telegram_bot.send_message":
                assert set(a) == {"action", "continue_on_error", "data"} and a["continue_on_error"] is True, a
                self.sent.append(self.render(a["data"], ctx))
            else:
                raise AssertionError(("unknown action", a))

    def play(self, events, burst):
        """events: (entity, state) pairs; (entity, "restart") drops the sensor's old state."""
        queued = []
        for entity, state in events:
            if state == "restart":
                self.sensors.clear()
                continue
            attr_only = state == "attr"
            ctx = self.fire(entity, self.sensors[entity] if attr_only else state, attr_only)
            if ctx is None:
                continue
            if burst:
                queued.append(ctx)
            else:
                self.run(AUTO["actions"], ctx)
        for ctx in queued:
            self.run(AUTO["actions"], ctx)
        return self.sent


def seq(entity, states):
    return [(entity, s) for s in states.split()]


ONE = [
    (WASHER, "power_off initial detecting running rinsing spinning end power_off"),
    (TOWER, "running cooling end power_off"),
    (TOWER, "running cooling running cooling end"),
    (TOWER, "running end"),
    (DISH, "running rinsing drying end night_dry power_off"),
    (STYLER, "drying end_cooling complete power_off"),
    (WASHER, "running unavailable end"),
    (WASHER, "running restart end"),
    (WASHER, "running end unavailable end"),
    (STYLER, "drying complete unavailable complete"),
    (WASHER, "running end attr"),
]

NONE = [
    (WASHER, "initial power_off"),
    (WASHER, "running power_off"),
    (WASHER, "restart unavailable end"),
    (WASHER, "running power_off end"),
    (WASHER, "end attr"),
]


def test_sequences():
    for burst in (False, True):
        for cases, want in ((ONE, 1), (NONE, 0)):
            for entity, states in cases:
                sent = Replay().play(seq(entity, states), burst)
                assert len(sent) == want, (burst, entity, states, len(sent))


def test_two_cycles_and_interleaved():
    for burst in (False, True):
        sent = Replay().play(seq(WASHER, "running end power_off running end power_off"), burst)
        assert len(sent) == 2, (burst, sent)
        mixed = [(WASHER, "running"), (DISH, "running"), (DISH, "end"), (WASHER, "end"),
                 (DISH, "night_dry"), (WASHER, "power_off")]
        sent = Replay().play(mixed, burst)
        assert [m["title"] for m in sent] == ["🍽️ 식기세척기 완료", "🧺 세탁기 완료"], (burst, sent)


def test_message():
    titles = {WASHER: "🧺 세탁기 완료", TOWER: "🧺 워시타워 완료", DISH: "🍽️ 식기세척기 완료",
              STYLER: "👔 스타일러 완료"}
    for entity, title in titles.items():
        done = "complete" if entity == STYLER else "end"
        msg = Replay().play(seq(entity, "running " + done), False)[0]
        assert msg == {"entity_id": "notify.telegram_owner", "disable_notification": False,
                       "title": title, "message": "11:58에 끝났습니다"}, msg


def test_no_time_after_reconnect():
    for states in ("running unavailable end", "running unknown end", "running restart end"):
        sent = Replay().play(seq(WASHER, states), False)
        assert sent[0]["message"] == "끝났습니다", (states, sent)


def test_silent_hours():
    for hm, silent in (("23:00", True), ("06:59", True), ("07:00", False), ("22:59", False)):
        sent = Replay(hm).play(seq(WASHER, "running end"), False)
        assert sent[0]["disable_notification"] is silent, (hm, sent)


def test_shape():
    assert AUTO["id"] == "appliance_done" and AUTO["alias"] == "가전 완료 알림"
    assert AUTO["mode"] == "queued" and AUTO["max"] == 50
    assert all("for" not in t and "from" not in t for t in AUTO["triggers"])
    assert sorted(AUTO["triggers"][0]["entity_id"]) == sorted([WASHER, TOWER, DISH, STYLER])
    assert len(DOC["input_boolean"]) == 4
    assert all(h["name"] and "initial" not in h for h in DOC["input_boolean"].values())
    assert "persistent_notification" not in str(DOC)


if __name__ == "__main__":
    test_sequences()
    test_two_cycles_and_interleaved()
    test_message()
    test_silent_hours()
    test_shape()
    print("appliance OK", len(ONE) + len(NONE))
