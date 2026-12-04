import { roadPath, roadPose } from "./traffic-motion.js";
import { VEHICLE_TYPES, trafficFootprint, footprintIndex } from "./traffic-footprints.js";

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

function describeLane(path) {
  return { path, startPose: roadPose(path, 0), endPose: roadPose(path, path.length), queue: [] };
}

function makeEdges(data) {
  return data.edges.map(([from, to, phase, speed, district, weight, points, way, next, count = 1, spacing = 3.15]) => {
    const base = describeLane(roadPath(points));
    return { from, to, phase, speed, district, weight, way, ...base, next,
      laneCount: count, laneSpacing: spacing, lanes: [base] };
  });
}

function laneAt(edge, index) {
  if (edge.lanes[index]) return edge.lanes[index];
  const points = edge.path.points, offset = index * edge.laneSpacing;
  const shifted = points.map(([x, z], i) => {
    const a = points[Math.max(0, i - 1)], b = points[Math.min(points.length - 1, i + 1)];
    const dx = b[0] - a[0], dz = b[1] - a[1], span = Math.hypot(dx, dz);
    return span > .01 ? [x - dz / span * offset, z + dx / span * offset] : [x, z];
  });
  const lane = describeLane(roadPath(shifted));
  edge.lanes[index] = lane;
  return lane;
}

function typeFor(rng, edge) {
  if (Math.abs(edge.laneSpacing) < 2.55 || edge.speed < 8.4) return rng < .28 ? 1 : 0;
  return rng < .57 ? 0 : rng < .84 ? 1 : rng < .94 ? 2 : 3;
}

function carGeometry(car, path, station) {
  const p = roadPose(path, station);
  return trafficFootprint(p.x, p.z, p.dx, p.dz, VEHICLE_TYPES[car.type]);
}

function savePose(index, car, footprint) {
  car.x = footprint.x;
  car.z = footprint.z;
  car.heading = Math.atan2(footprint.dx, footprint.dz);
  index.place(car, footprint);
}

function tryPose(motion, car, path, station) {
  const next = carGeometry(car, path, station);
  if (motion.space.occupied(next, car)) return false;
  const dx = next.x - car.x, dz = next.z - car.z;
  if (dx * dx + dz * dz > 3.24) {
    const middle = trafficFootprint(car.x + dx / 2, car.z + dz / 2, next.dx, next.dz,
      VEHICLE_TYPES[car.type]);
    if (motion.space.occupied(middle, car)) return false;
  }
  savePose(motion.space, car, next);
  return true;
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

function makeFleet(edges, profiles, period, density, space) {
  const fleet = [];
  edges.forEach((edge, index) => {
    const { path, speed, district, weight, laneCount } = edge;
    if (path.length < 13) return;
    const profile = profiles[district].vehicles_per_hour;
    const maxFlow = Math.max(...profile);
    const expected = density * maxFlow * weight * path.length / (3600 * speed);
    const capacity = Math.floor((path.length - 4) / GAP) * laneCount;
    const count = Math.min(capacity, Math.floor(expected + random(index + 443)));
    const firstLane = Math.floor(random(index + 7613) * laneCount);
    for (let n = 0; n < count; n++) {
      const lane = (n + firstLane) % laneCount;
      const lanePath = laneAt(edge, lane).path;
      const station = 2 + (lanePath.length - 4) * (n + .5) / count;
      const threshold = ((n / count + random(index + 9031)) % 1) * maxFlow;
      const type = typeFor(random(index + 3571 * (n + 1)), edge);
      const car = { seed: fleet.length + 1, type, edge: index, home: index, lane, homeLane: lane,
        station, origin: station, speed: speed * .86, active: threshold < profile[period],
        threshold, turns: 0, connector: null, next: -1 };
      const pose = carGeometry(car, lanePath, station);
      car.x = pose.x;
      car.z = pose.z;
      car.heading = Math.atan2(pose.dx, pose.dz);
      if (car.active) {
        car.active = !space.occupied(pose, car);
        if (car.active) space.place(car, pose);
      }
      fleet.push(car);
    }
  });
  return fleet;
}

export function createCityTraffic(data, period = seoulTrafficPeriod(), density = FLEET_SAMPLE) {
  const edges = makeEdges(data);
  const index = PERIODS.indexOf(period), selected = index < 0 ? 1 : index;
  const space = footprintIndex();
  return { data, edges, period: selected, clock: 0, accumulator: 0, space,
    nodes: data.nodes.map(() => null), occupied: new Set(),
    fleet: makeFleet(edges, data.profiles, selected, density, space) };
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

function enqueue(motion, lane, car) {
  lane.queue.push(car);
  motion.occupied.add(lane);
}

function nextLaneIndex(edge, next, lane) {
  // A negative interval means the first path is the outside lane.
  const fromInner = edge.laneSpacing < 0 ? edge.laneCount - 1 - lane : lane;
  const laneFromInner = Math.min(next.laneCount - 1, fromInner);
  return next.laneSpacing < 0 ? next.laneCount - 1 - laneFromInner : laneFromInner;
}

function gapBetween(car, other) {
  return (VEHICLE_TYPES[car.type].length + VEHICLE_TYPES[other.type].length) / 2 + 2.4;
}

function enterNext(motion, car, lane, station) {
  motion.nodes[motion.edges[car.edge].to] = null;
  car.connector = null;
  car.edge = car.next;
  car.lane = car.nextLane;
  car.next = -1;
  car.station = station;
  enqueue(motion, lane, car);
}

function moveThroughJunction(car, motion, dt) {
  const lane = laneAt(motion.edges[car.next], car.nextLane);
  const distance = Math.max(2.1, car.speed) * dt;
  const station = car.station + distance;
  const remaining = station - car.connector.length;
  if (remaining < 0) {
    if (tryPose(motion, car, car.connector, station)) car.station = station;
    else car.speed = 0;
    return;
  }
  if (lane.queue.some(other => other.station < gapBetween(car, other) + remaining)
      || !tryPose(motion, car, lane.path, remaining)) {
    car.speed = 0;
    return;
  }
  enterNext(motion, car, lane, remaining);
}

function moveCar(motion, lane, car, front, dt) {
  const edge = motion.edges[car.edge], node = motion.data.nodes[edge.to];
  const distance = lane.path.length - car.station;
  if (car.next < 0 && distance <= 45) {
    if (!edge.options) loadTurns(motion.edges, edge);
    const choice = chooseTurn(car, edge);
    car.next = choice.id;
    car.turn = choice.turn;
    car.nextLane = nextLaneIndex(edge, motion.edges[car.next], car.lane);
  }
  const green = approachSignal(motion.data.signals[node[2]], edge.phase, motion.clock, motion.legacySignals) === "green";
  const reserved = motion.nodes[edge.to] !== null && motion.nodes[edge.to] !== car;
  const next = car.next >= 0 ? laneAt(motion.edges[car.next], car.nextLane) : null;
  const queueBlocks = next?.queue.some(other => other.station < gapBetween(car, other) + 1.2);
  const wait = !green || reserved || queueBlocks;
  const frontGap = front && !front.connector && front.edge === car.edge && front.lane === car.lane
    ? Math.max(0, front.station - car.station - gapBetween(car, front)) : Infinity;
  const stopOffset = !green ? Math.max(0, VEHICLE_TYPES[car.type].length / 2 - 2.05) : 0;
  const available = Math.min(frontGap, wait ? Math.max(0, distance - stopOffset) : Infinity);
  const cruise = edge.speed * VEHICLE_TYPES[car.type].speed;
  const turnSpeed = car.turn > .45 && distance < 21 ? Math.min(cruise, 5.8) : cruise;
  const target = Math.min(turnSpeed, Math.sqrt(Math.max(0, available) * 6.4));
  car.speed += Math.max(-4.4 * dt, Math.min(2.3 * dt, target - car.speed));
  const increment = Math.min(car.speed * dt, available);
  if (increment < car.speed * dt) car.speed = 0;
  if (increment <= .00001) return;
  const station = car.station + increment;
  if (station <= lane.path.length || wait || !next) {
    if (tryPose(motion, car, lane.path, station)) car.station = station;
    else car.speed = 0;
    return;
  }
  const connection = connector(lane, next);
  const beyond = station - lane.path.length;
  if (!tryPose(motion, car, connection ?? next.path, beyond)) {
    car.speed = 0;
    return;
  }
  if (connection) {
    motion.nodes[edge.to] = car;
    car.connector = connection;
    car.station = beyond;
  } else {
    enterNext(motion, car, next, beyond);
  }
}

function step(motion, dt, camera) {
  motion.clock += dt;
  const connectors = [], changed = [];
  const { edges } = motion;
  const profiles = motion.data.profiles;
  for (const car of motion.fleet) {
    const home = edges[car.home];
    const desired = profiles[home.district].vehicles_per_hour[motion.period] > car.threshold;
    if (camera && !car.connector && car.active !== desired) {
      if (car.active && Math.hypot(car.x - camera.x, car.z - camera.z) > RETIRE_RANGE) {
        car.active = false;
        motion.space.remove(car);
      }
      if (!car.active && desired) changed.push(car);
    }
    if (car.active) {
      car.oldX = car.x;
      car.oldZ = car.z;
      car.oldHeading = car.heading;
      if (car.connector) connectors.push(car);
      else enqueue(motion, laneAt(edges[car.edge], car.lane), car);
    }
  }
  for (const car of changed) {
    const home = edges[car.home], lane = laneAt(home, car.homeLane);
    const pose = carGeometry(car, lane.path, car.origin);
    if (Math.hypot(pose.x - camera.x, pose.z - camera.z) < RETIRE_RANGE
        || lane.queue.some(other => Math.abs(other.station - car.origin) < gapBetween(car, other))
        || motion.space.occupied(pose, car)) continue;
    car.active = true;
    car.edge = car.home;
    car.lane = car.homeLane;
    car.station = car.origin;
    car.next = -1;
    car.speed = home.speed * .65;
    enqueue(motion, lane, car);
    savePose(motion.space, car, pose);
    car.oldX = car.x;
    car.oldZ = car.z;
    car.oldHeading = car.heading;
  }
  // Snapshot the lane queues before edge transitions add new members.
  const queues = [];
  for (const lane of motion.occupied) {
    if (lane.queue.length > 1) lane.queue.sort((a, b) => b.station - a.station);
    queues.push([lane, lane.queue.slice()]);
  }
  for (const car of connectors) moveThroughJunction(car, motion, dt);
  for (const [lane, cars] of queues) cars.forEach((car, i) => moveCar(motion, lane, car, cars[i - 1], dt));
  for (const lane of motion.occupied) lane.queue.length = 0;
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
