"""Vent level template: thresholds, hysteresis, caps, base windows. Needs jinja2 + pyyaml."""
import datetime
import pathlib
import types

import jinja2
import yaml

yaml.SafeLoader.add_constructor("!secret", lambda loader, node: "x")
PKG = pathlib.Path(__file__).parents[1] / "ha-config/packages/auto_vent.yaml"
SENSOR = yaml.safe_load(PKG.read_text(encoding="utf-8"))["template"][0]["sensor"][0]


def level(cur=0, co2=450, liv=5, bed=8, hm="12:00", temp=5, away="idle", src=True, key=None, out=None):
    st = {
        "sensor.gonggijil_senseo01_co2": co2,
        "sensor.gonggijil_senseo01_pm2_5": 0 if src else None,
        "sensor.cimsil_gonggiceongjeonggi_pm2_5": 0 if src else None,
        "sensor.vent_pm25_living_15m": liv,
        "sensor.vent_pm25_bedroom_15m": bed,
        "input_select.away_phase": away,
        "sensor.outdoor_pm25": out,
    }
    env = jinja2.Environment(extensions=["jinja2.ext.do"])
    env.filters["float"] = lambda v, d=0.0: float(v) if v not in (None, "None") else d
    env.globals.update(
        states=lambda e: str(st[e]),
        has_value=lambda e: st[e] is not None,
        is_state=lambda e, s: str(st[e]) == s,
        state_attr=lambda e, a: temp,
        now=lambda: datetime.datetime.strptime("2026-12-23 " + hm, "%Y-%m-%d %H:%M"),
        this=types.SimpleNamespace(state=str(cur)),
    )
    tpl = SENSOR["attributes"][key] if key else SENSOR["state"]
    out = env.from_string(tpl).render().strip()
    return out if key else int(out)


CASES = [
    (dict(), 0), (dict(liv=35), 0), (dict(liv=35.1), 1), (dict(bed=36), 1),
    (dict(liv=300), 1),                                   # PM alone never above 1
    (dict(cur=1, liv=31), 1), (dict(cur=1, liv=30), 0),    # hysteresis
    (dict(cur=1, bed=14), 0),                              # 14 no longer blocks step-down
    (dict(co2=800), 1), (dict(co2=1000), 2), (dict(co2=1500), 3),
    (dict(co2=1500, hm="23:30"), 2), (dict(co2=1500, temp=-10), 1),
    (dict(cur=3, src=False), 1),
    (dict(hm="09:39"), 0), (dict(hm="09:40"), 1), (dict(hm="10:09"), 1), (dict(cur=1, hm="10:10"), 0),
    (dict(hm="14:40"), 1), (dict(hm="19:40"), 1), (dict(cur=1, hm="20:10"), 0),
    (dict(liv=60, out=36), 0), (dict(liv=60, out=35), 1),  # dirty outside: no PM trigger
    (dict(hm="09:50", out=36), 0), (dict(hm="09:50", out=35), 1),
    (dict(co2=1000, out=90), 2), (dict(cur=1, co2=720, liv=60, out=90), 1),
    (dict(hm="09:50", co2=1000), 2), (dict(hm="09:50", away="away"), 0),
]


def test_level():
    for kw, want in CASES:
        assert level(**kw) == want, (kw, want, level(**kw))


def outdoor(items, hm="10:40"):
    rest = next(s for s in yaml.safe_load(PKG.read_text(encoding="utf-8"))["sensor"] if s["platform"] == "rest")
    env = jinja2.Environment()

    def to_int(v, d=0):
        try:
            return int(v)
        except (TypeError, ValueError):
            return d

    env.filters.update(int=to_int, as_local=lambda v: v)
    env.globals.update(as_datetime=datetime.datetime.fromisoformat, timedelta=datetime.timedelta,
                       now=lambda: datetime.datetime.fromisoformat("2026-12-23 " + hm))
    rows = [{"dataTime": t, "pm25Value": v} for t, v in items]
    return env.from_string(rest["value_template"]).render(value_json={"response": {"body": {"items": rows}}}).strip()


def test_outdoor():
    assert outdoor([("2026-12-23 10:00", "38"), ("2026-12-23 09:00", "34")]) == "38"
    assert outdoor([("2026-12-23 10:00", "-"), ("2026-12-23 09:00", "34")]) == "34"
    assert outdoor([("2026-12-23 10:00", None), ("2026-12-23 07:00", "34")]) == "None"
    assert outdoor([("2026-12-22 24:00", "20")], "00:30") == "20"


def test_base_flag():
    assert level(hm="10:34", key="base") == "True"
    assert level(hm="10:35", key="base") == "False"
    assert level(hm="10:00", co2=900, key="base") == "False"


if __name__ == "__main__":
    test_level()
    test_base_flag()
    test_outdoor()
    print("vent level OK", len(CASES))
