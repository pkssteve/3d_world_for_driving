# 서울 3D 탐험

서울 25개 구의 GLB, 흰 차선, 노란 중앙선과 신호 시설을 한 HTML에 담습니다.
다운로드한 HTML을 브라우저에서 열면 지도 자체는 외부 요청 없이 작동합니다.
기본 위치는 마포구 상암동의 모의 신호 지점입니다. 오른쪽 지도 또는 상단 자치구 목록을 이용해
이동할 수 있습니다.

- W, A, S, D로 수평 이동합니다.
- 방향키 또는 마우스 드래그로 바라보는 방향을 조절합니다.
- Q와 E로 높이를 조절하고 Shift로 빠르게 이동합니다.
- R을 누르면 선택한 구의 시작 위치로 돌아갑니다.
- 휴대폰에서는 방향 버튼을 눌러 이동하고 장면을 손가락으로 밀어 시점을 돌립니다.
- 두 손가락을 벌리거나 오므리면 확대하거나 축소합니다.
- 상승·하강 버튼으로 높이를 바꾸고 지도 버튼에서 거리·상공 시점과 지도 레이어를 선택합니다.

지도 데이터는 [서울 25개 구 빌드](../docs/seoul-25-districts.md)에서 준비합니다.
빌드에는 Node.js와 Python의 pyproj, shapely가 필요합니다. 뷰어는 WebGL과 브라우저의
gzip 압축 해제 기능을 사용합니다.

    npm --prefix viewer ci
    npm --prefix viewer run build
    python viewer/build.py --scene path/to/seoul --bundle-js viewer/viewer.bundle.js --three-license viewer/node_modules/three/LICENSE --centerlines path/to/seoul-surveyed-centerline-overlay.zip --white path/to/seoul-surveyed-white-lane-overlay.zip --signals path/to/seoul-municipal-facilities.zip --output Seoul-3D.html

웹에 올릴 때는 같은 명령에서 `--hosted --output dist/index.html`을 사용합니다.
`dist/tiles/`을 함께 배포하면 현재 위치 주변 타일만 브라우저가 불러옵니다.

## 서울 거리와 교통 시뮬레이션

화면 상단의 **신호 보기**는 선택한 구의 가까운 신호 지점으로 이동합니다.
**지도 → 교통 동작 보기**에서 직진, 좌·우회전, 비보호 좌회전, 유턴 장면을
고를 수 있습니다. 차량이 지나는 구역을 비운 뒤 보행자가 횡단합니다. 보호 회전은
화살표 신호를 따르고 비보호 좌회전은 반대편 진입 차량에 양보합니다. 유턴을
시연하는 구간에는 파란 궤적을 표시합니다. 이 동작과 신호 주기는 시뮬레이션 설정입니다.

서울시 2026년 가로수 자료의 좌표를 공통 좌표로 바꾸어 25개 구에 배치합니다.
수종에 따라 수관 모양과 색을 나누고 높이는 시각화를 위한 근사값을 사용합니다.
신호 시나리오는 실제 위치와 면형이 일치하는 횡단보도, 주변 서울시 신호 부착대,
지상의 OSM 양방향 도로를 대조해 구성합니다.

    PYTHONPATH=scripts/seoul python viewer/build-streetscape.py --world path/to/seoul --trees path/to/trees.xlsx --paint path/to/surveyed-crosswalk-overlay.zip --facilities path/to/seoul-municipal-facilities.zip --crosswalk-polygons path/to/A004_A.zip --crosswalk-locations path/to/crosswalk-locations.xlsx --output path/to/streetscape
    PYTHONPATH=scripts/seoul python viewer/build-traffic-routes.py --world path/to/seoul --sites path/to/streetscape/traffic-scenes.json --paint path/to/surveyed-crosswalk-overlay.zip --facilities path/to/seoul-municipal-facilities.zip --crosswalk-polygons path/to/A004_A.zip --crosswalk-locations path/to/crosswalk-locations.xlsx --output traffic-candidates.json
    PYTHONPATH=scripts/seoul python viewer/align-traffic-lanes.py --world path/to/seoul --traffic traffic-candidates.json --survey path/to/seoul-lanes.zip --output traffic-aligned.json --report alignment.json
    node viewer/verify-traffic-routes.js traffic-aligned.json traffic-verified.json traffic-report.json
    node --test viewer/traffic-motion.test.js

앞선 뷰어 빌드 명령에 `--crosswalks path/to/surveyed-crosswalk-overlay.zip`,
`--trees path/to/streetscape/seoul-street-trees.zip`, `--traffic traffic-verified.json`을
추가하면 교통 시나리오와 거리 레이어가 반영됩니다.

중앙선과 차선은 같은 지상 도로 메시에서 검사합니다. 점선은 측량 선형
전체에서 생성한 뒤 타일에 맞춰 잘라냅니다. 횡단보도 주변과 도로 밖의
도색을 제외하고 노란 중앙선과 흰 차선이 겹치는 곳은 중앙선을 남깁니다.
중앙선의 양쪽 접근 구간은 도색을 자르기 전에 지상 도로의 공통 선형에
맞춥니다. 교차로에서 경로가 갈라지거나 흰 차선 자료와 충돌하는 곳은
측량 선형을 사용합니다.

    PYTHONPATH=scripts/seoul python viewer/build-road-paint.py --world path/to/seoul --survey path/to/seoul-lanes.zip --crosswalks path/to/surveyed-crosswalk-overlay.zip --old-yellow path/to/previous-centerlines.zip --old-white path/to/previous-white-lanes.zip --output road-paint --jobs 4

`road-paint/centerlines.zip`, `road-paint/white-lanes.zip`을 뷰어에 넘깁니다.
`road-paint/marking-verification.json`에는 이전 버전과 새 메시 검사 결과가 기록됩니다.
횡단보도 양쪽의 중앙선을 같은 지점에서 비교하려면 아래 명령으로 두 GLB 자료를 검사합니다.

    PYTHONPATH=scripts/seoul python viewer/audit-centerline-crossings.py --world path/to/seoul --crossings traffic-verified.json --before path/to/previous-centerlines.zip --after road-paint/centerlines.zip --report crossing-comparison.json

양쪽 중앙선의 연결 상태가 나빠진 지점이 있으면 빌드 명령에
`--review-report crossing-comparison.json --reuse-paint road-paint`를 추가해
해당 접근로가 들어 있는 타일을 새 출력 폴더에서 다시 생성합니다.

중앙선의 끊김은 결과 GLB에서 찾습니다. 측량 실선 안에서 도색이 비는 구간과
같은 방향으로 이어지는 실선 끝점을 검사합니다. 양쪽에 기존 도색이 있고
도로 면이 이어지는 구간에 도색을 추가합니다. 점선, 횡단보도, 교차로와
차선 표시 주변은 각 표시의 위치를 대조해 제외합니다.

    PYTHONPATH=scripts/seoul python viewer/repair-centerline-gaps.py --world path/to/seoul --survey path/to/seoul-lanes.zip --crosswalks path/to/surveyed-crosswalk-overlay.zip --yellow road-paint/centerlines.zip --white road-paint/white-lanes.zip --traffic traffic-verified.json --review crossing-comparison.json --output gap-repair

`gap-repair/centerlines.zip`에 기존 도색과 검증된 연결을 담습니다.
`gap-repair/gap-repair-report.json`에는 각 구간의 좌표와 렌더용 메시 검사 결과가 기록됩니다.
서울시 방향표시와 같은 진행 방향의 차도에서 확인한 유턴 개구부 6곳은
`data/seoul-official-turn-openings.json`에 기록돼 있습니다. 중앙선 연결과
재정렬 과정에서 이 구간을 채우는 도색은 제외합니다.
[서울시 방향표시 자료](https://data.seoul.go.kr/dataList/OA-15536/S/1/datasetView.do)
읽어 들인 GLB에서 연결 검사에 실패한 후보가 있으면
`--resume-report gap-repair/gap-repair-report.json`과 별도 출력 폴더를 지정해
검사를 통과한 후보만 다시 생성합니다.

연결부 양측의 위치가 서로 어긋나는 경우,
기존 GLB의 도색 단면을 읽어 가까운 도로 축에서 놓인 위치를 비교합니다.
양쪽 실선의 종류와 방향이 일치하면 해당 연결부의 도색을 한 선형으로 다시 생성합니다.

    PYTHONPATH=scripts/seoul python viewer/realign-centerline-joints.py --world path/to/seoul --survey path/to/seoul-lanes.zip --crosswalks path/to/surveyed-crosswalk-overlay.zip --yellow gap-repair/centerlines.zip --white road-paint/white-lanes.zip --traffic traffic-verified.json --output aligned-joints

`aligned-joints/joint-verification.json`에서 보정 전후 도색 단면 간 거리와
중앙선을 다시 그린 구간을 확인할 수 있습니다.

시작 화면의 도로는 배포 HTML에서 출발 교차로와 카메라를 읽어 검수합니다.
정면 횡단보도와 뒤쪽 도로가 같은 왕복 4차로라면 측량 실선 구간을 각 방향에서
같은 도로 축으로 대조합니다.

    node viewer/startup-view.mjs dist/index.html > startup-view.json
    PYTHONPATH=scripts/seoul python viewer/repair-startup-road.py --world path/to/seoul --view startup-view.json --survey path/to/seoul-lanes.zip --crosswalks path/to/surveyed-crosswalk-overlay.zip --yellow aligned-joints/centerlines.zip --white road-paint/white-lanes.zip --output startup-road

`startup-road/startup-road-verification.json`에는 정면과 뒤쪽의 도색 단면을
배포용 메시에서 읽은 보정 전후 값이 기록됩니다.

목동중앙로의 검토된 안전지대(서울시 A005_A 시설 ID `14-0000018350`) 안에 들어간
중앙선 끝을 21차 타일에서 잘라냅니다. 수정 전에 A058_L 중앙선과 거리, 흰색 차선과
횡단보도 겹침을 검사합니다. 생성된 GLB를 다시 읽어 변경 대상 밖 삼각형과 나머지 타일을 비교합니다.

```bash
PYTHONPATH=scripts/seoul python viewer/repair-yangcheon-safety-zone.py --world path/to/seoul --survey path/to/seoul-lanes.zip --crosswalks path/to/surveyed-crosswalk-overlay.zip --yellow release-v21/centerlines.zip --white path/to/white-lanes.zip --output mokdong-safety-zone
```

[서울시 안전지대 원본](https://data.seoul.go.kr/dataList/OA-15533/S/1/datasetView.do)

[서울시 가로수 위치](https://data.seoul.go.kr/dataList/OA-22904/S/1/datasetView.do) ·
[서울시 횡단보도 면 자료](https://data.seoul.go.kr/dataList/OA-15554/F/1/datasetView.do) ·
[서울시 신호등 부착대](https://data.seoul.go.kr/dataList/OA-15546/A/1/datasetView.do)

지도와 건물 위치는 OSM, 시내 도로 표시와 신호 시설은 서울시 공개 데이터에
기반합니다. 도로의 지상층 중심 메시를 탐험하는 카메라를 제공하며 지도에서
확정한 차량 물리나 신호 일정은 각각의 실험에서 검증합니다.

[OpenStreetMap 저작권](https://www.openstreetmap.org/copyright) ·
[서울 열린데이터광장](https://data.seoul.go.kr/)

### Citywide traffic and approach signals

The viewer's city network is generated separately from the 3D tile assets. Start with
the same Seoul scene directories and signal scenarios as the base viewer. Aggregate
all twelve 2025 monthly Seoul TOPIS detector workbooks using
`python viewer/topis-traffic.py SCENE WORKBOOKS topis.json`. This excludes missing
hours and detectors without at least 30 valid days for every hour. It keeps the
reported traffic volumes in vehicles per hour per detector direction.

Run `python viewer/build-city-traffic.py --help` for the inputs. Use the Seoul
signal-arm CSV, the Seoul C-ITS intersection CSV, and a JSON dictionary of the 25
districts' apartment-building counts from the Korea Real Estate Board inventory.
An optional NGII C1_TRAFFICLIGHT shapefile with its original projection takes
priority when a head location can be associated with an approach. Seoul's survey
is the next position source. The generator estimates a head for any eligible
unmatched inbound direction and omits unobserved junctions with two narrow street
axes. The generated signal cycle and inferred positions are simulation data.

The worker samples regional traffic demand at 27% of estimated road occupancy.
The lane enrichment step reads directional lane tags and supplies individual
lane paths. The city displays separately controlled through lights and protected
left arrows. Vehicles stop behind marked lines on yellow and red. Vehicles
already committed on green clear the junction whenever space permits. Right
turns stop before the matched outgoing crosswalk and yield to pedestrians.
On red, a right turn also requires a stop at the incoming line. Run
`enrich-right-turn-crossings.py --help` to associate the traffic graph with
the survey overlay. The worker compares vehicle footprints before advancing and
updates distant vehicles at a lower rate. Seoul time selects the initial
traffic period and lighting. A period change updates the lighting and adjusts
traffic counts outside the visible radius.

Build the browser worker from `city-traffic-worker.js` with the same esbuild
settings as the viewer entry point and pass the network and worker bundle as
`--city-traffic` and `--city-traffic-worker` to `viewer/build.py`. Hosted builds
keep the large compressed file out of the initial HTML. Only vehicles within
320 m and signal heads within 370 m in the camera's view get rendered instances.
CPU movement and signal state are independent of what is rendered.

Run `node --test viewer/traffic-motion.test.js viewer/city-traffic.test.js` and
`node viewer/verify-city-traffic.mjs NETWORK SCENARIOS STARTUP REPORT` to check
all signal groups, directed edges, startup crossing, time bands, and continued
off-screen movement. Create STARTUP with `node viewer/startup-view.mjs INDEX`.

- [Seoul TOPIS traffic counts](https://topis.seoul.go.kr/refRoom/openRefRoom_2.do)
- [Seoul traffic signal fixtures](https://data.seoul.go.kr/dataList/OA-15546/S/1/datasetView.do)
- [Seoul C-ITS intersection positions](https://data.seoul.go.kr/dataList/OA-21674/L/1/datasetView.do)
- [NGII high-definition road map](https://www.data.go.kr/data/15059912/fileData.do)
- [Korea Real Estate Board apartment inventory](https://www.data.go.kr/data/15106861/fileData.do)

### Continuous Seoul view

District selection moves the camera within one shared coordinate frame. Nearby
tiles still supply the detailed streets and buildings. The city overview mesh
fills the rest of Seoul and its per-tile mask hides a region only once the
corresponding detailed tile has loaded. The Seoul-wide map button fits all 25
districts into the current screen shape. The high viewpoint draws the overview
with the dedicated tall landmark models.

Create the overview with
`python viewer/build-city-overview.py SCENE overview.glb report.json`. It reuses
the tiled ground and water, combines the main OSM roads, and aggregates building
roofs to keep district skylines visible at a distance. Compile the viewer as
usual and pass the GLB to `viewer/build.py --city-overview`.

### Lotte World Tower

Run `python viewer/prepare-lotte-tower.py SCENE detail-tile.zip landmark.json`
to remove the old overlapping tower blocks from their detailed tile.
Pass `--base-overrides detail-tile.zip` to both the overview generator and
`viewer/build.py`, and pass `--lotte-tower landmark.json` to the viewer build.
The same procedural tower is visible at both levels of detail. The query
`?view=lotte-world-tower` selects its Jamsil viewpoint.

### Seoul relief and parks

Use `/usr/bin/python3 viewer/build-ground-relief.py DEM PARK_ZIP GRID REPORT`
with the projected Seoul FABDEM crop and the Seoul OA-15529 park shapefile ZIP.
The builder records the 60 m display grid, 16 m display datum and named views.
Pass `--ground-relief GRID --landscape-views REPORT` to `viewer/build.py`.
The underlying CARLA mesh and traffic graph stay independent of the viewer
relief. Detailed roads are clipped to the terrain grid triangles before
applying their elevations. Park colors use the municipal boundaries and the
existing OpenStreetMap green spaces and paths.

- [FABDEM V1-2 source and license](https://doi.org/10.5523/bris.s5hqmjcdj8yo2ibzi9b4ew3sn)
- [Seoul park boundaries](https://data.seoul.go.kr/dataList/OA-15529/F/1/datasetView.do)

### Landmarks, transit and building clearance

**지도 → 랜드마크 선택** focuses the camera on a mapped public site or
apartment complex. The models use mapped outlines and the reference links in
`seoul-civic-profiles.json` and `seoul-apartment-profiles.json`.

Run `prepare-seoul-landmarks.py --help`, `prepare-seoul-transit.py --help`
and `trim-buildings-to-streets.py --help` for the asset builders. The transit
builder combines the Seoul bus and subway coordinate tables with mapped subway
entrances. The building builder compares existing roofs with ground-level road
surfaces. Optional Overture building outlines are accepted as newline-delimited
records containing `geometry`, `height_m`, and `subtype`.

Use the resulting replacement archive for both overview and detailed tiles.
Pass the transit and landmark files as `--transit` and `--landmarks`.
Include `--building-infill` when deploying Overture-derived buildings.
