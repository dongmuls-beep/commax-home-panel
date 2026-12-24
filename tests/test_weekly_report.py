"""Weekly report: run the real YAML against fake recorder responses. Needs jinja2 + pyyaml."""
import ast
import datetime as dt
import json
import math
import pathlib
import re

import yaml
from jinja2 import StrictUndefined
from jinja2.sandbox import ImmutableSandboxedEnvironment

PKG = pathlib.Path(__file__).parents[1] / "ha-config/packages/weekly_report.yaml"
RAW = PKG.read_text(encoding="utf-8")
DOC = yaml.safe_load(RAW)
SCRIPT = DOC["script"]["weekly_report"]

KST = dt.timezone(dt.timedelta(hours=9))
HOUR = dt.timedelta(hours=1)
WEEK = dt.timedelta(days=7)
SENT = "input_text.weekly_report_sent"

ELEC, HEAT = "sensor.electric_energy", "sensor.heating_energy"
WATER, WARM, GAS = "sensor.water_volume", "sensor.warm_water_volume", "sensor.gas_volume"
LIVING, BED = "sensor.geosil_temperature", "sensor.cimsil1_temperature"
CO2 = "sensor.gonggijil_senseo01_co2"
PM_L = "sensor.gonggijil_senseo01_pm2_5"
PM_B = "sensor.cimsil_gonggiceongjeonggi_pm2_5"
PM_O = "sensor.outdoor_pm25"
STAT_IDS = [ELEC, HEAT, WATER, WARM, GAS, LIVING, BED, CO2, PM_L, PM_B, PM_O]

WASHER = "sensor.setagsil_setaggi_current_status"
TOWER = "sensor.setagsil_weositaweo_current_status"
DISH = "sensor.jubang_siggiseceoggi_current_status"
STYLER = "sensor.cimsil_seutailreo_current_status"
LEAK = "input_boolean.leak_alerted"
HIST_IDS = [WASHER, TOWER, DISH, STYLER, LEAK]


def at(day, hm="00:00"):
    return dt.datetime.fromisoformat(f"{day}T{hm}").replace(tzinfo=KST)


def iso(t):
    return t.astimezone(dt.timezone.utc).isoformat()


class ServiceError(Exception):
    pass


def forgiving(cast):
    def convert(value, default=None):
        try:
            return cast(float(value))
        except (TypeError, ValueError):
            if default is None:
                raise
            return default
    return convert


def is_number(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def as_datetime(value):
    if isinstance(value, str):
        return dt.datetime.fromisoformat(value)
    return dt.datetime.fromtimestamp(value, dt.timezone.utc)


class HA:
    def __init__(self, now):
        self.now = now
        self.states = {}
        self.stats = {}    # id -> {hour start: row values}
        self.history = {}  # id -> [(time, state)]
        self.sent = []
        self.log = []
        self.broken = set()  # actions that raise
        self.env = ImmutableSandboxedEnvironment(undefined=StrictUndefined)
        funcs = dict(
            now=lambda: self.now, timedelta=dt.timedelta, is_number=is_number,
            states=lambda e: self.states.get(e, "unknown"),
            has_value=lambda e: self.states.get(e, "unknown") not in ("unknown", "unavailable"),
            as_datetime=as_datetime, as_local=lambda t: t.astimezone(KST),
            as_timestamp=lambda v: (as_datetime(v) if isinstance(v, str) else v).timestamp(),
        )
        self.env.globals.update(funcs, float=forgiving(float), int=forgiving(int))
        self.env.filters.update(funcs, float=forgiving(float), int=forgiving(int),
                                round=lambda v, n=0: round(float(v), n))
        self.env.filters.update(to_json=json.dumps, from_json=json.loads)  # HA filters

    def render(self, value, ctx):
        if isinstance(value, dict):
            return {k: self.render(v, ctx) for k, v in value.items()}
        if isinstance(value, list):
            return [self.render(v, ctx) for v in value]
        if not (isinstance(value, str) and ("{{" in value or "{%" in value)):
            return value
        out = self.env.from_string(value).render(ctx).strip()
        try:
            return ast.literal_eval(out)
        except (ValueError, SyntaxError):
            return out

    def check(self, step, ctx):
        assert step["condition"] == "template" and set(step) == {"condition", "value_template"}, step
        result = self.render(step["value_template"], ctx)
        assert isinstance(result, bool), (step, result)
        return result

    def run(self, steps, ctx):
        for step in steps:
            if "variables" in step:
                assert set(step) == {"variables"}, step
                for key, value in step["variables"].items():
                    ctx[key] = self.render(value, ctx)
            elif "condition" in step:
                if not self.check(step, ctx):
                    return
            elif "action" in step:
                assert set(step) <= {"action", "data", "target", "response_variable",
                                     "continue_on_error", "alias"}, step
                try:
                    response = self.call(step, self.render(step.get("data", {}), ctx), ctx)
                except ServiceError:
                    if not step.get("continue_on_error"):
                        raise
                    continue
                if "response_variable" in step:
                    ctx[step["response_variable"]] = response
            else:
                raise AssertionError(("unknown step", step))

    def call(self, step, data, ctx):
        action = step["action"]
        if action in self.broken:
            raise ServiceError(action)
        if action == "recorder.get_statistics":
            start, end = self.period(data)
            assert sorted(data["statistic_ids"]) == sorted(STAT_IDS), data
            assert data["period"] == "hour" and sorted(data["types"]) == ["change", "max", "mean"], data
            assert data["units"] == {"energy": "kWh", "volume": "m³"}, data
            found = {}
            for key, rows in self.stats.items():
                picked = [{"start": iso(t), "end": iso(t + HOUR), **v}
                          for t, v in sorted(rows.items()) if start <= t < end]
                if picked:
                    found[key] = picked
            return {"statistics": found}
        if action == "recorder.get_history":
            start, end = self.period(data)
            assert sorted(data["entity_id"]) == sorted(HIST_IDS) and data["allow_truncation"] is True, data
            found = {}
            for key, changes in self.history.items():
                rows = []
                for t, state in sorted(changes, key=lambda c: c[0]):
                    if t >= end:
                        continue
                    if t <= start:
                        rows = [(start, state)]
                    elif not rows or rows[-1][1] != state:
                        rows.append((t, state))
                if rows:
                    ends = [r[0] for r in rows[1:]] + [end]
                    found[key] = [{"start": iso(t), "end": iso(e), "state": s}
                                  for (t, s), e in zip(rows, ends)]
            return {"history": found, "truncated": []}
        if action == "telegram_bot.send_message":
            assert "continue_on_error" not in step, step
            self.sent.append(data)
            self.log.append("send")
            return None
        if action == "input_text.set_value":
            assert self.render(step["target"], ctx) == {"entity_id": SENT}, step
            self.states[SENT] = str(data["value"])
            self.log.append("set")
            return None
        if action == "script.weekly_report":
            self.run(SCRIPT["sequence"], dict(data))
            return None
        raise AssertionError(("action not allowed", action))

    def period(self, data):
        start = dt.datetime.fromisoformat(data["start_time"])
        end = dt.datetime.fromisoformat(data["end_time"])
        monday = at((self.now.date() - dt.timedelta(days=self.now.weekday())).isoformat())
        assert (start, end) == (monday - 2 * WEEK, monday), (data, monday)
        return start, end

    def report(self, scheduled=True):
        self.run(SCRIPT["sequence"], {"scheduled": True} if scheduled else {})
        return self.sent[-1]

    def lines(self):
        return self.report()["message"].split("\n")

    def fill(self, key, week_start, hours=168, **values):
        rows = self.stats.setdefault(key, {})
        for i in range(hours):
            rows[week_start + i * HOUR] = dict(values)


# (id, kind, last week per hour, week before per hour)
FULL = [(ELEC, "change", 0.3, 0.25), (HEAT, "change", 0.5, 1.0), (WATER, "change", 0.01, 0.01),
        (WARM, "change", 0.005, 0.004), (GAS, "change", 0.002, 0.003),
        (LIVING, "mean", 23.4, 23.7), (BED, "mean", 22.0, 21.5), (CO2, "mean", 720, 700),
        (PM_L, "mean", 12, 15), (PM_B, "mean", 8, 8), (PM_O, "mean", 35, 20)]
CUR, PREV = at("2026-12-14"), at("2026-12-07")


def full(now=None):
    ha = HA(now or at("2026-12-21", "08:00"))
    for key, kind, cur, prev in FULL:
        for start, value in ((CUR, cur), (PREV, prev)):
            extra = {"max": 900} if key == CO2 else {}
            ha.fill(key, start, **{kind: value}, **extra)
    ha.stats[CO2][CUR + 30 * HOUR]["max"] = 1450
    ha.stats[CO2][PREV + 30 * HOUR]["max"] = 2000
    for key in (WASHER, TOWER, DISH, STYLER):
        ha.history[key] = [(PREV - WEEK, "power_off")]
    ha.history[LEAK] = [(PREV - WEEK, "off")]
    return ha


def cycles(ha, key, start, states):
    """One state per hour from start."""
    ha.history[key] += [(start + i * HOUR, s) for i, s in enumerate(states.split())]


def line(ha, prefix):
    found = [x for x in ha.lines() if x.startswith(prefix)]
    assert len(found) == 1, (prefix, ha.sent[-1]["message"])
    return found[0]


def test_full_two_weeks():
    ha = full()
    cycles(ha, WASHER, CUR + 10 * HOUR, "running end power_off running end power_off")
    cycles(ha, WASHER, PREV + 10 * HOUR, "running end power_off")
    ha.states.update({"sensor.elec_status": "ok", "sensor.elec_bill": "48213",
                      "sensor.elec_forecast": "301.2", "sensor.elec_forecast_tier": "2"})
    msg = ha.report()
    assert msg["entity_id"] == "notify.telegram_owner" and msg["parse_mode"] == "plain_text", msg
    assert msg["title"] == "📊 지난주 집 리포트" and msg["disable_notification"] is False, msg
    want = """12월 14일 ~ 12월 20일
⚡ 전기 50.4 kWh (전주보다 +20%)
♨️ 난방 84.0 kWh (전주보다 -50%)
🚰 수도 1.68 m³ (전주보다 +0%)
🚿 온수 0.84 m³ (전주보다 +25%)
🔥 가스 0.34 m³ (전주보다 -33%)
🌡️ 거실 23.4°C (전주보다 -0.3)
🌡️ 침실 22.0°C (전주보다 +0.5)
🫁 이산화탄소 평균 720 ppm (전주보다 +20), 최고 1450 ppm
😷 초미세먼지 거실 12 µg/m³ (전주보다 -3)
😷 초미세먼지 침실 8 µg/m³ (전주보다 +0)
😷 초미세먼지 바깥 35 µg/m³ (전주보다 +15)
🧺 세탁기 2회 (전주 1회)
🧺 워시타워 0회 (전주 0회)
🍽️ 식기세척기 0회 (전주 0회)
👔 스타일러 0회 (전주 0회)
💰 예상 요금 약 48,200원 (2단계, 추정)
💧 누수 알림 없음"""
    assert msg["message"] == want, msg["message"]
    print(msg["title"], msg["message"], sep="\n")


def test_week_boundaries():
    ha = full()
    ha.fill(ELEC, PREV, change=0.1)
    ha.fill(ELEC, CUR, change=0.1)
    ha.stats[ELEC][CUR - HOUR]["change"] = 10.1  # Sunday 23:00, week before
    ha.stats[ELEC][CUR]["change"] = 20.1         # Monday 00:00, last week
    assert line(ha, "⚡") == "⚡ 전기 36.8 kWh (전주보다 +37%)"


def test_missing():
    ha = full()
    del ha.stats[ELEC], ha.stats[LIVING]
    ha.fill(HEAT, CUR)
    ha.fill(CO2, CUR, max=900)
    assert line(ha, "⚡") == "⚡ 전기 자료 없음"
    assert line(ha, "♨️") == "♨️ 난방 자료 없음"
    assert line(ha, "🌡️ 거실") == "🌡️ 거실 자료 없음"
    assert line(ha, "🫁") == "🫁 이산화탄소 자료 없음"
    assert line(ha, "🚰").startswith("🚰 수도 1.68")


def drop(ha, key, start, keep):
    for i in range(keep, 168):
        del ha.stats[key][start + i * HOUR]


def test_coverage():
    ha = full()
    drop(ha, ELEC, CUR, 152)
    assert line(ha, "⚡") == "⚡ 전기 45.6 kWh (전주보다 +9%)"
    del ha.stats[ELEC][CUR + 151 * HOUR]
    assert line(ha, "⚡") == "⚡ 전기 45.3 kWh (일부 자료 89%)"
    ha = full()
    drop(ha, ELEC, PREV, 151)
    drop(ha, LIVING, CUR, 151)
    assert line(ha, "⚡") == "⚡ 전기 50.4 kWh"
    assert line(ha, "🌡️ 거실") == "🌡️ 거실 23.4°C (일부 자료 89%)"


def test_first_week():
    ha = full()
    for rows in ha.stats.values():
        for t in [t for t in rows if t < CUR]:
            del rows[t]
    for key in ha.history:
        ha.history[key] = [(CUR, "off" if key == LEAK else "power_off")]
    message = ha.report()["message"]
    assert "전주" not in message and "⚡ 전기 50.4 kWh\n" in message, message
    assert "🧺 세탁기 0회\n" in message, message


def test_zero():
    ha = full()
    ha.fill(ELEC, CUR, change=0)
    assert line(ha, "⚡") == "⚡ 전기 0.0 kWh (전주보다 -100%)"
    ha.fill(ELEC, PREV, change=0)
    assert line(ha, "⚡") == "⚡ 전기 0.0 kWh"


def test_year_end():
    ha = HA(at("2027-01-04", "08:00"))
    ha.fill(ELEC, at("2026-12-28"), change=0.3)
    ha.fill(ELEC, at("2026-12-21"), change=0.25)
    out = ha.lines()
    assert out[0] == "12월 28일 ~ 1월 3일", out
    assert out[1] == "⚡ 전기 50.4 kWh (전주보다 +20%)", out


def test_appliance_counts():
    for states, want in (("running end night_dry power_off", 1), ("running end unavailable end", 1),
                         ("running unavailable end", 1), ("running end wrinkle_care end", 1),
                         ("running end power_off running end", 2)):
        ha = full()
        cycles(ha, WASHER, CUR + HOUR, states)
        assert line(ha, "🧺 세탁기") == f"🧺 세탁기 {want}회 (전주 0회)", (states, ha.sent[-1])
    ha = full()
    ha.history[WASHER] = [(PREV - HOUR, "end"), (CUR + HOUR, "power_off")]
    ha.history[STYLER] += [(PREV + HOUR, "complete"), (CUR - HOUR, "drying"), (CUR, "complete")]
    del ha.history[DISH]
    assert line(ha, "🧺 세탁기") == "🧺 세탁기 0회 (전주 0회)"
    assert line(ha, "👔") == "👔 스타일러 1회 (전주 1회)"
    assert line(ha, "🍽️") == "🍽️ 식기세척기 자료 없음"


def test_appliance_coverage():
    ha = full()
    cycles(ha, WASHER, CUR + HOUR, "running end power_off")
    ha.history[WASHER] += [(CUR + 24 * HOUR, "unavailable"), (CUR + 48 * HOUR, "power_off")]
    ha.history[TOWER] = [(PREV - HOUR, "unavailable"), (CUR - HOUR, "power_off")]
    ha.history[DISH] = [(PREV - HOUR, "unavailable")]
    assert line(ha, "🧺 세탁기") == "🧺 세탁기 1회 (일부 자료)"
    assert line(ha, "🧺 워시타워") == "🧺 워시타워 0회"  # week before: no data
    assert line(ha, "🍽️") == "🍽️ 식기세척기 자료 없음"


def test_bill():
    base = {"sensor.elec_bill": "48250", "sensor.elec_forecast_tier": "3"}
    for status, want in (("ok", " 약 48,300원 (3단계, 추정)"), ("early", ": 검침 기간 초라 아직 없음"),
                         ("no_data", ": 자료 없음"), ("input", ": 설정 확인 필요"),
                         ("unavailable", ": 자료 없음")):
        ha = full()
        ha.states.update(base, **{"sensor.elec_status": status})
        got = line(ha, "💰")
        assert got == "💰 예상 요금" + want, got
        assert (re.search(r"\d원", ha.sent[-1]["message"]) is not None) == (status == "ok"), got
    ha = full()
    ha.states.update({"sensor.elec_status": "ok", "sensor.elec_bill": "unavailable"})
    assert line(ha, "💰") == "💰 예상 요금: 자료 없음"


def test_leak():
    ha = full()
    cycles(ha, LEAK, CUR + HOUR, "on off on off")
    cycles(ha, LEAK, PREV + HOUR, "on off")
    assert line(ha, "💧") == "💧 누수 알림 2건"
    assert line(full(), "💧") == "💧 누수 알림 없음"
    ha = full()
    del ha.history[LEAK]
    assert "누수" not in ha.report()["message"]


def test_action_failures():
    ha = full()
    ha.broken = {"recorder.get_statistics"}
    out = ha.lines()
    assert "⚡ 전기 자료 없음" in out and "🫁 이산화탄소 자료 없음" in out and "🧺 세탁기 0회 (전주 0회)" in out, out
    ha = full()
    ha.broken = {"recorder.get_history"}
    out = ha.lines()
    assert "🧺 세탁기 자료 없음" in out and "💧 누수 알림 자료 없음" in out, out
    assert "⚡ 전기 50.4 kWh (전주보다 +20%)" in out, out


def test_length_and_korean():
    for hours in (168, 151):
        ha = HA(at("2026-12-21", "08:00"))
        for key, kind, _, _ in FULL:
            ha.fill(key, CUR, hours, **{kind: 99999.99}, max=99999)
            ha.fill(key, PREV, **{kind: 0.5}, max=1)
        for key in HIST_IDS:
            ha.history[key] = [(PREV - HOUR, "off")]
            cycles(ha, key, PREV, "running end complete on " * 40)
            cycles(ha, key, CUR, "running end complete on " * 40)
        ha.states.update({"sensor.elec_status": "ok", "sensor.elec_bill": "99999999",
                          "sensor.elec_forecast_tier": "3"})
        msg = ha.report(scheduled=False)
        text = msg["title"] + msg["message"]
        assert len(text) <= 1000, len(text)
        rest = re.sub("kWh|µg/m³|m³|ppm|°C", "", text)
        assert not re.search("[A-Za-z_]", rest), rest


def simulate(ha, start, end, down=(), fail=()):
    """Full-hour ticks in [start, end). Helper states outlive restarts; nothing else is kept."""
    auto = DOC["automation"][0]
    assert auto["triggers"] == [{"trigger": "time_pattern", "minutes": 0}], auto["triggers"]
    t = start
    while t < end:
        if not any(a <= t < b for a, b in down):
            ha.now = t
            ha.broken = {"telegram_bot.send_message"} if t in fail else set()
            if all(ha.check(c, {}) for c in auto["conditions"]):
                before = len(ha.sent)
                try:
                    ha.run(auto["actions"], {})
                except ServiceError:
                    pass
                if len(ha.sent) > before:
                    ha.log.append(t.strftime("%m-%d %H"))
        t += HOUR


def sends(ha):
    return [x for x in ha.log if x not in ("send", "set")]


def sim(start="2026-12-20T00:00", end="2026-12-27T00:00", sent=None, **kw):
    ha = HA(at("2026-12-21"))
    if sent is not None:
        ha.states[SENT] = sent
    simulate(ha, at(*start.split("T")), at(*end.split("T")), **kw)
    return ha


def test_once_a_week():
    ha = sim("2026-12-21T00:00", "2027-01-04T00:00", sent="2026-12-14")
    assert sends(ha) == ["12-21 08", "12-28 08"], ha.log
    assert all(m["title"] == "📊 지난주 집 리포트" for m in ha.sent)
    ha = sim("2026-12-28T00:00", "2027-01-11T00:00")
    assert sends(ha) == ["12-28 08", "01-04 08"] and ha.states[SENT] == "2027-01-04", ha.log


def test_hours_and_downtime():
    monday = "2026-12-21"
    assert sends(sim(monday + "T00:00", monday + "T08:00")) == []
    for down, want in ((("07:20", "10:20"), "12-21 11"), (("07:20", "22:30"), "12-22 08")):
        ha = sim(down=[(at(monday, down[0]), at(monday, down[1]))])
        # Sunday 12-20 is in the range too and belongs to the week before.
        assert sends(ha) == ["12-20 08", want], (down, ha.log)
    # Back on late in the week: still sent once.
    ha = sim("2026-12-21T00:00", "2026-12-28T00:00", down=[(at(monday), at("2026-12-27", "20:30"))])
    assert sends(ha) == ["12-27 21"], ha.log
    # Restart after the send: the stored mark stops a second one.
    ha = sim(monday + "T00:00", down=[(at(monday, "08:30"), at(monday, "09:30"))])
    assert sends(ha) == ["12-21 08"], ha.log


def test_failed_send():
    ha = sim("2026-12-21T00:00", "2026-12-21T09:00", fail=[at("2026-12-21", "08:00")])
    assert ha.sent == [] and SENT not in ha.states and ha.log == [], ha.log
    simulate(ha, at("2026-12-21", "09:00"), at("2026-12-28"))
    assert ha.log == ["send", "set", "12-21 09"], ha.log


def test_manual_run():
    ha = HA(at("2026-12-21", "07:00"))
    assert ha.report(scheduled=False)["title"] == "[시험] 📊 지난주 집 리포트"
    assert SENT not in ha.states and ha.log == ["send"], ha.log
    simulate(ha, at("2026-12-21", "08:00"), at("2026-12-28"))
    assert [m["title"] for m in ha.sent][1:] == ["📊 지난주 집 리포트"], ha.sent


def test_sent_mark():
    for sent, want in (("unknown", 1), ("", 1), ("2026-12-14", 1), ("2026-12-21", 0)):
        ha = sim("2026-12-21T08:00", "2026-12-21T12:00", sent=sent)
        assert len(ha.sent) == want, (sent, ha.log)


def test_shape():
    auto = DOC["automation"][0]
    assert auto["id"] == "weekly_report_send" and auto["alias"] == "주간 집 리포트 발송"
    assert auto["mode"] == "single" and SCRIPT["mode"] == "single"
    assert auto["actions"] == [{"action": "script.weekly_report", "data": {"scheduled": True}}]
    # The automation and the script must agree on this week's Monday, every day of the week.
    monday = SCRIPT["sequence"][0]["variables"]["monday"]
    for day in range(14):
        ha = HA(at("2026-12-28", "08:00") + dt.timedelta(days=day))
        ha.states[SENT] = str(ha.render(monday, {}))
        assert not all(ha.check(c, {}) for c in auto["conditions"]), ha.now

    def keys(node):
        if isinstance(node, dict):
            yield from node
        for child in node.values() if isinstance(node, dict) else node if isinstance(node, list) else []:
            yield from keys(child)

    assert "initial" not in set(keys(DOC)) and "persistent_notification" not in RAW
    actions = [s.get("action") for s in SCRIPT["sequence"]]
    send = SCRIPT["sequence"][actions.index("telegram_bot.send_message")]
    assert "continue_on_error" not in send
    assert actions.index("input_text.set_value") > actions.index("telegram_bot.send_message")
    assert not re.search(r"20\d\d-\d\d-\d\d", RAW)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("weekly report OK")
