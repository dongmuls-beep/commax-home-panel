"""Electricity cost package: runs the real templates offline. Needs jinja2 + pyyaml."""
import ast
import datetime as dt
import pathlib

import jinja2
import jinja2.sandbox
import yaml

PKG = pathlib.Path(__file__).parents[1] / "ha-config/packages/energy_cost.yaml"
KST = dt.timezone(dt.timedelta(hours=9))
NUMERIC = ["used", "tier", "forecast", "forecast_tier", "bill"]


def package():
    return yaml.safe_load(PKG.read_text(encoding="utf-8"))


def at(text):
    return dt.datetime.fromisoformat(text).replace(tzinfo=KST)


def environment(now, states, attrs):
    def is_number(v):
        try:
            float(v)
            return True
        except (TypeError, ValueError):
            return False

    def strict(cast):
        def f(v, default=None):
            try:
                return cast(float(v))
            except (TypeError, ValueError):
                if default is None:
                    raise
                return default
        return f

    env = jinja2.sandbox.ImmutableSandboxedEnvironment()
    env.filters.update(float=strict(float), int=strict(int))
    env.tests["is_number"] = is_number
    env.globals.update(
        now=lambda: now, timedelta=dt.timedelta, is_number=is_number, float=strict(float), int=strict(int),
        as_datetime=dt.datetime.fromisoformat, as_local=lambda v: v.astimezone(KST),
        states=lambda e: states.get(e, "unknown"),
        state_attr=lambda e, a: attrs.get(e, {}).get(a),
        is_state=lambda e, s: states.get(e, "unknown") == s,
    )
    return env


def render(env, value, ctx):
    if isinstance(value, dict):
        return {k: render(env, v, ctx) for k, v in value.items()}
    if isinstance(value, list):
        return [render(env, v, ctx) for v in value]
    if not isinstance(value, str):
        return value
    out = env.from_string(value).render(**ctx).strip()
    try:
        return ast.literal_eval(out)
    except (ValueError, SyntaxError):
        return out


def day_rows(first, last, kwh):
    """Daily rows: the day before the period (ignored), all usage on the first day, then zeros."""
    rows = []
    day = first - dt.timedelta(days=1)
    while day <= last:
        change = 99.0 if day < first else kwh if day == first else 0.0
        start = dt.datetime.combine(day, dt.time(), KST).astimezone(dt.timezone.utc)
        rows.append({"start": start.isoformat(), "change": change})
        day += dt.timedelta(days=1)
    return rows


def run(now, kwh=0.0, day="1", contract="고압", corr="0", mangle=None, no_id=False):
    now = at(now)
    states = {"input_number.elec_meter_day": str(day), "input_select.elec_contract": contract,
              "input_number.elec_correction": str(corr)}
    env = environment(now, states, {})
    block = package()["template"][0]
    ctx = {}
    for step in block["actions"]:
        if "variables" in step:
            for k, v in step["variables"].items():
                ctx[k] = render(env, v, ctx)
            continue
        assert step["action"] == "recorder.get_statistics" and step["continue_on_error"] is True
        data = step["data"]
        assert data["statistic_ids"] in ("sensor.electric_energy", ["sensor.electric_energy"])
        assert data["period"] == "day" and data["types"] == ["change"]
        first = dt.date.fromisoformat(ctx["period"]["start"])
        sent = dt.datetime.fromisoformat(str(render(env, data["start_time"], ctx)))
        assert sent == dt.datetime.combine(first - dt.timedelta(days=1), dt.time(), KST), sent
        base = now.replace(minute=0, second=0, microsecond=0)
        rows = day_rows(first, (base - dt.timedelta(hours=1)).date(), kwh)
        if mangle:
            rows = mangle(rows)
        ctx[step["response_variable"]] = {"statistics": {} if no_id else {"sensor.electric_energy": rows}}
    out = {}
    for s in block["sensor"]:
        name = s["default_entity_id"].removeprefix("sensor.elec_")
        ok = bool(render(env, s.get("availability", "true"), ctx))
        out[name] = {"ok": ok, "state": render(env, s["state"], ctx) if ok else None,
                     "attr": render(env, s.get("attributes", {}), ctx)}
    return out


def status(r):
    return r["status"]["state"]


def empty(r, names=NUMERIC):
    return all(not r[n]["ok"] for n in names)


# contract, season -> kWh: won
TABLE = {
    ("고압", False): {199: 27500, 200: 27640, 201: 28450, 340: 57890, 399: 70390, 400: 70610, 401: 76300, 450: 90460},
    ("저압", False): {199: 31070, 200: 31220, 201: 32260, 340: 68070, 399: 83270, 400: 83530, 401: 90310, 450: 108050},
    ("고압", True): {299: 40920, 300: 41050, 301: 41860, 449: 73210, 450: 73420, 451: 79120},
    ("저압", True): {299: 46170, 300: 46320, 301: 47360, 449: 85480, 450: 85740, 451: 92530},
}


def test_bill_table():
    for (contract, summer), cases in TABLE.items():
        for kwh, won in cases.items():
            r = run("2027-07-16 12:00" if summer else "2026-12-16 12:00", kwh, contract=contract)
            got = r["used"]["attr"]["bill_so_far"]
            assert got == won, (contract, summer, kwh, won, got)
            limits = (300, 450) if summer else (200, 400)
            assert r["tier"]["state"] == 1 + sum(kwh > x for x in limits), (summer, kwh)


def test_forecast_bill():
    # 372 of 744 hours, so the forecast is twice the usage
    for contract, used, won in (("고압", 170, 57890), ("저압", 225, 108050)):
        r = run("2026-12-16 12:07", used, contract=contract)
        assert status(r) == "ok" and r["forecast"]["state"] == used * 2, r
        assert r["bill"]["state"] == won, r["bill"]


def test_periods():
    for now, first, last, days in (
            ("2027-02-10", "2027-01-31", "2027-02-27", 28), ("2027-03-10", "2027-02-28", "2027-03-30", 31),
            ("2027-04-10", "2027-03-31", "2027-04-29", 30), ("2028-02-10", "2028-01-31", "2028-02-28", 29),
            ("2028-03-10", "2028-02-29", "2028-03-30", 31)):
        a = run(now + " 12:00", 10, day=31)["status"]["attr"]
        assert (a["period_start"], a["period_end"], a["period_days"]) == (first, last, days), (now, a)
    a = run("2027-01-03 12:00", 10, day=15)["status"]["attr"]
    assert (a["period_start"], a["period_end"], a["period_days"]) == ("2026-12-15", "2027-01-14", 31), a


def test_mixed_season():
    r = run("2027-07-01 00:00", 340, day=15)
    assert r["used"]["attr"]["bill_so_far"] == 54260, r["used"]
    assert r["tier"]["attr"] == {"limit1": 246, "limit2": 423}, r["tier"]
    assert r["tier"]["state"] == 2


def test_no_data():
    def drop_change(rows):
        del rows[5]["change"]
        return rows

    for kw in (dict(no_id=True), dict(mangle=drop_change), dict(mangle=lambda r: r[:5] + r[6:]),
               dict(mangle=lambda r: r[1:]), dict(mangle=lambda r: r[:-1])):
        r = run("2026-12-16 12:00", 170, **kw)
        assert status(r) == "no_data" and r["status"]["ok"] and empty(r), (kw, r)


def test_early():
    r = run("2026-12-01 00:30", 5)
    assert status(r) == "early" and r["status"]["attr"]["elapsed_hours"] == 0 and empty(r), r
    r = run("2026-12-03 23:59", 30)
    assert status(r) == "early" and r["used"]["state"] == 30 and r["tier"]["state"] == 1, r
    assert empty(r, ["forecast", "forecast_tier", "bill"]), r
    r = run("2026-12-04 00:00", 30)
    assert status(r) == "ok" and r["forecast"]["state"] == 310 and not empty(r, ["bill"]), r


def test_input():
    for bad in ("unknown", "unavailable"):
        for key in ("day", "contract", "corr"):
            r = run("2026-12-16 12:00", 170, **{key: bad})
            assert status(r) == "input" and r["status"]["ok"] and empty(r), (key, bad, r)
    assert run("2026-12-16 12:00", 170, contract="unknown")["status"]["attr"]["contract"] is None


def test_correction():
    assert run("2026-12-16 12:00", 200, corr="0")["used"]["state"] == 200
    assert run("2026-12-16 12:00", 200, corr="0.4")["used"]["state"] == 200
    assert run("2026-12-16 12:00", 200, corr="1.1")["used"]["state"] == 220


def test_rates_ok():
    assert run("2027-03-31 23:00", 10)["status"]["attr"]["rates_ok"] is True
    assert run("2027-04-01 00:00", 10)["status"]["attr"]["rates_ok"] is False


def alert(now="2026-12-16 12:00", kwh=150, saved="unknown", day="1", override=None, cross=...):
    """Feed the computed sensors to the automation. Returns (service calls, or [] when blocked)."""
    r = run(now, kwh, day=day)
    states = {"input_text.elec_tier_alerted": saved}
    attrs = {}
    for name, v in r.items():
        entity = "sensor.elec_" + name
        states[entity] = str(v["state"]) if v["ok"] else "unavailable"
        attrs[entity] = v["attr"] if v["ok"] else {}
    states.update(override or {})
    if cross is not ...:
        attrs["sensor.elec_forecast_tier"]["cross_date"] = cross
    env = environment(at(now), states, attrs)
    auto = next(a for a in package()["automation"] if a["id"] == "p19_elec_tier_alert")
    assert auto["mode"] == "single" and auto["triggers"] == [{"trigger": "time_pattern", "minutes": 10}]
    if not all(render(env, c["value_template"], {}) is True for c in auto["conditions"]):
        return []
    send, save = auto["actions"]
    assert send["action"] == "telegram_bot.send_message" and "continue_on_error" not in send
    assert save["action"] == "input_text.set_value"
    assert save["target"]["entity_id"] == "input_text.elec_tier_alerted"
    return [render(env, send["data"], {}), render(env, save["data"], {})]


def test_alert_once_per_tier_and_period():
    send, save = alert(kwh=150)  # tier 1, forecast 300
    assert send["entity_id"] == "notify.telegram_owner" and save["value"] == "2026-12-01|2", (send, save)
    assert send["title"] == "⚡ 전기 2단계로 넘어갈 것 같아요", send
    assert not alert(kwh=150, saved="2026-12-01|2")
    assert not alert(kwh=90, saved="2026-12-01|2")  # back to tier 1
    assert not alert(kwh=150, saved="2026-12-01|2")
    assert alert(kwh=220, saved="2026-12-01|2")[1]["value"] == "2026-12-01|3"
    assert alert(kwh=150, saved="2026-11-01|3")[1]["value"] == "2026-12-01|2"
    for broken in ("", "2026-12-01", "2026-12-01|x"):
        assert alert(kwh=150, saved=broken), broken


def test_alert_blocked():
    assert not alert(kwh=205)  # already in tier 2 and alert tier 2
    assert not alert(kwh=101.5)  # forecast 203, inside the 3% margin
    assert alert(kwh=105)  # forecast 210
    assert not alert(now="2026-12-03 12:00", kwh=150)  # early
    assert not alert(kwh=150, day="unknown")  # input
    assert not alert(now="2026-12-01 00:00", kwh=0)
    for status_ in ("early", "no_data", "input", "unavailable"):
        assert not alert(override={"sensor.elec_status": status_}), status_
    gone = {f"sensor.elec_{n}": "unavailable" for n in NUMERIC}
    assert not alert(override=gone)


def test_alert_quiet_hours():
    for clock, silent in (("22:59", False), ("23:00", True), ("06:59", True), ("07:00", False)):
        send, _ = alert(now="2026-12-16 " + clock, kwh=150)
        assert send["disable_notification"] is silent, (clock, send)


def test_alert_message():
    send, _ = alert(now="2027-01-11 00:00", kwh=89.4)
    assert send["title"] == "⚡ 전기 2단계로 넘어갈 것 같아요", send
    assert send["message"].split("\n") == [
        "지금 89.4kWh, 1단계", "예상 277kWh, 1월 23일쯤 넘어요",
        f"예상 요금 약 {(run('2027-01-11 00:00', 89.4)['bill']['state'] + 50) // 100 * 100:,}원",
        "추정 · 고압 기준"], send["message"]
    send, _ = alert(now="2027-01-11 00:00", kwh=89.4, cross=None)
    assert send["message"].split("\n")[1] == "예상 277kWh", send["message"]


def test_cross_date_follows_alert_tier():
    # 240 h elapsed, forecast 403 (tier 3) but alert tier 2: the date is for 201 kWh
    r = run("2026-12-11 00:00", 130)["forecast_tier"]
    assert r["state"] == 3 and r["attr"] == {"alert_tier": 2, "cross_date": "2026-12-16"}, r
    send, _ = alert(now="2026-12-11 00:00", kwh=130)
    assert "12월 16일" in send["message"], send
    assert run("2026-12-16 12:00", 90)["forecast_tier"]["attr"]["cross_date"] is None


def main():
    tests = [v for k, v in globals().items() if k.startswith("test_")]
    for t in tests:
        t()
    print("energy cost OK", len(tests))


if __name__ == "__main__":
    main()
