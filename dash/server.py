"""Home status dashboard (no login: private network only).

GET /            -> index.html
GET /api/dashboard -> one JSON for the whole page (60 s cache)
GET /api/air_chart?hours=6|24|72 -> air chart only (60 s cache)
GET /healthz     -> ok
GET /air-island.js, /home-charts.js, /vendor/<4 whitelisted js files> -> static (dict whitelist only)
POST /api/control -> allowlisted control (needs Content-Type json + X-Dash: 1)

Read side only calls script.heat_slot (pure lookup), at most once per hour.
POST /api/control (allowlist, see validate_control) queues commands through
script.commax_cmd / script.heat_set, or the LG purifier directly.
HA token is read from /run/ha_token and never reaches the browser. stdlib only.
Local preview without HA:  python server.py --mock
"""
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HA = os.environ.get("HA_URL", "http://homeassistant:8123")
TOKEN_FILE = os.environ.get("HA_TOKEN_FILE", "/run/ha_token")
DB_PATH = os.environ.get("CONTROL_DB", "/data/control.db")
HERE = os.path.dirname(os.path.abspath(__file__))
KST = timezone(timedelta(hours=9))
WEEKDAY = "월화수목금토일"
CACHE_SECONDS = 60
MOP_DAYS = (0, 3)  # Mon, Thu 13:00 vacuum+mop (HA automation)
VAC = "vacuum.canggobang_ggalggeumi"
VAC_KO = {"docked": "충전 중", "cleaning": "청소 중", "returning": "복귀 중", "paused": "일시 정지",
          "idle": "대기", "error": "오류"}
VAC_STATION_KO = {"idle": "대기", "emptying_dustbin": "먼지 비우는 중", "washing_mop": "걸레 세척 중",
                  "drying_mop": "걸레 건조 중"}
VAC_MODE_KO = {"mop": "물걸레", "mop_after_vacuum": "흡입 후 물걸레", "vacuum": "흡입", "vacuum_and_mop": "흡입+물걸레"}

# Same slot times as script.heat_slot in packages/routines.yaml (keep in sync).
PREHEAT_FIXED = "17:30"
SLOTS_WEEKDAY = [("07:00", "wake"), ("08:30", "leave"), (PREHEAT_FIXED, "preheat"), ("23:00", "sleep")]
SLOTS_WEEKEND = [("09:00", "home_day"), ("23:00", "sleep")]
SLOT_LABEL = {"wake": "기상", "leave": "외출", "preheat": "예열", "home_day": "재택", "sleep": "취침"}

ROOMS = [("climate.geosil", "거실"), ("climate.cimsil1", "침실1"),
         ("climate.cimsil2", "침실2"), ("climate.cimsil3", "침실3")]
ROOM_NAME = dict(ROOMS)
STATUS_KO = {
    # idle
    "power_off": "꺼짐", "power_on": "켜짐", "initial": "대기", "initializing": "대기", "standby": "대기",
    "stay": "대기", "sleep": "절전", "reserved": "예약됨", "pause": "일시정지", "paused": "일시정지",
    "charging": "충전 중", "charging_complete": "충전 완료",
    # working
    "running": "동작 중", "detecting": "감지 중", "display_loadsize": "세탁량 확인 중",
    "checking_turbidity": "오염도 확인 중", "add_drain": "급수·배수 중", "dispensing": "세제 투입 중",
    "detergent_amount": "세제 투입 중", "soaking": "불림 중", "prewash": "애벌 세척 중", "rinsing": "헹굼 중",
    "rinse_hold": "헹굼 대기", "spinning": "탈수 중", "softening": "유연제 투입 중", "drying": "건조 중",
    "cooling": "식히는 중", "cool_down": "식히는 중", "end_cooling": "식히는 중", "steam": "스팀 중",
    "steam_softening": "스팀 중", "presteam": "스팀 준비 중", "preheat": "예열 중", "refreshing": "리프레시 중",
    "sterilize": "살균 중", "shoes_module": "신발 건조 중", "smart_grid_run": "절전 운전 중",
    "night_dry": "야간 건조 중", "wrinkle_care": "구김 방지 중",
    # done
    "end": "완료", "complete": "완료", "done": "완료", "running_end": "완료", "cancel": "취소됨",
    # other
    "error": "오류", "as_pop_up": "확인 필요", "power_fail": "정전", "diagnosis": "진단 중",
    "firmware": "업데이트 중", "fota": "업데이트 중", "frozen_prevent_initial": "동파 방지 대기",
    "frozen_prevent_running": "동파 방지 중", "frozen_prevent_pause": "동파 방지 일시정지",
    "preference": "설정 중", "change_condition": "설정 중", "lock": "잠금", "unavailable": "끊김",
}
WEATHER_KO = {"clear-night": "맑음", "sunny": "맑음", "partlycloudy": "구름 조금", "cloudy": "흐림",
              "rainy": "비", "pouring": "많은 비", "snowy": "눈", "snowy-rainy": "진눈깨비",
              "fog": "안개", "windy": "바람", "lightning": "뇌우", "lightning-rainy": "뇌우",
              "hail": "우박", "exceptional": "특이 날씨"}
AIR_KO = {"good": "좋음", "moderate": "보통", "normal": "보통", "bad": "나쁨", "very_bad": "매우 나쁨",
          "poor": "나쁨", "unknown": "알 수 없음"}
DEVICE_DOMAINS = ("climate.", "switch.", "fan.", "light.", "select.", "number.")
LOG_KO = {"on": "켜짐", "off": "꺼짐", "heat": "난방", "unavailable": "끊김", "unknown": "알 수 없음"}
AUTOMATIONS = ["gyeoul_nanbang_siganpyo", "bujae_nanbang_enjin", "bujae_jung_dongpa_gamsi",
               "gonggijil_nabbeum_hwangi_kyeogi", "gonggiceongjeonggi_sogdo_jojeol",
               "pyeongil_07_30_anbang_bul_kyeogi"]
CUMULATIVE = ["sensor.electric_energy", "sensor.heating_energy", "sensor.water_volume",
              "sensor.warm_water_volume", "sensor.gas_volume"]
CHART_ENTITIES = ["sensor.geosil_temperature", "sensor.cimsil1_temperature",
                  "sensor.geosil_setpoint", "sensor.cimsil1_setpoint"]


# ---------- pure functions (tested in test_server.py) ----------

def fmt_kst(dt):
    """11-25(수) 16:05"""
    dt = dt.astimezone(KST)
    return f"{dt.strftime('%m-%d')}({WEEKDAY[dt.weekday()]}) {dt.strftime('%H:%M')}"


def slots_for(dt, preheat=PREHEAT_FIXED):
    if dt.weekday() >= 5:
        return SLOTS_WEEKEND
    return [(preheat if k == "preheat" else t, k) for t, k in SLOTS_WEEKDAY]


def slot_at(dt, preheat=PREHEAT_FIXED):
    """Slot key active at dt. Before the first slot of the day it is still 'sleep'."""
    hm = dt.strftime("%H:%M")
    key = "sleep"
    for t, k in slots_for(dt, preheat):
        if t <= hm:
            key = k
    return key


def next_slot(dt, preheat=PREHEAT_FIXED):
    """(datetime, key) of the next slot start strictly after dt (may be tomorrow).
    preheat is today's start time; tomorrow keeps the fixed one."""
    for day in (0, 1):
        d = (dt + timedelta(days=day)).replace(second=0, microsecond=0)
        for t, k in slots_for(d, PREHEAT_FIXED if day else preheat):
            at = d.replace(hour=int(t[:2]), minute=int(t[3:]))
            if at > dt:
                return at, k
    raise AssertionError("unreachable")


def next_mop(dt):
    """Next Mon/Thu 13:00 strictly after dt (same schedule as the HA vacuum automation)."""
    for day in range(8):
        d = (dt + timedelta(days=day)).replace(hour=13, minute=0, second=0, microsecond=0)
        if d.weekday() in MOP_DAYS and d > dt:
            return d
    raise AssertionError("unreachable")


def appliance_ko(state):
    """Korean name of an appliance state. Never returns the raw English value."""
    return STATUS_KO.get(state, "알 수 없음")


def preheat_view(st, now):
    """Today's calculated preheat start and what really happened, from the helpers of packages/routines.yaml.
    None on weekends, April to October, or without the helpers. Only HH:MM strings leave this function."""
    start = st("input_datetime.preheat_start")
    if start is None or now.weekday() >= 5 or 4 <= now.month <= 10:
        return None
    today = now.strftime("%Y-%m-%d")

    def today_value(v):  # "YYYY-MM-DD HH:MM:SS" of today, else None
        ok = v and re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", v)
        return v if ok and v[:10] == today else None

    calc = today_value(start)
    calc = calc[11:16] if calc and "14:30" <= calc[11:16] <= "17:30" else None
    auto = st("input_boolean.preheat_auto_enabled") == "on"
    run = today_value(st("input_datetime.preheat_run"))
    if run and run[11:] == "00:00:00":  # a new helper starts at midnight: no value
        run = None
    reached = today_value(st("input_datetime.preheat_reached"))
    return {"calc": calc, "fixed": PREHEAT_FIXED, "auto": auto, "actual": run[11:16] if run else None,
            "reached": reached[11:16] if run and reached and reached >= run else None,
            "effective": calc if auto and calc else PREHEAT_FIXED}


def cost_view(st, at):
    """Electricity estimate from the sensor.elec_* values of the HA package; None without the package.
    Nothing is recomputed here except rounding the bill to 100 won."""
    status = st("sensor.elec_status")
    if status not in ("ok", "early", "no_data", "input"):
        return None

    def val(name, *states):
        v = num(st("sensor." + name)) if status in states else None
        return None if v is None or not math.isfinite(v) else v

    def whole(name, *states):
        v = val(name, *states)
        return None if v is None else int(v)

    def day(attr):
        v = at("sensor.elec_status", attr)
        return str(v)[5:10] if v else None

    contract = at("sensor.elec_status", "contract")
    bill = whole("elec_bill", "ok")
    return {"status": status, "contract": contract if contract in ("고압", "저압") else None,
            "start": day("period_start"), "end": day("period_end"),
            "used": val("elec_used", "ok", "early"), "tier": whole("elec_tier", "ok", "early"),
            "forecast": whole("elec_forecast", "ok"), "forecast_tier": whole("elec_forecast_tier", "ok"),
            "bill": None if bill is None else (bill + 50) // 100 * 100,
            "rates_ok": at("sensor.elec_status", "rates_ok") is not False}


def value_at(points, t):
    """Last known value at or before t (step hold), None if nothing earlier."""
    v = None
    for ts, val in points:
        if ts <= t:
            v = val
        else:
            break
    return v


def hourly_means(points, start, hours, end=None):
    """Time-weighted mean per hour bin. points: sorted [(datetime, float)] state changes.
    A bin with no known value is None. end limits the last partial bin."""
    out = []
    for i in range(hours):
        b0 = start + timedelta(hours=i)
        b1 = b0 + timedelta(hours=1)
        if end is not None and b0 >= end:
            out.append(None)
            continue
        if end is not None and b1 > end:
            b1 = end
        total = 0.0
        covered = 0.0
        cur = value_at(points, b0)
        cursor = b0
        for ts, val in points:
            if ts <= b0:
                continue
            if ts >= b1:
                break
            if cur is not None:
                total += cur * (ts - cursor).total_seconds()
                covered += (ts - cursor).total_seconds()
            cur, cursor = val, ts
        if cur is not None:
            total += cur * (b1 - cursor).total_seconds()
            covered += (b1 - cursor).total_seconds()
        out.append(round(total / covered, 2) if covered > 0 else None)
    return out


def hourly_increase(points, start, hours, end=None):
    """Increase of a total_increasing counter per hour bin. A drop (counter reset) counts 0."""
    out = []
    for i in range(hours):
        b0 = start + timedelta(hours=i)
        b1 = b0 + timedelta(hours=1)
        if end is not None and b0 >= end:
            out.append(None)
            continue
        if end is not None and b1 > end:
            b1 = end
        v0, v1 = value_at(points, b0), value_at(points, b1)
        if v0 is None or v1 is None:
            out.append(None)
        else:
            out.append(round(max(0.0, v1 - v0), 3))
    return out


def grade_co2(v):
    return None if v is None else "좋음" if v < 800 else "보통" if v < 1000 else "나쁨"


def grade_pm25(v):
    return None if v is None else "좋음" if v <= 15 else "보통" if v <= 35 else "나쁨" if v <= 75 else "매우 나쁨"


AIR_SENSORS = ["sensor.gonggijil_senseo01_co2", "sensor.gonggijil_senseo01_pm2_5",
               "sensor.cimsil_gonggiceongjeonggi_pm2_5", "switch.cimsil_gonggiceongjeonggi_power",
               "select.cimsil_gonggiceongjeonggi_speed"]
AIR_RANGES = {6: 10, 24: 10, 72: 30}  # hours -> bin minutes
PURIFIER_KEYS = ("low", "mid", "high", "power", "auto")


def bin_hold(points, start, n, step, end):
    """Step-hold value at the start of each bin; None before the first sample or after end (gap)."""
    out = []
    for i in range(n):
        t = start + step * i
        out.append(None if t > end else value_at(points, t))
    return out


def fan_level(state, pct):
    """0 off, 1/2/3 by percentage (same cut points as fan_key), None when unknown/unavailable."""
    if state == "off":
        return 0
    if state == "on":
        p = num(pct, 0)
        return 1 if p <= 40 else 2 if p <= 80 else 3
    return None


def purifier_key(power, speed):
    """None (unknown), 'off', or a speed key."""
    if power is None:
        return None
    if power != "on":
        return "off"
    return speed if speed in PURIFIER_KEYS else None


VENT_RANK = {0: 0, 1: 1, 2: 2, 3: 3}
PURIFIER_RANK = {"off": 0, "auto": 1, "low": 2, "mid": 3, "high": 4, "power": 5}


def bin_max(points, start, n, step, end, rank):
    """Highest value inside each bin [t, t+step); the value held at bin start is a candidate too.
    None (unknown) is ignored; None when no known candidate or t > end."""
    out = []
    for i in range(n):
        t = start + step * i
        if t > end:
            out.append(None)
            continue
        cand = [value_at(points, t)] + [v for ts, v in points if t < ts < t + step and ts <= end]
        known = [v for v in cand if v is not None]
        out.append(max(known, key=rank.get) if known else None)
    return out


def purifier_points(sw_pts, sp_pts):
    """Merge switch and speed change times into one [(ts, purifier_key)] timeline."""
    times = sorted({ts for ts, _ in sw_pts} | {ts for ts, _ in sp_pts})
    return [(ts, purifier_key(value_at(sw_pts, ts), value_at(sp_pts, ts))) for ts in times]


def parse_fan_points(rows):
    """Full (non-minimal) history rows of the fan -> [(datetime, level|None)]."""
    out = []
    for p in rows or []:
        ts = p.get("last_changed") or p.get("last_updated")
        if not ts:
            continue
        out.append((datetime.fromisoformat(ts), fan_level(p.get("state"), (p.get("attributes") or {}).get("percentage"))))
    out.sort(key=lambda x: x[0])
    return out


def parse_text_points(rows):
    """String states -> [(datetime, state|None)]; unavailable/unknown become None."""
    out = []
    for p in rows or []:
        ts = p.get("last_changed") or p.get("last_updated")
        if not ts:
            continue
        s = p.get("state")
        out.append((datetime.fromisoformat(ts), None if s in (None, "unavailable", "unknown") else s))
    out.sort(key=lambda x: x[0])
    return out


def air_chart_from_rows(now, rows, fan_rows, hours=24):
    """rows: {entity_id: raw HA history rows (minimal)}, fan_rows: raw rows of fan.hwangi01 with attributes.
    `hours` (6/24/72) in 10 min (72 h: 30 min) bins ending at now; missing input yields None bins, never an error."""
    step = timedelta(minutes=AIR_RANGES[hours])
    nb = hours * 60 // AIR_RANGES[hours]
    start = now - step * nb
    b = lambda pts: bin_hold(pts, start, nb, step, now)
    bm = lambda pts, rank: bin_max(pts, start, nb, step, now, rank)
    num_pts = lambda e: parse_points(rows.get(e) or [])
    sw_pts = parse_text_points(rows.get("switch.cimsil_gonggiceongjeonggi_power"))
    sp_pts = parse_text_points(rows.get("select.cimsil_gonggiceongjeonggi_speed"))
    return {"labels": [(start + step * i).strftime("%H:%M") for i in range(nb)],
            "hours": hours, "step_min": AIR_RANGES[hours],
            "end": now.isoformat(),
            "co2": b(num_pts("sensor.gonggijil_senseo01_co2")),
            "pm_living": b(num_pts("sensor.gonggijil_senseo01_pm2_5")),
            "pm_bedroom": b(num_pts("sensor.cimsil_gonggiceongjeonggi_pm2_5")),
            "vent": bm(parse_fan_points(fan_rows), VENT_RANK),
            "purifier": bm(purifier_points(sw_pts, sp_pts), PURIFIER_RANK)}


def mock_air_chart(hours):
    """Deterministic sample data (no randomness) for --mock; same shape as air_chart_from_rows."""
    step = timedelta(minutes=AIR_RANGES[hours])
    nb = hours * 60 // AIR_RANGES[hours]
    now = datetime.now(KST)
    start = now - step * nb
    keys = ["off", "auto", "low", "mid", "high", "power"]
    co2 = [round(600 + 800 * (1 + math.sin(i / 9.0)) / 2 + 120 * math.sin(i / 3.0)) for i in range(nb)]
    pml = [round(8 + 25 * (1 + math.sin(i / 7.0 + 1)) / 2) for i in range(nb)]
    pmb = [round(5 + 20 * (1 + math.sin(i / 11.0 + 2)) / 2) for i in range(nb)]
    vent = [0 if c < 800 else 1 if c < 1000 else 2 if c < 1500 else 3 for c in co2]
    pur = [keys[(i // 6) % 6] for i in range(nb)]
    for ser in (co2, pml, pmb, vent, pur):
        for i in range(3, 6):
            ser[i] = None
    return {"labels": [(start + step * i).strftime("%H:%M") for i in range(nb)],
            "hours": hours, "step_min": AIR_RANGES[hours], "end": now.isoformat(),
            "co2": co2, "pm_living": pml, "pm_bedroom": pmb, "vent": vent, "purifier": pur}


# ---------- HA access ----------

def ha(method, path, body=None):
    with open(TOKEN_FILE) as f:
        token = f.read().strip()
    req = urllib.request.Request(
        HA + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def num(s, default=None):
    try:
        return float(s)
    except (TypeError, ValueError):
        return default


def parse_points(rows):
    out = []
    for p in rows:
        v = num(p.get("state"))
        ts = p.get("last_changed") or p.get("last_updated")
        if v is None or not ts:
            continue
        out.append((datetime.fromisoformat(ts), v))
    out.sort(key=lambda x: x[0])
    return out


def fetch_history(start, end, entities):
    q = urllib.parse.urlencode({"filter_entity_id": ",".join(entities), "minimal_response": "",
                                "no_attributes": "", "end_time": end.isoformat()})
    data = ha("GET", "/api/history/period/" + urllib.parse.quote(start.isoformat()) + "?" + q)
    res = {}
    for rows in data:
        if rows:
            res[rows[0]["entity_id"]] = parse_points(rows)
    return res


def fetch_rows(start, end, entities, minimal=True):
    """Raw history rows per entity. minimal=False keeps attributes (needed for fan percentage)."""
    p = {"filter_entity_id": ",".join(entities), "end_time": end.isoformat()}
    if minimal:
        p["minimal_response"] = ""
        p["no_attributes"] = ""
    data = ha("GET", "/api/history/period/" + urllib.parse.quote(start.isoformat()) + "?" + urllib.parse.urlencode(p))
    return {rows[0]["entity_id"]: rows for rows in data if rows}


def air_chart(now, hours=24):
    start = now - timedelta(hours=hours)
    try:
        rows = fetch_rows(start, now, AIR_SENSORS)
        fan = fetch_rows(start, now, [FAN], minimal=False).get(FAN, [])
        return air_chart_from_rows(now, rows, fan, hours)
    except Exception as e:
        print("air_chart failed", repr(e), flush=True)
        return None


SLOT_CACHE = {}        # (date, key) -> {entity_id: temp}
SLOT_CALL = [None]     # last hour key we called heat_slot for


def slot_targets(now, preheat=PREHEAT_FIXED):
    """Next slot values via script.heat_slot, at most one call per clock hour."""
    at, key = next_slot(now, preheat)
    hour_key = now.strftime("%Y-%m-%d %H")
    ck = (at.strftime("%Y-%m-%d"), key)
    if ck not in SLOT_CACHE and SLOT_CALL[0] != hour_key:
        SLOT_CALL[0] = hour_key  # set first: a failure retries next hour, not every minute
        try:
            r = ha("POST", "/api/services/script/heat_slot?return_response", {"slot": key})
            tg = (r.get("service_response") or {}).get("targets") or []
            SLOT_CACHE[ck] = {e: t for e, t in tg}
            for k in [k for k in SLOT_CACHE if k[0] < now.strftime("%Y-%m-%d")]:
                del SLOT_CACHE[k]
        except Exception as e:
            print("heat_slot failed", e, flush=True)
    return at, key, SLOT_CACHE.get(ck)


def fill_today_slots(now, preheat=PREHEAT_FIXED):
    """Values for every slot of today (one heat_slot call per slot per day)."""
    day = now.strftime("%Y-%m-%d")
    for _, k in slots_for(now, preheat):
        if (day, k) in SLOT_CACHE:
            continue
        try:
            r = ha("POST", "/api/services/script/heat_slot?return_response", {"slot": k})
            SLOT_CACHE[(day, k)] = {e: v for e, v in (r.get("service_response") or {}).get("targets") or []}
        except Exception as e:
            print("heat_slot failed", e, flush=True)
            return


def log_text(eid, old, new):
    """climate rows are stored as 'heat temperature=21.0' -> readable Korean."""
    if eid.startswith("climate."):
        def parse(v):
            st, _, rest = (v or "").partition(" ")
            t = rest.split("=")[1] if "=" in rest else None
            return st, t
        (s0, t0), (s1, t1) = parse(old), parse(new)
        if s0 != s1:
            return LOG_KO.get(s0, s0), LOG_KO.get(s1, s1)
        f = lambda t: (t.rstrip("0").rstrip(".") + "°C") if t else "-"
        return "설정 " + f(t0), f(t1)
    return LOG_KO.get(old, old), LOG_KO.get(new, new)


def read_log():
    try:
        c = sqlite3.connect("file:" + DB_PATH + "?mode=ro", uri=True, timeout=3)
        rows = c.execute("select ts, name, entity_id, old, new, cause from control_log "
                         "order by id desc limit 20").fetchall()
        c.close()
    except Exception as e:
        print("control.db failed", e, flush=True)
        return []
    out = []
    for ts, name, eid, old, new, cause in rows:
        o, n = log_text(eid, old, new)
        out.append({"ts": ts[5:16], "name": ROOM_NAME.get(eid, name or eid) + (" 난방" if eid in ROOM_NAME else ""),
                    "old": o, "new": n, "cause": cause or ""})
    return out


def build():
    now = datetime.now(KST)
    S = {s["entity_id"]: s for s in ha("GET", "/api/states")}

    def st(e):
        return (S.get(e) or {}).get("state")

    def at(e, a):
        return ((S.get(e) or {}).get("attributes") or {}).get(a)

    today0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    yday0 = today0 - timedelta(days=1)
    chart0 = (now - timedelta(hours=23)).replace(minute=0, second=0, microsecond=0)
    H = fetch_history(yday0, now, CUMULATIVE + CHART_ENTITIES)

    def pts(e):
        return H.get(e, [])

    def usage(e):
        p = pts(e)
        cur = num(st(e))
        t0 = value_at(p, today0)
        # ponytail: sensor born after midnight -> count from its first value (or no change yet)
        if t0 is None:
            t0 = p[0][1] if p else cur
        y0 = value_at(p, yday0)
        ysame = value_at(p, now - timedelta(days=1))
        d = lambda a, b: None if a is None or b is None else round(max(0.0, a - b), 2)
        return {"today": d(cur, t0), "yesterday": d(t0, y0), "yesterday_same": d(ysame, y0)}

    use = {e.split(".")[1]: usage(e) for e in CUMULATIVE}
    # real devices only: orphan helpers/automations left by removed features are not "devices"
    dead = [s["attributes"].get("friendly_name") or s["entity_id"] for s in S.values()
            if s["state"] == "unavailable" and s["entity_id"].startswith(DEVICE_DOMAINS)]
    unavailable = len(dead)
    armed = st("input_boolean.away_armed") == "on"
    preheat = preheat_view(st, now)
    pre_at = preheat["effective"] if preheat else PREHEAT_FIXED
    cur_key = slot_at(now, pre_at)
    nxt_at, nxt_key, nxt_tg = slot_targets(now, pre_at)
    fill_today_slots(now, pre_at)
    tg_name = None
    if nxt_tg:
        tg_name = {ROOM_NAME[e]: t for e, t in nxt_tg.items() if e in ROOM_NAME}
    sl = slots_for(now, pre_at)
    ph = [{"at": t, "key": k, "label": SLOT_LABEL[k]} for t, k in sl]
    # position of "now" inside the active cell, 0..1 (sleep spans 23:00 -> next first slot)
    mins = now.hour * 60 + now.minute
    starts = [int(t[:2]) * 60 + int(t[3:]) for t, _ in sl]
    if mins < starts[0]:
        idx, a, b = len(sl) - 1, starts[-1] - 1440, starts[0]
    else:
        idx = max(i for i, s in enumerate(starts) if s <= mins)
        a = starts[idx]
        b = starts[idx + 1] if idx + 1 < len(starts) else starts[0] + 1440
    frac = round((mins - a) / (b - a), 3)
    cur_tg = SLOT_CACHE.get((now.strftime("%Y-%m-%d"), cur_key))
    slots = []
    for s in ph:
        tgs = SLOT_CACHE.get((now.strftime("%Y-%m-%d"), s["key"]))
        slots.append({**s, "targets": {ROOM_NAME[e]: t for e, t in tgs.items() if e in ROOM_NAME} if tgs else None})

    rooms = [{"id": e, "key": e.split(".")[1], "name": n, "state": st(e), "current": at(e, "current_temperature"),
              "target": at(e, "temperature"), "active": st(e) == "heat"} for e, n in ROOMS]
    away_end = st("input_datetime.away_end") if armed else None
    away = {"armed": armed, "phase": st("input_select.away_phase"), "type": st("input_select.away_type"),
            "end": away_end[5:16].replace("-", "-") if away_end else None}
    co2, pm_l, pm_b = num(st("sensor.gonggijil_senseo01_co2")), num(st("sensor.gonggijil_senseo01_pm2_5")), \
        num(st("sensor.cimsil_gonggiceongjeonggi_pm2_5"))
    pm_o = num(st("sensor.outdoor_pm25"))
    pct = at("fan.hwangi01", "percentage")
    wd = st("weather.jib")
    autos = []
    for a in AUTOMATIONS:
        s = S.get("automation." + a)
        if s:
            lt = s["attributes"].get("last_triggered")
            autos.append({"name": s["attributes"].get("friendly_name") or a, "state": s["state"],
                          "last": fmt_kst(datetime.fromisoformat(lt)) if lt else None})
    sched_on = st("input_boolean.heat_schedule_enabled") == "on"
    vs = st(VAC)
    verr = st("sensor.ggalggeumi_error")
    vmode = st("select.ggalggeumi_work_mode")
    vst = st("sensor.canggobang_ggalggeumi_station_state")
    nm = next_mop(now)
    vacuum = {"state": vs if vs in VAC_KO else None, "label": VAC_KO.get(vs, "알 수 없음"),
              "battery": num(st("sensor.canggobang_ggalggeumi_battery")),
              "station": VAC_STATION_KO.get(vst, vst) if vst not in (None, "unknown", "unavailable") else None,
              "mop_attached": st("binary_sensor.canggobang_ggalggeumi_mop_attached") == "on",
              "area": num(st("sensor.canggobang_ggalggeumi_area_cleaned")),
              "duration": num(st("sensor.canggobang_ggalggeumi_cleaning_duration")),
              "error": None if verr in (None, "0", "unknown", "unavailable", "") else verr,
              "mode": VAC_MODE_KO.get(vmode, vmode) if vmode not in (None, "unknown", "unavailable") else None,
              "next_clean": fmt_kst(nm)}
    return {
        "now": fmt_kst(now), "updated": int(time.time()), "weekend": now.weekday() >= 5,
        "outside": {"temp": at("weather.jib", "temperature"), "label": WEATHER_KO.get(wd, wd or "")},
        "down": st("binary_sensor.commax_down") == "on", "down_list": at("binary_sensor.commax_down", "down") or [],
        "unavailable": unavailable, "dead": dead[:5], "away": away, "rooms": rooms,
        "indoor": {"geosil": num(st("sensor.geosil_temperature")), "cimsil1": num(st("sensor.cimsil1_temperature")),
                   "sensor_temp": num(st("sensor.on_seubdo_senseo01_temperature")),
                   "humidity": num(st("sensor.on_seubdo_senseo01_humidity"))},
        "air": {"co2": co2, "co2_grade": grade_co2(co2), "pm25_living": pm_l, "pm25_living_grade": grade_pm25(pm_l),
                "pm25_bedroom": pm_b, "pm25_bedroom_grade": grade_pm25(pm_b),
                "pm25_outdoor": pm_o, "pm25_outdoor_grade": grade_pm25(pm_o),
                "purifier_grade": AIR_KO.get(st("sensor.cimsil_gonggiceongjeonggi_overall_air_quality"),
                                             st("sensor.cimsil_gonggiceongjeonggi_overall_air_quality")),
                "vent_level": num(st("sensor.vent_level")), "fan_on": st("fan.hwangi01") == "on",
                "fan_pct": pct, "fan_key": fan_key(st("fan.hwangi01"), pct), "purifier_on": st("switch.cimsil_gonggiceongjeonggi_power") == "on",
                "purifier_speed": st("select.cimsil_gonggiceongjeonggi_speed")},
        "energy": {"power_w": num(st("sensor.seumateu_miteoring01_electric_power")),
                   "electric": use["electric_energy"], "heating": use["heating_energy"],
                   "water": use["water_volume"], "warm_water": use["warm_water_volume"], "gas": use["gas_volume"],
                   "hourly_electric": hourly_increase(pts("sensor.electric_energy"), chart0, 24, now)},
        "cost": cost_view(st, at),
        "lights": [{"key": k, "name": n, "on": st(e) == "on"} for k, n, e in
                   [("geosildeung", "거실등", "switch.geosildeung"), ("tongrodeung", "통로등", "switch.tongrodeung"),
                    ("cimsil1_light_1", "침실1 조명1", "switch.cimsil1_light_1"),
                    ("cimsil1_light_2", "침실1 조명2", "switch.cimsil1_light_2")]],
        "light_level": num(st("number.geosil_geosildeung_balggi")),
        "appliances": [{"name": n, "state": appliance_ko(st(e)),
                        "active": st(e) not in ("power_off", "initial", "charging_complete", None, "unavailable", "unknown")}
                       for n, e in [("세탁기", "sensor.setagsil_setaggi_current_status"),
                                    ("워시타워", "sensor.setagsil_weositaweo_current_status"),
                                    ("식기세척기", "sensor.jubang_siggiseceoggi_current_status"),
                                    ("스타일러", "sensor.cimsil_seutailreo_current_status")]],
        "fridge": {"door_open": st("binary_sensor.jubang_naengjanggo_door") == "on",
                   "fridge": num(st("number.jubang_naengjanggo_fridge_temperature")),
                   "freezer": num(st("number.jubang_naengjanggo_freezer_temperature"))},
        "schedule": {"enabled": sched_on, "slots": slots, "current": cur_key, "current_targets":
                     ({ROOM_NAME[e]: t for e, t in cur_tg.items() if e in ROOM_NAME} if cur_tg else None),
                     "frac": frac, "index": idx, "preheat": preheat,
                     "next": {"at": nxt_at.strftime("%H:%M"), "key": nxt_key, "label": SLOT_LABEL[nxt_key],
                              "tomorrow": nxt_at.date() != now.date(), "targets": tg_name}},
        "chart": {"labels": [(chart0 + timedelta(hours=i)).strftime("%H") for i in range(24)],
                  "now_index": 23,
                  "geosil": hourly_means(pts("sensor.geosil_temperature"), chart0, 24, now),
                  "cimsil1": hourly_means(pts("sensor.cimsil1_temperature"), chart0, 24, now),
                  "geosil_set": hourly_means(pts("sensor.geosil_setpoint"), chart0, 24, now),
                  "cimsil1_set": hourly_means(pts("sensor.cimsil1_setpoint"), chart0, 24, now),
                  "heat_kwh": hourly_increase(pts("sensor.heating_energy"), chart0, 24, now)},
        "vacuum": vacuum, "air_chart": air_chart(now),
        "log": read_log(), "automations": autos,
    }


# ---------- control (allowlist; entity ids come from here, never from the client) ----------

ROOM_KEYS = {"geosil": "climate.geosil", "cimsil1": "climate.cimsil1",
             "cimsil2": "climate.cimsil2", "cimsil3": "climate.cimsil3"}
LIGHT_KEYS = {"geosildeung": "switch.geosildeung", "tongrodeung": "switch.tongrodeung",
              "cimsil1_light_1": "switch.cimsil1_light_1", "cimsil1_light_2": "switch.cimsil1_light_2"}
DIMMER = "number.geosil_geosildeung_balggi"
FAN = "fan.hwangi01"
VENT = {"off": None, "low": 33, "mid": 66, "high": 100}  # same as relay.py
PURIFIER_POWER = "switch.cimsil_gonggiceongjeonggi_power"
PURIFIER_SPEED = "select.cimsil_gonggiceongjeonggi_speed"
PURIFIER_SPEEDS = ["low", "mid", "high", "power"]
VAC_START_OK = ("docked", "idle")
VAC_DOCK_OK = ("cleaning", "paused", "idle")
SENT = "전송, 반영 1~5분"
SAME = "이미 그 상태"


class ControlError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code, self.msg = code, msg


def fan_key(state, pct):
    if state != "on":
        return "off"
    p = num(pct, 0)
    return "low" if p <= 40 else "mid" if p <= 80 else "high"


def _cmd(action, entity, service_data=None):
    return ("script/turn_on", {"entity_id": "script.commax_cmd",
                               "variables": {"cmd_action": action, "target_entity": entity,
                                             "service_data": service_data or {}}})


def validate_control(body, state_lookup):
    """body: parsed JSON from the browser. state_lookup(entity_id) -> {"state", "attributes"} or None.
    Returns (ha_service_path, data) or (None, message) when nothing needs sending.
    Raises ControlError(code, message)."""
    if not isinstance(body, dict):
        raise ControlError(400, "허용되지 않음")
    kind = body.get("kind")

    def stt(e):
        return (state_lookup(e) or {}).get("state")

    def on_flag():
        v = body.get("on")
        if not isinstance(v, bool):
            raise ControlError(400, "허용되지 않음")
        return v

    if kind in ("heat_temp", "heat_mode"):
        eid = ROOM_KEYS.get(body.get("room"))
        if eid is None:
            raise ControlError(400, "허용되지 않음")
        if kind == "heat_temp":
            t = body.get("temp")
            if isinstance(t, bool) or not isinstance(t, (int, float)) or not 15 <= t <= 26 or t != int(t):
                raise ControlError(400, "온도는 15~26, 1도 단위")
            if stt(eid) != "heat":
                raise ControlError(409, "난방이 꺼져 있음")
            return ("script/turn_on", {"entity_id": "script.heat_set",
                                       "variables": {"targets": [[eid, float(t)]], "label": "대시보드"}})
        want = on_flag()
        if (stt(eid) == "heat") == want:
            return None, SAME
        return _cmd("climate.set_hvac_mode", eid, {"hvac_mode": "heat" if want else "off"})
    if kind == "light":
        eid = LIGHT_KEYS.get(body.get("name"))
        if eid is None:
            raise ControlError(400, "허용되지 않음")
        want = on_flag()
        if (stt(eid) == "on") == want:
            return None, SAME
        return _cmd("switch.turn_on" if want else "switch.turn_off", eid)
    if kind == "brightness":
        lv = body.get("level")
        if isinstance(lv, bool) or not isinstance(lv, int) or not 1 <= lv <= 5:
            raise ControlError(400, "밝기는 1~5")
        if stt("switch.geosildeung") != "on":
            raise ControlError(409, "거실등이 꺼져 있음")
        if num(stt(DIMMER)) == lv:
            return None, SAME
        return _cmd("number.set_value", DIMMER, {"value": lv})
    if kind == "vent":
        lvl = body.get("level")
        if lvl not in VENT:
            raise ControlError(400, "허용되지 않음")
        fs = state_lookup(FAN) or {}
        if fan_key(fs.get("state"), (fs.get("attributes") or {}).get("percentage")) == lvl:
            return None, SAME
        if lvl == "off":
            return _cmd("fan.turn_off", FAN)
        return _cmd("fan.set_percentage", FAN, {"percentage": VENT[lvl]})
    if kind == "purifier_power":
        want = on_flag()
        if (stt(PURIFIER_POWER) == "on") == want:
            return None, SAME
        return ("switch/turn_on" if want else "switch/turn_off", {"entity_id": PURIFIER_POWER})
    if kind == "purifier_speed":
        sp = body.get("speed")
        if sp not in PURIFIER_SPEEDS:
            raise ControlError(400, "허용되지 않음")
        if stt(PURIFIER_POWER) != "on":
            raise ControlError(409, "공기청정기가 꺼져 있음")
        if stt(PURIFIER_SPEED) == sp:
            return None, SAME
        return ("select/select_option", {"entity_id": PURIFIER_SPEED, "option": sp})
    if kind == "vacuum":
        act = body.get("action")
        if act not in ("start", "dock"):
            raise ControlError(400, "허용되지 않음")
        s = stt(VAC)
        if act == "start":
            if s not in VAC_START_OK:
                raise ControlError(409, "충전대에 있을 때만 시작할 수 있음")
            return ("vacuum/start", {"entity_id": VAC})
        if s not in VAC_DOCK_OK:
            raise ControlError(409, "청소 중일 때만 충전대로 보낼 수 있음")
        return ("vacuum/return_to_base", {"entity_id": VAC})
    raise ControlError(400, "허용되지 않음")


def control_headers_ok(content_type, x_dash):
    """CSRF guard: a cross-site form/fetch cannot set both."""
    return (content_type or "").split(";")[0].strip().lower() == "application/json" and x_dash == "1"


def handle_control(body):
    """-> (http_code, dict). Does the HA call (mock mode: validates shape only, no HA)."""
    def lookup(e):
        return ha("GET", "/api/states/" + e)
    kind = body.get("kind") if isinstance(body, dict) else "?"
    try:
        if MOCK[0]:
            print("CTRL", kind, "-> mock", flush=True)
            return 200, {"ok": True, "msg": "(mock) 전송 안 함"}
        svc, data = validate_control(body, lookup)
        if svc is None:
            print("CTRL", kind, json.dumps(body, ensure_ascii=False), "->", data, flush=True)
            return 200, {"ok": True, "msg": data}
        ha("POST", "/api/services/" + svc, data)
        with LOCK:
            CACHE["t"] = 0.0
        print("CTRL", kind, json.dumps(body, ensure_ascii=False), "-> sent", flush=True)
        return 200, {"ok": True, "msg": SENT}
    except ControlError as e:
        print("CTRL", kind, "->", e.code, e.msg, flush=True)
        return e.code, {"ok": False, "msg": e.msg}
    except Exception as e:
        print("CTRL failed", repr(e), flush=True)
        return 502, {"ok": False, "msg": "HA 연결 실패"}


# ---------- HTTP ----------

LOCK = threading.Lock()
CACHE = {"t": 0.0, "data": None}
MOCK = [False]


def dashboard_json():
    if MOCK[0]:
        with open(os.path.join(HERE, "mock.json"), "rb") as f:
            return f.read()
    with LOCK:  # one HA round trip even with concurrent requests
        if CACHE["data"] is None or time.time() - CACHE["t"] >= CACHE_SECONDS:
            try:
                CACHE["data"] = json.dumps(build(), ensure_ascii=False).encode()
                CACHE["t"] = time.time()
            except Exception as e:
                print("build failed", repr(e), flush=True)
                if CACHE["data"] is None:
                    raise
        return CACHE["data"]


AIR_CACHE = {}  # hours -> (time, bytes)


def parse_hours(query):
    """'hours=24' -> 24; anything outside AIR_RANGES (or missing/duplicated) -> None."""
    v = urllib.parse.parse_qs(query).get("hours") or []
    return int(v[0]) if len(v) == 1 and v[0] in ("6", "24", "72") else None


def air_chart_response(query):
    """-> (http_code, json bytes). 60 s cache per range."""
    h = parse_hours(query)
    if h is None:
        return 400, '{"error":"hours must be 6, 24 or 72"}'.encode()
    if MOCK[0]:
        return 200, json.dumps(mock_air_chart(h), ensure_ascii=False).encode()
    with LOCK:
        hit = AIR_CACHE.get(h)
        if not hit or time.time() - hit[0] >= CACHE_SECONDS:
            ac = air_chart(datetime.now(KST), h)
            if ac is None:
                return 502, '{"error":"upstream"}'.encode()
            hit = AIR_CACHE[h] = (time.time(), json.dumps(ac, ensure_ascii=False).encode())
        return 200, hit[1]


STATIC = {  # URL path -> (relative file, Cache-Control); the only source of served file paths
    "/air-island.js": ("air-island.js", "no-cache"),
    "/home-charts.js": ("home-charts.js", "no-cache"),
    "/vendor/react.production.min.js": ("vendor/react.production.min.js", "public, max-age=86400"),
    "/vendor/react-dom.production.min.js": ("vendor/react-dom.production.min.js", "public, max-age=86400"),
    "/vendor/prop-types.min.js": ("vendor/prop-types.min.js", "public, max-age=86400"),
    "/vendor/Recharts.js": ("vendor/Recharts.js", "public, max-age=86400"),
}


def static_lookup(path):
    return STATIC.get(path)


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype, cache="no-store"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        try:
            if path == "/":
                with open(os.path.join(HERE, "index.html"), "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            elif path == "/api/dashboard":
                self._send(200, dashboard_json(), "application/json; charset=utf-8")
            elif path == "/api/air_chart":
                code, body = air_chart_response(self.path.partition("?")[2])
                self._send(code, body, "application/json; charset=utf-8")
            elif static_lookup(path):
                rel, cc = static_lookup(path)
                try:
                    with open(os.path.join(HERE, rel), "rb") as f:
                        body = f.read()
                except OSError:
                    self._send(404, b"not found", "text/plain")
                else:
                    self._send(200, body, "text/javascript; charset=utf-8", cc)
            elif path == "/healthz":
                self._send(200, b"ok", "text/plain")
            else:
                self._send(404, b"not found", "text/plain")
        except Exception:
            self._send(502, b'{"error":"upstream"}', "application/json")

    def do_POST(self):
        path = self.path.split("?")[0]
        js = "application/json; charset=utf-8"
        if path != "/api/control":
            return self._send(404, b"not found", "text/plain")
        if not control_headers_ok(self.headers.get("Content-Type"), self.headers.get("X-Dash")):
            return self._send(403, '{"ok":false,"msg":"허용되지 않음"}'.encode(), js)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > 1024:
            return self._send(413, '{"ok":false,"msg":"요청이 너무 큼"}'.encode(), js)
        try:
            body = json.loads(self.rfile.read(n) or b"null")
        except ValueError:
            return self._send(400, '{"ok":false,"msg":"허용되지 않음"}'.encode(), js)
        code, res = handle_control(body)
        self._send(code, json.dumps(res, ensure_ascii=False).encode(), js)

    def do_OPTIONS(self):
        self._send(405, b"method not allowed", "text/plain")

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    port = 8090
    if "--mock" in sys.argv:
        MOCK[0] = True
    if "--port" in sys.argv:
        port = int(sys.argv[sys.argv.index("--port") + 1])
    host = "127.0.0.1" if MOCK[0] else "0.0.0.0"
    print("dash on", host, port, "mock" if MOCK[0] else "", flush=True)
    ThreadingHTTPServer((host, port), Handler).serve_forever()
