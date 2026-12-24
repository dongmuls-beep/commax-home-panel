"""Telegram chat -> NVIDIA NIM (nemotron lightning) -> allowlisted HA actions.

HA forwards plain Telegram text (allowed chat only) to POST /chat. The LLM may
call the tools below; every tool is an allowlist entry, so gas valve, door
lock and anything not listed cannot be reached. Secrets: NVIDIA_API_KEY in the
env file, HA token mounted at /run/ha_token (both server-local, never in git).
"""
import json
import math
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LLM_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
# 1순위 lightning(빠름), 실패(429 한도·5xx·시간 초과) 시 super로 한 번 더
MODELS = ["nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia/nemotron-3.5-super-vl-120b-a12b"]
HA = os.environ.get("HA_URL", "http://homeassistant:8123")
MAX_ROUNDS = 3

LIGHTS = {"거실등": "switch.geosildeung", "통로등": "switch.tongrodeung",
          "침실1 조명1": "switch.cimsil1_light_1"}
ROOMS = {"거실": "climate.geosil", "침실1": "climate.cimsil1"}
VENT = {"off": None, "low": 33, "mid": 66, "high": 100}
PURIFIER = ["low", "mid", "high", "power"]
STATUS = {"공기질·환기 단계(0~3)": "sensor.vent_level", "환기팬": "fan.hwangi01",
          "침실 공기청정기 전원": "switch.cimsil_gonggiceongjeonggi_power",
          "침실 공기청정기 속도(전원 켜졌을 때만 의미)": "select.cimsil_gonggiceongjeonggi_speed",
          "거실 난방": "climate.geosil", "침실1 난방": "climate.cimsil1",
          "거실등": "switch.geosildeung", "통로등": "switch.tongrodeung",
          "침실1 조명1": "switch.cimsil1_light_1",
          "거실등 밝기(1~5)": "number.geosil_geosildeung_balggi"}
DIMMER = "number.geosil_geosildeung_balggi"
# Korean labels so the model repeats Korean, not "heat"/"off"
KO = {"heat": "난방 중", "off": "꺼짐", "on": "켜짐", "low": "약", "mid": "중",
      "high": "강", "power": "터보", "unavailable": "연결 끊김", "unknown": "알 수 없음"}
ATTR_KO = {"co2": "CO2(ppm)", "pm25": "거실 PM2.5", "pm25_bedroom": "침실 PM2.5",
           "percentage": "풍량(%)", "temperature": "설정 온도", "current_temperature": "현재 온도"}

WEATHER_KO = {"clear-night": "맑음", "sunny": "맑음", "partlycloudy": "구름 조금", "cloudy": "흐림",
              "rainy": "비", "pouring": "많은 비", "snowy": "눈", "snowy-rainy": "진눈깨비",
              "fog": "안개", "windy": "바람", "lightning": "뇌우", "lightning-rainy": "뇌우",
              "hail": "우박", "exceptional": "특이 날씨"}  # same as dash/server.py

SYSTEM = ("너는 한 세대 집의 제어 도우미다. 짧은 한국어 평문으로 답한다(마크다운·별표 금지, 영어 상태값 금지). 도구에 없는 기기"
          "(가스 밸브, 도어락 등)는 제어할 수 없다고 답한다. 상태를 묻기 전에는 "
          "get_status를 부르지 않는다. 집을 비우는 기간 말을 들으면 away_draft로 시작·끝 시각만 넘긴다. "
          "설정된 외출의 귀가 시각만 바꾸는 말(예: 3시간 늦어졌어, 하루 일찍 가)은 away_change: 늦거나 이른 만큼이면 delay_minutes(이르면 음수), 새 시각을 말하면 end. "
          "away_confirm은 사용자의 이번 메시지가 확인(예: 확인, 응)일 때만 부르고, away_draft와 같은 턴에서는 부르지 않는다. "
          "청소기 상태·배터리·오류·소모품을 물으면 vacuum_status를 부른다(일반 get_status 아님). "
          "청소기를 움직이는 말은 vacuum_action: 청소 시작/청소해=start, "
          "멈춰/잠깐/일시정지=pause(예: '멈춰'는 action=pause, stop 아님), "
          "그만/끝/집에 가/충전대로=dock(예: '그만'은 action=dock, 되묻지 말고 바로 부른다), "
          "정지=사용자가 '정지'라고 말할 때만 stop, "
          "찾아줘/어디야/어디 있어=locate, 이어서 해/재개=resume. 청소기 명령은 한 메시지에 한 번만 부른다. "
          "기기 이름 없이 '멈춰'나 '그만'만 말하면 청소기를 가리킨다(청소 중이거나 방금 청소기 얘기를 했을 때). "
          "단 불/조명/난방/환기 등 기기 이름이 있으면 그 기기 도구를 쓴다(예: '불 꺼'=set_light, '환기 멈춰'=set_vent).")
SYSTEM += (" 청소기 설정을 바꾸는 말은 vacuum_set: 흡입 세게/강하게=suction max, 최강/제일 세게=suction max_plus, "
           "흡입 조용히=suction quiet, 흡입 보통=suction normal, 물걸레 모드=work_mode mop, 흡입만=work_mode vacuum, "
           "흡입+물걸레/같이=work_mode vacuum_and_mop, 흡입 후 물걸레=work_mode mop_after_vacuum, "
           "물 많이=water 강, 물 적게=water 약, 물 보통=water 중, 물 숫자=water 숫자, 볼륨 N=volume N, 청소 N번=clean_count N. "
           "범위를 고치지 말고 말한 값을 넘긴다. "
           "도크 기능은 vacuum_station: 자동 비움 켜=vacuum_station auto_empty_on, 자동 비움 꺼=vacuum_station auto_empty_off, "
           "먼지통 비워/지금 비워=empty_now, 걸레 세척/걸레 빨아=wash_mop, 방해금지=dnd.")
SYSTEM += (" 방 이름을 말하며 청소하라는 말은 vacuum_clean(rooms=방 이름 목록): 예 '거실 청소해'=rooms [거실]. "
           "세기·모드·물을 같이 말하면 같은 vacuum_clean 호출에 넣고 vacuum_set을 따로 부르지 않는다. "
           "집중/꼼꼼히=count 2, 그 외에는 count를 넣지 않는다. 목록에 없는 방(예: 안방, 침실)은 vacuum_clean을 부르지 말고 "
           "지원하는 방이 거실, 주방뿐이라고 답한다. 방 이름 없이 '청소해'만 말하면 vacuum_action start.")
SYSTEM += (" 조명 이름 없이 '불 꺼줘'라고 하면 get_status를 먼저 부르지 말고 곧바로 set_light(on=false)를 부른다(거실등부터).")
SYSTEM += (" 청소 이력·청소 기록·최근 청소·언제 청소했어를 물으면 vacuum_history(일수를 말했을 때만 days, 예 '지난 3일 청소 기록'=days 3). "
           "청소기 상태·소모품은 vacuum_status.")
SYSTEM += (" 바깥 날씨·바깥 온도·바깥 미세먼지를 물으면 get_status의 '바깥' 값으로 답한다. 지금 값만 있고 예보는 없다.")
KST = timezone(timedelta(hours=9))
WEEKDAY = "월화수목금토일"
FMT = "%Y-%m-%d %H:%M"

SYSTEM += (" 전기요금·전기세·누진 단계·이번 달 전기 사용량을 물으면 energy_cost를 부르고 직접 계산하지 않는다.")

TOOLS = [
    {"type": "function", "function": {
        "name": "get_status", "description": "제어 가능한 기기, 실내 공기질, 바깥 날씨·온도·초미세먼지의 현재 상태",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "set_light", "description": "조명 켜기/끄기",
        "parameters": {"type": "object", "required": ["name", "on"], "properties": {
            "name": {"type": "string", "enum": list(LIGHTS)},
            "on": {"type": "boolean"}}}}},
    {"type": "function", "function": {
        "name": "set_brightness", "description": "거실등 밝기 1~5 (5가 최대로 추정). 거실등이 켜져 있을 때만",
        "parameters": {"type": "object", "required": ["level"], "properties": {
            "level": {"type": "integer", "minimum": 1, "maximum": 5}}}}},
    {"type": "function", "function": {
        "name": "set_vent", "description": "환기 속도. 반영에 1~2분 걸린다",
        "parameters": {"type": "object", "required": ["speed"], "properties": {
            "speed": {"type": "string", "enum": list(VENT)}}}}},
    {"type": "function", "function": {
        "name": "set_purifier", "description": "침실 공기청정기 속도",
        "parameters": {"type": "object", "required": ["speed"], "properties": {
            "speed": {"type": "string", "enum": PURIFIER}}}}},
    {"type": "function", "function": {
        "name": "set_heating", "description": "난방 설정 온도(15~26)",
        "parameters": {"type": "object", "required": ["room", "temperature"], "properties": {
            "room": {"type": "string", "enum": list(ROOMS)},
            "temperature": {"type": "integer", "minimum": 15, "maximum": 26}}}}},
    {"type": "function", "function": {
        "name": "away_draft", "description": "집을 비우는 기간 초안. LLM은 날짜만 넘긴다(형식 YYYY-MM-DD HH:MM, KST). 유형·온도는 코드가 정한다",
        "parameters": {"type": "object", "required": ["start", "end"], "properties": {
            "start": {"type": "string"}, "end": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "away_change",
        "description": "이미 설정된 부재의 귀가 시각 변경 초안. delay_minutes(늦으면 양수, 이르면 음수)와 end(YYYY-MM-DD HH:MM, KST) 중 하나만 넘긴다. "
                       "away_confirm으로 확정해야 적용된다",
        "parameters": {"type": "object", "properties": {
            "delay_minutes": {"type": "integer"}, "end": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "away_confirm", "description": "부재 초안 확정. 사용자 메시지가 확인일 때만",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "away_cancel", "description": "부재 취소. '부재 취소', '집에 가는 중' 같은 말",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "vacuum_status", "description": "로봇 청소기 상태·배터리·오류·걸레·흡입 세기·작업 모드·물 분사량과 소모품 남은 수명(읽기 전용)",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "vacuum_action",
        "description": "로봇 청소기 동작. start 청소 시작, pause 일시정지, stop 정지(사용자가 '정지'라고 말할 때만), "
                       "dock 충전대 복귀, locate 위치 찾기 소리, resume 일시정지 뒤 재개. 상태·점검은 코드가 한다",
        "parameters": {"type": "object", "required": ["action"], "properties": {
            "action": {"type": "string", "enum": ["start", "pause", "stop", "dock", "locate", "resume"]}}}}},
    {"type": "function", "function": {
        "name": "vacuum_set",
        "description": "로봇 청소기 설정 변경. suction 흡입 세기(quiet 조용, normal 보통, max 강, max_plus 최강), "
                       "work_mode 작업 모드(vacuum 흡입, mop 물걸레, vacuum_and_mop 흡입+물걸레, mop_after_vacuum 흡입 후 물걸레, 대기·충전 중에만), "
                       "water 물 분사량(약/중/강 또는 0~50), clean_count 청소 횟수(1~2), volume 볼륨(0~10). "
                       "값은 말한 그대로 넘기고 검증은 코드가 한다",
        "parameters": {"type": "object", "required": ["setting", "value"], "properties": {
            "setting": {"type": "string", "enum": ["suction", "work_mode", "water", "clean_count", "volume"]},
            "value": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "vacuum_station",
        "description": "로봇 청소기 도크 기능. auto_empty_on 자동 비움 켜기, auto_empty_off 자동 비움 끄기, "
                       "empty_now 지금 먼지통 비우기(도크 위에서만), wash_mop 걸레 세척, dnd 방해금지. 가능 여부는 코드가 판정한다",
        "parameters": {"type": "object", "required": ["action"], "properties": {
            "action": {"type": "string", "enum": ["auto_empty_on", "auto_empty_off", "empty_now", "wash_mop", "dnd"]}}}}},
    {"type": "function", "function": {
        "name": "vacuum_clean",
        "description": "로봇 청소기 방별 청소. rooms 방 이름 목록(목록에 있는 방만), suction·work_mode·water는 말했을 때만, "
                       "count 청소 횟수(집중·꼼꼼히=2, 기본 1). 점검·설정 순서는 코드가 한다",
        "parameters": {"type": "object", "required": ["rooms"], "properties": {
            "rooms": {"type": "array", "minItems": 1, "items": {"type": "string", "enum": ["거실", "주방", "부엌"]}},
            "suction": {"type": "string", "enum": ["quiet", "normal", "max", "max_plus"]},
            "work_mode": {"type": "string", "enum": ["mop", "mop_after_vacuum", "vacuum", "vacuum_and_mop"]},
            "water": {"type": "string"},
            "count": {"type": "integer", "minimum": 1, "maximum": 2}}}}},
    {"type": "function", "function": {
        "name": "vacuum_history",
        "description": "로봇 청소기 최근 청소 이력(작업별 날짜·결과·면적·시간, 읽기 전용). "
                       "days 기간 1~10일, 사용자가 일수를 말했을 때만 넣는다(기본 7일)",
        "parameters": {"type": "object", "properties": {"days": {"type": "integer", "minimum": 1, "maximum": 10}}}}},
    {"type": "function", "function": {
        "name": "energy_cost",
        "description": "이번 검침 기간 전기 사용량, 누진 단계, 예상 요금(읽기 전용)",
        "parameters": {"type": "object", "properties": {}}}},
]

# 청소기 엔티티
VAC = "vacuum.canggobang_ggalggeumi"
VAC_BATTERY = "sensor.canggobang_ggalggeumi_battery"
VAC_STATION = "sensor.canggobang_ggalggeumi_station_state"
VAC_ERROR = "sensor.ggalggeumi_error"
VAC_MOP = "binary_sensor.canggobang_ggalggeumi_mop_attached"
VAC_MODE = "select.ggalggeumi_work_mode"
VAC_WATER = "number.canggobang_ggalggeumi_water_flow_level"
VAC_LIFESPAN = {label: f"sensor.canggobang_ggalggeumi_{k}_lifespan" for label, k in (
    ("메인 브러시", "main_brush"), ("사이드 브러시", "side_brush"), ("필터", "filter"),
    ("핸드 필터", "hand_filter"), ("오수통", "sewage_box"), ("세정액", "cleaning_solution"),
    ("유닛 케어", "unit_care"))}
VAC_STATE_KO = {"cleaning": "청소 중", "docked": "충전 중", "idle": "대기",
                "paused": "일시 정지", "returning": "복귀 중", "error": "오류"}
# drying_mop is excluded on purpose: drying can run for hours after a job ends
VAC_DOCK_WASH = {"washing_mop", "emptying_dustbin"}
VAC_MODE_KO = {"mop": "물걸레", "mop_after_vacuum": "흡입 후 물걸레", "vacuum": "흡입", "vacuum_and_mop": "흡입+물걸레"}
VAC_FAN_KO = {"quiet": "조용", "normal": "보통", "max": "강", "max_plus": "최강"}
VAC_WASH_WINDOW = timedelta(minutes=15)  # same as the 15 min docking rule of vac_done in vacuum.yaml
VAC_ALLOWED = {"start": {"docked", "idle"}, "pause": {"cleaning", "returning"},
               "stop": {"cleaning", "paused", "returning"},
               "dock": {"cleaning", "paused", "idle", "error"}, "resume": {"paused"}}
VAC_SERVICE = {"start": "start", "pause": "pause", "stop": "stop", "dock": "return_to_base",
               "locate": "locate", "resume": "start"}  # resume = vacuum.start
VAC_ACTION_KO = {"start": "청소 시작", "pause": "일시정지", "stop": "정지", "dock": "충전대 복귀",
                 "locate": "위치 찾기", "resume": "재개"}
VAC_MIN_BATTERY = 20
VAC_COOLDOWN = 30  # seconds, per action
# True only after 11-DEVICE-TESTS R passes
VAC_RESUME_ENABLED = False
VAC_RESUME_OFF = "재개는 아직 시험 전이라 지원하지 않아요. 일시정지 상태에서는 앱에서 재개하세요"
VAC_MOP_MODES = {"mop", "mop_after_vacuum", "vacuum_and_mop"}
def josa(w, kind):
    """Attach the right Korean particle by final sound (digits read as Sino-Korean)."""
    c = w[-1]
    if "가" <= c <= "힣":
        t = (ord(c) - 0xAC00) % 28
    else:
        t = 1 if c in "013678" else 0
    a, b = {"이가": ("이", "가"), "은는": ("은", "는"), "을를": ("을", "를"),
            "으로": ("으로", "로"), "이에요": ("이에요", "예요")}[kind]
    return w + (a if t and not (kind == "으로" and t == 8) else b)


VAC_LAST = {}  # action -> time.monotonic() of last send; process memory only
# clean_count/volume IDs are not in states (guessed); confirmed in 14-03
VAC_CLEAN_COUNT = "number.canggobang_ggalggeumi_clean_count"
VAC_VOLUME = "number.canggobang_ggalggeumi_volume"
# shortcut: 앱 약/중/강 실측 전 임시값, 11-DEVICE-TESTS WL 통과 후 실측값으로 바꾸고 응답의 임시값 표기를 뺀다
VAC_WATER_STEP = {"약": 10, "중": 30, "강": 50}
VAC_NUM_RANGE = {"water": (VAC_WATER, 0, 50), "clean_count": (VAC_CLEAN_COUNT, 1, 2), "volume": (VAC_VOLUME, 0, 10)}
VAC_SET_KO = {"suction": "흡입 세기", "work_mode": "작업 모드", "water": "물 분사량",
              "clean_count": "청소 횟수", "volume": "볼륨"}
# VAC-11: matches vac_suction_by_day / vac_mop_mon_thu in vacuum.yaml
VAC_AUTO_EMPTY = "switch.canggobang_ggalggeumi_auto_empty"
VAC_EMPTY = "button.canggobang_ggalggeumi_empty_dustbin"
VAC_STATION_KO = {"auto_empty_on": "자동 비움 켜기", "auto_empty_off": "자동 비움 끄기", "empty_now": "지금 비우기",
                  "wash_mop": "걸레 세척", "dnd": "방해금지"}
# True only after 11-DEVICE-TESTS W1 / D pass; the fixed command is added by that /gsd-quick
VAC_WASH_ENABLED = False
VAC_DND_ENABLED = False
VAC_TEST_OFF = {"wash_mop": "걸레 세척은 아직 실기기 시험 전이라 지원하지 않아요. 앱에서 해 주세요.",
                "dnd": "방해금지는 아직 실기기 시험 전이라 지원하지 않아요. 앱에서 설정해 주세요."}
VAC_SET_NOTE = {"suction": " 00:05와 HA 재시작 때 요일 기본값(월·목 강, 그 외 최강)으로 돌아가고, 월·목 13:00 자동 청소도 강으로 바꿔요.",
                "work_mode": " 월·목 13:00 자동 청소가 흡입+물걸레로 바꿔요."}
# 11-EVIDENCE로 확정된 라벨만, 나머지 방은 앱 라벨 확정 후 /gsd-quick으로 추가
VAC_ROOMS = {"거실": "geosil", "주방": "jubang", "부엌": "jubang"}
VAC_SETTLE = 10  # 설정 반영 대기 초
VAC_ROOMS_OK = "지원하는 방: 거실, 주방"
# VAC-16 이력
VAC_LAST_JOB = "event.canggobang_ggalggeumi_last_job"
VAC_AREA = "sensor.canggobang_ggalggeumi_area_cleaned"
VAC_DURATION = "sensor.canggobang_ggalggeumi_cleaning_duration"
VAC_TOTAL = "sensor.canggobang_ggalggeumi_total_cleanings"
# shortcut: 면적·시간은 작업 끝 5분 뒤 센서 값, 16-DEVICE-TESTS에서 앱 기록과 다르면 창을 조정
VAC_HIST_LAG = timedelta(minutes=5)
VAC_HIST_DAYS = (1, 10, 7)  # min, max, default

def ha(method, path, body=None):
    token = open("/run/ha_token").read().strip()
    req = urllib.request.Request(
        HA + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def queue_cmd(cmd_action, entity_id, service_data=None):
    """COMMAX command via script.commax_cmd (queued, 30 s spacing in HA).
    Started non-blocking with script.turn_on: the script itself takes 30 s+."""
    ha("POST", "/api/services/script/turn_on", {
        "entity_id": "script.commax_cmd",
        "variables": {"cmd_action": cmd_action, "target_entity": entity_id,
                      "service_data": service_data or {}}})


LOCK = threading.Lock()
PENDING = {}   # latest away draft: plan + expires + req (lost on restart, D-07)
REQ = [0]      # per-chat() counter: a draft cannot be confirmed in the same request


def _kst(x):
    return datetime.strptime(x, FMT).replace(tzinfo=KST)


def _fmt(d):
    return f"{d.strftime('%m-%d')}({WEEKDAY[d.weekday()]}) {d.strftime('%H:%M')}"


def validate_away(start_str, end_str, now):
    """Pure check of LLM dates. Start in the past -> now. >=72 h = long."""
    now = now.replace(second=0, microsecond=0)
    try:
        start, end = _kst(start_str), _kst(end_str)
    except (ValueError, TypeError):
        raise ValueError("시각 형식이 YYYY-MM-DD HH:MM이 아님")
    start = max(start, now)
    if end <= start:
        raise ValueError("끝이 시작보다 늦어야 함")
    if end > now + timedelta(days=30):
        raise ValueError("끝은 지금부터 30일 안이어야 함")
    hours = (end - start).total_seconds() / 3600
    return {"start": start, "end": end, "hours": hours,
            "type": "long" if hours >= 72 else "short"}


def away_draft_logic(start_str, end_str, now, req_no):
    p = validate_away(start_str, end_str, now)
    with LOCK:
        PENDING.clear()
        PENDING.update(p, expires=now + timedelta(minutes=10), req=req_no)
    rule = ("꺼진 방은 그대로, 난방 중인 방은 그 시각 시간표 -3도, 귀가 2시간 전 시간표로 복귀" if p["type"] == "short"
            else "난방 방 10도, 꺼진 방도 켜서 10도, 귀가 4시간 전 시간표로 복귀(켠 방은 다시 끔)")
    return (f"부재 초안: {_fmt(p['start'])} ~ {_fmt(p['end'])} ({'단기' if p['type'] == 'short' else '장기'}, "
            f"{p['hours']:.0f}시간). {rule}. 11~3월에만 난방을 건드림. 10분 안에 '확인'이라고 보내세요.")


def away_confirm_logic(now, req_no, armed):
    """Returns (plan or None, message). Pure: the caller writes to HA."""
    with LOCK:
        if not PENDING:
            return None, "확인할 초안이 없음. 먼저 기간을 말해 주세요"
        if PENDING["req"] == req_no:
            return None, "확인은 다음 메시지로 받아야 함"
        if now > PENDING["expires"]:
            PENDING.clear()
            return None, "초안이 10분 지나 만료됨. 다시 말해 주세요"
        if p_change := PENDING.get("change"):
            if not armed:
                PENDING.clear()
                return None, "부재가 이미 끝나 변경하지 않음"
        if armed and not p_change:
            return None, "이미 부재가 설정되어 있음. 먼저 취소하세요"
        p = dict(PENDING)
        PENDING.clear()
        return p, "부재 설정 완료"


def away_change_logic(delay, end_str, cur, now, req_no):
    """Draft a new return time. cur = stored helpers: armed, start, end, phase, type."""
    if not cur["armed"]:
        return "설정된 부재가 없음. 먼저 기간을 말해 주세요"
    if (delay is None) == (not end_str):
        raise ValueError("늦어진 시간과 새 귀가 시각 중 하나만 필요함")
    if not end_str:
        end_str = (_kst(cur["end"]) + timedelta(minutes=int(delay))).strftime(FMT)
    p = validate_away(cur["start"], end_str, now)
    lead = timedelta(hours=4 if cur["type"] == "long" else 2)
    # preheat already running: go back to away only if that saves real heating time
    rewind = cur["phase"] == "preheat" and p["end"] - lead - now > timedelta(hours=6)
    if cur["phase"] != "idle" and not rewind:
        p["type"] = cur["type"]  # rooms are already set for this type
    else:
        p["type"] = "long" if p["end"] - _kst(cur["start"]) >= timedelta(hours=72) else "short"
    with LOCK:
        PENDING.clear()
        PENDING.update(p, change=True, rewind=rewind, expires=now + timedelta(minutes=10), req=req_no)
    note = ""
    if cur["phase"] == "preheat":
        note = " 예열을 멈추고 부재 난방으로 돌아감." if rewind else " 예열은 이미 시작돼 그대로 둠."
    elif cur["phase"] == "away" and p["end"] - lead <= now:
        note = " 확인하면 바로 예열 시작."
    return (f"귀가 시각 변경 초안: {_fmt(_kst(cur['end']))} -> {_fmt(p['end'])}.{note} "
            "10분 안에 '확인'이라고 보내세요.")


def away_read():
    s = {k: ha("GET", "/api/states/" + e)["state"] for k, e in (
        ("armed", "input_boolean.away_armed"), ("start", "input_datetime.away_start"),
        ("end", "input_datetime.away_end"), ("phase", "input_select.away_phase"), ("type", "input_select.away_type"))}
    return {**s, "armed": s["armed"] == "on", "start": s["start"][:16], "end": s["end"][:16]}


def away_apply_change(p):
    """The engine re-runs on the away_end change, so away_end is written last."""
    ha("POST", "/api/services/input_select/select_option",
       {"entity_id": "input_select.away_type", "option": p["type"]})
    if p["rewind"]:
        ha("POST", "/api/services/input_select/select_option",
           {"entity_id": "input_select.away_phase", "option": "idle"})
    ha("POST", "/api/services/input_datetime/set_datetime",
       {"entity_id": "input_datetime.away_end", "datetime": p["end"].strftime("%Y-%m-%d %H:%M:00")})
    return f"귀가 시각 변경 완료: {_fmt(p['end'])}"


def away_confirm(req_no):
    armed = ha("GET", "/api/states/input_boolean.away_armed")["state"] == "on"
    p, msg = away_confirm_logic(datetime.now(KST), req_no, armed)
    if p is None:
        return msg
    if p.get("change"):
        return away_apply_change(p)
    for e, k in (("start", "input_datetime.away_start"), ("end", "input_datetime.away_end")):
        ha("POST", "/api/services/input_datetime/set_datetime",
           {"entity_id": k, "datetime": p[e].strftime("%Y-%m-%d %H:%M:00")})
    ha("POST", "/api/services/input_select/select_option",
       {"entity_id": "input_select.away_type", "option": p["type"]})
    ha("POST", "/api/services/input_text/set_value", {"entity_id": "input_text.away_woken", "value": ""})
    ha("POST", "/api/services/input_select/select_option",
       {"entity_id": "input_select.away_phase", "option": "idle"})
    ha("POST", "/api/services/input_boolean/turn_on", {"entity_id": "input_boolean.away_armed"})  # last
    return f"{msg}: {_fmt(p['start'])} ~ {_fmt(p['end'])} ({'단기' if p['type'] == 'short' else '장기'})"


def away_cancel():
    with LOCK:
        if PENDING:
            change = PENDING.get("change")
            PENDING.clear()
            return "변경 초안 취소함. 부재는 그대로임. 부재도 끝내려면 '부재 취소'를 한 번 더 보내세요" if change else "초안 취소함"
    if ha("GET", "/api/states/input_boolean.away_armed")["state"] == "on":
        ha("POST", "/api/services/input_boolean/turn_off", {"entity_id": "input_boolean.away_armed"})
        return "부재 취소, 난방 복귀 중(켜 둔 방은 다시 끔)"
    return "취소할 부재 없음"


QUEUED = "대기열에 넣음, 반영까지 최대 몇 분. 같은 기기에 다시 보내지 말 것"

_BAD = (None, "unknown", "unavailable")


def vac_state_ko(state, station, recent_cleaning):
    if state == "docked":
        if station in VAC_DOCK_WASH or recent_cleaning:
            return "청소 중(도크에서 세척)"
        if station == "drying_mop":
            return "충전 중, 걸레 건조 중"
    return VAC_STATE_KO.get(state, "확인 불가")


def vac_recent_cleaning(hist):
    return any(x.get("state") == "cleaning" for series in hist for x in series)


def _pct(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def vacuum_text(st, recent_cleaning):
    def val(v, fmt=lambda x: x):
        return "확인 불가" if v in _BAD else fmt(v)
    err = st.get(VAC_ERROR)
    err_s = "오류 없음" if err in _BAD or err in ("", "0") else f"오류 {err}"
    bat = _pct(st.get(VAC_BATTERY))
    water = st.get(VAC_WATER)
    first = (f"청소기: {vac_state_ko(st.get(VAC), st.get(VAC_STATION), recent_cleaning)}, "
             f"배터리 {'확인 불가' if bat is None else f'{bat}%'}, {err_s}, "
             f"걸레 {val(st.get(VAC_MOP), lambda x: '부착' if x == 'on' else '미부착')}, "
             f"흡입 {val(st.get('fan_speed'), lambda x: VAC_FAN_KO.get(x, x))}, "
             f"작업 모드 {val(st.get(VAC_MODE), lambda x: VAC_MODE_KO.get(x, x))}, "
             f"물 분사량 {'확인 불가' if water in _BAD else f'{water}/50'}")
    items = []
    for label, e in VAC_LIFESPAN.items():
        p = _pct(st.get(e))
        if p is not None:
            items.append(f"{label} {p}%" + (" 교체 필요" if float(st[e]) <= 20 else ""))
    return first + "\n소모품: " + (", ".join(items) or "확인 불가")


def _vac_cleaning(st, recent):
    state = st.get(VAC)
    return state == "cleaning" or (state == "docked" and (st.get(VAC_STATION) in VAC_DOCK_WASH or recent))


def vac_check(action, st, recent_cleaning):
    """None = ok to send, str = refusal text. Pure: no HA calls."""
    state, station = st.get(VAC), st.get(VAC_STATION)
    if state in _BAD:
        return "청소기 연결 상태를 확인할 수 없어 명령을 보내지 않았어요."
    if not VAC_RESUME_ENABLED and (action == "resume" or (action == "start" and state == "paused")):
        return VAC_RESUME_OFF
    cleaning = _vac_cleaning(st, recent_cleaning)
    docked = state == "docked" and not cleaning
    if action in ("start", "resume") and cleaning:
        return "이미 청소 중이에요."
    if action == "pause" and state == "paused":
        return "이미 일시 정지 상태예요."
    if action in ("dock", "stop") and docked:
        return "이미 충전대에 있어요."
    if action == "dock" and state == "returning":
        return "이미 충전대로 돌아가는 중이에요."
    if action == "stop" and state == "idle":
        return "이미 멈춰 있어요."
    eff = "cleaning" if cleaning else state
    if action != "locate" and eff not in VAC_ALLOWED[action]:
        return f"지금 {vac_state_ko(state, station, recent_cleaning)} 상태라 {VAC_ACTION_KO[action]}할 수 없어요."
    if action != "start":
        return None
    try:
        b = float(st.get(VAC_BATTERY))
    except (TypeError, ValueError):
        return "배터리를 확인할 수 없어 시작하지 않아요."
    if b < VAC_MIN_BATTERY:
        return f"배터리가 {b:g}%라 시작하지 않아요(최소 {VAC_MIN_BATTERY}%)."
    err = st.get(VAC_ERROR)
    if err in _BAD:
        return "오류 상태를 확인할 수 없어 시작하지 않아요."
    if err not in ("0", ""):
        return f"오류 {err} 상태라 시작하지 않아요. 앱에서 오류를 먼저 확인하세요."
    if st.get(VAC_MODE) in VAC_MOP_MODES and st.get(VAC_MOP) != "on":
        return "작업 모드가 물걸레를 포함하는데 걸레가 부착되지 않아 시작하지 않아요."
    return None


def vac_cooldown(action, now):
    """now = time.monotonic(). Compares only; the caller records VAC_LAST under LOCK."""
    if action not in VAC_LAST:
        return None
    left = VAC_COOLDOWN - (now - VAC_LAST[action])
    if left > 0:
        return f"같은 명령을 방금 보냈어요. {math.ceil(left)}초 뒤에 다시 말해 주세요."
    return None


def vac_set_check(setting, value, st, recent):
    """(path, body, text) = ok to send, str = refusal text. Pure: no HA calls."""
    if setting not in VAC_SET_KO:
        return "허용되지 않은 청소기 설정"
    state = st.get(VAC)
    if state in _BAD:
        return "청소기 연결 상태를 확인할 수 없어 설정을 바꾸지 않았어요."
    label = VAC_SET_KO[setting]
    v = str(value).strip()
    temp = ""
    if setting in ("suction", "work_mode"):
        ko = VAC_FAN_KO if setting == "suction" else VAC_MODE_KO
        key = v if v in ko else next((k for k, x in ko.items() if x == v), None)
        if key is None:
            return f"{josa(label, '은는')} {', '.join(ko.values())} 중에서 골라 주세요."
        cur, disp = (st.get("fan_speed") if setting == "suction" else st.get(VAC_MODE)), ko[key]
        want = key
    else:
        ent, lo, hi = VAC_NUM_RANGE[setting]
        if setting == "water" and v in VAC_WATER_STEP:
            want = VAC_WATER_STEP[v]
            temp = f"({v}, 임시값: 앱 단계 실측 전)"
        elif v.isdigit() and lo <= int(v) <= hi:
            want = int(v)
        else:
            rng = f"약, 중, 강 또는 {lo}~{hi}" if setting == "water" else f"{lo}~{hi}"
            return f"{josa(label, '은는')} {rng} 사이 숫자로 말해 주세요."
        cur = st.get(ent)
        if cur in _BAD:
            if setting == "water":
                return "물 분사량 값을 확인할 수 없어 바꾸지 않았어요."
            return f"{label} 엔티티가 꺼져 있어요. HA에서 활성화가 필요해요(11-HANDOFF)."
        try:
            cur = float(cur) == want
        except ValueError:
            cur = False
        disp = f"{want}/50" if setting == "water" else str(want)
    if setting == "work_mode":
        if st.get(VAC_MODE) in _BAD:
            return "작업 모드 값을 확인할 수 없어 바꾸지 않았어요."
        if _vac_cleaning(st, recent) or state not in ("docked", "idle"):
            return (f"지금 {vac_state_ko(state, st.get(VAC_STATION), recent)} 상태라 작업 모드를 바꿀 수 없어요. "
                    "대기나 충전 중에만 바꿀 수 있어요.")
    if cur is True or (setting in ("suction", "work_mode") and cur == want):
        return f"이미 {josa(label, '이가')} {josa(disp, '이에요')}{temp}."
    text = f"{josa(label, '을를')} {josa(disp, '으로')}{temp} 바꾸는 명령을 보냈어요."
    if setting == "suction" and _vac_cleaning(st, recent):
        text += " 청소 중이라 다음 구간부터 반영될 수 있어요."
    text += VAC_SET_NOTE.get(setting, "")
    if setting == "suction":
        return "/api/services/vacuum/set_fan_speed", {"entity_id": VAC, "fan_speed": want}, text
    if setting == "work_mode":
        return "/api/services/select/select_option", {"entity_id": VAC_MODE, "option": want}, text
    return "/api/services/number/set_value", {"entity_id": ent, "value": want}, text


def vac_station_check(action, st, recent):
    """(path, body, text) = ok to send, str = refusal text. Pure: no HA calls."""
    if action not in VAC_STATION_KO:
        return "허용되지 않은 청소기 동작"
    if action in ("wash_mop", "dnd"):
        if not (VAC_WASH_ENABLED if action == "wash_mop" else VAC_DND_ENABLED):
            return VAC_TEST_OFF[action]
        return "허용되지 않은 청소기 동작"  # no fixed command yet; no raw device command
    state, station = st.get(VAC), st.get(VAC_STATION)
    if state in _BAD:
        return "청소기 연결 상태를 확인할 수 없어 명령을 보내지 않았어요."
    if action == "empty_now":
        if station in _BAD:
            return "도크 상태를 확인할 수 없어 먼지통을 비우지 않았어요."
        if state != "docked" or station != "idle" or _vac_cleaning(st, recent):
            return ("먼지통 비우기는 청소기가 도크 위에서 쉬고 있을 때만 해요. "
                    f"지금은 {vac_state_ko(state, station, recent)} 상태예요.")
        return "/api/services/button/press", {"entity_id": VAC_EMPTY}, "먼지통 비우기 명령을 보냈어요."
    want = "on" if action == "auto_empty_on" else "off"
    cur = st.get(VAC_AUTO_EMPTY)
    if cur in _BAD:
        return "자동 비움 상태를 확인할 수 없어 바꾸지 않았어요."
    if cur == want:
        return f"이미 자동 비움이 {'켜져' if want == 'on' else '꺼져'} 있어요."
    return (f"/api/services/switch/turn_{want}", {"entity_id": VAC_AUTO_EMPTY},
            f"자동 비움을 {'켜는' if want == 'on' else '끄는'} 명령을 보냈어요.")


def _vac_read():
    """GET only: (state dict, recent cleaning bool)."""
    st = {}
    for e in (VAC, VAC_BATTERY, VAC_STATION, VAC_ERROR, VAC_MOP, VAC_MODE, VAC_WATER, *VAC_LIFESPAN.values()):
        try:
            s = ha("GET", "/api/states/" + e)
        except urllib.error.HTTPError as ex:
            if ex.code != 404:
                raise
            st[e] = None
            continue
        st[e] = s["state"]
        if e == VAC:
            st["fan_speed"] = s.get("attributes", {}).get("fan_speed")
            st["rooms"] = s.get("attributes", {}).get("rooms")
    recent = False
    if st[VAC] == "docked":
        since = urllib.parse.quote((datetime.now(KST) - VAC_WASH_WINDOW).isoformat())
        recent = vac_recent_cleaning(ha(
            "GET", f"/api/history/period/{since}?filter_entity_id={VAC}&minimal_response&no_attributes"))
    return st, recent


def vacuum_status():
    """Read-only: GET only, never a service call."""
    return vacuum_text(*_vac_read())


def vac_history_text(hist, days, now):
    """Pure: HA history lists -> code-built job lines (no HA call)."""
    by = {}
    for series in hist:
        for x in series:
            by.setdefault(x.get("entity_id") or series[0].get("entity_id"), []).append(x)
    since = now - timedelta(days=days)

    def iso(s):
        try:
            d = datetime.fromisoformat(s)
        except (TypeError, ValueError):
            return None
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

    def val_at(eid, t):
        v = None
        for x in sorted(by.get(eid, []), key=lambda x: iso(x.get("last_changed")) or since):
            c = iso(x.get("last_changed"))
            if c is not None and c <= t:
                v = x.get("state")
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    # last_job event has no usable state in HA history; a job = total_cleanings increment (= job end),
    # start = first vacuum "cleaning" after the previous end, area/duration = peak of live sensors.
    tail = " (HA 기록 기준, 최대 10일까지 볼 수 있어요)"
    ser = lambda e: sorted(((iso(x.get("last_changed")), x.get("state")) for x in by.get(e, [])
                            if iso(x.get("last_changed"))), key=lambda p: p[0])
    ends, prev = [], None
    for t, v in ser(VAC_TOTAL):
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if prev is not None and v > prev and since <= t <= now:
            ends.append((t, int(v - prev)))
        prev = v
    cleans = [t for t, v in ser(VAC) if v == "cleaning"]
    if not ends:
        return f"최근 {days}일 청소 기록이 없어요{tail}."
    out = [f"최근 {days}일 청소 {sum(n for _, n in ends)}회{tail}"]
    last, rows = since, []
    for t, n in ends:
        st = next((c for c in cleans if last < c <= t), None)
        lo = st or t - timedelta(hours=3)
        peak = lambda e: max((float(v) for c, v in ser(e) if lo <= c <= t + VAC_HIST_LAG and _pct(v) is not None), default=None)
        a, m = peak(VAC_AREA), peak(VAC_DURATION)
        k = t.astimezone(KST)
        when = f"{_fmt(k)[:-6]} " + (f"{st.astimezone(KST).strftime('%H:%M')}~" if st else "") + k.strftime("%H:%M") + ("" if st else " 끝")
        rows.append(f"- {when}, 면적 {'확인 불가' if a is None else f'{int(a)}㎡'}, "
                   f"{'시간 확인 불가' if m is None else f'청소 {int(m)}분'}" + (f" ({n}회 합산)" if n > 1 else ""))
        last = t
    return "\n".join(out + rows[::-1])


def vacuum_history(days=None):
    """Read-only: one history GET, summary built by vac_history_text."""
    lo, hi, dflt = VAC_HIST_DAYS
    if days is None:
        days = dflt
    elif isinstance(days, str) and days.isdigit():
        days = int(days)
    if isinstance(days, bool) or not isinstance(days, int) or not lo <= days <= hi:
        return f"기간은 {lo}~{hi}일로 말해 주세요."
    now = datetime.now(KST)
    q = urllib.parse.quote
    ents = ",".join((VAC, VAC_AREA, VAC_DURATION, VAC_TOTAL))
    try:
        hist = ha("GET", f"/api/history/period/{q((now - timedelta(days=days)).isoformat())}"
                         f"?filter_entity_id={ents}&end_time={q(now.isoformat())}")
        return vac_history_text(hist, days, now)
    except (urllib.error.URLError, ValueError, KeyError):
        return "청소 이력을 읽지 못했어요. 잠시 뒤 다시 물어봐 주세요."


VAC_REQ = [0]  # last req_no that reached vacuum_action
VAC_DONE = {"start": "청소 시작 명령을 보냈어요.", "pause": "일시정지 명령을 보냈어요.",
            "stop": "정지 명령을 보냈어요.", "dock": "충전대 복귀 명령을 보냈어요.",
            "locate": "위치 찾기 명령을 보냈어요. 청소기에서 소리가 나요.", "resume": "재개 명령을 보냈어요."}


def vacuum_action(action, req_no):
    """One fixed HA vacuum service per call, only after vac_check/vac_cooldown pass."""
    if action not in VAC_SERVICE:
        return "허용되지 않은 청소기 동작"
    with LOCK:
        if VAC_REQ[0] == req_no:
            return "한 메시지에서는 청소기 명령을 한 번만 보내요."
        VAC_REQ[0] = req_no
    st, recent = _vac_read()
    reason = vac_check(action, st, recent)
    if reason:
        return reason
    now = time.monotonic()
    with LOCK:  # judge and record together so two requests cannot both pass
        reason = vac_cooldown(action, now)
        if reason:
            return reason
        VAC_LAST[action] = now
    try:
        ha("POST", f"/api/services/vacuum/{VAC_SERVICE[action]}", {"entity_id": VAC})
    except Exception:
        with LOCK:
            VAC_LAST.pop(action, None)
        raise
    return VAC_DONE[action] + " 반영은 '청소기 상태'로 확인하세요."


def _vac_once(req_no):
    with LOCK:
        if VAC_REQ[0] == req_no:
            return "한 메시지에서는 청소기 명령을 한 번만 보내요."
        VAC_REQ[0] = req_no
    return None


def _vac_send(key, path, body):
    """None = POST sent, str = cooldown refusal. A failed POST leaves no cooldown record."""
    now = time.monotonic()
    with LOCK:  # judge and record together so two requests cannot both pass
        reason = vac_cooldown(key, now)
        if reason:
            return reason
        VAC_LAST[key] = now
    try:
        ha("POST", path, body)
    except Exception:
        with LOCK:
            VAC_LAST.pop(key, None)
        raise
    return None


def _vac_get_extra(st, e):
    try:
        st[e] = ha("GET", "/api/states/" + e)["state"]
    except urllib.error.HTTPError as ex:
        if ex.code != 404:
            raise
        st[e] = None


def vacuum_set(setting, value, req_no):
    """One fixed HA service per call, only after vac_set_check/cooldown pass."""
    if setting not in VAC_SET_KO:
        return "허용되지 않은 청소기 설정"
    reason = _vac_once(req_no)
    if reason:
        return reason
    st, recent = _vac_read()
    if setting in ("clean_count", "volume"):
        _vac_get_extra(st, VAC_NUM_RANGE[setting][0])
    res = vac_set_check(setting, value, st, recent)
    if isinstance(res, str):
        return res
    path, body, text = res
    reason = _vac_send("set:" + json.dumps(body, sort_keys=True, ensure_ascii=False), path, body)
    return reason or text + " 반영은 '청소기 상태'로 확인하세요."


def vacuum_station(action, req_no):
    """One fixed HA switch/button call per call. wash_mop/dnd never touch HA (flags off)."""
    if action not in VAC_STATION_KO or action in ("wash_mop", "dnd"):
        return vac_station_check(action, {}, False)
    reason = _vac_once(req_no)
    if reason:
        return reason
    st, recent = _vac_read()
    if action.startswith("auto_empty"):
        _vac_get_extra(st, VAC_AUTO_EMPTY)
    res = vac_station_check(action, st, recent)
    if isinstance(res, str):
        return res
    path, body, text = res
    reason = _vac_send("station:" + action, path, body)
    return reason or text + " 반영은 '청소기 상태'로 확인하세요."


def vac_room_ids(labels, rooms_attr):
    """Labels -> int room ids from the vacuum rooms attribute, or a refusal str. Pure."""
    if not isinstance(labels, list) or not labels:
        return "어느 방을 청소할지 말해 주세요. " + VAC_ROOMS_OK
    ids = []
    for lb in labels:
        if lb not in VAC_ROOMS:
            return f"{josa(str(lb), '은는')} 지원하지 않는 방이에요. " + VAC_ROOMS_OK
        slug = VAC_ROOMS[lb]
        if not isinstance(rooms_attr, dict) or slug not in rooms_attr:
            keys = ", ".join(k or "(이름 없음)" for k in rooms_attr) if isinstance(rooms_attr, dict) else "없음"
            return f"지도에서 {lb} 방을 찾지 못해 명령을 보내지 않았어요. 현재 방 목록: {keys}"
        v = rooms_attr[slug]
        for x in (v if isinstance(v, list) else [v]):
            if type(x) is not int:
                return f"방 번호를 확인할 수 없어 {lb} 청소 명령을 보내지 않았어요."
            ids.append(x)
    return list(dict.fromkeys(ids))


def vacuum_clean(rooms, suction=None, work_mode=None, water=None, count=None, req_no=0):
    """Rooms by label: check -> settings -> wait -> one fixed spot_area. Refusals send nothing."""
    reason = _vac_once(req_no)
    if reason:
        return reason
    st, recent = _vac_read()
    ids = vac_room_ids(rooms, st.get("rooms"))
    if isinstance(ids, str):
        return ids
    if count is None:
        count = 1
    elif type(count) is str and count.isdigit():
        count = int(count)
    if type(count) is not int or not 1 <= count <= 2:
        return "청소 횟수는 1~2로 말해 주세요."
    chk = dict(st)
    key = work_mode if work_mode in VAC_MODE_KO else next((k for k, x in VAC_MODE_KO.items() if x == work_mode), None)
    if key:
        chk[VAC_MODE] = key  # 요청 모드 기준으로 걸레 점검
    reason = vac_check("start", chk, recent)
    if reason:
        return reason
    sends, changed = [], []
    for setting, value in (("suction", suction), ("work_mode", work_mode), ("water", water)):
        if value is None:
            continue
        res = vac_set_check(setting, value, st, recent)
        if isinstance(res, str):
            if res.startswith("이미"):  # vac_set_check의 같은 값 판정: 건너뜀
                continue
            return res
        sends.append(res[:2])
        changed.append((setting, value, res[2]))
    labels = ", ".join(dict.fromkeys(rooms))
    ckey = "clean:" + json.dumps([ids, count, suction, work_mode, water], ensure_ascii=False)
    now = time.monotonic()
    with LOCK:  # judge and record together so two requests cannot both pass
        reason = vac_cooldown(ckey, now)
        if reason:
            return reason
        VAC_LAST[ckey] = now
    try:
        for path, body in sends:
            ha("POST", path, body)
        if sends:
            time.sleep(VAC_SETTLE)
        ha("POST", "/api/services/vacuum/send_command",
           {"entity_id": VAC, "command": "spot_area", "params": {"rooms": ids, "cleanings": count}})
    except Exception:
        with LOCK:
            VAC_LAST.pop(ckey, None)
        raise
    out = f"{labels} 청소 명령을 보냈어요({count}회)."
    if changed:
        shown = []
        for setting, value, _ in changed:
            v = str(value)
            if setting == "suction":
                v = VAC_FAN_KO.get(v, v)
            elif setting == "work_mode":
                v = VAC_MODE_KO.get(v, v)
            shown.append(f"{VAC_SET_KO[setting]} {v}")
        out += " 먼저 바꾼 설정: " + ", ".join(shown) + "."
        out += "".join(VAC_SET_NOTE[s] for s, _, _ in changed if s in VAC_SET_NOTE)
    return out + " 실제로 시작했는지는 '청소기 상태'로 확인하세요."


def outside():
    """Current outdoor values; a broken source must not break the rest of get_status."""
    out = {"날씨": "값 없음", "온도(°C)": "값 없음", "PM2.5(µg/m³)": "값 없음"}
    try:
        w = ha("GET", "/api/states/weather.jib")
        out["날씨"] = WEATHER_KO.get(w["state"], "값 없음")
        if w["attributes"].get("temperature") is not None:
            out["온도(°C)"] = w["attributes"]["temperature"]
    except Exception as e:
        print("outside weather", type(e).__name__, flush=True)
    try:
        v = float(ha("GET", "/api/states/sensor.outdoor_pm25")["state"])
        out["PM2.5(µg/m³)"] = round(v)
        out["PM2.5 등급"] = "좋음" if v <= 15 else "보통" if v <= 35 else "나쁨" if v <= 75 else "매우 나쁨"
    except Exception as e:  # "unknown" when AirKorea has been silent for 3 h
        print("outside pm25", type(e).__name__, flush=True)
    return out


COST_KEYS = ("status", "used", "tier", "forecast", "forecast_tier", "bill")  # sensor.elec_*
COST_FAIL = "전기요금 값을 읽지 못했어요."


def cost_text(values):
    """Pure: {key in COST_KEYS: HA state dict} -> the whole answer. Nothing is recalculated here
    except rounding the bill to 100 won, same as cost_view in dash/server.py."""
    status = values["status"].get("state")
    if status == "no_data":
        return "전기 사용 기록이 부족해서 이번 기간 전기요금은 계산할 수 없어요."
    if status == "input":
        return "전기 검침일이나 계약 같은 설정값이 없어서 전기요금을 계산할 수 없어요."
    if status not in ("ok", "early"):
        return COST_FAIL
    a = values["status"].get("attributes") or {}
    ft = values["forecast_tier"].get("attributes") or {}

    def val(key):
        try:
            v = float(values[key].get("state"))
        except (TypeError, ValueError):
            return None
        return v if math.isfinite(v) else None

    def day(iso):
        try:
            d = datetime.strptime(str(iso)[:10], "%Y-%m-%d")
        except ValueError:
            return None
        return f"{d.month}월 {d.day}일"

    head = []
    if a.get("contract") in ("고압", "저압"):
        head.append(a["contract"] + " 기준")
    start, end = day(a.get("period_start")), day(a.get("period_end"))
    if start and end:
        head.append(f"{start}~{end}")
    out = "전기요금 추정" + (f"({', '.join(head)})" if head else "") + ": "
    used, tier = val("used"), val("tier")
    so_far = None if used is None or tier is None else f"지금까지 {used:.1f}kWh({int(tier)}단계)"
    if status == "early":
        out += (so_far or "아직 집계된 사용량이 없어요") + ". 예상 사용량과 요금은 기간 시작 72시간 뒤부터 나와요."
    else:
        fc, ftier, bill = val("forecast"), val("forecast_tier"), val("bill")
        if so_far is None or fc is None or ftier is None or bill is None:
            return COST_FAIL
        won = (int(bill) + 50) // 100 * 100
        out += f"{so_far}, 예상 {int(fc)}kWh({int(ftier)}단계), 예상 요금 약 {won:,}원."
        cross = day(ft.get("cross_date"))
        if cross:  # same choice as "target" in energy_cost.yaml: alert_tier if it is a rise, else the forecast
            alert = int(ft.get("alert_tier") or 0)
            out += f" {cross}쯤 {alert if alert > tier else int(ftier)}단계."
    if a.get("rates_ok") is False:
        out += " 연료비 단가 확인이 필요해요."
    return out + " TV 수신료와 공동전기료 제외"


def energy_cost():
    """Read-only: GET only, never a service call."""
    try:
        return cost_text({k: ha("GET", "/api/states/sensor.elec_" + k) for k in COST_KEYS})
    except Exception as e:  # package not loaded (404), HA down
        print("energy_cost", type(e).__name__, flush=True)
        return COST_FAIL


def run_tool(name, a, req_no=0):
    if name == "get_status":
        out = {}
        for label, e in STATUS.items():
            s = ha("GET", "/api/states/" + e)
            out[label] = {"상태": KO.get(s["state"], s["state"]),
                          **{ATTR_KO[k]: v for k, v in s["attributes"].items() if k in ATTR_KO}}
        out["바깥"] = outside()
        return out
    if name == "set_light":
        e = LIGHTS[a["name"]]
        want = "on" if a["on"] else "off"
        if ha("GET", "/api/states/" + e)["state"] == want:
            return "이미 그 상태"
        queue_cmd("switch.turn_on" if a["on"] else "switch.turn_off", e)
        return QUEUED
    if name == "set_brightness":
        lv = max(1, min(5, int(a["level"])))
        if ha("GET", "/api/states/switch.geosildeung")["state"] != "on":
            return "거실등이 꺼져 있어 밝기를 바꾸지 않음. 먼저 켜야 함"
        if float(ha("GET", "/api/states/" + DIMMER)["state"]) == lv:
            return "이미 그 상태"
        queue_cmd("number.set_value", DIMMER, {"value": lv})
        return QUEUED
    if name == "set_vent":
        pct = VENT[a["speed"]]
        s = ha("GET", "/api/states/fan.hwangi01")
        if pct is None:
            if s["state"] == "off":
                return "이미 그 상태"
            queue_cmd("fan.turn_off", "fan.hwangi01")
        else:
            shown = 67 if pct == 66 else pct  # integration reports speed 2 as 67
            if s["state"] == "on" and s["attributes"].get("percentage") == shown:
                return "이미 그 상태"
            queue_cmd("fan.set_percentage", "fan.hwangi01", {"percentage": pct})
        return QUEUED
    if name == "set_purifier":
        # LG purifier is not COMMAX: outside the queue
        ha("POST", "/api/services/select/select_option",
           {"entity_id": "select.cimsil_gonggiceongjeonggi_speed", "option": a["speed"]})
        return "명령 전송"
    if name == "set_heating":
        t = max(15, min(26, int(a["temperature"])))
        # script.heat_set checks the cloud value after 5 min and alerts on mismatch
        ha("POST", "/api/services/script/turn_on", {
            "entity_id": "script.heat_set",
            "variables": {"targets": [[ROOMS[a["room"]], t]], "label": "대화"}})
        return f"{a['room']} {t}도 전송, 반영 5분 안팎"
    if name == "vacuum_status":
        return vacuum_status()
    if name == "vacuum_action":
        return vacuum_action(a.get("action"), req_no)
    if name == "vacuum_set":
        return vacuum_set(a.get("setting"), a.get("value"), req_no)
    if name == "vacuum_station":
        return vacuum_station(a.get("action"), req_no)
    if name == "vacuum_clean":
        return vacuum_clean(a.get("rooms"), a.get("suction"), a.get("work_mode"), a.get("water"), a.get("count"), req_no)
    if name == "vacuum_history":
        return vacuum_history(a.get("days"))
    if name == "energy_cost":
        return energy_cost()
    if name == "away_draft":
        try:
            return away_draft_logic(a.get("start"), a.get("end"), datetime.now(KST), req_no)
        except ValueError as e:
            return f"초안 실패: {e}"
    if name == "away_change":
        try:
            return away_change_logic(a.get("delay_minutes"), a.get("end"), away_read(), datetime.now(KST), req_no)
        except (ValueError, TypeError, OverflowError) as e:
            return f"초안 실패: {e}"
    if name == "away_confirm":
        return away_confirm(req_no)
    if name == "away_cancel":
        return away_cancel()
    return "허용되지 않은 도구"


def llm(messages):
    key = os.environ["NVIDIA_API_KEY"]
    for i, model in enumerate(MODELS):
        body = {"model": model, "messages": messages, "tools": TOOLS, "max_tokens": 2000}
        req = urllib.request.Request(
            LLM_URL, data=json.dumps(body).encode(), method="POST",
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=25) as r:  # 3 rounds x 2 models x 25 s = HA 150 s
                return json.load(r)["choices"][0]["message"]
        except Exception as e:  # HTTPError(429/5xx), timeout, network
            if i == len(MODELS) - 1:
                raise
            print("FALLBACK", model, "->", MODELS[i + 1], e, flush=True)


def chat(text):
    now = datetime.now(KST)
    with LOCK:
        REQ[0] += 1
        req_no = REQ[0]
    system = SYSTEM + f" 현재: {now.strftime('%Y-%m-%d')}({WEEKDAY[now.weekday()]}) {now.strftime('%H:%M')} KST"
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": text}]
    for _ in range(MAX_ROUNDS):
        m = llm(msgs)
        calls = m.get("tool_calls") or []
        if not calls:
            return (m.get("content") or "").strip() or "답이 비었습니다."
        msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
        for c in calls:
            fn = c["function"]
            try:
                res = run_tool(fn["name"], json.loads(fn.get("arguments") or "{}"), req_no)
            except Exception as e:  # report to the model, never crash the relay
                res = f"실패: {e}"
            print("TOOL", fn["name"], fn.get("arguments"), "->", res, flush=True)
            # away replies go out verbatim: the LLM paraphrase hid the real
            # weekday of a mistyped date (12-20 said "토요일", is Sunday)
            # vacuum_status too: code-built text, the LLM must not invent values
            # vacuum_action too: the robot's answer is the code's sentence as is
            # vacuum_set: settings answer is code text incl. automation override note
            # vacuum_history too: history lines are code-built, the LLM must not invent jobs
            # energy_cost too: the amounts must match the dashboard
            if fn["name"].startswith("away_") or fn["name"] in ("vacuum_status", "vacuum_action", "vacuum_set", "vacuum_station", "vacuum_clean", "vacuum_history", "energy_cost"):
                return res
            msgs.append({"role": "tool", "tool_call_id": c["id"],
                         "content": json.dumps(res, ensure_ascii=False)})
    return "처리 단계가 너무 많아 중단했습니다."


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            text = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["text"]
            reply = chat(text[:500])
        except Exception as e:
            reply = f"오류: {e}"
        out = json.dumps({"reply": reply}, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(out)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8099), H).serve_forever()
