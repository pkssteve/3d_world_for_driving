import * as THREE from "three";
import { pedestrianSignalFacing } from "./traffic-motion.js";
import { VEHICLE_TYPES } from "./traffic-footprints.js";
import { pedestrianProfile } from "./pedestrian-profile.js";
import { advanceWalkingNetwork, createWalkingNetwork, WALKING_RANGE } from "./walking-network.js";
import { advanceCityTraffic, approachLeftArrow, approachSignal, cityRightCrossings, cityStopLines,
  createCityTraffic, pedestrianCrosswalkState, renderableTraffic, setCityTrafficPeriod, SIGNAL_RANGE, VEHICLE_RANGE } from "./city-traffic.js";

const palette = ["#dbdfdf", "#36748e", "#b8503d", "#4f5861", "#d5a750", "#949cac"].map(c => new THREE.Color(c));
const signalColors = ["#ff332f", "#ffc229", "#53f781"].map(c => new THREE.Color(c));
const darkLamp = new THREE.Color("#38413e");
const cargoPaint = new THREE.Color("#c5d4d3");
const busStripe = new THREE.Color("#67a37f");
const pedestrianColors = ["#344951", "#b35b51", "#486d70", "#7d718b", "#c2ab62"].map(c => new THREE.Color(c));
const hairColors = ["#34302c", "#514239", "#695549", "#55504d", "#322a29", "#a1a2a3"].map(c => new THREE.Color(c));
const skinColors = ["#dfb58d", "#c68f68", "#c29c81", "#f0c9a6", "#9f6f52"].map(c => new THREE.Color(c));
const box = new THREE.BoxGeometry(1, 1, 1);
const post = new THREE.CylinderGeometry(1, 1, 1, 7);
const lamp = new THREE.CylinderGeometry(1, 1, 1, 10);
const arrowShape = new THREE.Shape()
  .moveTo(-.16,0).lineTo(-.015,.105).lineTo(-.015,.040).lineTo(.145,.040)
  .lineTo(.145,-.040).lineTo(-.015,-.040).lineTo(-.015,-.105).closePath();
const leftLamp = new THREE.ShapeGeometry(arrowShape);
const solid = (color, roughness = .75) => new THREE.MeshStandardMaterial({ color, roughness });

function instances(root, geometry, material, capacity) {
  const mesh = new THREE.InstancedMesh(geometry, material, capacity);
  mesh.count = 0;
  mesh.frustumCulled = false; // The individual instances are culled before their matrices are written.
  mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
  root.add(mesh);
  return mesh;
}

export function openCityTrafficWorker(period, position, walkingAsset) {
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
    worker.postMessage({ type: "start", period, position, walkingAsset });
  });
}

export function cityTrafficLayer(scene, data, period, remote = null, heightAt = () => 0, walkingData = null) {
  const motion = remote ? null : createCityTraffic(data, period);
  const walking = walkingData ? createWalkingNetwork(walkingData) : null;
  const personCache = new Map();
  const root = new THREE.Group();
  scene.add(root);
  const vehicleCap = Math.min(720, Math.max(1, motion?.fleet.length ?? data.capacity));
  const body = instances(root, box, solid("#ffffff"), vehicleCap * 3);
  const windows = instances(root, box, solid("#394e61", .35), vehicleCap * 2);
  const wheelCap = vehicleCap * 6;
  const wheels = instances(root, post, solid("#24282b"), wheelCap);
  const walkingCap = 620;
  const personTorso = instances(root, box, solid("#ffffff"), walkingCap);
  const personHead = instances(root, new THREE.IcosahedronGeometry(1, 1), solid("#ffffff"), walkingCap);
  const personHair = instances(root, new THREE.IcosahedronGeometry(1, 1), solid("#ffffff"), walkingCap);
  const personLegs = instances(root, box, solid("#3c454a"), walkingCap * 2);
  const personBags = instances(root, box, solid("#ffffff"), walkingCap);
  const personGlasses = instances(root, box, solid("#37404a"), walkingCap);
  const signalCap = 720;
  const poles = instances(root, post, solid("#758480"), signalCap);
  const booms = instances(root, box, solid("#758480"), signalCap);
  const housings = instances(root, box, solid("#263030"), signalCap);
  const walkHousings = instances(root, box, solid("#263030"), signalCap*2);
  const walkBulbs = instances(root, box, new THREE.MeshBasicMaterial({ color: "#ffffff" }), signalCap*2);
  const walkPoles = instances(root, post, solid("#758480"), signalCap);
  const bulbs = instances(root, lamp, new THREE.MeshBasicMaterial({ color: "#ffffff" }), signalCap * 3);
  const leftLamps = instances(root, leftLamp, new THREE.MeshBasicMaterial({color:"#ffffff",side:THREE.DoubleSide}),signalCap);
  const stopPaint = instances(root, box, solid("#d5d7c7"), 1700);
  const item = new THREE.Object3D();
  const cameraMatrix = new THREE.Matrix4(), frustum = new THREE.Frustum();
  const point = new THREE.Vector3();
  const grid = new Map();
  const markings = new Map();
  const crosswalkHeads = new Map();
  const cell = 250;
  data.signals.forEach(signal => {
    const key = `${Math.floor(signal[0] / cell)}:${Math.floor(signal[1] / cell)}`;
    if (!grid.has(key)) grid.set(key, []);
    grid.get(key).push(signal);
  });
  for (const line of data.stopLines ?? (motion ? cityStopLines(motion) : [])) {
    const key = `${Math.floor(line[0] / cell)}:${Math.floor(line[1] / cell)}`;
    if (!markings.has(key)) markings.set(key, []);
    markings.get(key).push(line);
  }
  for (const crossing of data.rightCrossings ?? (motion ? cityRightCrossings(motion) : [])) {
    const key = `${Math.floor(crossing[0]/cell)}:${Math.floor(crossing[1]/cell)}`;
    if (!crosswalkHeads.has(key)) crosswalkHeads.set(key,[]);
    crosswalkHeads.get(key).push(crossing);
  }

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

  function drawVehicle(seed, type, x, z, heading, position) {
    const { length, width, height } = VEHICLE_TYPES[type];
    const color = palette[seed % palette.length];
    const dx = Math.sin(heading), dz = Math.cos(heading);
    const slope = -Math.atan2(heightAt(x + dx * length / 2, z + dz * length / 2) -
      heightAt(x - dx * length / 2, z - dz * length / 2), length);
    const shell = (color_, along, y, sides) => {
      body.setColorAt(body.count, color_);
      add(body, x + dx * along, y, z + dz * along, heading, sides, slope);
    };
    const glass = (along, y, sides) =>
      add(windows, x + dx * along, y, z + dz * along, heading, sides, slope);
    if (type < 2) {
      shell(color, 0, height * .44, [width, height * .52, length]);
      glass(-length * .035, height * .78, [width * .83, height * .35, length * (type ? .65 : .48)]);
      shell(color, -length * .035, height * .97, [width * .82, .10, length * (type ? .62 : .44)]);
    } else if (type === 2) {
      shell(color, length * .33, height * .42, [width, height * .59, length * .31]);
      glass(length * .37, height * .69, [width * .90, height * .29, length * .22]);
      shell(cargoPaint, -length * .14, height * .57, [width, height * .83, length * .67]);
    } else {
      shell(busStripe, 0, height * .54, [width, height * .87, length]);
      glass(length * .025, height * .68, [width * 1.008, height * .28, length * .92]);
      shell(cargoPaint, 0, height * .98, [width *.98, .11, length *.97]);
    }
    if (renderableTraffic(x, z, position, 150)) {
      const axles = type === 2 ? [-.35, -.22, .31] : [-.32, .32];
      const radius = type < 2 ? .34 : .47;
      for (const side of [-1, 1]) for (const axle of axles) {
        const along = axle * length;
        add(wheels, x + dz * side * width * .47 + dx * along, radius,
          z - dx * side * width * .47 + dz * along, heading, [radius, .23, radius], 0, Math.PI / 2);
      }
    }
  }

  function drawWalker(id, x, z, heading, clock) {
    if (!personCache.has(id)) personCache.set(id, pedestrianProfile(id));
    const p = personCache.get(id), h = p.height, w = p.width;
    const dx = Math.sin(heading), dz = Math.cos(heading);
    const leaning = p.senior ? -.13 : 0;
    personTorso.setColorAt(personTorso.count, pedestrianColors[p.tone]);
    add(personTorso, x, h*.65, z, heading, [w, h*.34, w*.67], leaning);
    personHead.setColorAt(personHead.count, skinColors[p.tone]);
    add(personHead, x + dx * (p.senior ? .045 : .012), h*.905,
      z + dz * (p.senior ? .045 : .012), heading, [w*.30, h*.086, w*.29], leaning);
    personHair.setColorAt(personHair.count, hairColors[p.senior ? 5 : p.tone]);
    add(personHair, x-dx*.035, p.tallHair ? h*.928 : h*.956, z-dz*.035,
      heading, [w*.31, h*(p.tallHair ? .071 : .046), w*.30]);
    for (const side of [-1, 1]) {
      const swing = side * Math.sin((clock * 8 + id) * p.stride) * (p.senior ? .21 : .42);
      add(personLegs, x + dz * side * w*.24, h*.23, z - dx*side*w*.24, heading,
        [w*.34, h*.46, w*.37], swing);
    }
    if (p.backpack) {
      personBags.setColorAt(personBags.count, pedestrianColors[(p.tone + 2) % pedestrianColors.length]);
      add(personBags, x-dx*w*.39, h*.652, z-dz*w*.39, heading, [w*.70, h*.245, w*.42], leaning);
    }
    if (p.glasses) add(personGlasses, x+dx*w*.287, h*.915, z+dz*w*.287,
      heading, [w*.52, .027, .038]);
  }

  let refresh = Infinity, workerRefresh = Infinity, active = true, nearest = null, renderedCars = 0;
  return {
    motion,
    get closest() { return nearest; },
    get visibleCars() { return renderedCars; },
    get visibleWalkers() { return personTorso.count; },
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
          const crossings = legacySignals.map(({signal,leftSignal,walkSignal,walkers,crosswalkEnds}) =>
            ({signal,leftSignal,walkSignal,crosswalkEnds,occupied:walkers.some(actor=>actor.stage==="crossing")}));
          remote.worker.postMessage({ type: "view", position: { x: position.x, y: position.y, z: position.z }, crossings });
          workerRefresh = 0;
        }
      } else {
        motion.legacySignals = legacySignals;
        advanceCityTraffic(motion, dt, position);
        advanceWalkingNetwork(walking, dt);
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
      const consider = (seed, x, z, oldX, oldZ, heading, oldHeading, type) => {
        x = THREE.MathUtils.lerp(oldX, x, blend);
        z = THREE.MathUtils.lerp(oldZ, z, blend);
        if (!inView(x, z, 1, position, VEHICLE_RANGE, 7)) return;
        const delta = oldHeading - heading;
        const angle = heading + Math.atan2(Math.sin(delta), Math.cos(delta)) * (1 - blend);
        vehicles.push([seed, x, z, angle, type]);
      };
      if (frame) {
        const items = frame.positions;
        for (let i = 0; i < items.length; i += frame.stride) {
          consider(items[i], items[i + 1], items[i + 2], items[i + 3], items[i + 4], items[i + 5], items[i + 6], items[i + 7]);
        }
      } else if (motion) {
        for (const car of motion.fleet) {
          if (car.active && renderableTraffic(car.x, car.z, position, VEHICLE_RANGE + 10)) {
            consider(car.seed, car.x, car.z, car.oldX ?? car.x, car.oldZ ?? car.z,
              car.heading, car.oldHeading ?? car.heading, car.type);
          }
        }
      }
      if (vehicles.length > vehicleCap) {
        const range = ([, x, z]) => (x - position.x) ** 2 + (z - position.z) ** 2;
        vehicles.sort((a, b) => range(a) - range(b));
      }
      renderedCars = Math.min(vehicleCap, vehicles.length);
      for (const [seed, x, z, heading, type] of vehicles.slice(0, renderedCars)) {
        drawVehicle(seed, type, x, z, heading, position);
      }
      const considerWalker = (id, x, z, oldX, oldZ, heading) => {
        if (personTorso.count >= walkingCap) return;
        x = THREE.MathUtils.lerp(oldX, x, blend);
        z = THREE.MathUtils.lerp(oldZ, z, blend);
        if (inView(x, z, 1, position, WALKING_RANGE, 5)) drawWalker(id, x, z, heading, clock);
      };
      if (frame?.walkerPositions) {
        const actors = frame.walkerPositions;
        for (let i = 0; i < actors.length; i += frame.walkingStride) {
          considerWalker(actors[i], actors[i + 1], actors[i + 2], actors[i + 3], actors[i + 4], actors[i + 5]);
        }
      } else if (walking) {
        for (const actor of walking.walkers) considerWalker(actor.id, actor.x, actor.z, actor.oldX, actor.oldZ, actor.heading);
      }
      nearest = null;
      let best = 80;
      if (position.y < SIGNAL_RANGE) {
        const minX = Math.floor((position.x - SIGNAL_RANGE) / cell), maxX = Math.floor((position.x + SIGNAL_RANGE) / cell);
        const minZ = Math.floor((position.z - SIGNAL_RANGE) / cell), maxZ = Math.floor((position.z + SIGNAL_RANGE) / cell);
        for (let ix = minX; ix <= maxX; ix++) for (let iz = minZ; iz <= maxZ; iz++) {
          for (const [x,z,heading,signalId,...crosswalk] of crosswalkHeads.get(`${ix}:${iz}`) ?? []) {
            if (walkPoles.count >= signalCap || !inView(x,z,2.6,position,SIGNAL_RANGE,4)) continue;
            const state = pedestrianCrosswalkState(data.signals[signalId],crosswalk,clock,legacySignals);
            add(walkPoles,x,1.32,z,heading,[.075,2.64,.075]);
            add(walkHousings,x,2.58,z,heading,[.45,.55,.27]);
            walkBulbs.setColorAt(walkBulbs.count,signalColors[state.green ? 2 : 0]);
            add(walkBulbs,x+Math.sin(heading)*.16,2.58,z+Math.cos(heading)*.16,heading,[.29,.33,.06]);
          }
          for (const [x,z,heading,width] of markings.get(`${ix}:${iz}`) ?? []) {
            if (stopPaint.count >= 1700 || !inView(x,z,0,position,SIGNAL_RANGE,4)) continue;
            const dx = Math.cos(heading)*width*.5, dz = -Math.sin(heading)*width*.5;
            const slope = Math.atan2(heightAt(x+dx,z+dz)-heightAt(x-dx,z-dz),width);
            add(stopPaint,x,.078,z,heading,[width,.022,.44],0,slope);
          }
          for (const signal of grid.get(`${ix}:${iz}`) ?? []) {
            if (!renderableTraffic(signal[0], signal[1], position, SIGNAL_RANGE + 35)) continue;
            for (const [x, z, heading, source, phase] of signal[3]) {
              if (poles.count >= signalCap || !inView(x, z, 4, position, SIGNAL_RANGE, 12)) continue;
              const state = approachSignal(signal, phase, clock, legacySignals);
              const left = approachLeftArrow(signal,phase,clock,legacySignals);
              const distance = Math.hypot(x - position.x, z - position.z);
              if (distance < best) {
                nearest = { state, left, source, verifiedJunction: signal[4] === 1 };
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
              add(housings, headX, 4.89, headZ, heading, [1.68, .54, .28]);
              ["red", "yellow", "green"].forEach((name, index) => {
                const offset = [-.58,-.19,.59][index];
                bulbs.setColorAt(bulbs.count, state === name ? signalColors[index] : darkLamp);
                add(bulbs, headX + dx*offset - dz*.16, 4.89, headZ + dz*offset + dx*.16, heading,
                  [.16, .055, .16], Math.PI / 2);
              });
              leftLamps.setColorAt(leftLamps.count,left ? signalColors[2] : darkLamp);
              add(leftLamps,headX+dx*.20-dz*.172,4.89,headZ+dz*.20+dx*.172,heading,[1,1,1]);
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
