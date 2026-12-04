import { roadPath, roadPose } from "./traffic-motion.js";

export const PERIODS = ["morning", "day", "night", "dawn"];
export const VEHICLE_RANGE = 320;
export const SIGNAL_RANGE = 370;
export const FLEET_SAMPLE = .18 * 1.5;
const RETIRE_RANGE = VEHICLE_RANGE + 130;
const GAP = 7.3;
const STEP = .20;

export function seoulTrafficPeriod(date = new Date()) {
  const hour = Math.floor(date.getTime() / 3600000 + 9) % 24;
  return hour < 6 ? "dawn" : hour < 10 ? "morning" : hour < 18 ? "day" : "night";
}

export function approachSignal(signal, phase, clock, crossings) {
  if (!signal || phase < 0) return "green";
  const crossing = crossings?.[signal[6]];
  if (crossing) return crossing.signal;
  const phases = signal[2];
  const slot = phases > 2 ? 20 : 25;
  const offset = Math.abs(Math.round(signal[0] * .21 + signal[1] * .17)) % (slot * phases + 12);
  const time = (clock + offset) % (slot * phases + 12);
  if (Math.floor(time / slot) !== phase) return "red";
  if (time % slot >= slot - 3) return "red";
  return time % slot >= slot - 6 ? "yellow" : "green";
}

function random(seed) {
  let x = Math.imul(seed ^ (seed >>> 16), 0x7feb352d);
  x = Math.imul(x ^ (x >>> 15), 0x846ca68b);
  return ((x ^ (x >>> 16)) >>> 0) / 4294967296;
}

function endPose(edge, atEnd) {
  return atEnd ? edge.endPose : edge.startPose;
}

function connector(edge, next) {
  const a = endPose(edge, true), b = endPose(next, false);
  const span = Math.hypot(b.x - a.x, b.z - a.z);
  if (span < .06) return null;
  const bend = Math.min(9, Math.max(.3, span * .48));
  const points = [[a.x, a.z]];
  for (let i = 1; i <= 8; i++) {
    const t = i / 8, s = 1 - t;
    points.push([s ** 3 * a.x + 3 * s * s * t * (a.x + a.dx * bend) +
      3 * s * t * t * (b.x - b.dx * bend) + t ** 3 * b.x,
    s ** 3 * a.z + 3 * s * s * t * (a.z + a.dz * bend) +
      3 * s * t * t * (b.z - b.dz * bend) + t ** 3 * b.z]);
  }
  return roadPath(points);
}

function makeEdges(data) {
  return data.edges.map(([from, to, phase, speed, district, weight, points, way, next]) => {
    const path = roadPath(points);
    return { from, to, phase, speed, district, weight, way, path, startPose: roadPose(path, 0),
      endPose: roadPose(path, path.length), next, queue: [] };
  });
}

function loadTurns(edges, edge) {
  const a = edge.endPose;
  edge.options = edge.next.map(id => {
    const other = edges[id], b = other.startPose;
    const dot = a.dx * b.dx + a.dz * b.dz;
    return { id, weight: (dot > .90 ? 6 : dot > .32 ? 2 : 1) * (other.way === edge.way ? 1.9 : 1)
      * (.45 + other.weight), turn: Math.acos(Math.max(-1, Math.min(1, dot))) };
  });
  edge.weightTotal = edge.options.reduce((sum, row) => sum + row.weight, 0);
  if (!edge.options.length) throw new Error("A traffic route has no supported onward edge.");
}

function makeFleet(edges, profiles, period, density) {
  const fleet = [];
  edges.forEach((edge, index) => {
    const { path, speed, district, weight } = edge;
    if (path.length < 13) return;
    const profile = profiles[district].vehicles_per_hour;
    const maxFlow = Math.max(...profile);
    // Flow in vehicles/hour becomes occupancy using travel time. Densities cover one modelled lane.
    const expected = density * maxFlow * weight * path.length / (3600 * speed);
    const capacity = Math.floor((path.length - 4) / GAP);
    const count = Math.min(capacity, Math.floor(expected + random(index + 443)));
    for (let n = 0; n < count; n++) {
      const station = 2 + (path.length - 4) * (n + .5) / count;
      const threshold = ((n / count + random(index + 9031)) % 1) * maxFlow;
      const pose = roadPose(path, station);
      fleet.push({ seed: fleet.length + 1, edge: index, home: index, station, origin: station,
        speed: speed * .86, x: pose.x, z: pose.z, heading: Math.atan2(pose.dx, pose.dz),
        active: threshold < profile[period], threshold, turns: 0, connector: null, next: -1 });
    }
  });
  return fleet;
}

export function createCityTraffic(data, period = seoulTrafficPeriod(), density = FLEET_SAMPLE) {
  const edges = makeEdges(data);
  const selected = PERIODS.indexOf(period);
  return { data, edges, period: selected < 0 ? 1 : selected, clock: 0, accumulator: 0,
    nodes: data.nodes.map(() => null), occupied: new Set(), fleet: makeFleet(edges, data.profiles, selected < 0 ? 1 : selected, density) };
}

export function setCityTrafficPeriod(motion, period) {
  const index = PERIODS.indexOf(period);
  if (index >= 0) motion.period = index;
}

function chooseTurn(car, edge) {
  let pick = random(car.seed + ++car.turns * 145819) * edge.weightTotal;
  for (const next of edge.options) {
    pick -= next.weight;
    if (pick < 0) return next;
  }
  return edge.options.at(-1);
}

function setPose(car, path, station, observer) {
  const pose = roadPose(path, station);
  car.x = pose.x;
  car.z = pose.z;
  if (!observer || renderableTraffic(car.x, car.z, observer, RETIRE_RANGE + 85)) {
    car.heading = Math.atan2(pose.dx, pose.dz);
  }
}

function moveThroughJunction(car, motion, node, dt) {
  const next = motion.edges[car.next];
  car.station += car.speed * dt;
  if (car.station < car.connector.length) {
    setPose(car, car.connector, car.station, motion.observer);
    return;
  }
  const distance = car.station - car.connector.length;
  if (next.queue.some(other => other.station < GAP + distance)) {
    car.station = car.connector.length;
    setPose(car, car.connector, car.station, motion.observer);
    return;
  }
  motion.nodes[node] = null;
  car.connector = null;
  car.edge = car.next;
  car.next = -1;
  car.station = distance;
  next.queue.push(car);
  motion.occupied.add(next);
  setPose(car, next.path, distance, motion.observer);
}

function moveCar(motion, edge, car, front, dt) {
  const node = motion.data.nodes[edge.to];
  const distance = edge.path.length - car.station;
  if (car.next < 0 && distance <= 45) {
    if (!edge.options) loadTurns(motion.edges, edge);
    const choice = chooseTurn(car, edge);
    car.next = choice.id;
    car.turn = choice.turn;
  }
  const green = approachSignal(motion.data.signals[node[2]], edge.phase, motion.clock, motion.legacySignals) === "green";
  const reserved = motion.nodes[edge.to] !== null && motion.nodes[edge.to] !== car;
  const next = motion.edges[car.next];
  const queueBlocks = next?.queue.some(other => other.station < GAP * 1.4);
  const wait = !green || reserved || queueBlocks;
  const frontGap = front ? Math.max(0, front.station - car.station - GAP) : Infinity;
  const available = Math.min(frontGap, wait ? distance : Infinity);
  const turnSpeed = car.turn > .45 && distance < 21 ? Math.min(edge.speed, 5.8) : edge.speed;
  const target = Math.min(turnSpeed, Math.sqrt(Math.max(0, available) * 6.4));
  car.speed += Math.max(-4.4 * dt, Math.min(2.3 * dt, target - car.speed));
  const increment = Math.min(car.speed * dt, available);
  if (increment < car.speed * dt) car.speed = 0;
  car.station += increment;
  if (car.station <= edge.path.length || wait || !next) {
    setPose(car, edge.path, car.station, motion.observer);
    return;
  }
  const path = connector(edge, next);
  car.station -= edge.path.length;
  if (path) {
    motion.nodes[edge.to] = car;
    car.connector = path;
    setPose(car, path, car.station, motion.observer);
  } else {
    car.edge = car.next;
    car.next = -1;
    next.queue.push(car);
    motion.occupied.add(next);
    setPose(car, next.path, car.station, motion.observer);
  }
}

function step(motion, dt, camera) {
  motion.clock += dt;
  motion.observer = camera;
  const connectors = [], changed = [];
  const { edges } = motion;
  const profiles = motion.data.profiles;
  for (const car of motion.fleet) {
    const home = edges[car.home];
    const desired = profiles[home.district].vehicles_per_hour[motion.period] > car.threshold;
    if (camera && !car.connector && car.active !== desired) {
      if (car.active && Math.hypot(car.x - camera.x, car.z - camera.z) > RETIRE_RANGE) car.active = false;
      if (!car.active && desired) changed.push(car);
    }
    if (car.active) {
      car.oldX = car.x;
      car.oldZ = car.z;
      car.oldHeading = car.heading;
    }
    if (car.active && car.connector) connectors.push(car);
    else if (car.active) {
      const edge = edges[car.edge];
      edge.queue.push(car);
      motion.occupied.add(edge);
    }
  }
  for (const car of changed) {
    const home = edges[car.home], pose = roadPose(home.path, car.origin);
    if (Math.hypot(pose.x - camera.x, pose.z - camera.z) < RETIRE_RANGE
        || home.queue.some(other => Math.abs(other.station - car.origin) < GAP * 1.5)) continue;
    car.active = true;
    car.edge = car.home;
    car.station = car.origin;
    car.next = -1;
    car.speed = home.speed * .65;
    home.queue.push(car);
    motion.occupied.add(home);
    setPose(car, home.path, car.station, motion.observer);
    car.oldX = car.x;
    car.oldZ = car.z;
    car.oldHeading = car.heading;
  }
  // Snapshot queues before traversing them, so no actor gets advanced twice after entering another edge.
  const queues = [];
  for (const edge of motion.occupied) {
    if (edge.queue.length > 1) edge.queue.sort((a, b) => b.station - a.station);
    queues.push([edge, edge.queue.slice()]);
  }
  for (const car of connectors) moveThroughJunction(car, motion, edges[car.edge].to, dt);
  for (const [edge, cars] of queues) {
    cars.forEach((car, i) => moveCar(motion, edge, car, cars[i - 1], dt));
  }
  for (const edge of motion.occupied) edge.queue.length = 0;
  motion.occupied.clear();
}

export function advanceCityTraffic(motion, dt, camera) {
  motion.accumulator += dt;
  while (motion.accumulator >= STEP) {
    motion.accumulator -= STEP;
    step(motion, STEP, camera);
  }
}

export function renderableTraffic(x, z, position, distance) {
  return (x - position.x) ** 2 + (z - position.z) ** 2 + position.y ** 2 <= distance ** 2;
}
