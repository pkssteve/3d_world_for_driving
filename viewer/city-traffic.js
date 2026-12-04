import { roadPath, roadPose } from "./traffic-motion.js";
import { VEHICLE_TYPES, trafficFootprint, footprintIndex } from "./traffic-footprints.js";

export const PERIODS = ["morning", "day", "night", "dawn"];
export const VEHICLE_RANGE = 320;
export const SIGNAL_RANGE = 370;
export const FLEET_SAMPLE = .18 * 1.5;
const RETIRE_RANGE = VEHICLE_RANGE + 130;
const FULL_RATE_RANGE = VEHICLE_RANGE + 220;
const GAP = 7.3;
const STEP = .20;
const STOP_LINE_INSET = 4.6;
const TURN_THRESHOLD = .70;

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
  return { path, startPose: roadPose(path, 0), endPose: roadPose(path, path.length), queue: [], connections: new Map() };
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

function lineStation(lane) {
  return Math.max(lane.path.length * .34, lane.path.length - STOP_LINE_INSET);
}

export function cityStopLines(motion) {
  const paint = [], marks = new Set();
  for (const edge of motion.edges) {
    if (edge.phase < 0 || motion.data.nodes[edge.to][2] < 0 || edge.path.length < 7) continue;
    for (let i=0;i<edge.laneCount;i++) {
      const lane = laneAt(edge,i), p = roadPose(lane.path,lineStation(lane));
      const yaw = Math.atan2(p.dx,p.dz);
      const key = `${Math.round(p.x)}:${Math.round(p.z)}:${Math.round(yaw*4)}`;
      if (marks.has(key)) continue;
      marks.add(key);
      paint.push([p.x,p.z,yaw,Math.min(3.65,Math.abs(edge.laneSpacing))*.91]);
    }
  }
  return paint;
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
    const cross = a.dx * b.dz - a.dz * b.dx;
    const turn = Math.atan2(cross, dot);
    return { id, weight: (dot > .90 ? 6 : dot > .32 ? 2 : 1) * (other.way === edge.way ? 1.9 : 1)
      * (.45 + other.weight), turn };
  });
  if (!edge.options.length) throw new Error("A traffic route has no supported onward edge.");
  edge.turnsByLane = Array.from({ length: edge.laneCount }, (_, lane) => {
    const inner = laneFromInner(edge, lane);
    const choices = edge.options.filter(({ turn }) => Math.abs(turn) <= TURN_THRESHOLD ||
      (turn < 0 ? inner === 0 : inner === edge.laneCount - 1));
    const available = choices.length ? choices : edge.options;
    return { available, total: available.reduce((sum, row) => sum + row.weight, 0) };
  });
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
      const laneView = laneAt(edge, lane), lanePath = laneView.path;
      const threshold = ((n / count + random(index + 9031)) % 1) * maxFlow;
      const type = typeFor(random(index + 3571 * (n + 1)), edge);
      const end = edge.phase >= 0 ? Math.max(2, lineStation(laneView) - VEHICLE_TYPES[type].length / 2 - .28)
        : lanePath.length - 2;
      const station = 2 + (end - 2) * (n + .5) / count;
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
    nodes: data.nodes.map(() => null), occupied: new Set(), tick: 0,
    fleet: makeFleet(edges, data.profiles, selected, density, space) };
}

export function setCityTrafficPeriod(motion, period) {
  const index = PERIODS.indexOf(period);
  if (index >= 0) motion.period = index;
}

function chooseTurn(car, edge) {
  const { available, total } = edge.turnsByLane[car.lane];
  let pick = random(car.seed + ++car.turns * 145819) * total;
  for (const next of available) {
    pick -= next.weight;
    if (pick < 0) return next;
  }
  return available.at(-1);
}

function enqueue(motion, lane, car) {
  lane.queue.push(car);
  motion.occupied.add(lane);
}

function laneFromInner(edge, lane) {
  return edge.laneSpacing < 0 ? edge.laneCount - 1 - lane : lane;
}

export function continuationLane(edge, next, lane, turn) {
  // Both conventions store only lanes in the edge's direction of travel.
  const ordinal = turn < -TURN_THRESHOLD ? 0 : turn > TURN_THRESHOLD ? next.laneCount - 1
    : Math.min(next.laneCount - 1, laneFromInner(edge, lane));
  return laneFromInner(next, ordinal);
}

function gapBetween(car, other) {
  return (VEHICLE_TYPES[car.type].length + VEHICLE_TYPES[other.type].length) / 2 + 2.4;
}

function enterNext(motion, car, lane, station) {
  const node = motion.edges[car.edge].to;
  const owners = motion.nodes[node];
  if (owners?.delete(car) && !owners.size) motion.nodes[node] = null;
  car.connector = null;
  car.edge = car.next;
  car.lane = car.nextLane;
  car.next = -1;
  car.turn = 0;
  car.committed = false;
  car.station = station;
  enqueue(motion, lane, car);
}

function moveThroughJunction(car, motion, dt) {
  const next = motion.edges[car.next], lane = laneAt(next, car.nextLane);
  const cruise = next.speed * VEHICLE_TYPES[car.type].speed;
  const limit = Math.abs(car.turn) > TURN_THRESHOLD ? Math.min(cruise, 6.6) : cruise;
  car.speed += Math.max(-4.4 * dt, Math.min(2.8 * dt, limit - car.speed));
  const distance = car.speed * dt;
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
  const signal = motion.data.signals[node[2]];
  const distance = lane.path.length - car.station;
  if (car.next < 0 && distance <= 45) {
    if (!edge.options) loadTurns(motion.edges, edge);
    const choice = chooseTurn(car, edge);
    car.next = choice.id;
    car.turn = choice.turn;
    car.nextLane = continuationLane(edge, motion.edges[car.next], car.lane, car.turn);
  }
  const green = distance > 45 || approachSignal(signal, edge.phase, motion.clock, motion.legacySignals) === "green";
  const owners = distance > 45 ? null : motion.nodes[edge.to];
  const reserved = owners && [...owners].some(other => other !== car &&
    !(car.edge === other.edge && car.next === other.next && car.lane !== other.lane &&
      car.nextLane !== other.nextLane && Math.abs(car.turn) < TURN_THRESHOLD && Math.abs(other.turn) < TURN_THRESHOLD));
  const next = car.next >= 0 ? laneAt(motion.edges[car.next], car.nextLane) : null;
  const queueBlocks = next?.queue.some(other => other.station < gapBetween(car, other) + 1.2);
  const wait = (!green && !car.committed) || reserved || queueBlocks;
  const frontGap = front && !front.connector && front.edge === car.edge && front.lane === car.lane
    ? Math.max(0, front.station - car.station - gapBetween(car, front)) : Infinity;
  const bodyInset = VEHICLE_TYPES[car.type].length / 2 + .28;
  const stop = signal && edge.phase >= 0 && !car.committed ? lineStation(lane) - bodyInset
    : lane.path.length - Math.min(1.35,bodyInset*.41);
  const available = Math.min(frontGap, wait ? Math.max(0, stop - car.station) : Infinity);
  const cruise = edge.speed * VEHICLE_TYPES[car.type].speed;
  const turnLimit = Math.abs(car.turn) > TURN_THRESHOLD
    ? Math.sqrt(6.6 ** 2 + Math.max(0, distance - 3) * 6.2) : Infinity;
  const target = Math.min(cruise, turnLimit, Math.sqrt(Math.max(0, available) * 6.4));
  car.speed += Math.max(-4.4 * dt, Math.min(2.8 * dt, target - car.speed));
  const increment = Math.min(car.speed * dt, available);
  if (increment < car.speed * dt) car.speed = 0;
  if (increment <= .00001) return;
  const station = car.station + increment;
  if (station <= lane.path.length || wait || !next) {
    if (tryPose(motion, car, lane.path, station)) {
      car.station = station;
      if (!wait && signal && station > lineStation(lane) - VEHICLE_TYPES[car.type].length / 2) car.committed = true;
    }
    else car.speed = 0;
    return;
  }
  if (!lane.connections.has(next)) lane.connections.set(next, connector(lane, next));
  const connection = lane.connections.get(next);
  const beyond = station - lane.path.length;
  if (!tryPose(motion, car, connection ?? next.path, beyond)) {
    car.speed = 0;
    return;
  }
  if (connection) {
    (motion.nodes[edge.to] ??= new Set()).add(car);
    car.connector = connection;
    car.station = beyond;
  } else {
    enterNext(motion, car, next, beyond);
  }
}

function step(motion, dt, camera) {
  motion.clock += dt;
  motion.tick++;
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
      const near = !camera || (car.x-camera.x)**2 + (car.z-camera.z)**2 <= FULL_RATE_RANGE**2;
      car.stepTime = near ? dt : ((car.seed + motion.tick) % 2 ? dt*2 : 0);
      if (car.stepTime) {
        car.oldX = car.x;
        car.oldZ = car.z;
        car.oldHeading = car.heading;
      }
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
    car.stepTime = dt;
  }
  // Snapshot the lane queues before edge transitions add new members.
  const queues = [];
  for (const lane of motion.occupied) {
    if (lane.queue.length > 1) lane.queue.sort((a, b) => b.station - a.station);
    queues.push([lane, lane.queue.slice()]);
  }
  for (const car of connectors) if (car.stepTime) moveThroughJunction(car, motion, car.stepTime);
  for (const [lane, cars] of queues) cars.forEach((car, i) => {
    if (car.stepTime) moveCar(motion, lane, car, cars[i - 1], car.stepTime);
  });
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
