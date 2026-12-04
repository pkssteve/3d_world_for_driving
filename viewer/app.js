import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { preferredDistrictTraffic, trafficView } from "./traffic-motion.js";
import { trafficLayer, treeLayer } from "./streetscape.js";
import { seoulTrafficPeriod } from "./city-traffic.js";
import { cityTrafficLayer, openCityTrafficWorker } from "./city-traffic-layer.js";
import { attachCityOverview, cityViewPose, DETAIL_ALTITUDE } from "./city-overview.js";
import { lotteTowerView, lotteWorldTower } from "./lotte-world-tower.js";
import { decodeRelief, placeOnTerrain, terrainLayer } from "./ground-relief.js";
import { createSeoulLandmark, retainSkylineDetail, seoulLandmarkView } from "./seoul-landmarks.js";
import { parseMapCoordinates } from "./coordinates.js";
import { transitLayer } from "./transit-layer.js";

const el = id => document.getElementById(id);
const sceneData = JSON.parse(el("scene-index").textContent);
const landmark = sceneData.lotteTower;
const requestedView = new URLSearchParams(location.search).get("view");
if (sceneData.buildingInfill) el("building-source").hidden = false;
const landscape = sceneData.landscapeViews?.[requestedView];
const landmarks = sceneData.landmarks ?? [];
const selectedLandmark = landmarks.find(item => item.id === requestedView);
const landmarkSelect = el("landmark-select");
let relief = null;
let updateTransit = null;
const groundAt = (x, z) => relief?.heightAt(x, z) ?? 0;
const viewport = el("viewport");
const loader = new GLTFLoader();
const scene = new THREE.Scene();
scene.background = new THREE.Color("#c4d9de");
scene.fog = new THREE.Fog("#c4d9de", 1250, 5100);
const camera = new THREE.PerspectiveCamera(62, 1, .9, 45000);
const coordinateReadout = el("picked-coordinate");
const coordinateRay = new THREE.Raycaster();
const mapCanvas = el("minimap");
const map = mapCanvas.getContext("2d");
const select = el("district");
const loading = el("loading");
const mapButton = el("mobile-map");
const wantedKeys = new Set();
const held = new Set();
const touchHeld = new Map();
const touchPointers = new Map();
const entries = new Map();
const [west, southZ, east, northZ] = sceneData.bounds;
const tileSize = sceneData.tile_size;
const layers = { paint: el("show-paint").checked, signals: el("show-signals").checked, trees: el("show-trees").checked };
const sites = sceneData.traffic ?? [];
const traffic = trafficLayer(scene, sites);
const trafficButton = el("traffic-focus");
const maneuverSelect = el("maneuver");
const trafficStatus = el("traffic-status");
const trafficOption = el("show-traffic");
const periodSelect = el("traffic-period");
let cityTraffic = null;
let overview = null;
let cityOverviewLocked = false;
const overviewButton = el("city-overview");
let demoTraffic = false;
periodSelect.value = seoulTrafficPeriod();
const trafficLabels = { red: "차량 정지", yellow: "차량 황색", green: "차량 통행" };
trafficButton.hidden = el("traffic-option").hidden = !sites.length;
traffic.visible = trafficOption.checked;
el("tree-option").hidden = !Object.values(sceneData.tiles).some(tile => tile.trees);
const maneuverLabels = { straight: "직진", left: "좌회전", right: "우회전",
  permissive: "비보호 좌회전", uturn: "유턴" };
function showsManeuver(site, mode) {
  return site.vehicleRoutes?.some(route => route.gates.some(gate => gate.mode === mode));
}
for (const [mode, label] of Object.entries(maneuverLabels)) {
  if (sites.some(site => showsManeuver(site, mode))) maneuverSelect.add(new Option(label, mode));
}
maneuverSelect.hidden = maneuverSelect.options.length < 2;
const controlledKeys = new Set([
  "KeyW", "KeyA", "KeyS", "KeyD", "KeyQ", "KeyE",
  "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "ShiftLeft", "ShiftRight", "KeyR"
]);
const position = new THREE.Vector3(...sceneData.start);
let yaw = 0.55;
let pitch = -.36;
let districtName = "마포구";
let headingDistrict = "마포구";
let activeLoads = 0;
let hasLoaded = false;
let dirty = true;
let lastTilesUpdate = -Infinity;
let lastTelemetry = -Infinity;
let dragging = null;
let pinchSpan = 0;

const skyLight = new THREE.HemisphereLight("#eef9fb", "#7c816a", 2.25);
scene.add(skyLight);
const sun = new THREE.DirectionalLight("#fff3d8", 2.0);
sun.position.set(-2500, 3400, -1900);
scene.add(sun);
const lighting = {
  morning: ["#c7d9db", "#ffdfb4", 2.0, 2.2, 1800],
  day: ["#c4d9de", "#fff3d8", 2.25, 2.0, 3400],
  night: ["#33435c", "#efaa73", 1.05, 1.25, 660],
  dawn: ["#747e98", "#ffd0a0", 1.30, 1.08, 940],
};
function applyLighting(period) {
  const [sky, sunColor, ambient, direct, elevation] = lighting[period] ?? lighting.day;
  scene.background.set(sky);
  scene.fog.color.set(sky);
  skyLight.intensity = ambient;
  sun.color.set(sunColor);
  sun.intensity = direct;
  sun.position.y = elevation;
  viewport.dataset.lighting = period;
  dirty = true;
}
applyLighting(periodSelect.value);
const tower = landmark ? lotteWorldTower(landmark) : null;
if (tower) {
  retainSkylineDetail(tower);
  scene.add(tower);
}
const landmarkGroups = new Map();

function updateLandmarks() {
  for (const item of landmarks) {
    const [x, , z] = item.position;
    const range = item.range ?? 2850;
    const skyline = item.model === "n-tower" || item.model === "tower-63";
    const visible = skyline || (item.model === "gt" && cityOverviewLocked) ||
      (x-position.x)**2 + (z-position.z)**2 + position.y**2 <= range**2;
    let group = landmarkGroups.get(item);
    if (visible && !group) {
      group = createSeoulLandmark(item, groundAt);
      group.position.y += groundAt(x, z);
      if (skyline) retainSkylineDetail(group);
      scene.add(group);
      landmarkGroups.set(item, group);
    }
    if (group) {
      group.visible = visible;
      const detail = group.getObjectByName("Detail");
      if (detail) detail.visible = visible && Math.hypot(x-position.x,z-position.z,position.y)<720;
    }
  }
}

function errorMessage(message) {
  el("loading-text").textContent = message;
  loading.classList.add("error");
  loading.hidden = false;
  viewport.dataset.ready = "error";
}

function dispose(group) {
  group.removeFromParent();
  group.traverse(object => {
    if (!object.isMesh) return;
    object.geometry.dispose();
    for (const material of [object.material].flat()) material.dispose();
  });
}

async function decodedAsset(asset) {
  let stream;
  if (viewport.dataset.tileSource === "hosted") {
    const response = await fetch(`./tiles/${asset}.bin`);
    if (!response.ok || !response.body) throw new Error("Asset missing");
    stream = response.body;
  } else {
    const payload = el(asset);
    if (!payload) throw new Error("Asset missing");
    const compressed = Uint8Array.from(atob(payload.textContent.trim()), value => value.charCodeAt(0));
    stream = new Blob([compressed]).stream();
  }
  return new Response(stream.pipeThrough(new DecompressionStream("gzip")));
}

function syncTraffic() {
  traffic.visible = trafficOption.checked;
  traffic.details = demoTraffic || !cityTraffic;
  if (cityTraffic) cityTraffic.visible = trafficOption.checked && !demoTraffic;
  dirty = true;
}

async function loadCityTraffic() {
  if (!sceneData.cityTraffic) return;
  try {
    const remoteResult = sceneData.trafficWorker
      ? await openCityTrafficWorker(periodSelect.value, { x: position.x, y: position.y, z: position.z },
        sceneData.walkingNetwork).catch(() => null)
      : null;
    const data = remoteResult?.data ?? await (await decodedAsset(sceneData.cityTraffic)).json();
    const walkingData = !remoteResult && sceneData.walkingNetwork
      ? await (await decodedAsset(sceneData.walkingNetwork)).json() : null;
    cityTraffic = cityTrafficLayer(scene, data, periodSelect.value, remoteResult?.remote, groundAt, walkingData);
    cityTraffic.period = periodSelect.value;
    viewport.dataset.trafficEngine = remoteResult ? "worker" : "main";
    traffic.connectedCrossings = data.signals.map(signal => signal[6]).filter(index => index >= 0);
    el("period-option").hidden = false;
    viewport.dataset.network = "ready";
    syncTraffic();
  } catch (error) {
    viewport.dataset.network = "unavailable";
    console.error("Seoul traffic data could not be loaded", error);
  }
}

async function glb(asset) {
  const data = await (await decodedAsset(asset)).arrayBuffer();
  return (await loader.parseAsync(data, "")).scene;
}

async function loadGround() {
  if (!sceneData.groundRelief) return;
  try {
    relief = decodeRelief(await (await decodedAsset(sceneData.groundRelief)).arrayBuffer());
    scene.add(terrainLayer(relief));
    if (tower) tower.position.y += groundAt(tower.position.x, tower.position.z);
    traffic.heightAt = groundAt;
    viewport.dataset.terrain = "ready";
    el("terrain-source").hidden = false;
  } catch (error) {
    relief = null;
    viewport.dataset.terrain = "unavailable";
    console.error("Seoul relief could not be loaded", error);
  }
}

function landscapeView(view) {
  const [x, z] = view.target, dx = -550, dz = 780;
  const altitude = 280;
  return { position: [x + dx, altitude, z + dz], yaw: Math.atan2(-dx, dz),
    pitch: Math.atan2(groundAt(x, z) - groundAt(x + dx, z + dz) - altitude + 23, Math.hypot(dx, dz)) };
}

async function loadOverview() {
  if (!sceneData.cityOverview) return;
  try {
    const group = await glb(sceneData.cityOverview);
    if (relief) placeOnTerrain(group, relief, true);
    overview = attachCityOverview(group);
    for (const [key, entry] of entries) {
      if (entry.state === "ready") overview.setDetailed(key, true);
    }
    scene.add(group);
    overviewButton.hidden = false;
    viewport.dataset.overview = String(overview.tileCount);
    dirty = true;
  } catch (error) {
    viewport.dataset.overview = "unavailable";
    console.error("Seoul overview could not be loaded", error);
  }
}

function applyCityView() {
  const view = cityViewPose(sceneData.bounds, camera.aspect, camera.fov);
  position.set(...view.position);
  yaw = view.yaw;
  pitch = view.pitch;
  camera.zoom = 1;
  camera.updateProjectionMatrix();
  dirty = true;
}

function syncLayers() {
  scene.traverse(object => {
    if (object.userData.overlay && object.userData.overlay !== "trees") object.visible = layers[object.userData.overlay];
  });
  for (const [key, entry] of entries) updateTrees(key, entry);
  dirty = true;
}

function updateTrees(key, entry) {
  if (!entry.trees) return;
  const [col, row] = key.split("_").map(Number);
  const distance = Math.hypot((col + .5) * tileSize - position.x, -(row + .5) * tileSize - position.z);
  const visible = layers.trees && distance < 1650;
  if (entry.trees.visible !== visible) {
    entry.trees.visible = visible;
    dirty = true;
  }
}

function loadTile(key) {
  const tile = sceneData.tiles[key];
  const entry = { state: "loading" };
  entries.set(key, entry);
  activeLoads++;
  const group = new THREE.Group();
  glb(tile.base).then(base => {
    if (entries.get(key) !== entry || !wantedKeys.has(key)) {
      dispose(base);
      return;
    }
    if (relief) placeOnTerrain(base, relief);
    group.add(base);
    entry.state = "ready";
    entry.group = group;
    scene.add(group);
    overview?.setDetailed(key, true);
    hasLoaded = true;
    loading.hidden = true;
    viewport.dataset.ready = "true";
    dirty = true;
    return Promise.allSettled(Object.entries(tile).filter(([name]) => name !== "base")
      .map(async ([name, asset]) => {
        const overlay = name === "trees"
          ? treeLayer(await (await decodedAsset(asset)).json(), groundAt) : await glb(asset);
        if (entries.get(key) !== entry) {
          dispose(overlay);
          return;
        }
        if (relief && name !== "trees") placeOnTerrain(overlay, relief);
        if (name === "pavement") {
          group.add(overlay);
          dirty = true;
          return;
        }
        const category = name === "signals" || name === "trees" ? name : "paint";
        overlay.userData.overlay = category;
        overlay.visible = layers[category];
        if (name === "trees") {
          entry.trees = overlay;
          updateTrees(key, entry);
        }
        if (name === "crosswalks") overlay.position.y += .012;
        group.add(overlay);
        dirty = true;
      }));
  }).catch(() => {
    if (entries.get(key) === entry) entry.state = "unavailable";
  }).finally(() => {
    activeLoads--;
    if (entries.get(key) === entry && !wantedKeys.has(key)) entries.delete(key);
    pumpTiles();
  });
}

let orderedTiles = [];
function pumpTiles() {
  for (const key of orderedTiles) {
    if (activeLoads >= 3) break;
    if (!entries.has(key)) loadTile(key);
  }
  const loaded = orderedTiles.filter(key => entries.get(key)?.state === "ready").length;
  el("tile-status").textContent = overview
    ? `서울 전체 · 주변 상세 ${loaded} / ${orderedTiles.length}`
    : `주변 타일 ${loaded} / ${orderedTiles.length}`;
  if (!activeLoads && !hasLoaded && orderedTiles.length &&
      orderedTiles.every(key => entries.get(key)?.state === "unavailable")) {
    if (overview) {
      loading.hidden = true;
      viewport.dataset.ready = "overview";
    } else {
      errorMessage("3D 타일을 읽지 못했습니다. HTML 파일을 다시 열어 주세요.");
    }
  }
}

function updateTiles() {
  updateLandmarks();
  updateTransit?.(position);
  const col = Math.floor(position.x / tileSize);
  const row = Math.floor(-position.z / tileSize);
  const nearby = [];
  if (!overview || position.y < DETAIL_ALTITUDE) {
    for (let dx = -2; dx <= 2; dx++) {
      for (let dy = -2; dy <= 2; dy++) {
        const key = `${col + dx}_${row + dy}`;
        if (sceneData.tiles[key]) nearby.push([key, dx * dx + dy * dy]);
      }
    }
  }
  orderedTiles = nearby.sort((a, b) => a[1] - b[1]).map(([key]) => key);
  wantedKeys.clear();
  orderedTiles.forEach(key => wantedKeys.add(key));
  for (const [key, entry] of entries) {
    if (wantedKeys.has(key)) {
      updateTrees(key, entry);
      continue;
    }
    if (entry.group) {
      overview?.setDetailed(key, false);
      dispose(entry.group);
    }
    entries.delete(key);
    dirty = true;
  }
  if (!orderedTiles.length) el("tile-status").textContent = overview ? "서울 전체" : "지도 경계 바깥";
  else pumpTiles();
}

const width = mapCanvas.width;
const height = mapCanvas.height;
const scale = Math.min((width - 18) / (east - west), (height - 18) / (northZ - southZ));
const offsetX = (width - (east - west) * scale) / 2;
const offsetY = (height - (northZ - southZ) * scale) / 2;
const mapX = x => offsetX + (x - west) * scale;
const mapY = z => offsetY + (z - southZ) * scale;
const districtPaths = new Map();
for (const district of sceneData.districts) {
  const path = new Path2D();
  for (const ring of district.rings) {
    ring.forEach(([x, z], index) => index ? path.lineTo(mapX(x), mapY(z)) : path.moveTo(mapX(x), mapY(z)));
    path.closePath();
  }
  districtPaths.set(district.name, path);
  select.add(new Option(district.name, district.name));
}
select.value = districtName;

function updateMap() {
  const x = mapX(position.x);
  const y = mapY(position.z);
  headingDistrict = districtAtPixel(x, y) ?? "서울시 경계";
  map.clearRect(0, 0, width, height);
  map.fillStyle = "#1a2c29";
  map.fillRect(0, 0, width, height);
  for (const [name, path] of districtPaths) {
    map.fillStyle = name === headingDistrict ? "#5c9975" : "#36594b";
    map.fill(path, "evenodd");
    map.strokeStyle = "#91ae9c";
    map.lineWidth = .55;
    map.stroke(path);
  }
  map.save();
  map.translate(x, y);
  map.rotate(yaw);
  map.fillStyle = "#effcc9";
  map.beginPath();
  map.moveTo(0, -7);
  map.lineTo(5, 5);
  map.lineTo(0, 3);
  map.lineTo(-5, 5);
  map.closePath();
  map.fill();
  map.restore();
  el("location").textContent = headingDistrict;
  el("height").textContent = `${Math.round(position.y)} m`;
  viewport.dataset.x = position.x.toFixed(2);
  viewport.dataset.z = position.z.toFixed(2);
  viewport.dataset.height = position.y.toFixed(2);
  viewport.dataset.yaw = yaw.toFixed(3);
  viewport.dataset.pitch = pitch.toFixed(3);
  updateTrafficStatus();
}

function districtAtPixel(x, y) {
  for (const [name, path] of districtPaths) {
    if (map.isPointInPath(path, x, y, "evenodd")) return name;
  }
  return undefined;
}

function updateTrafficStatus() {
  if (cityTraffic && !demoTraffic && trafficOption.checked) {
    const nearest = cityTraffic.closest;
    trafficStatus.hidden = !nearest;
    viewport.dataset.trafficMode = "city";
    viewport.dataset.cars = String(cityTraffic.visibleCars);
    viewport.dataset.walkers = String(cityTraffic.visibleWalkers);
    viewport.dataset.heads = String(cityTraffic.visibleHeads);
    if (!nearest) {
      delete viewport.dataset.signal;
      delete viewport.dataset.leftSignal;
      return;
    }
    viewport.dataset.signal = nearest.state;
    viewport.dataset.leftSignal = String(nearest.left);
    trafficStatus.dataset.signal = nearest.left ? "green" : nearest.state;
    const source = nearest.source ? "공개 위치" : "배치 추정";
    trafficStatus.textContent = `${nearest.left ? "좌회전 화살표" : trafficLabels[nearest.state]} · ${source}`;
    return;
  }
  viewport.dataset.trafficMode = demoTraffic ? "demo" : "legacy";
  const nearest = traffic.closest;
  trafficStatus.hidden = !nearest || !trafficOption.checked;
  if (trafficStatus.hidden) {
    delete viewport.dataset.signal;
    return;
  }
  const { motion } = nearest;
  trafficStatus.dataset.signal = motion.leftSignal ? "green" : motion.signal;
  const vehicleSignal = motion.leftSignal ? "좌회전 화살표" : trafficLabels[motion.signal];
  trafficStatus.textContent = `모의 신호 · ${vehicleSignal} · ${motion.walkSignal ? "보행 횡단" : "보행 대기"}`;
  viewport.dataset.signal = motion.signal;
}

function aimAtTraffic(site) {
  const view = trafficView(site);
  position.set(...view.position);
  yaw = view.yaw;
  pitch = view.pitch;
}

function nearbyTraffic() {
  return preferredDistrictTraffic(sites, districtName, position.x, position.z);
}

function centerDistrict(name, scenario, customView) {
  const district = sceneData.districts.find(item => item.name === name);
  if (!district) return;
  districtName = name;
  cityOverviewLocked = false;
  if (!scenario) {
    demoTraffic = false;
    syncTraffic();
  }
  select.value = name;
  position.set(...(name === "마포구" ? sceneData.start : district.position));
  yaw = .55;
  pitch = -.36;
  const site = scenario ?? nearbyTraffic();
  if (customView) {
    position.set(...customView.position);
    yaw = customView.yaw;
    pitch = customView.pitch;
  } else if (site && trafficOption.checked) {
    aimAtTraffic(site);
  }
  hasLoaded = false;
  loading.classList.remove("error");
  el("loading-text").textContent = `${name} 주변 타일을 불러오는 중`;
  loading.hidden = false;
  viewport.dataset.ready = "loading";
  updateTiles();
  if (overview || orderedTiles.some(key => entries.get(key)?.state === "ready")) {
    loading.hidden = true;
    viewport.dataset.ready = "true";
    hasLoaded = true;
  }
  updateMap();
  toggleMap(false);
  viewport.focus({ preventScroll: true });
  dirty = true;
}

for (const item of landmarks) {
  if (!["banpo-chavit", "banpo-solvit"].includes(item.id)) landmarkSelect.add(new Option(item.name, item.id));
}
if (landmark) landmarkSelect.add(new Option("롯데월드타워", landmark.id));
landmarkSelect.hidden = landmarkSelect.options.length < 2;
if (requestedView) landmarkSelect.value = requestedView;
landmarkSelect.addEventListener("change", () => {
  const item = landmarks.find(entry => entry.id === landmarkSelect.value);
  if (item) centerDistrict(item.district, undefined, seoulLandmarkView(item));
  else if (landmark?.id === landmarkSelect.value) centerDistrict(landmark.district, undefined, lotteTowerView(landmark));
});
const coordinateInput = el("coordinate-input");
const coordinateStatus = el("coordinate-status");
coordinateInput.addEventListener("input", () => { coordinateStatus.textContent = ""; });
el("coordinate-form").addEventListener("submit", event => {
  event.preventDefault();
  const point = parseMapCoordinates(coordinateInput.value);
  if (!point || !Number.isFinite(point.x) || !Number.isFinite(point.z) ||
      (point.y !== undefined && !Number.isFinite(point.y))) {
    coordinateStatus.textContent = "X와 Z를 숫자로 입력해 주세요.";
    return;
  }
  const district = districtAtPixel(mapX(point.x), mapY(point.z));
  if (!district) {
    coordinateStatus.textContent = "서울 지도 범위 내 좌표를 입력해 주세요.";
    return;
  }
  const height = point.y === undefined ? 3 : THREE.MathUtils.clamp(point.y - groundAt(point.x, point.z) + 2.7, 3, 12000);
  coordinateStatus.textContent = "";
  el("coordinate-jump").open = false;
  centerDistrict(district, undefined, { position: [point.x, height, point.z], yaw, pitch: -.22 });
});

function isField(element) {
  return element instanceof HTMLElement &&
    (element.matches("input, select, button, textarea, summary, a") || element.isContentEditable);
}

window.addEventListener("keydown", event => {
  if (!controlledKeys.has(event.code) || isField(event.target) || event.altKey || event.ctrlKey || event.metaKey) return;
  event.preventDefault();
  if (event.code === "KeyR") {
    if (!event.repeat) centerDistrict(districtName);
    return;
  }
  held.add(event.code);
});
window.addEventListener("keyup", event => held.delete(event.code));

function clearInput() {
  held.clear();
  for (const press of touchHeld.values()) press.button.classList.remove("is-pressed");
  touchHeld.clear();
  touchPointers.clear();
  pinchSpan = 0;
  dragging = null;
  viewport.classList.remove("dragging");
}
window.addEventListener("blur", clearInput);
document.addEventListener("visibilitychange", () => { if (document.hidden) clearInput(); });

function showPickedCoordinate(clientX, clientY) {
  const bounds = viewport.getBoundingClientRect();
  if (!bounds.width || !bounds.height) return;
  scene.updateMatrixWorld(true);
  camera.updateMatrixWorld(true);
  coordinateRay.setFromCamera(new THREE.Vector2(
    (clientX-bounds.left)/bounds.width*2-1,
    1-(clientY-bounds.top)/bounds.height*2,
  ), camera);
  const surfaces = [];
  scene.traverseVisible(object => {
    if (object.isMesh && !object.isInstancedMesh) surfaces.push(object);
  });
  const hit = coordinateRay.intersectObjects(surfaces,false)[0];
  if (!hit) return;
  const { x,y,z } = hit.point;
  coordinateReadout.textContent = `3D 좌표 · X ${x.toFixed(2)} · Y ${y.toFixed(2)} · Z ${z.toFixed(2)}m`;
  coordinateReadout.hidden = false;
}

viewport.addEventListener("pointerdown", event => {
  if (event.button !== 0 || (dragging && event.pointerType !== "touch")) return;
  toggleMap(false);
  viewport.focus({ preventScroll: true });
  viewport.setPointerCapture(event.pointerId);
  if (event.pointerType === "touch") {
    touchPointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (touchPointers.size >= 2) {
      dragging = null;
      pinchSpan = touchSpan();
      return;
    }
  }
  dragging = { id: event.pointerId, x: event.clientX, y: event.clientY, distance: 0 };
  viewport.classList.add("dragging");
});

function touchSpan() {
  const [a, b] = touchPointers.values();
  return Math.max(16, Math.hypot(a.x - b.x, a.y - b.y));
}

viewport.addEventListener("pointermove", event => {
  if (dragging || touchPointers.size >= 2) cityOverviewLocked = false;
  const touch = touchPointers.get(event.pointerId);
  if (touch) {
    touch.x = event.clientX;
    touch.y = event.clientY;
    if (touchPointers.size >= 2) {
      const span = touchSpan();
      camera.zoom = THREE.MathUtils.clamp(camera.zoom * span / pinchSpan, .7, 4);
      camera.updateProjectionMatrix();
      pinchSpan = span;
      dirty = true;
      return;
    }
  }
  if (dragging?.id !== event.pointerId) return;
  dragging.distance += Math.hypot(event.clientX-dragging.x,event.clientY-dragging.y);
  yaw -= (event.clientX - dragging.x) * .004;
  pitch = THREE.MathUtils.clamp(pitch + (event.clientY - dragging.y) * .0035, -1.48, 1.48);
  dragging.x = event.clientX;
  dragging.y = event.clientY;
  dirty = true;
});
for (const type of ["pointercancel", "pointerup", "lostpointercapture"]) {
  viewport.addEventListener(type, event => {
    const wasTouch = touchPointers.delete(event.pointerId);
    if (wasTouch && touchPointers.size >= 2) {
      pinchSpan = touchSpan();
      return;
    }
    if (wasTouch && touchPointers.size === 1) {
      const [id, point] = touchPointers.entries().next().value;
      dragging = { id, ...point, distance: 0 };
      pinchSpan = 0;
      return;
    }
    if (!wasTouch && dragging?.id !== event.pointerId) return;
    if (type === "pointerup" && event.pointerType === "mouse" && dragging?.distance <= 4) {
      showPickedCoordinate(event.clientX,event.clientY);
    }
    dragging = null;
    pinchSpan = 0;
    viewport.classList.remove("dragging");
  });
}

for (const button of document.querySelectorAll(".touch-controls [data-move]")) {
  const code = button.dataset.move;
  button.addEventListener("pointerdown", event => {
    if (event.button !== 0) return;
    button.setPointerCapture(event.pointerId);
    touchHeld.set(event.pointerId, { button, code, applied: false });
    button.classList.add("is-pressed");
  });
  for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
    button.addEventListener(type, event => {
      const press = touchHeld.get(event.pointerId);
      if (!press) return;
      touchHeld.delete(event.pointerId);
      if (![...touchHeld.values()].some(other => other.button === button)) button.classList.remove("is-pressed");
      if (type === "pointerup" && !press.applied) tickMovement(1 / 30, code);
    });
  }
  button.addEventListener("click", event => {
    if (event.detail === 0) tickMovement(1 / 12, code);
  });
}

function toggleMap(open) {
  mapButton.setAttribute("aria-expanded", String(open));
  viewport.closest(".app").classList.toggle("map-open", open);
}
mapButton.addEventListener("click", () => toggleMap(mapButton.getAttribute("aria-expanded") === "false"));

select.addEventListener("change", () => centerDistrict(select.value));
el("home").addEventListener("click", () => centerDistrict(districtName));
overviewButton.addEventListener("click", () => {
  if (!overview) return;
  cityOverviewLocked = true;
  applyCityView();
  updateTiles();
  updateMap();
  toggleMap(false);
  viewport.focus({ preventScroll: true });
});
for (const [id, altitude, angle] of [["street", 4.5, -.035], ["air", 170, -.54]]) {
  el(id).addEventListener("click", () => {
    if (position.y >= DETAIL_ALTITUDE) {
      const district = sceneData.districts.find(item => item.name === districtName);
      const site = nearbyTraffic();
      if (site) aimAtTraffic(site);
      else position.set(...district.position);
    }
    cityOverviewLocked = false;
    position.y = altitude;
    pitch = angle;
    toggleMap(false);
    viewport.focus({ preventScroll: true });
    dirty = true;
  });
}
el("show-paint").addEventListener("change", event => { layers.paint = event.target.checked; syncLayers(); });
el("show-signals").addEventListener("change", event => { layers.signals = event.target.checked; syncLayers(); });
el("show-trees").addEventListener("change", event => { layers.trees = event.target.checked; syncLayers(); });
trafficOption.addEventListener("change", () => {
  syncTraffic();
  updateTrafficStatus();
  dirty = true;
});
trafficButton.addEventListener("click", () => {
  const site = nearbyTraffic();
  if (!site) return;
  cityOverviewLocked = false;
  aimAtTraffic(site);
  trafficOption.checked = true;
  demoTraffic = false;
  syncTraffic();
  toggleMap(false);
  updateTiles();
  updateMap();
  viewport.focus({ preventScroll: true });
  dirty = true;
});
maneuverSelect.addEventListener("change", () => {
  const mode = maneuverSelect.value;
  maneuverSelect.value = "";
  if (!mode) return;
  const distance = site => Math.hypot(site.center[0] - position.x, site.center[1] - position.z);
  const site = sites.filter(site => showsManeuver(site, mode)).sort((a, b) => distance(a) - distance(b))[0];
  if (!site) return;
  trafficOption.checked = true;
  demoTraffic = true;
  syncTraffic();
  centerDistrict(site.district, site);
});

periodSelect.addEventListener("change", () => {
  applyLighting(periodSelect.value);
  if (!cityTraffic) return;
  cityTraffic.period = periodSelect.value;
  demoTraffic = false;
  trafficOption.checked = true;
  syncTraffic();
});

mapCanvas.addEventListener("click", event => {
  const rect = mapCanvas.getBoundingClientRect();
  const x = (event.clientX - rect.left) * width / rect.width;
  const y = (event.clientY - rect.top) * height / rect.height;
  const district = districtAtPixel(x, y);
  if (district) centerDistrict(district);
});

function tickMovement(delta, tapped = null) {
  if (!held.size && !touchHeld.size && !tapped) return;
  const inputs = new Set(held);
  for (const press of touchHeld.values()) {
    inputs.add(press.code);
    press.applied = true;
  }
  if (tapped) inputs.add(tapped);
  const has = key => Number(inputs.has(key));
  const fast = held.has("ShiftLeft") || held.has("ShiftRight");
  const viewSpeed = position.y < DETAIL_ALTITUDE ? 13 + Math.min(position.y, 370) * .36
    : Math.min(position.y * .18, 6500);
  const speed = viewSpeed * (fast ? 3.25 : 1);
  yaw += (has("ArrowRight") - has("ArrowLeft")) * delta * 1.55;
  pitch = THREE.MathUtils.clamp(pitch + (has("ArrowUp") - has("ArrowDown")) * delta * 1.22, -1.48, 1.48);
  const forward = has("KeyW") - has("KeyS");
  const side = has("KeyD") - has("KeyA");
  const movement = speed * delta / Math.max(1, Math.hypot(forward, side));
  cityOverviewLocked = false;
  position.x += (Math.sin(yaw) * forward + Math.cos(yaw) * side) * movement;
  position.z += (-Math.cos(yaw) * forward + Math.sin(yaw) * side) * movement;
  position.x = THREE.MathUtils.clamp(position.x, west - 30, east + 30);
  position.z = THREE.MathUtils.clamp(position.z, southZ - 30, northZ + 30);
  position.y = THREE.MathUtils.clamp(position.y + (has("KeyE") - has("KeyQ")) * speed * delta, 2.6, overview ? Math.max(160000, position.y) : 1400);
  dirty = true;
}

async function main() {
  if (!window.DecompressionStream) {
    errorMessage("압축 타일을 읽으려면 최신 브라우저에서 열어 주세요.");
    return;
  }
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "default" });
  } catch {
    errorMessage("WebGL을 사용할 수 없습니다. 브라우저가 그래픽 가속을 허용하는지 확인해 주세요.");
    return;
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.05;
  viewport.appendChild(renderer.domElement);
  const resize = () => {
    const box = viewport.getBoundingClientRect();
    renderer.setSize(box.width, box.height);
    camera.aspect = box.width / Math.max(1, box.height);
    if (cityOverviewLocked) applyCityView();
    camera.updateProjectionMatrix();
    dirty = true;
  };
  new ResizeObserver(resize).observe(viewport);
  resize();
  await loadGround();
  if (landmark && requestedView === landmark.id) centerDistrict(landmark.district, undefined, lotteTowerView(landmark));
  else if (selectedLandmark) centerDistrict(selectedLandmark.district, undefined, seoulLandmarkView(selectedLandmark));
  else if (landscape) centerDistrict(landscape.district, undefined, landscapeView(landscape));
  else centerDistrict(districtName);
  loadCityTraffic();
  loadOverview();
  if (sceneData.transit) {
    decodedAsset(sceneData.transit).then(response => response.json()).then(data => {
      updateTransit = transitLayer(scene,data,groundAt);
      updateTransit(position);
      viewport.dataset.transit = "ready";
      dirty = true;
    }).catch(error => console.error("Seoul transit could not be loaded",error));
  }
  let lastFrame = performance.now();
  renderer.setAnimationLoop(now => {
    const elapsed = Math.min((now - lastFrame) / 1000, .05);
    lastFrame = now;
    tickMovement(elapsed);
    camera.position.copy(position);
    camera.position.y += groundAt(position.x, position.z);
    const horizontal = Math.cos(pitch);
    camera.lookAt(position.x + Math.sin(yaw) * horizontal, camera.position.y + Math.sin(pitch),
                  position.z - Math.cos(yaw) * horizontal);
    dirty = traffic.update(elapsed, position) || dirty;
    if (cityTraffic) dirty = cityTraffic.update(elapsed, camera, traffic.crossingMotions) || dirty;
    if (now - lastTilesUpdate > 135) {
      lastTilesUpdate = now;
      updateTiles();
    }
    if (now - lastTelemetry > 100 && dirty) {
      lastTelemetry = now;
      updateMap();
    }
    if (!dirty) return;
    const far = Math.max(45000, position.y * 2.6);
    if (camera.far !== far) {
      camera.far = far;
      camera.updateProjectionMatrix();
    }
    if (overview) {
      scene.fog.near = Math.max(1600, position.y * 1.55);
      scene.fog.far = Math.max(13500, position.y * 3.2);
    }
    renderer.render(scene, camera);
    dirty = false;
  });
}

main();
