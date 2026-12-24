# 코맥스 월패드 아파트용 Home Assistant 구성

**한국어** | [English](README.en.md)

코맥스(COMMAX) IoT 월패드가 있는 한국 아파트를 기준으로 만든 Home Assistant 설정과 웹 대시보드입니다. 난방, 환기, 공기질, 검침, 공기청정기, 로봇청소기를 한곳에서 보고 제어합니다.

## 화면

아래 화면은 모두 **예시 데이터**입니다. 실제 집의 기록이 아닙니다.

![온도, 공기, 난방 시간표를 보여주는 대시보드](docs/desktop-light.png)

공기질과 환기, 공기청정기 가동을 한 그래프에서 비교합니다.

![CO2와 PM2.5, 기기 가동 그래프](docs/air-chart.png)

| 다크 모드 | 휴대폰 |
|---|---|
| <img src="docs/desktop-dark.png" width="560" alt="다크 모드 대시보드"> | <img src="docs/mobile.png" width="220" alt="휴대폰 대시보드"> |

HA 없이 같은 화면을 보려면 `python dash/server.py --mock`을 실행하고 `http://127.0.0.1:8090`을 엽니다.

## 쓰면 좋은 점

- **한 화면에서 확인:** 월패드 앱, 공기청정기 앱, 청소기 앱을 따로 열지 않아도 됩니다.
- **공기에 맞춘 환기:** CO2가 오르면 환기를 켜고 단계를 올립니다. 공기가 좋아지면 끕니다.
- **바깥 먼지 고려:** 바깥 PM2.5가 높으면 정기 환기와 먼지 때문에 켜는 환기를 막습니다. CO2가 높을 때는 환기합니다.
- **켜 둔 환기 자동 끄기:** 월패드에서 켜고 잊은 환기는 공기가 깨끗하면 1시간 뒤 끕니다.
- **시간대별 난방:** 기상, 외출, 귀가, 취침에 맞춰 설정 온도를 바꿉니다. 꺼 둔 방은 켜지 않습니다.
- **AI 비서로 제어:** 쓰는 AI 비서에게 "거실 청소해줘", "내일부터 일요일까지 집 비워"라고 말해 제어합니다. [연결 방법](docs/ai-assistant.md)
- **긴 외출 대비:** 외출 중 온도를 낮추고 돌아오기 전에 예열합니다. 실내가 너무 차가워지면 온도를 올립니다.
- **원인이 남는 기록:** 언제 무엇이 바뀌었는지, 자동화인지 월패드인지 볼 수 있습니다. 1시간 단위 통계는 계속 보관합니다.
- **실패 알림:** 명령이 반영되지 않거나 COMMAX 연결이 끊기면 텔레그램으로 알려줍니다.

### 실제로 확인한 효과

한 집에서 환기 기준을 조정하고 유지 시간을 5분에서 20분으로 늘린 뒤, 환기가 켜지는 횟수가 **하루 약 12번에서 1~2번**으로 줄었습니다. 조정 전 약 1주와 조정 후 약 3주를 비교한 값입니다. 날씨와 생활 차이는 보정하지 않았고, 지금 들어 있는 기준은 그 뒤에 한 번 더 바꾼 것입니다.

난방비나 전기 요금이 얼마나 줄어드는지는 **측정하지 않았습니다.**

## 주의

- COMMAX, LG, 에어코리아와 무관한 **비공식** 프로젝트입니다. 서비스 약관은 직접 확인하세요. 계정 제한이나 오작동의 책임은 사용자에게 있습니다.
- 클라우드 조회 간격을 60초보다 짧게 줄이지 마세요.
- HA와 대시보드 포트를 인터넷에 공개하지 마세요. 대시보드에는 로그인이 없고 기기 제어가 됩니다.
- 가스 밸브와 도어락 제어는 일부러 넣지 않았습니다.
- 시간표와 기준값은 예시입니다. 집에 맞게 바꾸세요.

## 구성

| 경로 | 내용 |
|---|---|
| `docker-compose.yml` | Home Assistant, Mosquitto, 텔레그램 챗봇, 대시보드, AI 비서 연결 |
| `ha-config/packages/auto_vent.yaml` | CO2, PM2.5, 바깥 공기에 따른 환기와 기본 환기 |
| `ha-config/packages/routines.yaml` | 겨울 난방 시간표, 외출 난방 |
| `ha-config/packages/preheat.yaml` | 귀가 예열 시작 시각 계산(자동 적용은 기본 꺼짐) |
| `ha-config/packages/leak.yaml` | 물이 오래 흐르거나 외출 중 흐르면 알림 |
| `ha-config/packages/appliance.yaml` | 세탁기, 식기세척기 등 완료 알림 |
| `ha-config/packages/energy_cost.yaml` | 전기요금과 누진 단계 예상(주택용 요금표 기준 추정) |
| `ha-config/packages/weekly_report.yaml` | 월요일 아침 주간 리포트 |
| `ha-config/packages/purifier.yaml` | LG 공기청정기 속도와 전원 |
| `ha-config/packages/vacuum.yaml` | 에코백스 로봇청소기 일정 |
| `ha-config/packages/phase2_data.yaml` | 검침 센서와 연결 끊김 감지 |
| `ha-config/packages/telegram*.yaml` | 알림과 챗봇 연결 |
| `dash/` | 웹 대시보드 (Python 표준 라이브러리만 사용) |
| `relay/relay.py` | 텔레그램 문장을 허용 목록 안의 동작으로 바꾸는 챗봇 |
| `relay/mcp_server.py` | AI 비서가 같은 동작을 부르는 MCP 서버 |
| `patches/` | `commax_iot` 통합용 패치 (환기 수동 단계, 조명 밝기) |
| `scripts/` | 제어 기록 저장, 기기 목록 익명화 |

## 설치

1. 서버의 `~/homeassistant`에 이 저장소를 받습니다.
2. [yoonpooh/homeassistant-commax-iot](https://github.com/yoonpooh/homeassistant-commax-iot)를 받아 `custom_components/commax_iot`를 `ha-config/custom_components/`에 넣습니다. 패치는 커밋 `3f7c8dd` 기준입니다.
   ```bash
   cd ~/homeassistant/ha-config
   patch -p0 < ../patches/commax-fan-manual.patch
   patch -p0 < ../patches/commax-dimmer-number.patch
   ```
3. `ha-config/secrets.example.yaml`을 `secrets.yaml`로 복사하고 [공공데이터포털](https://www.data.go.kr) 에어코리아 키를 넣습니다. 콜론 뒤에 띄어쓰기가 있어야 합니다.
4. `auto_vent.yaml`의 `stationName`을 가까운 측정소로 바꿉니다.
5. `docker compose up -d homeassistant mosquitto`로 켜고, HA 화면에서 COMMAX와 쓰는 기기 통합을 추가합니다.
6. HA 장기 토큰을 `~/.ha_token`에 저장하고 `chmod 600 ~/.ha_token`을 실행합니다.
7. `bash scripts/control-log.sh`를 한 번 실행한 뒤 `docker compose up -d dash`로 대시보드를 켭니다. 기본 주소는 서버 안에서만 열리는 `127.0.0.1:8090`입니다. VPN 주소로 열려면 `.env`에 `DASH_BIND`를 적습니다.
8. 챗봇을 쓰려면 `relay/relay.env.example`을 `relay.env`로 복사해 NVIDIA API 키를 넣고 `exaone-relay`를 켭니다.
9. AI 비서로 제어하려면 [AI 비서 연결](docs/ai-assistant.md)을 따라 `ai-mcp`를 켭니다. 허용한 기기만 접속할 수 있습니다.

없는 기기의 패키지 파일은 지우세요.

## 엔티티 이름 맞추기

기기 이름은 집마다 다릅니다. 예를 들어 `climate.geosil`(거실), `climate.cimsil1`(침실1), `fan.hwangi01`(환기), `weather.jib`(날씨)을 쓰니, HA에서 내 엔티티 이름을 확인해 `ha-config`, `dash`, `relay`에서 함께 바꾸세요. 난방 시간표를 바꾸면 `dash/server.py`의 `SLOTS_WEEKDAY`도 같이 바꿔야 합니다.

## 테스트

```bash
python dash/test_server.py
pip install jinja2 pyyaml
python tests/test_vent_level.py
cd relay && python test_away.py && python test_mcp.py
```

## 라이선스

MIT. `patches/`는 [yoonpooh/homeassistant-commax-iot](https://github.com/yoonpooh/homeassistant-commax-iot)(MIT)의 코드를 일부 포함합니다. `dash/vendor/`의 라이브러리는 각자의 라이선스를 따릅니다.
