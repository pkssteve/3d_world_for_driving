# 마포구 전체 주행 환경

상암 DMC 파일럿과 같은 좌표 원점을 사용해 마포구 전체의 도로망과 3D 메시를 생성합니다.
메시는 경도·위도 좌표를 미터로 투영한 뒤 행정경계에서 자릅니다. OpenDRIVE는 경계를
오가는 도로를 연결하기 위해 경계 주변 도로도 포함합니다. 전체 구역의 파일럿 경계는
[OpenStreetMap의 마포구 관계 2419949](https://www.openstreetmap.org/relation/2419949)이며,
미터로 투영한 면적은 23.916㎢입니다. 서울시가 게시한 마포구의 면적은 23.85㎢입니다.
[서울시 자치구 소개](https://world.seoul.go.kr/city-hall/organization-chart/5-districts/)

| 파일 | 내용 |
| --- | --- |
| `MapoGu.xodr` | 도로, 차선, 교차로 연결, OSM 기반 시뮬레이션 신호 |
| `tiles/tile_*.glb` | 지면·도로·보행로·건물·식생·수면을 담은 600m 격자 메시 |
| `manifest.json` | 좌표 원점, 타일별 면적과 메시 수, 데이터 출처, 시·구 시설 반영 범위 |
| `validation.json` | 메시 방향·면적과 CARLA가 읽은 OpenDRIVE 연결 검증 |
| `road-surface-audit.json` | CARLA 차로 중심 표본과 GLB 도로 표면의 수평·높이 정합도 |
| `overview.png` | Blender에서 렌더링한 구 전체 조감도 |

OpenDRIVE는 X가 동쪽, Y가 남쪽, Z가 위쪽입니다. GLB는 X가 동쪽, Y가 위쪽,
Z가 남쪽입니다. 두 파일의 지리 원점은 경도 126.88925°, 위도 37.57930°입니다.
건물 높이는 OSM 높이 태그와 층수를 우선 사용하고, 나머지에는 기본 높이를 적용합니다.
지면은 평면으로 두고 고가·지하도로의 상대 높이는 OSM 도로 층 속성을 사용합니다.

## 마포구 빌드 결과

2026-12-01T20:58:13Z Geofabrik 스냅샷으로 23.9164㎢를 덮는 94개 타일을
생성했습니다. 건물 외형 18,001개와 OSM 보행로 2,374개, 횡단보도 234개가
포함됩니다. 서울시 위치를 사용한 신호등 부착대 1,441개와 보행등 1,147개도
표현했습니다. 1,243,461개 삼각형을 검사한 결과, 첫 빌드의 뒤집힌 표면 80개와
면적이 0에 가까운 삼각형 24개를 수정해 두 유형 모두 0개였습니다. 지면과 수면의
합산 면적이 타일 면적과 가장 크게 차이 난 경우는 0.116㎡였습니다. FBX를
다시 읽어 발견한 중복 삼각형 1,334개를 제거한 뒤 GLB와 FBX는 각각 고유 삼각형
1,242,127개를 포함했습니다. 재가져온 FBX와 GLB의 경계 좌표 차이는 0.663mm 이내였습니다.

CARLA가 맵을 읽어 도로망 연결 48,606개를 확인했습니다. 양 끝이 마포구 안에 있는
연결 41,599개 중 2,485개가 600m 타일 경계를 넘었습니다. 5m 간격의 차로 중심
표본 190,543개 중 186,797개(98.03%)가 GLB 도로 표면에 놓였습니다. 표면이
누락된 표본은 3,746개였고, 표면에 놓인 표본 가운데 높이 차가 25cm를 넘는 것은
42개였습니다. 정합된 표본의 높이 차 95백분위수는 약 0.38mm였습니다.

상암 DMC부터 공덕까지 포함하는 다섯 경로의 방향 연결을 CARLA 지도 그래프에서
확인했습니다. 이 경로들에서 CARLA 0.9.15의 기본 회전 지시 계산은 방향 벡터가
없는 교차로 연결을 만나 실패했습니다. 연결 경로의 기점과 종점은 도로 세그먼트
단위입니다. 지도에서 차량이 실제로 주행하는 검증은 Unreal 맵 패키징 후에 진행합니다.

## 데이터를 준비하고 생성하기

Linux x86_64의 Python 3.10, CARLA 0.9.15, 독립 실행형 SUMO `netconvert`,
Blender에서 실행합니다. 마포구 전역의 OpenDRIVE는 SUMO 1.28.0으로 변환합니다.
[Geofabrik의 대한민국 OSM 추출 파일](https://download.geofabrik.de/asia/south-korea.html)

```bash
python3.10 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt 'osmium>=4.2,<5' 'eclipse-sumo==1.28.0'
mkdir -p inputs out
curl --fail --location https://download.geofabrik.de/asia/south-korea-latest.osm.pbf \
  -o inputs/south-korea-latest.osm.pbf
curl --fail --location https://download.geofabrik.de/asia/south-korea-latest.osm.pbf.md5 \
  -o inputs/south-korea-latest.osm.pbf.md5
(cd inputs && md5sum -c south-korea-latest.osm.pbf.md5)
python scripts/seoul/extract-mapo.py --input inputs/south-korea-latest.osm.pbf \
  --boundary data/mapo-boundary.geojson --output out/mapo.osm.gz
python scripts/seoul/build-mapo.py --osm out/mapo.osm.gz --boundary data/mapo-boundary.geojson \
  --source-metadata out/mapo.osm.gz.json --netconvert "$(command -v netconvert)" --output out/mapo
python scripts/seoul/validate-mapo.py --district out/mapo --boundary data/mapo-boundary.geojson \
  --report out/mapo/validation.json
python scripts/seoul/audit-mapo-roads.py --district out/mapo --boundary data/mapo-boundary.geojson \
  --report out/mapo/road-surface-audit.json
```

도형만 점검할 때는 `validate-mapo.py --meshes-only`를 사용합니다. 같은 좌표와
도로망에서 타일을 다시 만들 때는 `build-mapo.py --existing-opendrive out/mapo/MapoGu.xodr`를
사용해 변환을 생략할 수 있습니다.

서울시 신호등 부착대와 횡단보도·보행등 좌표를 추가할 수 있습니다. 부착대와 보행등은
간단한 3D 실루엣으로 표현하고, 횡단보도 중심은 시설 정합도 점검에 사용합니다.
횡단보도 표면 형태는 OSM 선형을 따릅니다. 신호의 진행 순서와 시간은 시뮬레이터에서
설정합니다.
[신호등 부착대 CSV](https://data.seoul.go.kr/dataList/OA-15546/A/1/datasetView.do) ·
[횡단보도 및 보행등 XLSX](https://data.seoul.go.kr/dataList/OA-22364/F/1/datasetView.do)

```bash
python scripts/seoul/extract-mapo-facilities.py --boundary data/mapo-boundary.geojson \
  --signals inputs/signals.csv --crossings inputs/crossings.xlsx --crossing-crs EPSG:5186 \
  --output out/mapo-facilities.json
python scripts/seoul/build-mapo.py --osm out/mapo.osm.gz --boundary data/mapo-boundary.geojson \
  --source-metadata out/mapo.osm.gz.json --facilities out/mapo-facilities.json \
  --netconvert "$(command -v netconvert)" --output out/mapo-city
```

## Unreal과 CARLA에서 열기

```bash
blender --background --threads 2 --python-exit-code 1 --python scripts/seoul/export-mapo-assets.py -- \
   --district out/mapo --output out/import/MapoGu --preview
```

가져오기에는 `MapoGu.fbx`, `MapoGu.xodr`, `MapoGu.json`을 같은 폴더에 둡니다.
CARLA 소스 루트에 `scripts/seoul/carla-0.9.15-sangam-asset-tags.patch`를 적용하고,
`out/import/MapoGu`를 `Import/` 폴더에 옮긴 뒤 CARLA 소스 루트에서 `make import`를
실행합니다. GLB 메시와 OpenDRIVE를 각각 읽는 검증과 Unreal에서 맵 전체를
패키징한 뒤 차량·보행자가 움직이는 검증은 별도 단계입니다.
[CARLA 사용자 지도 가이드](https://carla.readthedocs.io/en/0.9.15/tuto_M_custom_map_overview/)

## 보행자 경로 파일 생성

CARLA용 RecastBuilder를 준비한 뒤 GLB의 보행로와 횡단보도 등을 OBJ로 내보냅니다.
별도 타일 범위를 시험할 때는 `--tile`을 지정합니다. 구 전체로 확장하려면 해당 옵션을
빼고 Recast가 출력한 타일 수와 오류를 확인합니다.

```bash
python scripts/seoul/export-mapo-navigation.py --district out/mapo \
  --tile=6_-5 --tile=7_-5 --output out/nav/MapoGu-east.obj
RecastBuilder out/nav/MapoGu-east.obj
```

두 600m 타일의 생성 파일을 Detour에서 다시 열었습니다. 보행로 폴리곤 1,884개와
횡단보도 폴리곤 304개를 확인했으며, 보행로 폴리곤 249개가 횡단보도에 연결됩니다.

## 서울시 실측 차선과 비교

서울시 차선 지도 `A058_L_차선.zip`의 2021-08-09 공개 파일을 별도 기준으로
사용했습니다. 마포구의 실측 차선 15,796개에서 약 5m 간격으로 표본 164,751개를
뽑았습니다. 시뮬레이션 차선에서 1m 이내가 29.26%, 2m 이내가 52.76%였습니다.
실측 표본의 50.17%는 시뮬레이션 도로 표면과 수평 좌표가 겹쳤습니다.
차선과 도로 표면을 함께 맞추려면 먼저 두 원본의 좌표와 도로 폭을 확인한 뒤,
수평으로 겹치는 실측 선을 고도와 차선 코드에 맞춰 적용해야 합니다.
[서울시 차선 관련 정보](https://data.seoul.go.kr/dataList/OA-15537/S/1/datasetView.do) ·
[실측 차선 검사 결과](mapo-marking-audit.json)

```bash
pip install 'pyshp>=2.3,<3'
python scripts/seoul/audit-mapo-municipal-markings.py --district out/mapo --boundary data/mapo-boundary.geojson \
  --reference inputs/seoul-lanes.zip --report out/mapo/municipal-marking-audit.json
```

OSM 경계와 도로·건물 데이터는 © OpenStreetMap contributors, ODbL 1.0입니다.
서울시 시설 두 데이터셋의 공개 페이지에는 이용허락범위 제한 없음으로 표시됩니다.
원본 시설 파일은 위의 데이터 출처에서 준비할 수 있습니다.
[OpenStreetMap 저작권과 출처 표시](https://www.openstreetmap.org/copyright) ·
[ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/)
