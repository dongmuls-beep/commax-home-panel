"""Self-check for the electricity cost tool (fake HA and LLM, no network): python test_cost.py"""
import relay as r

VALUES = {"status": "ok", "used": "210.4", "tier": "2", "forecast": "410", "forecast_tier": "3", "bill": "57890"}
ATTRS = {"status": {"contract": "고압", "period_start": "2026-01-01", "period_end": "2026-01-31", "rates_ok": True},
         "forecast_tier": {"alert_tier": 3, "cross_date": "2026-01-23"}}


def values(attrs=None, **over):
    a = {k: dict(v) for k, v in ATTRS.items()}
    for k, v in (attrs or {}).items():
        a.setdefault(k, {}).update(v)
    return {k: {"state": over.get(k, v), "attributes": a.get(k, {})} for k, v in VALUES.items()}


def text(attrs=None, **over):
    return r.cost_text(values(attrs, **over))


out = text()
for part in ("추정", "고압 기준", "1월 1일~1월 31일", "210.4kWh(2단계)", "410kWh(3단계)", "약 57,900원",
             "1월 23일쯤 3단계"):
    assert part in out, (part, out)
assert out.endswith("TV 수신료와 공동전기료 제외"), out
assert not any(w in out for w in ("sensor.", "elec", "ok", "early", "no_data", "none", "unavailable")), out
# same rounding as dash/server.py cost_view (same expected numbers, no import)
for raw, shown in (("57890", "57,900"), ("57850", "57,900"), ("57840", "57,800")):
    assert f"약 {shown}원" in text(bill=raw)
# the date belongs to alert_tier when that is a rise, else to forecast_tier (now tier 2, then tier 1)
assert "1월 23일쯤 3단계" in text({"forecast_tier": {"alert_tier": 2}})
assert "1월 23일쯤 2단계" in text({"forecast_tier": {"alert_tier": 2}}, tier="1")
assert "1월 23일쯤 2단계" in text({"forecast_tier": {"alert_tier": 1}}, tier="1", forecast_tier="2")
assert "쯤" not in text({"forecast_tier": {"cross_date": "none"}})

off = dict(forecast="unavailable", forecast_tier="unavailable", bill="unavailable")
out = text(status="early", **off)
assert "210.4kWh(2단계)" in out and "72시간 뒤부터" in out and "원" not in out and "쯤" not in out, out
out = text(status="early", used="unavailable", tier="unavailable", **off)
assert "72시간 뒤부터" in out and "kWh" not in out and "0원" not in out, out
for status, reason in (("no_data", "기록이 부족"), ("input", "설정값")):
    out = text(status=status, used="unavailable", tier="unavailable", **off)
    assert reason in out and not any(c.isdigit() for c in out), out
assert "단가 확인" not in text()
assert "연료비 단가 확인이 필요" in text({"status": {"rates_ok": False}})
for broken in (dict(status="unavailable"), dict(bill="unavailable"), dict(used="unknown")):
    assert "읽지 못했어요" in text(**broken), broken

# energy_cost: GET only
calls = []
data = values()


def fake_ha(method, path, body=None):
    calls.append((method, path))
    return data[path.rsplit(".elec_", 1)[1]]


r.ha = fake_ha
assert r.energy_cost() == r.cost_text(data)
assert len(calls) == 6 and all(m == "GET" and p.startswith("/api/states/sensor.elec_") for m, p in calls), calls


def down(method, path, body=None):
    raise OSError("down")


r.ha = down
assert r.energy_cost() == "전기요금 값을 읽지 못했어요."

# chat() returns the code sentence as is (one LLM call)
n = [0]


def fake_llm(messages):
    n[0] += 1
    return {"content": "", "tool_calls": [{"id": "1", "function": {"name": "energy_cost", "arguments": "{}"}}]}


r.ha, r.llm = fake_ha, fake_llm
calls.clear()
assert r.chat("이번 달 전기요금 얼마 나올까") == r.cost_text(data) and n[0] == 1
assert all(m == "GET" for m, _ in calls)
assert [t["function"]["name"] for t in r.TOOLS].count("energy_cost") == 1 and "energy_cost" in r.SYSTEM

print("COST_OK")
