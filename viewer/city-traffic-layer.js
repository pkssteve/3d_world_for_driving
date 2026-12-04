import * as THREE from "three";
import { pedestrianSignalFacing } from "./traffic-motion.js";
import { advanceCityTraffic, approachSignal, createCityTraffic, renderableTraffic, setCityTrafficPeriod,
  SIGNAL_RANGE, VEHICLE_RANGE } from "./city-traffic.js";

const palette = ["#dbdfdf", "#36748e", "#b8503d", "#4f5861", "#d5a750", "#949cac"].map(c => new THREE.Color(c));
const signalColors = ["#ff332f", "#ffc229", "#53f781"].map(c => new THREE.Color(c));
const darkLamp = new THREE.Color("#38413e");
const box = new THREE.BoxGeometry(1, 1, 1);
const post = new THREE.CylinderGeometry(1, 1, 1, 7);
const lamp = new THREE.CylinderGeometry(1, 1, 1, 10);
const solid = (color, roughness = .75) => new THREE.MeshStandardMaterial({ color, roughness });

function instances(root, geometry, material, capacity) {
  const mesh = new THREE.InstancedMesh(geometry, material, capacity);
  mesh.count = 0;
  mesh.frustumCulled = false; // The individual instances are culled before their matrices are written.
  mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
  root.add(mesh);
  return mesh;
}

export function openCityTrafficWorker(period, position) {
  return new Promise((resolve, reject) => {
    const worker = new Worker("./city-traffic-worker.js");
    const remote = { worker, frame: null };
    let pending = true;
    const failed = error => {
      if (!pending) return;
      pending = false;
      clearTimeout(timeout);
      worker.terminate();
      reject(error);
    };
    const timeout = setTimeout(() => failed(new Error("City traffic worker did not load")), 30000);
    worker.onerror = () => failed(new Error("City traffic worker could not start"));
    worker.onmessage = ({ data }) => {
      if (data.type === "ready" && pending) {
        pending = false;
        clearTimeout(timeout);
        resolve({ remote, data });
      } else if (data.type === "frame") {
        remote.frame = { ...data, received: performance.now() };
      } else if (data.type === "error") {
        failed(new Error(data.message));
      }
    };
    worker.postMessage({ type: "start", period, position });
  });
}

export function cityTrafficLayer(scene, data, period, remote = null, heightAt = () => 0) {
  const motion = remote ? null : createCityTraffic(data, period);
  const root = new THREE.Group();
  scene.add(root);
  const vehicleCap = Math.min(720, Math.max(1, motion?.fleet.length ?? data.capacity));
  const body = instances(root, box, solid("#ffffff"), vehicleCap);
  const windows = instances(root, box, solid("#394e61", .35), vehicleCap);
  const wheelCap = vehicleCap * 4;
  const wheels = instances(root, post, solid("#24282b"), wheelCap);
  const signalCap = 720;
  const poles = instances(root, post, solid("#758480"), signalCap);
  const booms = instances(root, box, solid("#758480"), signalCap);
  const housings = instances(root, box, solid("#263030"), signalCap);
  const walkHousings = instances(root, box, solid("#263030"), signalCap);
  const walkBulbs = instances(root, box, new THREE.MeshBasicMaterial({ color: "#ffffff" }), signalCap);
  const bulbs = instances(root, lamp, new THREE.MeshBasicMaterial({ color: "#ffffff" }), signalCap * 3);
  const item = new THREE.Object3D();
  const cameraMatrix = new THREE.Matrix4(), frustum = new THREE.Frustum();
  const point = new THREE.Vector3();
  const grid = new Map();
  const cell = 250;
  data.signals.forEach(signal => {
    const key = `${Math.floor(signal[0] / cell)}:${Math.floor(signal[1] / cell)}`;
    if (!grid.has(key)) grid.set(key, []);
    grid.get(key).push(signal);
  });

  function add(mesh, x, y, z, heading, sides, tilt = 0, roll = 0) {
    item.position.set(x, y + heightAt(x, z), z);
    item.rotation.set(tilt, heading, roll, "YXZ");
    item.scale.set(...sides);
    item.updateMatrix();
    mesh.setMatrixAt(mesh.count++, item.matrix);
  }

  function inView(x, z, height, position, range, behindPad) {
    if (!renderableTraffic(x, z, position, range)) return false;
    point.set(x, height + heightAt(x, z), z);
    return frustum.planes.every(plane => plane.distanceToPoint(point) >= -behindPad);
  }

  let refresh = Infinity, workerRefresh = Infinity, active = true, nearest = null;
  return {
    motion,
    get closest() { return nearest; },
    get visibleCars() { return body.count; },
    get visibleHeads() { return poles.count; },
    set visible(value) { root.visible = value; active = value; },
    set period(value) {
      if (remote) remote.worker.postMessage({ type: "period", period: value });
      else setCityTrafficPeriod(motion, value);
    },
    update(dt, camera, legacySignals) {
      const { x: camX, y: camY, z: camZ } = camera.position;
      const position = { x: camX, y: camY - heightAt(camX, camZ), z: camZ };
      if (remote) {
        workerRefresh += dt;
        if (workerRefresh >= .10) {
          const crossings = legacySignals.map(({ signal }) => ({ signal }));
          remote.worker.postMessage({ type: "view", position: { x: position.x, y: position.y, z: position.z }, crossings });
          workerRefresh = 0;
        }
      } else {
        motion.legacySignals = legacySignals;
        advanceCityTraffic(motion, dt, position);
      }
      refresh += dt;
      if (!active || refresh < .032) return false;
      refresh = 0;
      camera.updateMatrixWorld();
      cameraMatrix.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
      frustum.setFromProjectionMatrix(cameraMatrix);
      for (const mesh of root.children) mesh.count = 0;
      const vehicles = [];
      const frame = remote?.frame;
      const clock = frame?.clock ?? motion?.clock ?? 0;
      const fraction = frame ? (frame.remainder + (performance.now() - frame.received) / 1000) / .20
        : (motion?.accumulator ?? 0) / .20;
      const blend = Math.min(1, fraction);
      const consider = (seed, x, z, oldX, oldZ, heading, oldHeading) => {
        x = THREE.MathUtils.lerp(oldX, x, blend);
        z = THREE.MathUtils.lerp(oldZ, z, blend);
        if (!inView(x, z, 1, position, VEHICLE_RANGE, 7)) return;
        const delta = oldHeading - heading;
        const angle = heading + Math.atan2(Math.sin(delta), Math.cos(delta)) * (1 - blend);
        vehicles.push([seed, x, z, angle]);
      };
      if (frame) {
        const items = frame.positions;
        for (let i = 0; i < items.length; i += frame.stride) {
          consider(items[i], items[i + 1], items[i + 2], items[i + 3], items[i + 4], items[i + 5], items[i + 6]);
        }
      } else if (motion) {
        for (const car of motion.fleet) {
          if (car.active && renderableTraffic(car.x, car.z, position, VEHICLE_RANGE + 10)) {
            consider(car.seed, car.x, car.z, car.oldX ?? car.x, car.oldZ ?? car.z,
              car.heading, car.oldHeading ?? car.heading);
          }
        }
      }
      if (vehicles.length > vehicleCap) {
        const range = ([, x, z]) => (x - position.x) ** 2 + (z - position.z) ** 2;
        vehicles.sort((a, b) => range(a) - range(b));
      }
      for (const [seed, x, z, heading] of vehicles.slice(0, vehicleCap)) {
        body.setColorAt(body.count, palette[seed % palette.length]);
        add(body, x, .68, z, heading, [1.81, .64, 4.3]);
        add(windows, x, 1.16, z, heading, [1.55, .41, 2.08]);
        if (renderableTraffic(x, z, position, 135)) {
          for (const side of [-1, 1]) for (const along of [-1.35, 1.35]) {
            const dx = Math.cos(heading), dz = -Math.sin(heading);
            add(wheels, x + dx * side * .84 - dz * along, .343, z + dz * side * .84 + dx * along,
              heading, [.34, .22, .34], 0, Math.PI / 2);
          }
        }
      }
      nearest = null;
      let best = 80;
      if (position.y < SIGNAL_RANGE) {
        const minX = Math.floor((position.x - SIGNAL_RANGE) / cell), maxX = Math.floor((position.x + SIGNAL_RANGE) / cell);
        const minZ = Math.floor((position.z - SIGNAL_RANGE) / cell), maxZ = Math.floor((position.z + SIGNAL_RANGE) / cell);
        for (let ix = minX; ix <= maxX; ix++) for (let iz = minZ; iz <= maxZ; iz++) {
          for (const signal of grid.get(`${ix}:${iz}`) ?? []) {
            if (!renderableTraffic(signal[0], signal[1], position, SIGNAL_RANGE + 35)) continue;
            for (const [x, z, heading, source, phase] of signal[3]) {
              if (poles.count >= signalCap || !inView(x, z, 4, position, SIGNAL_RANGE, 12)) continue;
              const state = approachSignal(signal, phase, clock, legacySignals);
              const distance = Math.hypot(x - position.x, z - position.z);
              if (distance < best) {
                nearest = { state, source, verifiedJunction: signal[4] === 1 };
                best = distance;
              }
              const dx = Math.cos(heading), dz = -Math.sin(heading);
              const crossing = legacySignals?.[signal[6]];
              const walkingDirection = pedestrianSignalFacing(x, z, crossing?.crosswalkEnds);
              if (walkingDirection !== null) {
                add(walkHousings, x, 2.62, z, walkingDirection, [.45, .54, .27]);
                walkBulbs.setColorAt(walkBulbs.count, signalColors[crossing.walkSignal ? 2 : 0]);
                const px = x + Math.sin(walkingDirection) * .15;
                const pz = z + Math.cos(walkingDirection) * .15;
                add(walkBulbs, px, 2.62, pz, walkingDirection, [.3, .33, .06]);
              }
              const arm = 3.35, headX = x - dx * arm, headZ = z - dz * arm;
              add(poles, x, 2.43, z, heading, [.09, 4.86, .09]);
              add(booms, x - dx * arm / 2, 4.89, z - dz * arm / 2, heading, [arm, .105, .105]);
              add(housings, headX, 4.89, headZ, heading, [.63, 1.40, .28]);
              ["red", "yellow", "green"].forEach((name, index) => {
                bulbs.setColorAt(bulbs.count, state === name ? signalColors[index] : darkLamp);
                add(bulbs, headX - dz * .16, 5.33 - index * .44, headZ + dx * .16, heading,
                  [.19, .055, .19], Math.PI / 2);
              });
            }
          }
        }
      }
      for (const mesh of root.children) {
        mesh.instanceMatrix.needsUpdate = true;
        if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
      }
      return true;
    },
  };
}
