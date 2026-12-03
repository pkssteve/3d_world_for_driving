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

마포구 교차로의 공개 신호 자료 및 절차 생성 주행 검증은 별도 문서에 정리했습니다. [연속 신호 교차로 검증](mapo-linked-signals.md)

## 마포구 빌드 결과

도로 표면을 보정한 최종 타일 94개를 Blender에서 불러온 조감도입니다. 경계와 건물 및
도로의 원본은 OpenStreetMap이며 신호등 부착대 위치는 서울시 공개 데이터를 사용했습니다.
[마포구 전체 조감도](media/mapo-gu-overview.png)

같은 최종 타일에서 카메라 위치와 방향을 바꿔 가까이 렌더링한 1,280×800 이미지입니다.
건물의 외곽과 높이, 도로 표면, 신호등 부착대를 단순화해서 볼 수 있습니다.

- 북동쪽 상공에서 본 경기장 외곽과 중앙 운동장입니다. [서울월드컵경기장 확대](media/mapo-world-cup-stadium-oblique.png) · [OSM 경기장](https://www.openstreetmap.org/way/168102974)
- 도로 위 약 8m에서 성암로를 따라 바라본 모습입니다. [성암로 낮은 시점](media/mapo-sangam-seongamro-street.png) · [OSM 성암로](https://www.openstreetmap.org/way/515850853)
- 북동쪽 상공에서 건물 높이와 도로 사이의 배치를 바라본 모습입니다. [상암 DMC 건물군 확대](media/mapo-sangam-dmc-oblique.png) · [OSM MBC 건물](https://www.openstreetmap.org/way/691116428)

© OpenStreetMap contributors. 신호등 부착대와 보행등 위치는 서울시 공개 자료에 기반합니다.
[OpenStreetMap 저작권](https://www.openstreetmap.org/copyright) · [서울시 신호등 부착대](https://data.seoul.go.kr/dataList/OA-15546/A/1/datasetView.do) · [서울시 횡단보도 및 보행등](https://data.seoul.go.kr/dataList/OA-22364/F/1/datasetView.do)

2026-12-01T20:58:13Z Geofabrik 스냅샷으로 23.9164㎢를 덮는 94개 타일을
생성했습니다. 건물 외형 18,001개와 OSM 보행로 2,374개, 횡단보도 234개가
포함됩니다. 건물 높이는 OSM 높이 태그 2,083개, 층수 3,480개, 기본 높이
12,438개에서 가져왔습니다. 국토교통부 GIS건물통합정보는 건물 도형과
건축물대장 속성을 함께 제공하며 공공누리 제1유형으로 공개돼 있습니다.
이를 추가할 때는 같은 건물 도형인지 검사하고 높이가 있는 레코드만 적용합니다.
[국토교통부 GIS건물통합정보](https://www.data.go.kr/data/15083092/fileData.do)

서울시 위치를 사용한 신호등 부착대 1,441개와 보행등 1,147개도
표현했습니다. 1,243,461개 삼각형을 검사한 결과, 첫 빌드의 뒤집힌 표면 80개와
면적이 0에 가까운 삼각형 24개를 수정해 두 유형 모두 0개였습니다. 지면과 수면의
합산 면적이 타일 면적과 가장 크게 차이 난 경우는 0.116㎡였습니다. FBX를
다시 읽어 발견한 중복 삼각형 1,334개를 제거한 뒤 GLB와 FBX는 각각 고유 삼각형
1,242,127개를 포함했습니다. 재가져온 FBX와 GLB의 경계 좌표 차이는 0.663mm 이내였습니다.

CARLA가 맵을 읽어 도로망 연결 48,606개를 확인했습니다. 양 끝이 마포구 안에 있는
연결 41,599개 중 2,485개가 600m 타일 경계를 넘었습니다.

내부 차로 시작점과 교차로 도로 표면을 보정한 뒤 같은 5m 간격 차로 중심 표본
190,543개 중 190,535개(99.9958%)가 GLB 도로 표면에 놓였습니다. 표면 밖 표본은
3,746개에서 8개로 줄었고, 표면까지 높이 차가 25cm를 넘은 표본은 42개에서 0개로
줄었습니다. 높이 차의 95백분위수는 약 0.38mm에서 0.337mm로 줄었습니다. 보정한
94개 타일을 모두 검증했습니다. Blender에서 다시 연 FBX에는 메시 691개와 삼각형
2,163,675개가 있었고 GLB와 삼각형 수가 일치했습니다. 경계 좌표 차이는 최대
0.663mm였습니다.

남은 8개 표본은 평탄한 일반 도로 8개의 굴곡부에서 확인했습니다. 3m 간격으로 만든
메시에서 표본과 가장 가까운 도로 삼각형 사이의 수평 거리는 0.070~1.140m였습니다.
해당 도로를 1m 간격으로 다시 계산해 기존 메시와 겹치지 않는 부분을 7개 타일에
추가했습니다. 7개 타일의 기존 차로 중심 표본 31,816개를 다시 검사해 도로 표면을
놓친 표본이 8개에서 0개로 줄었고, 높이 차가 25cm를 넘은 표본도 0개였습니다.
나머지 87개 타일은 같은 파일을 사용합니다. 이 조합의 94개 타일을 다시 읽고 지면
면적, 표면 방향과 삼각형을 검증했습니다. 교체 타일은 삼각형 172개를 추가하며
단독 GLB 및 OpenDRIVE 묶음 `mapo-gu-corrected-tiles.zip` 위에 적용합니다. 이 변경을
FBX로 사용하려면 교체 타일이 포함된 폴더에서 Unreal용 에셋을 다시 내보냅니다.

```bash
python scripts/seoul/refine-mapo-road-tiles.py --district out/mapo-corrected \
  --boundary data/mapo-boundary.geojson --output out/mapo-road-refinement \
  --tile 6_-5 --tile 6_-6 --tile 6_-7 --tile 7_-5 --tile 7_-7 --tile 10_-5 --tile 10_-6 \
  --road 72879 --road 74648 --road 78453 --road 79196 --road 81122 --road 81292 --road 108858 --road 111871
```

교체 타일을 포함한 최종 메시 94개에서 구 안의 CARLA 차로 중심 표본 190,543개를
다시 검사했습니다. 수평으로 벗어난 표본과 높이 차가 25cm를 넘은 표본은 모두 0개였고,
높이 차의 95백분위수는 0.337mm였습니다. 새 FBX를 Blender에서 다시 읽어 메시 691개와
삼각형 2,163,847개가 GLB와 일치함을 확인했습니다. 경계 좌표 차이는 최대 0.663mm였습니다.

상암 DMC부터 공덕까지 포함하는 다섯 경로를 CARLA 지도 그래프에서 계산했습니다.
방향 벡터가 없는 교차로 대안을 건너뛰는 아래 경로 지시 패치를 적용하자 다섯 경로의
회전 지시를 계산했고, 모든 경로 표본이 마포구 안에 있었습니다. 세 경로는 목표 30m
안에서 끝났습니다. 상암 DMC에서 월드컵경기장으로 가는 경로는 571.21m, 공덕에서
상암 DMC로 가는 경로는 127.20m를 남겼습니다. 요청 좌표는 각각 차로 중심에서
21.76m, 24.32m 떨어져 있어 CARLA가 마지막 구간에서 사용하는 종료 반경 8m에
들어가지 않았습니다. 목적지를 같은 차로의 좌표로 투영해 다시 계산했습니다.

| 경로 | 요청 좌표에 직접 경로 요청 | 차로에 투영 후 요청 |
| --- | ---: | ---: |
| 상암 DMC → 월드컵경기장 | 571.21m | 22.32m |
| 공덕 → 상암 DMC | 127.20m | 25.41m |

수치는 각 경로의 마지막 표본에서 원래 요청 좌표까지의 거리입니다. 두 경로 모두
마포구 안에 머물렀으며 마지막 표본은 투영한 차로 좌표에서 각각 4.95m와 7.35m
떨어졌습니다. 연속 표본 간격이 20m를 넘는 곳은 각각 2곳과 6곳이었습니다.
양화로의 차량 주행은 CARLA가 생성한 별도 도로 월드에서 시험했습니다. 마포구
전역의 차량·보행자 주행은 Unreal 맵 패키징 뒤 확인합니다.
[경로 종점 비교 기록](mapo-route-endpoints.json)

```bash
PYTHONPATH=/path/to/CARLA/PythonAPI/carla python scripts/seoul/audit-mapo-route-endpoints.py \
  --district out/mapo-final --boundary data/mapo-boundary.geojson \
  --routes out/mapo-final/Verification/directed-maneuver-routes.json \
  --output out/mapo-route-endpoints.json
```

`mapo-gu-corrected-world-kit.zip`에는 교체 타일을 포함한 최종 GLB 94개, 같은 도로망의
OpenDRIVE, Unreal 가져오기용 FBX와 JSON, 같은 타일로 생성한 `Nav/MapoGu.bin`,
조감도와 검증 기록이 들어 있습니다. 압축 파일 안의 `SHA256SUMS`로 자료의 SHA-256을
검사할 수 있습니다.
`1bae7116307daec8a50ee098998778b4db484bd58be8696853976e57eb2c5dfb`

### 건물 외형 보강 후보

국토교통부 GIS건물통합정보의 이용 조건과 도형 형식을 확인했습니다. 이번 환경에서
브이월드 파일 링크는 HTTP 503을 반환했습니다. 별도로 Overture Maps 2026-11-18.0에서
마포구에 걸친 건물과 건물 부분을 추출했습니다. 면적이 2㎡ 이상인 건물 20,411개 중
17,676개에서 기존 OSM 도형과 겹치는 면적이 두 도형의 합집합 면적의 80% 이상이었습니다.
이 기준으로 보강할 수 있는 새 높이·층수는 0개였습니다.
[국토교통부 GIS건물통합정보](https://www.data.go.kr/data/15083092/fileData.do) · [Overture 릴리스](https://docs.overturemaps.org/blog/2026/11/18/release-notes/)

기존 OSM 건물에서 1m 이상 떨어진 15㎡ 이상의 후보 2,504개를 도로, 차선, 보도,
횡단보도, 철도, 수면과 비교했습니다. 1,737개가 간격 기준을 통과했고, 그중 연구
데이터 출처가 명확한 1,735개를 검토용 GLB 58개로 생성했습니다. 내보낸 GLB를
다시 읽어 기준보다 가까운 후보가 0개임을 확인했습니다. 도형 총면적은 122,537.80㎡입니다.
높이가 없는 후보는 비교 화면에 6m로 표시했습니다. 기존 지도와 별도로 불러올 수 있는
`mapo-gu-building-proposals.zip`에 GLB, 근거 자료, 두 패널 비교 이미지를 담았습니다.
`ac486ad94048c78853c5155f5c2ca84f6a3d492182695b21413c113c76c74c7a`

검토 레이어는 Overture Maps 건물 자료의 ODbL 1.0을 따릅니다. 외형 원본은 Qian Shi
외 동아시아 건물 데이터의 CC BY 4.0 도형이며 지도 배경은 © OpenStreetMap contributors입니다.
[건물 자료 이용 조건](https://docs.overturemaps.org/attribution/#buildings) · [외형 원본과 이용 조건](https://doi.org/10.5281/zenodo.8174931)

```bash
python scripts/seoul/export-mapo-building-proposals.py --district out/mapo-final \
  --footprints out/mapo-building-review/building-footprints.geojson --output out/mapo-proposals
```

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
마포구 가져오기 패치는 건물, 기둥, 식생, 수면을 CARLA 의미 분할 경로에 따로 배치합니다.
[CARLA 사용자 지도 가이드](https://carla.readthedocs.io/en/0.9.15/tuto_M_custom_map_overview/)

전체 자료를 푼 폴더에서 아래 명령으로 UE 가져오기 폴더를 따로 만들 수 있습니다.
검증 파일과 Nav는 가져오기 설정 검색 범위 밖에 둡니다. CARLA 0.9.15의 실제
`Import.py`로 준비 폴더를 확인했습니다. MapoGu 설정 하나를 찾았으며, 단위 변환을
사용하고 각 메시를 유지하는 FBX 설정을 출력했습니다. 691개 FBX 객체의 이름은
준비 패치에서 여덟 개의 의미 분할 폴더에 배정됩니다.
[Unreal 가져오기 사전 검증](mapo-unreal-import-preflight.json) · [CARLA 가져오기 코드](https://github.com/carla-simulator/carla/blob/0.9.15/Util/BuildTools/Import.py)

```bash
python scripts/seoul/stage-mapo-unreal-import.py --assets out/mapo-final \
  --signal-compatibility out/mapo-compatibility --output out/mapo-import-stage
```

`out/mapo-import-stage/Import/MapoGu` 폴더를 CARLA 소스의 `Import/`로 옮겨
`make import`를 실행합니다. 생성된 `Unreal/CarlaUE4/Content/MapoGu/Maps/MapoGu/Nav/`에
준비 폴더의 `Nav/MapoGu.bin`을 두면 같은 94개 GLB에서 구운 Nav를 사용할 수 있습니다.

차선 도색의 표본 중 도로 표면과 수평으로 겹친 7,390개에서 도색은 도로보다 중앙값
28.0mm 높았습니다. `carla-0.9.15-mapo-visual-road-markings.patch`는 MapoGu의
도색을 시각 메시로 사용하도록 해당 메시 컴포넌트의 충돌을 끕니다. 별도 패치를
기존 의미 분할 패치 뒤 CARLA 0.9.15 소스에 적용할 수 있음을 검증했습니다.
이번 환경에는 UE4Editor가 없어 패치를 빌드한 전체 지도의 충돌 검증이 남아 있습니다.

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
기본 51.2m 설정은 구 전체 빌드에서 폴리곤 한도 오류 54개가 난 뒤 Recast의
세부 메시 생성에서 종료됐습니다. 38.4m 시험에서도 같은 위치에서 종료됐습니다.
35.2m 타일, monotone 파티션, 1.2m 세부
표본 간격과 20mm 표고 허용오차를 적용해 구 전체를 생성했습니다. Detour에서
타일 13,983개, 보행로 폴리곤 35,892개, 횡단보도 폴리곤 1,514개를 읽었습니다.
보행로가 있는 600m 타일은 76개였습니다. 두 횡단보도 폴리곤을 이용해 양쪽
보행로를 연결하는 9.878m 경로도 확인했습니다.

차로 표면 보정을 포함한 최종 GLB 94개로 같은 설정의 Nav를 다시 생성했습니다.
Detour에서 타일 13,983개, 보행로 폴리곤 35,901개, 횡단보도 폴리곤 1,505개를
확인했습니다. 보행로 폴리곤 1,127개가 횡단보도와 연결됐고, 같은 9.878m 경로는
횡단보도 폴리곤 두 개를 포함한 네 개의 폴리곤을 사용했습니다.

```bash
python scripts/seoul/export-mapo-navigation.py --district out/mapo --output out/nav/MapoGu.obj \
  --recast-tile-cells 176 --recast-monotone --recast-detail-spacing-m 1.2 --recast-detail-error-m .02
RecastBuilder out/nav/MapoGu.gset
recast=/path/to/carla-recastnavigation
c++ -O2 -std=c++17 -I "$recast/Detour/Include" \
  scripts/seoul/audit-mapo-navigation.cpp "$recast"/Detour/Source/*.cpp -o out/audit-mapo-navigation
out/audit-mapo-navigation out/nav/MapoGu.bin
```

전체 지도를 CARLA에 가져온 뒤 해당 지도 `Nav/` 폴더에 `MapoGu.bin`을 배치합니다.
양화로의 검증 구간은 별도 OpenDRIVE 월드에서 CARLA 보행자 액터까지 확인했습니다.
CARLA에서 내려받은 파일의 SHA-256이 제작한 Nav 파일과 일치했고, 무작위 보행
위치 5개가 모두 양화로 Nav의 좌표 범위에 있었습니다. 보행자 액터는 6.55초 동안
8.766m 이동하고 목표 0.919m 앞에 도달했습니다. 실제 이동 궤적 중 2.424m가
횡단보도 메시의 수평 투영 안에 있었습니다. 마포구 전역의 보행자와 차량 동시 주행은
Unreal에서 전체 지도를 패키징한 뒤 검증합니다.

CARLA 0.9.15는 같은 클라이언트에서 지도를 바꿀 때 이전 보행자 탐색 상태를 갖고
있을 수 있습니다. 독립 CARLA 서버의 `CarlaUE4/Content/Carla/Maps/Nav/`에 해당
구간의 Nav 파일을 `OpenDriveMap.bin`으로 배치합니다. 도로 생성과 보행 시험을
별도 Python 프로세스에서 실행합니다. `--nav-bounds`에는 `export-mapo-navigation.py`의
표준 출력 JSON을 사용합니다. 현재 보행 시험의 로컬 임시 캐시는 Linux `memfd`를 사용합니다.

```bash
python scripts/seoul/smoke-mapo-pedestrian.py --generate-only --port 2708 \
  --opendrive out/yanghwa-runtime/pedestrian-window.xodr --cache out/yanghwa-generate-cache
python scripts/seoul/smoke-mapo-pedestrian.py --port 2708 --cache out/yanghwa-walk-cache \
  --opendrive out/yanghwa-runtime/pedestrian-window.xodr --nav out/yanghwa/Nav/MapoGu-Yanghwa.bin \
  --nav-bounds out/yanghwa-nav-bounds.json --detour-report out/yanghwa/detour-audit.json \
  --report out/yanghwa-walker.json
```

### 홍익 교차로 보행과 차량 접근

최종 4_-5 타일에서 별도 시험 Nav를 생성했습니다. Detour에서 보도 폴리곤 564개,
횡단보도 폴리곤 83개와 주변의 연결 보행 경로 69개를 확인했습니다. 선택한 24.61m
경로는 GLB 횡단보도의 22.07m를 따라갑니다. 이 경로와 서울시 횡단보도 중심점의
최단 거리는 1.73m였습니다. 차량 차로와 만나는 위치는 차량 정지 지점보다 34.27m
지난 곳입니다. [서울시 횡단보도 및 보행등](https://data.seoul.go.kr/dataList/OA-22364/F/1/datasetView.do)

| 보행 검증 | 소요 시간 | 보행 거리 | 목적지 잔여 거리 | 1m 이내 |
| --- | ---: | ---: | ---: | --- |
| 처음 시험 | 30.05초 | 23.105m | 1.257m | 미충족 |
| 최대 34.05초 재시험 | 30.55초 | 23.778m | 0.831m | 충족 |

처음 시험의 마지막 0.5초 동안 잔여 거리가 1.876m에서 1.257m로 줄었습니다.
같은 구간과 목표, 1m 미만 기준을 유지하고 시간 한도를 34.05초로 늘렸습니다.
재시험 궤적의 22.173m가 GLB 횡단보도 안에 있었습니다. 이 시험의 시간 한도는
`smoke-mapo-pedestrian.py --max-walk-ticks 681`로 지정할 수 있습니다.

기준 차량을 같은 교차로에 추가한 공동 시험에서 기준 차량은 정지선 4.204m 앞에서
멈췄습니다. 보행자는 시험 시작 후 17.45초에 목표 1m 안에 도달했습니다. 다음
프레임에 차량 신호를 녹색으로 바꿨습니다. 공유 지점 2m 안에 보행자 중심이 있었던
시간은 3.55~6.50초였고, 차량 중심은 27.90초에 들어왔습니다. 시험 마지막 프레임에는
차량이 출구 차로로 들어선 상태였으며 차량 중심이 공유 지점에서 1.195m 떨어져
있었습니다. 두 투영 외곽 사이의 최소 간격은 2.384m였고, 동시 점유와 접촉 이벤트는
0건이었습니다.

보행자는 목표에 닿은 뒤 자동 이동으로 돌아서 시험 종료 시 목표에서 13.53m 떨어진
곳에 있었습니다. 기본 CARLA WalkerAIController는 보행자의 물리 충돌을 끄므로
보행자와 차량의 간격은 실제 위치와 차체 및 보행자 외곽을 투영해 측정했습니다.
세 시험의 원본과 위치 도식을 `mapo-hongik-pedestrian.zip`에 담았습니다.
`499bc6a605ef0995c555c6e080fdf192d6ae567fe23effdaeb74729a5faa4750`
[CARLA 보행자 컨트롤러](https://github.com/carla-simulator/carla/blob/0.9.15/LibCarla/source/carla/client/WalkerAIController.cpp#L18-L44)

후속 시험에서는 같은 목표에 닿은 17.45초에 보행자 컨트롤러를 정지했습니다.
그 뒤 보행자의 수평 위치 변화는 0.000m였습니다. 차량 중심 대신 차체 전체 외곽을
사용해 공유 지점의 2m 범위를 벗어날 때까지 기록했습니다. 보행자 외곽은
3.40~6.65초, 차량 외곽은 27.30~29.60초에 범위 안에 있었습니다. 두 외곽의 최소
간격은 15.250m였고, 동시 점유와 접촉 이벤트는 0건이었습니다. 이전 시험과
후속 시험은 보행자의 대기 여부와 관측 종료 조건이 다릅니다. 후속 시험의 원본은
`mapo-hongik-curb-hold.zip`에 넣었습니다.
`690ac0370f4499c05ccc8d51c0dd192713c060411ceb04912ae8a584977d321e`

```bash
PYTHONPATH=/path/to/CARLA/PythonAPI/carla python scripts/seoul/smoke-mapo-walker-and-vehicle.py \
  --port 2722 --cache out/hongik-curb-cache --opendrive out/hongik/HongikJunction.runtime.xodr \
  --nav out/hongik/Nav/HongikJunction.bin --mapped-tile out/mapo-final/tiles/tile_4_-5.glb \
  --crosswalk-route out/hongik/Hongik/crosswalk-plan.json --anchors out/hongik/Hongik/approach-anchors.json \
  --source-inventory out/hongik/Hongik/source-inventory.json --runtime-aliases out/hongik/Hongik/runtime-aliases.json \
  --hold-at-curb --report out/hongik-curb-hold.json
```

## 양화로 경로 검증

합정에서 홍대입구까지 양화로를 포함하는 0.827㎢의 시험 구간을 만들었습니다.
이 구간의 타일 7개와 도로망을 별도로 준비하면 차량 주행을 좁은 범위에서 검증할 수
있습니다. CARLA 0.9.15 PythonAPI에 `carla-0.9.15-mapo-route-directions.patch`를
적용하면 방향 정보가 없는 교차로 대안이 회전 각도 계산에서 빠집니다.
시험 구간의 양방향 경로는 1,242m와 1,659m였고, 재표본으로 검사한 경로가 모두
시험 경계 안에 있었습니다. CARLA가 반환한 지점 사이를 2.5m 이내로 재표본하고
경로의 시작점과 끝점이 설정한 기준점에서 30m 안에 있는지 확인합니다.
초기 양화로 메시에서 도로 위에 없던 차로 중심 표본 241개를 분석한 결과, 모두
차로 시작점에 있었습니다. 시작점을 포함하고 교차부의 교차하는 외곽선을 짧은
구간별로 합치면서 누락 표본을 0개로 줄였습니다. 1m 간격으로 메시를 샘플링한 뒤
높이 차가 25cm를 넘는 표본은 13개에서 1개가 됐습니다. 비교에는 같은 OpenDRIVE의
표본 11,409개를 사용했습니다.

`--road-step-m 3 --graded-road-step-m 1`은 평탄한 구간을 3m, 높이가 변하는
구간을 1m 간격으로 생성합니다. 보정된 양화로의 GLB 용량은 전 구간 1m의 3.79MB에서
2.57MB로 줄었으며, 도로 표본 11,409개의 수평 위치와 25cm 높이 기준을 모두 충족했습니다.

SUMO 교차부의 일부 높이 보간에서 구간 양 끝보다 과도하게 높아지는 현상을
확인했습니다. 경계 주변을 포함한 마포구 OpenDRIVE에서 급경사와 1m 초과 높이
편차가 동시에 있는 13개 구간을 찾아 양 끝 높이를 보존하며 보정했습니다.
이 구간의 최대 편차는 51.08m에서 0m가 됐습니다. 양화로에 같은 보정을 적용해
다시 생성한 메시에서는 표본 11,409개 모두가 도로 위에 있었고 높이 차가 25cm를
넘은 표본도 0개였습니다. 높이는 상대적 시뮬레이션 값입니다.

```bash
python scripts/seoul/repair-mapo-elevations.py --opendrive out/mapo/MapoGu.xodr \
  --output out/mapo-repaired.xodr --report out/mapo-elevation-repair.json
```

새 지도와 메시를 함께 만들려면 `build-mapo.py`의 `--existing-opendrive`에 이 보정
파일을 지정합니다.

SUMO는 신호 컨트롤러를 만들었고 원본 파일의 교차로 연결에는 컨트롤러 참조가
0개였습니다. CARLA 0.9.15는 컨트롤러에 교차로 참조가 있어야 해당 신호기를
정상적으로 등록합니다. SUMO 컨트롤러와 교차로 이름의 일치 관계로 마포구 128개와
양화로 20개를 연결했습니다. 원본 양화로의 신호 상태를 유지한 주행 시험에서는
차량이 368m를 주행한 뒤 정지했습니다. 연결을 추가한 파일은 CARLA가 읽었으며
기존 도로 연결 5,299개와 신호기 156개를 확인했습니다. 연결 수정 뒤 주행과 신호
상태는 독립 도로 월드에서 다음과 같이 검사했습니다.

| 신호 설정 | 주행 거리 | 종점 오차 | 차로 중심에 대한 최대 편차 | `static.unknown` 접촉 이벤트 |
| --- | ---: | ---: | ---: | ---: |
| 기본 신호 상태 | 1,236.94m | 0.405m | 1.885m | 5 |
| 신호기 156개를 모두 초록색으로 고정 | 1,236.70m | 0.637m | 1.765m | 3 |

두 시험 모두 경계 밖 표본은 없었으며 199개 중 198개 표본이 주행 차로 안에
있었습니다. 두 시험 모두 종점에 도달했고 무접촉 통과 기준은 충족하지 못했습니다.
두 시험에서 유일하게 차로 밖으로 나간 표본은 시작 후 약 138초 지점에 있었습니다.
종점까지 사용하는 도로에서 약 867m 지난 월드컵북로에서 월드컵북로2길로 우회전하는
평탄한 연결로이며, 연결로 길이는 11.51m입니다. 두 시험의 기존 충돌 기록에는
시뮬레이터 프레임과 액터 유형만 저장됐으므로 정확한 접촉 위치나 부재는 확인하지
못했습니다. CARLA BasicAgent의 1초 간격 기록에는 차량에 적용된 신호가 없었습니다.
적색 신호 정지와 녹색 출발은 별도 지정 교차로에서 확인해야 합니다.

별도 신호 시험에서 양화로 OpenDRIVE의 고유 신호 ID 156개와 교차로 734에 연결된
컨트롤러 `13238587322`의 신호 ID 6개를 다시 확인했습니다. CARLA 서버는 도로와
겹치는 신호기에 대해 충돌을 끈다는 경고를 57건 출력했습니다. 그중 4건이 대상
컨트롤러의 신호기였습니다. 새 클라이언트의 첫 액터 목록에서 대상 ID 검색에
실패해 차로 연결과 적색·녹색 전환 관측까지 진행하지 못했습니다.

도로 9108, 9515, 9109와 교차로 734를 분리한 13,642바이트의 지도에서 다시
시험했습니다. 새 클라이언트가 연결된 직후에는 신호 액터가 0개였고 한 프레임 뒤
원본의 신호 ID 6개가 모두 나타났습니다. 10프레임까지 같은 목록을 확인했습니다.
여섯 신호기의 적용 차로는 OpenDRIVE와 동일하게 9108번 도로의 −6~−1번 차로였으며,
정지 지점도 각각 해당 차로의 신호 위치보다 약 3.00m 앞에 있었습니다. 상태 명령 뒤
여섯 신호기에서 적색과 녹색을 각각 읽었습니다. 실제 신호 주기와 차량의 반응은
별도 시험에서 확인합니다. 원본 기록은 `mapo-yanghwa-signal-runtime.zip`에 들어 있습니다.

```bash
python scripts/seoul/extract-mapo-signal-fixture.py --opendrive out/yanghwa-signals.xodr \
  --output out/yanghwa-fixture.xodr --report out/yanghwa-signal-inventory.json
python scripts/seoul/smoke-mapo-pedestrian.py --generate-only --port 2710 \
  --opendrive out/yanghwa-fixture.xodr --cache out/yanghwa-signal-generate-cache
python scripts/seoul/smoke-mapo-signals.py --port 2710 --cache out/yanghwa-signal-probe-cache \
  --inventory out/yanghwa-signal-inventory.json --report out/yanghwa-signal-runtime.json
```

같은 시험 지도에서 CARLA BasicAgent가 운전하는 기준 차량으로 신호와 정지선의
관계를 검사했습니다. 차량 앞쪽을 해당 차로의 중심선에 투영해 정지선 통과를
기록했습니다.

| 신호 | 차량 관측 |
| --- | --- |
| 적색 | 기준 운전자가 `13238587322_5` 신호기를 감지했습니다. 차량은 정지선 4.304m 앞에서 정지한 채 1초 이상 머물렀습니다. |
| 녹색 | 정지 상태에서 녹색으로 바꾼 뒤 1.80초에 정지선을 넘었습니다. 차량의 신호 관측도 `13238587322_5`의 녹색이었습니다. |
| 황색 | 같은 시작점에서 별도로 진입해 6.70초에 정지선을 넘었습니다. 시뮬레이터는 동일한 신호기의 황색을 보고했습니다. |

두 시험의 충돌 이벤트는 0건이었습니다. 이 결과의 운전자는 CARLA 기본 참조
운전자입니다. 강화학습 정책의 신호 대응은 별도 평가에서 측정합니다.
`mapo-yanghwa-signal-approach.zip`에 정지선 위치와 전체 주행 기록을 넣었습니다.

```bash
PYTHONPATH=/path/to/CARLA/PythonAPI/carla python scripts/seoul/smoke-mapo-signal-approach.py \
  --port 2710 --cache out/yanghwa-reference-cache --report out/yanghwa-signal-approach.json
```

### 홍익 교차로의 신호와 두 차량 주행

양화로에서 분리한 홍익 교차로 시험도에는 도로 23개, 연결로 15개와 신호 ID 24개가
있습니다. 두 차량의 지정 경로는 서로 96.40°로 교차합니다. 최종 GLB에서 경로 표본
149개를 비교해 도로 표면을 벗어난 표본 0개와 건물 외형에 겹친 표본 0개를 확인했습니다.

원본 시험도의 첫 프레임에서 구분할 수 있는 신호 ID는 10개였습니다. CARLA 0.9.15는
차량 신호기의 ID를 스냅샷의 32바이트 칸에 씁니다. 원본의 두 자리 접미사를
가진 신호 ID 14개는 33바이트였으며, 처음 32바이트가 각각 기존 ID와 겹쳤습니다.
별도 런타임 지도의 신호 ID와 컨트롤러 참조를 29바이트의 별칭으로 바꿨습니다.
새로 연결한 뒤 첫 프레임부터 25번째 프레임까지 신호 24개를 고유 ID로 구분했고,
24개 모두 원본과 같은 적용 차로를 보고했습니다. 교차로 그룹도 같은 24개 액터를 반환했습니다.
[CARLA 신호 스냅샷 필드](https://github.com/carla-simulator/carla/blob/0.9.15/LibCarla/source/carla/sensor/data/ActorDynamicState.h#L96-L106) · [CARLA 신호 ID 직렬화](https://github.com/carla-simulator/carla/blob/0.9.15/Unreal/CarlaUE4/Plugins/Carla/Source/Carla/Sensor/WorldObserver.cpp#L119-L130)

CARLA BasicAgent 기준 차량 두 대로 교차로 신호를 시험했습니다. 한 차량은 정지선
4.211m 앞에서 1초 이상 정지했고, 그동안 9131번 도로의 신호기 8개가 모두 적색을
보고했습니다. 다른 차량이 녹색인 9438번 도로에서 출발해 시험 시간 13.35초에
교차로를 빠져나갔습니다. 다음 프레임에 9131번 도로를 녹색으로 바꿨고, 기다리던
차량이 10.60초 뒤 출구 9442에 진입했습니다. 두 차의 중심 간 최소 수평 거리는
13.612m였고 충돌 이벤트는 0건이었습니다. 대기 차량은 적색 정지 시 신호기의
감지 영역 앞에 있었으며, 녹색으로 진입할 때 연결된 신호 ID를 보고했습니다.

마포구 전체 지도에서도 같은 방식으로 신호 ID 926개 중 259개를 치환했습니다.
별칭을 역으로 치환한 전체 XML을 비교해 도로 형상, 차로와 컨트롤러 연결이 일치하고,
926개 신호의 별칭 또는 원본 ID가 모두 31바이트 이내임을 확인했습니다. 양화로
156개 신호에서도 56개를 치환하고 같은 검사를 통과했습니다.
`mapo-gu-signal-id-compatibility.zip`은 구 전체의 별도 OpenDRIVE, 원본 ID 매핑과
홍익 교차로 시험 기록을 포함합니다.
`0668d38f5ce965641fd378102ab7220d17b305df590a271140fee3959a798001`

```bash
python scripts/seoul/normalize-mapo-signal-ids.py --opendrive out/mapo-final/MapoGu.xodr \
  --output out/MapoGu.runtime.xodr --report out/MapoGu.signal-id-map.json
python scripts/seoul/smoke-mapo-pedestrian.py --generate-only --port 2716 \
  --opendrive out/mapo-compatibility/Hongik/HongikJunction.runtime.xodr --cache out/hongik-generate-cache
PYTHONPATH=/path/to/CARLA/PythonAPI/carla python scripts/seoul/smoke-mapo-junction.py \
  --port 2716 --cache out/hongik-probe-cache \
  --anchors out/mapo-compatibility/Hongik/approach-anchors.json \
  --source-inventory out/mapo-compatibility/Hongik/original-inventory.json \
  --runtime-aliases out/mapo-compatibility/Hongik/runtime-aliases.json --report out/hongik-junction.json
```

### 양화로 주행 접촉 비교

차체 센서의 좌표와 법선 방향 충격량을 기록해 같은 경로를 다시 비교했습니다.

| 시험 속도 | 주행 거리 | 종점 오차 | 최대 경로 편차 | 접촉 이벤트 |
| --- | ---: | ---: | ---: | ---: |
| 23km/h | 1,236.72m | 0.654m | 1.893m | 5 |
| 15km/h | 1,237.23m | 0.700m | 1.588m | 2 |

두 시험의 접촉은 모두 높이가 일정한 우회전 연결로 10823의 −1번 차로 인근에서
기록됐습니다. 접촉 당시 센서는 오른쪽 차로 경계 밖으로 23km/h에서 0.069~0.516m,
15km/h에서 0.203~0.249m 벗어났습니다. 센서의 수직 좌표는 −0.115~−0.042m였고 충격량 크기의
98.7% 이상이 위쪽 방향이었습니다. 최대 수직 충격량은 2,340N·s에서 1,712N·s로
줄었습니다. 두 시험 모두 종점에 도달했으며 무접촉 기준을 충족하려면 연결로의
충돌 표면과 차량 자세를 추가로 확인해야 합니다. 비교 파일 `mapo-yanghwa-contact-comparison.zip`에
좌표, 프레임, 충격량 원본을 포함했습니다.

```bash
python scripts/seoul/bind-mapo-signal-controllers.py --opendrive out/mapo-repaired.xodr \
  --output out/mapo-signals.xodr --report out/mapo-signal-bindings.json
python scripts/seoul/build-mapo.py --osm out/mapo.osm.gz --boundary data/mapo-boundary.geojson \
  --source-metadata out/mapo.osm.gz.json --facilities out/mapo-facilities.json \
  --existing-opendrive out/mapo-signals.xodr --road-step-m 3 --graded-road-step-m 1 \
  --output out/mapo-corrected
python scripts/seoul/validate-mapo.py --district out/mapo-corrected --boundary data/mapo-boundary.geojson \
  --report out/mapo-corrected/validation.json
python scripts/seoul/audit-mapo-roads.py --district out/mapo-corrected --boundary data/mapo-boundary.geojson \
  --report out/mapo-corrected/road-surface-audit.json
```

양화로의 연결 수정본은 실행 중인 별도 CARLA 서버에서 주행 시험을 할 수 있습니다.
아래 명령은 지정한 포트에 독립 OpenDRIVE 도로 월드를 생성합니다. CARLA BasicAgent로
주행하면서 차량 위치, 속도, 조향, 브레이크 입력 및 신호 상태를 기록합니다. 충돌
기록에는 프레임, 차체에 붙인 센서의 위치, 법선 방향의 충격량 벡터가 포함됩니다.
`--try-all-green`을 넣으면 기본 주행 실패 뒤 모든 신호를 초록색으로 고정해 비교합니다.
`--target-speed-kmh`로 우회전 진입 속도가 접촉에 영향을 주는지 비교할 수 있습니다.

```bash
python scripts/seoul/repair-mapo-elevations.py --opendrive out/yanghwa/MapoGu.xodr \
  --output out/yanghwa-repaired.xodr --report out/yanghwa-elevation-repair.json
python scripts/seoul/bind-mapo-signal-controllers.py --opendrive out/yanghwa-repaired.xodr \
  --output out/yanghwa-signals.xodr --report out/yanghwa-signal-bindings.json
PYTHONPATH=/path/to/CARLA/PythonAPI/carla python scripts/seoul/smoke-mapo-corridor.py \
  --scene out/yanghwa --boundary data/mapo-boundary.geojson --window data/mapo-yanghwa-window.geojson \
  --opendrive out/yanghwa-signals.xodr --port 2706 --cache out/carla-cache \
  --report out/yanghwa-physics.json --try-all-green
```

양화로의 계획 경로에 길이 4.7m, 폭 1.92m인 차량 사각형을 놓고 건물 저면과
수평 투영을 비교했습니다. 합정 방향과 홍대입구 방향의 재표본 965개와 760개에서
겹친 경우는 0개였습니다. 마포구 전역의 도로와 건물 저면을 넓게 비교한 검사는
수평 면적 겹침 23,329㎡를 찾았습니다. 이 교차부의 실제 차량 여유 공간은 고도를
포함한 지도 검증에서 확인할 수 있습니다.

```bash
python scripts/seoul/audit-mapo-clearance.py --district out/yanghwa \
  --routes out/yanghwa/corridor-audit.json --report out/yanghwa/clearance-audit.json
```

```bash
python scripts/seoul/extract-mapo.py --input out/mapo.osm.gz --boundary data/mapo-boundary.geojson \
  --window data/mapo-yanghwa-window.geojson --output out/yanghwa.osm.gz
python scripts/seoul/build-mapo.py --osm out/yanghwa.osm.gz --boundary data/mapo-boundary.geojson \
  --window data/mapo-yanghwa-window.geojson --netconvert "$(command -v netconvert)" --output out/yanghwa
pip install networkx
PYTHONPATH=/path/to/CARLA/PythonAPI/carla python scripts/seoul/audit-mapo-corridor.py \
  --scene out/yanghwa --boundary data/mapo-boundary.geojson --window data/mapo-yanghwa-window.geojson \
  --report out/yanghwa/corridor-audit.json
```

## 서울시 실측 차선과 비교

서울시 차선 지도 `A058_L_차선.zip`의 2021-08-09 공개 파일을 별도 기준으로
사용했습니다. 마포구의 실측 차선 15,796개에서 약 5m 간격으로 표본 164,751개를
뽑았습니다. 시뮬레이션 차선에서 1m 이내가 29.26%, 2m 이내가 52.76%였습니다.
실측 표본의 50.17%는 시뮬레이션 도로 표면과 수평 좌표가 겹쳤습니다.
경계 주변을 포함한 변환 파일의 차로 구간 항목 36,619개 중 35,868개에서 폭 3.2m를
사용했습니다. 도로 형태를 생성할 때 이 차로 폭이 반영됩니다.
차선과 도로 표면을 함께 맞추려면 먼저 두 원본의 좌표와 도로 폭을 확인한 뒤,
수평으로 겹치는 실측 선을 고도와 차선 코드에 맞춰 적용해야 합니다.
[서울시 차선 관련 정보](https://data.seoul.go.kr/dataList/OA-15537/S/1/datasetView.do) ·
[실측 차선 검사 결과](mapo-marking-audit.json)

```bash
pip install 'pyshp>=2.3,<3'
python scripts/seoul/audit-mapo-municipal-markings.py --district out/mapo --boundary data/mapo-boundary.geojson \
  --reference inputs/seoul-lanes.zip --report out/mapo/municipal-marking-audit.json
```

실측 중앙선을 별도 GLB 빌드에 반영할 수 있습니다. 도로 표면과 기존 차선에 맞는
55개 구간에 노란 중앙선 1,590m를 적용했습니다. 확인 기준은 평면 도로 표본과의
겹침률 99%, 기존 차선에서 0.9m 이내인 표본 비율 80%입니다. 고도가 겹치는 곳은
건너뛰고, 실제 도로 메시 안에 페인트를 그립니다. 차선의 폭과 점선 길이는 시각화용
대표 치수입니다. OpenDRIVE와 도로, 보행로 및 건물 메시를 재사용합니다.

전체 실측 표본 가운데 차선에서 0.5m 이내인 표본은 24,941개에서 25,059개로
늘었습니다. 1m 이내 표본은 48,214개에서 48,208개로 바뀌었습니다. 이 빌드의
변화는 도로 표면과 맞는 일부 중앙선에 집중돼 있습니다.

```bash
python scripts/seoul/apply-mapo-surveyed-markings.py --district out/mapo --boundary data/mapo-boundary.geojson \
  --reference inputs/seoul-lanes.zip --output out/mapo-surveyed
```

OSM 경계와 도로·건물 데이터는 © OpenStreetMap contributors, ODbL 1.0입니다.
서울시 시설 두 데이터셋의 공개 페이지에는 이용허락범위 제한 없음으로 표시됩니다.
원본 시설 파일은 위의 데이터 출처에서 준비할 수 있습니다.
[OpenStreetMap 저작권과 출처 표시](https://www.openstreetmap.org/copyright) ·
[ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/)

## 지형 높이 자료 검토

서울시 OA-22241이 배포한 국토지리정보원 2023년 기준 1:5,000 수치지형도의
등고선과 표고점을 읽었습니다. 원본 좌표계는 EPSG:5174입니다. 마포구 경계와
주변 300m 안에서 등고선 327개와 표고점 2,486개를 사용했습니다. 입력점에서
50m 이내이고 보간 삼각형의 가장 긴 변이 150m 이하일 때만 격자에 값을 넣었습니다.
10m 격자의 구 안 239,100칸 중 150,817칸(63.08%)이 이 기준을 충족했습니다.
유효 표고는 3.29~103.82m이며 나머지 칸은 비워 두었습니다.

마포구 실측 표고점에서 391개를 빼고 다시 보간했습니다. 그중 표고를 예측할 수
있었던 262개에서 중앙 절대 오차는 일정 표고 기준 8.24m에서 0.93m로 줄었고,
95백분위 절대 오차는 47.94m에서 3.86m로 줄었습니다. 참조 격자를 GLB 지면과
OpenDRIVE 높이에 적용하려면 교량과 지하도로의 상대 높이, 건물 저면 및 자료
공백을 함께 검증해야 합니다. [서울시 등고선·표고점 자료](https://data.seoul.go.kr/dataList/OA-22241/F/1/datasetView.do)

2023년 12월에 마지막으로 수정된 같은 목록의 이전 첨부 파일에는 구 주변 300m
안의 등고선 401개와 표고점 2,859개가 있었습니다. 같은 기준의 유효 격자는
159,169칸(66.57%)이었습니다. 양화로의 1,242m 순방향 경로에 네 꼭짓점의 표고가
모두 있는 구간은 이전 첨부 파일에서 26m였고, 2025년 3월 수정본에서 94m였습니다.
경로 전체에 적용할 때는 이 자료의 공백부터 보완해야 합니다.

출처가 같은 두 판본에서 함께 지지되는 도로 주변 지면 경사도 비교했습니다. 140m
이상의 지상 도로 660개를 살펴보면서, 2025년 게시본에서 중심과 양옆 5m에 표고가
모두 있는 구간을 고르고 2023년 게시본과 비교했습니다. 중심 표고 차의 95백분위수가
2m 이하이고 경사 추정의 차가 0.6%p 이하인 64개 구간을 확인했습니다. 모래내로의
439m 구간은 두 판본에서 +5.45%와 +5.38%였고, 표고 차의 95백분위수는 0.54m였습니다.
방향은 OSM 도형을 따릅니다. 길이별 측정 기록을 `mapo-gu-road-grade-reference.zip`에
담았습니다. 노면에 적용하려면 지면 표고와 실제 도로의 높이를 대조하는 검증이 필요합니다.
[서울시 등고선·표고점 자료](https://data.seoul.go.kr/dataList/OA-22241/F/1/datasetView.do) · [OSM 모래내로](https://www.openstreetmap.org/way/37400418)

모래내로의 원본 OpenDRIVE 77582번 도로와 −1번 차로에서 264.04m에 걸쳐
134개 위치를 검사했습니다. 두 판본에서 모든 위치의 표고를 비교할 수 있었고 차이의
95백분위수는 0.87m였습니다. 두 지면 표고를 평균해 일정 경사로 맞추었을 때 기울기는
+5.687%, 잔차 RMSE는 1.81m였습니다. 원본 차로의 고도차는 −0.944m였습니다.

회생제동 비교를 위한 별도 OpenDRIVE 두 개는 같은 차로에 +5.687%와 −5.687%의
경사를 적용합니다. CARLA 지도 파서에서 각 끝의 고도 변화는 +15.016m와 −15.016m였고,
134개 위치의 수평 좌표가 원본과 일치했습니다. `mapo-moraenae-grade-fixture.zip`에
원본 분리 구간과 두 시험 지도를 넣었습니다. 차량 동역학 비교와 실제 노면 검증은
후속 시험에서 다룰 수 있습니다.
`c01befb882f7c7ccb3f1cd23318758e62889dbe9d63ae9f0ca5c0e2dc6d359ea`

```bash
pip install 'scipy>=1.10,<2' 'pyshp>=2.3,<3'
python scripts/seoul/build-mapo-terrain-reference.py --input inputs/seoul-contours.zip \
  --boundary data/mapo-boundary.geojson --output out/mapo-terrain-reference
python scripts/seoul/audit-mapo-road-grades.py --osm out/mapo.osm.gz --boundary data/mapo-boundary.geojson \
  --older out/terrain-2023/MapoGu-ground-reference.npz --newer out/mapo-terrain-reference/MapoGu-ground-reference.npz \
  --report out/mapo-road-grade-review.json
python scripts/seoul/stage-mapo-grade-fixtures.py --opendrive out/mapo-final/MapoGu.xodr --road-id 77582 --lane-id=-1 \
  --older out/terrain-2023/MapoGu-ground-reference.npz --newer out/mapo-terrain-reference/MapoGu-ground-reference.npz \
  --output out/moraenae-grade-fixtures
```

### 경사별 가속 페달 해제 시험

독립 CARLA 월드 안에 같은 평면 구성의 원본, 오르막, 내리막 차로를 따로 만들었습니다.
Model 3 기준 차량의 질량 1,845kg과 바퀴 설정은 12회 모두 같았습니다. 각 도로에서
가속 페달을 뗀 관성 주행과 회생제동을 각각 두 번씩 2초 동안 측정했습니다.
목표 출발 속도는 8m/s였고 첫 프레임의 실제 출발 속도는 6.814~6.868m/s였습니다.
차로 밖으로 나간 시험 및 접촉 이벤트는 각각 0건이었습니다.

| 차로 | 관성 주행 평균 감속 | 회생제동 적용 평균 감속 | 감속 증가량 |
| --- | ---: | ---: | ---: |
| 오르막 +5.687% | 2.502m/s² | 2.896m/s² | 0.394m/s² |
| 원본 모래내로 | 2.183m/s² | 2.617m/s² | 0.435m/s² |
| 내리막 −5.687% | 1.905m/s² | 2.346m/s² | 0.441m/s² |

회생제동에는 모델 저장소의 신호를 그대로 사용했습니다. 차량 속도가 2m/s 이상일 때
기준 종감속 명령은 0.8m/s²이며 마찰 브레이크는 0입니다. 표에는 물리 엔진에서 읽은
실제 속도 변화를 표시했습니다. `mapo-moraenae-native-grade-regeneration.zip`에
시험 XODR과 원본 속도 및 명령 기록을 넣었습니다.
`bcdb7e96a51353da1feb4935fae78cc750b2acdf80c0954b0f537a03c7cc5a7f`
[모델 저장소](https://github.com/pkssteve/auto_driving)

```bash
python scripts/seoul/smoke-mapo-pedestrian.py --generate-only --port 2726 \
  --opendrive out/moraenae-native/Moraenae-grade-dose-world.xodr --cache out/moraenae-generate-cache
PYTHONPATH=/path/to/auto_driving python scripts/seoul/smoke-mapo-grade-regeneration.py \
  --port 2726 --cache out/moraenae-probe-cache --opendrive out/moraenae-native/Moraenae-grade-dose-world.xodr \
  --fixture out/moraenae-native/grade-dose-roads.json --report out/moraenae-native-result.json
```

공개 Copernicus GLO-30의 마포구 해당 구간을 읽어 경계 안의 픽셀 31,589개를
검증했습니다. 높이 범위는 2.45–106.49m였고 중앙값은 16.70m였습니다.
이 수치표면모델에는 건물과 식생의 높이가 들어 있습니다. 지면 높이 후보로는
국토지리정보원의 공개 수치표고모델도 확인했습니다. 이 자료는 IMG 형식으로 제공됩니다.
[Copernicus DEM 공개 자료](https://registry.opendata.aws/copernicus-dem/) ·
[국토지리정보원 공개 수치표고모델](https://www.data.go.kr/data/15059920/fileData.do)

## 망원2주민센터 횡단보도 보충

서울시 2021년 조사 면형과 2026년 8월 24일 시설 목록을 횡단보도 관리번호로 비교했습니다.
마포구 시설 목록 949건 중 889건은 경계 안의 이전 조사 면형과 번호가 일치했습니다.
면형 면적 3–350㎡, 시설 중심과 면형 사이 거리 2m 이하를 적용하면 865건이 남았으며,
그중 598건은 최신 시설 목록에 보행등이 등록돼 있었습니다. 조사 시점이 서로 달라
이 번호와 위치의 일치만으로 현재 도색 범위를 확정할 수 없습니다.
[서울시 횡단보도 조사 면형 OA-15554](https://data.seoul.go.kr/dataList/OA-15554/F/1/datasetView.do) · [서울시 교차로 및 횡단보도 시설·위치정보 OA-23081](https://data.seoul.go.kr/dataList/OA-23081/F/1/datasetView.do)

MAP 허용 방향을 기존 차로에 대응한 회전 34개의 기준 차량 이동 범위를 확인했습니다.
기존 GLB의 횡단보도 표시와 겹친 회전은 6개였고, 시설 번호와 위치가 검증된 서울시 조사
면형과 겹친 회전은 31개였습니다. 겹친 횡단보도 42개 중 35곳에서 기존 표시 면적이
조사 면형의 5% 미만이었습니다. 망원2주민센터입구의 동일 접근 차로 76463에서 좌회전
경로는 조사 면형 1곳과 7.444㎡, 우회전은 2곳과 각각 13.363㎡와 7.714㎡ 겹쳤습니다.
이 면적은 차량 외곽을 진입로·회전 연결로·유출로에서 이어 계산했습니다.
[회전 경로와 보충 메시 검증 수치](../data/mapo-signal-tests/mapo-mangwon-official-crosswalk-supplement.json)

망원2주민센터입구의 조사 면형 세 곳에 대해 `tile_2_-4.glb`의 평탄한 도로에만
도색을 추가할 수 있는 별도 GLB를 생성했습니다. 조사 면형과 같은 번호의 최신 시설 중심이
세 곳 모두 면형 안에 있었습니다. 도색 면적 83.351㎡와 삼각형 80개를 확인했고, 공식 파일을
다시 받아 원본 해시와 ZIP CRC를 검사한 뒤 만든 GLB도 바이트가 일치했습니다. 띠 폭 0.50m,
간격 1.00m와 표면 위 높이 0.038m는 시뮬레이터 묘사 설정입니다. 보행등 주기, 보행자와의
접촉, 차량 양보는 이 단계에서 다루지 않았습니다.
[검증 수치와 원본 식별자](../data/mapo-signal-tests/mapo-mangwon-official-crosswalk-supplement.json)

파일을 재생성하려면 카탈로그에서 첨부를 받아 SHA-256을 위 수치 파일과 비교합니다. 원래의
마포 경계에서 `extract-mapo-official-crosswalk-polygons.py --locations FILE.xlsx --survey-archive FILE.zip --boundary data/mapo-boundary.geojson --output crossings.geojson.gz`를 실행합니다.
별도 표시는 원래 타일과 그 결과를 `stage-mapo-official-crosswalk-supplement.py --source-tile tile_2_-4.glb --collection crossings.geojson.gz --crosswalk 06-0000018729 --crosswalk 06-0000018727 --crosswalk 06-0000018730 --output mangwon-crosswalks.glb --report mangwon-crosswalks.json`에 지정하면 됩니다.
Python의 openpyxl, pyproj, pyshp, NumPy와 Shapely가 필요합니다.

## 공개 보행망과 횡단보도 양안 보도 비교

서울시 마포구 도보망에는 노드 8,662개, 링크 11,657개와 횡단보도 플래그 973개가 있습니다.
별도 대로변 횡단보도 자료는 노드 1,059개와 링크 611개를 제공합니다. 두 자료에서 횡단보도
링크 번호 일치가 0개라 번호를 동일 키로 사용하지 않고 미터 단위의 형상을 비교했습니다.
대로변 자료와 앞서 살핀 조사 면형 865곳 중 2m 이상 겹치는 쌍은 410개였고, 선 길이의
65% 이상이 조사 면형에 있으며 출입 노드가 0.25m 이내인 조합은 241개였습니다.
[서울시 마포구 도보망 OA-21208](https://data.seoul.go.kr/dataList/OA-21208/S/1/datasetView.do) · [서울시 대로변 횡단보도 OA-21209](https://data.seoul.go.kr/dataList/OA-21209/S/1/datasetView.do)

이 중 기존 마포 타일의 양안 보도가 공식 선의 두 끝에서 각각 2m 이내인 후보는 20곳입니다.
독립 공개 도보망의 양안에서 보행 전용이나 보행·자전거 겸용 구조를 모두 확인한 곳은 0곳으로,
이는 두 자료의 공간 정합성과 범위를 확인한 수치입니다. 망원2주민센터입구의 조사 면형 두 곳과
공식 대로변 횡단선을 일부 대조했으며, 가까운 접근선은 차량과 보행자를 모두 포함하는 공유 링크였습니다.
[관측 수치, 후보와 원본 다이제스트](../data/mapo-signal-tests/mapo-pedestrian-crosswalk-network-audit.json)

두 서울시 시트의 시군구명 필터를 마포구로 선택해 CSV를 받으면 `audit-mapo-crosswalk-network.py
--pedestrian-network network.csv --major-crosswalks crosswalks.csv --survey crossings.geojson.gz
--district out/mapo-final --report audit.json`으로 다시 검증할 수 있습니다. 원본 도보망은 두 번
다운로드할 때 행 순서가 달랐습니다. 노드와 링크 번호 순으로 정렬한 뒤 모든 열을 검증하면 내용의 SHA-256과 20개 후보가 일치했습니다.

### 신수천주교회 보행 경로와 좌회전 접근로

대로변 자료의 보행 링크 2282는 길이 27.634m 중 20.096m가 횡단보도
`06-0000001322`의 조사 면형 안에 있습니다. 기존 마포 Detour에서 양쪽 끝을 보도에
1.533m와 0m 옮기면 길이 28.951m의 연속 경로가 나왔습니다. 경로는 횡단 폴리곤
5개를 지나며 조사 면형 안에 20.049m, 기존 GLB 도색 위에 19.292m가 있습니다.
115×100m 범위만 따로 빌드한 Nav 파일은 78,776바이트입니다. 이 범위의 별도 Nav는 양안
경로를 유지하고 첫 끝의 보도 투영 거리를 1.533m에서 1.467m로 줄였습니다.
[신수천주교회 보행 경로 검증](../data/mapo-signal-tests/mapo-sinsucheon-pedestrian-conflict-geometry.json)

같은 곳의 C-ITS 교차로 2259에서 차량 접근 차로 71610의 좌회전 경로가 보행 경로와
차로 위치 `s=22.484m`에서 교차합니다. 공개 그룹20이 대응하는 차량 신호 위치는
`s=32.480m`이므로 보행 경로가 그보다 9.996m 앞에 있습니다. 이후 차량과 보행자의
공동 시험에서는 보행 경로 앞에 차량을 대기시키는 단계를 따로 둬야 합니다. 위 결과는
정적 경로 계산이며 실제 차량의 정차 또는 보행자의 움직임은 측정하지 않았습니다.
[서울 C-ITS 차로 및 노드](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10147) · [좌회전·보행 경로 검증](../data/mapo-signal-tests/mapo-sinsucheon-pedestrian-conflict-geometry.json)

![신수천주교회에서 보행 경로와 좌회전 차량이 만나는 곳과 차량 신호 위치](media/mapo-sinsucheon-crossing-geometry.png)

다음 명령은 기존 도로와 보도에서 해당 범위의 Recast 입력을 만듭니다. 이후 RecastBuilder로
생성한 `.bin`을 `audit-mapo-navigation MapoGu.bin 4002.31914 3524.33273 3999.81155 3551.85236`에 지정하면
이 두 위치의 Detour 경로와 횡단 폴리곤 수를 재현할 수 있습니다.

```bash
python scripts/seoul/export-mapo-navigation.py --district out/mapo-final --output out/Sinsu.obj \
  --tile 6_-6 --clip-min 3945 -1 3485 --clip-max 4060 72 3585 \
  --recast-tile-cells 176 --recast-monotone --recast-detail-spacing-m 1.2 --recast-detail-error-m .01
```
