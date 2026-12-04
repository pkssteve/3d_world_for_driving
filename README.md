# 서울 자율주행 시험 환경

상암 DMC 일대 약 1.015㎢의 도로, 건물, 보행로와 교통 시설을 CARLA 0.9.15에서
쓸 수 있는 형태로 제작합니다. OpenDRIVE는 도로와 차로 연결을, Blender에서
내보내는 FBX와 GLB는 도로 표면·보행로·건물 등의 메시를 담습니다.

## 마포구 전체 환경

공통 좌표에서 마포구 행정경계 전체를 타일로 만들고, 타일 사이의 도로 연결은
하나의 OpenDRIVE에 유지합니다. 서울시 신호등 부착대와 보행 시설 좌표를
선택적으로 반영할 수 있습니다. [마포구 제작과 검증](docs/mapo-district.md)

## 지도 제작

Linux x86_64의 Python 3.10 환경에 의존성을 설치합니다. 메시를 내보내려면
Blender가 필요합니다. 서울 열린데이터광장에서 신호등 부착대 CSV와
횡단보도·보행등 XLSX를 받아 각각 아래 경로에 둡니다.
횡단보도 원본 좌표에는 파일럿에서 EPSG:5186을 적용했습니다.
[신호등 부착대 CSV](https://data.seoul.go.kr/dataList/OA-15546/A/1/datasetView.do) · [횡단보도 및 보행등 XLSX](https://data.seoul.go.kr/dataList/OA-22364/F/1/datasetView.do)

```bash
python3.10 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
mkdir -p inputs
python scripts/seoul/build-pilot.py --osm data/sangam.osm \
  --signals inputs/signals.csv --crossings inputs/crossings.xlsx \
  --crossing-crs EPSG:5186 --output out/base
python scripts/seoul/attach-signals.py --xodr out/base/SangamDMC.xodr \
  --manifest out/base/manifest.json --mounts out/base/seoul_signal_mounts.geojson \
  --output out/traffic/SangamDMC.xodr --plan out/traffic/signal-plan.json
blender --background --threads 1 --python-exit-code 1 \
  --python scripts/seoul/export-assets.py -- --mesh out/base/mesh.json \
  --output out/export --omit-class TrafficLight --omit-class SignalLens
python scripts/seoul/stage-unreal-pilot.py --mesh out/export/SangamDMC.fbx \
  --xodr out/traffic/SangamDMC.xodr --output out/import/SangamDMC
python scripts/seoul/export-pedestrian-mesh.py --mesh out/base/mesh.json \
  --osm data/sangam.osm --manifest out/base/manifest.json --output out/nav/SangamDMC.obj
```

좌표 단위는 미터입니다. 원본 메시의 X는 동쪽, Y는 북쪽, Z는 위쪽입니다.
지도 원점은 경도 126.88925°, 위도 37.57930°입니다. 동적 신호의 진입 차로는
서울시 부착대 위치에서 추정하고, 신호 순서는 시뮬레이터 설정을 사용합니다.

## CARLA에서 검증

OpenDRIVE 도로망만 검사하려면 CARLA 서버를 준비하고 다음을 실행합니다.

```bash
python scripts/seoul/smoke-pilot.py --port 2000 --xodr out/traffic/SangamDMC.xodr \
  --signal-plan out/traffic/signal-plan.json --output out/traffic/smoke.json
```

전체 3D 장면은 CARLA 0.9.15 소스 루트에
`scripts/seoul/carla-0.9.15-sangam-asset-tags.patch`를 적용하고,
`out/import/SangamDMC`를 CARLA의 `Import/`로 옮겨 `make import`합니다.
보행자 경로가 필요하면 RecastBuilder로 OBJ를 구워 생성한
`SangamDMC.bin`을 맵의 `Nav/`에 둡니다. 설치된 지도는
`smoke-pilot.py --map-name SangamDMC --check-pedestrian-nav`로 시험합니다.
[CARLA 사용자 지도 가이드](https://carla.readthedocs.io/en/0.9.15/tuto_M_custom_map_overview/)

기존 OpenDRIVE 시험에서 신호 24개와 교차로 신호 그룹 7개의 상태 전환 및
보행자의 횡단보도 통과를 확인했습니다. Blender에서 재가져온 FBX의
도로 표면 표본 22,539개에서는 수정 후 누락과 아래쪽을 향한 표본이 각각
0개였습니다. Unreal에서 컴파일한 전체 FBX 장면의 통합 주행은 별도로
검증해야 합니다. [도로 표면 검증 결과](docs/road-surface-audit.json)

## 차량 물리와 조작

`seoul_driving_env`는 CARLA에서 수동 주행과 모델 주행에 같은 차량, 카메라,
조향·엑셀·브레이크 적용 경로를 제공합니다. 전기모터, 회생제동,
타이어·브레이크 열, 배터리·냉난방과 등화 상태도 이 패키지에서 계산합니다.
CARLA 0.9.15 서버가 실행 중일 때 환경 저장소에서 다음과 같이 수동 주행을 시작합니다.

```bash
python -m pip install -e '.[carla]'
python -m seoul_driving_env.manual --town Town04 --carla-port 2000 --output out/manual-01
```

같은 머신에서 `http://127.0.0.1:8765`를 열고 W/A/S/D 또는 화면 버튼을 사용합니다.
운전석에서 녹화를 켜면 관측, 사람이 요청한 조작과 차량 물리 상태를 동일한
시뮬레이션 틱에 맞춰 저장합니다. 이 콘솔은 CARLA에서 실행합니다.
소프트웨어 렌더링 환경에서는 `--camera-every 14`로 완전한 카메라 세트 사이의
간격을 늘릴 수 있습니다. 조작과 차량 물리 상태는 계속 매 틱 저장됩니다.
[녹화 형식과 전기차 검증](docs/vehicle-simulation.md)

주행 정책, 학습용 보상과 교사, 카메라 기반 3D 재구성은 모델 저장소에서 관리합니다.
[auto_driving](https://github.com/pkssteve/auto_driving)

## 데이터 출처

`data/sangam.osm`의 도로 및 건물 데이터는 © OpenStreetMap contributors이며
Open Database License 1.0(ODbL)로 제공됩니다. 서울시 시설 원본은
위의 공식 다운로드 경로에서 제공합니다.
[OpenStreetMap 저작권 및 출처 표시](https://www.openstreetmap.org/copyright) · [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/)
