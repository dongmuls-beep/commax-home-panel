# 코맥스 월패드 아파트용 Home Assistant 구성

코맥스(COMMAX) IoT 월패드가 있는 한국 아파트를 기준으로 만든 Home Assistant 설정과 웹 대시보드입니다. 난방, 환기, 공기질, 검침, 공기청정기, 로봇청소기를 한곳에서 보고 제어합니다.

> **English:** Built for Korean apartments with a COMMAX wall pad (ondol floor heating, built-in ventilation, AirKorea air data, Korean UI). If you live elsewhere, please adapt the entities, thresholds, schedule and data sources yourself. No support is provided.

## 주의

- COMMAX, LG, 에어코리아와 무관한 **비공식** 프로젝트입니다. 서비스 약관은 직접 확인하세요. 계정 제한이나 오작동의 책임은 사용자에게 있습니다.
- 클라우드 조회 간격을 60초보다 짧게 줄이지 마세요.
- HA와 대시보드 포트를 인터넷에 공개하지 마세요. 대시보드에는 로그인이 없고 기기 제어가 됩니다.
- 가스 밸브와 도어락 제어는 일부러 넣지 않았습니다.
- 시간표와 기준값은 예시입니다. 집에 맞게 바꾸세요.

## 구성

| 경로 | 내용 |
|---|---|
| `docker-compose.yml` | Home Assistant, Mosquitto, 텔레그램 챗봇, 대시보드 |
| `ha-config/packages/auto_vent.yaml` | CO2, PM2.5, 바깥 공기에 따른 환기와 기본 환기 |
| `ha-config/packages/routines.yaml` | 겨울 난방 시간표, 외출 난방 |
| `ha-config/packages/purifier.yaml` | LG 공기청정기 속도와 전원 |
| `ha-config/packages/vacuum.yaml` | 에코백스 로봇청소기 일정 |
| `ha-config/packages/phase2_data.yaml` | 검침 센서와 연결 끊김 감지 |
| `ha-config/packages/telegram*.yaml` | 알림과 챗봇 연결 |
| `dash/` | 웹 대시보드 (Python 표준 라이브러리만 사용) |
| `relay/` | 텔레그램 문장을 허용 목록 안의 동작으로 바꾸는 챗봇 |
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

없는 기기의 패키지 파일은 지우세요.

## 엔티티 이름 맞추기

기기 이름은 집마다 다릅니다. 예를 들어 `climate.geosil`(거실), `climate.cimsil1`(침실1), `fan.hwangi01`(환기), `weather.jib`(날씨)을 쓰니, HA에서 내 엔티티 이름을 확인해 `ha-config`, `dash`, `relay`에서 함께 바꾸세요. 난방 시간표를 바꾸면 `dash/server.py`의 `SLOTS_WEEKDAY`도 같이 바꿔야 합니다.

## 테스트

```bash
python dash/test_server.py
pip install jinja2 pyyaml
python tests/test_vent_level.py
```

## 라이선스

MIT. `patches/`는 [yoonpooh/homeassistant-commax-iot](https://github.com/yoonpooh/homeassistant-commax-iot)(MIT)의 코드를 일부 포함합니다. `dash/vendor/`의 라이브러리는 각자의 라이선스를 따릅니다.
