const LEFT_SECONDS = 7;
const GREEN_SECONDS = 21;
const YELLOW_SECONDS = 3;
const CLEARANCE_SECONDS = 4;
const WALK_SPEED = 1.45;

export function roadPath(points) {
  const stations = [0];
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1], b = points[i];
    stations.push(stations[i - 1] + Math.hypot(b[0] - a[0], b[1] - a[1]));
  }
  return { points, stations, length: stations.at(-1) };
}

export function roadPose(path, distance, direction = 1, side = 0) {
  const station = Math.max(0, Math.min(path.length, direction === 1 ? distance : path.length - distance));
  let end = path.stations.length - 1, first = 1;
  while (first < end) {
    const mid = (first + end) >> 1;
    if (path.stations[mid] < station) first = mid + 1;
    else end = mid;
  }
  const start = end - 1;
  const a = path.points[start], b = path.points[end];
  const length = path.stations[end] - path.stations[start];
  const fraction = length > 0 ? (station - path.stations[start]) / length : 0;
  const dx = length > 0 ? (b[0] - a[0]) / length * direction : 0;
  const dz = length > 0 ? (b[1] - a[1]) / length * direction : direction;
  return { x: a[0] + (b[0] - a[0]) * fraction - dz * side,
           z: a[1] + (b[1] - a[1]) * fraction + dx * side, dx, dz };
}

export function nearestDistrictTraffic(sites, district, x, z) {
  let nearest;
  let distance = Infinity;
  for (const site of sites) {
    if (site.district !== district) continue;
    const candidate = Math.hypot(site.center[0] - x, site.center[1] - z);
    if (candidate >= distance) continue;
    nearest = site;
    distance = candidate;
  }
  return nearest;
}

export function preferredDistrictTraffic(sites, district, x, z) {
  const nearest = candidates => nearestDistrictTraffic(candidates, district, x, z);
  return nearest(sites.filter(site => site.vehicleRoutes?.length && site.walkRoutes?.length))
    ?? nearest(sites.filter(site => site.vehicleRoutes?.length || site.walkRoutes?.length))
    ?? nearest(sites);
}

export function signalPostPose(site, crossing, direction) {
  const { dx, dz } = crossing;
  const firstEndOnRight = (-dz * (site.walk[0][0] - crossing.x) +
    dx * (site.walk[0][1] - crossing.z)) * direction > 0;
  const [endX, endZ] = site.walk[firstEndOnRight ? 0 : 1];
  let x = endX - dx * direction * 1.1;
  let z = endZ - dz * direction * 1.1;
  if (direction === 1 && Math.hypot(site.mount[0] - x, site.mount[1] - z) < 3) {
    [x, z] = site.mount;
  }
  return { x, z, heading: Math.atan2(-dx * direction, -dz * direction) };
}

export function trafficView(site) {
  const crossing = roadPose(roadPath(site.path), site.crossStation);
  const post = signalPostPose(site, crossing, 1);
  const toRoadX = crossing.x - post.x;
  const toRoadZ = crossing.z - post.z;
  const towardRoad = Math.min(.8, 4 / Math.max(1, Math.hypot(toRoadX, toRoadZ)));
  const x = post.x + toRoadX * towardRoad - crossing.dx * 16;
  const z = post.z + toRoadZ * towardRoad - crossing.dz * 16;
  const targetX = post.x + toRoadX * .28;
  const targetZ = post.z + toRoadZ * .28;
  const height = 3.4;
  return {
    position: [x, height, z],
    yaw: Math.atan2(targetX - x, z - targetZ),
    pitch: Math.atan2(3.2 - height, Math.hypot(targetX - x, targetZ - z)),
  };
}

function wrap(distance, length) {
  return ((distance % length) + length) % length;
}

export function carPose(car, distance = car.distance) {
  const at = station => roadPose(car.path, wrap(station, car.path.length));
  const pose = at(distance);
  // Use a short chord for the heading so a sampled curve has no steering snaps.
  const before = at(distance - .8), after = at(distance + .8);
  return { ...pose, heading: Math.atan2(after.x - before.x, after.z - before.z) };
}

export function createMotion(site) {
  const path = roadPath(site.path);
  const cars = (site.vehicleRoutes ?? []).map((route, index) => ({
    path: roadPath(route.path), gates: route.gates, direction: route.direction,
    distance: 2 + index * 3, speed: 0, cruise: 7.2 - index * .55,
  }));
  const walkers = (site.walkRoutes ?? []).map((points, index) => {
    const path = roadPath(index % 2 ? [...points].reverse() : points);
    return { path, distance: 0, direction: 1, stage: "approach", cycle: -1 };
  });
  const walkTime = Math.max(0, ...walkers.map(({ path }) => (path.stations[2] - path.stations[1]) / WALK_SPEED));
  const crossingStart = GREEN_SECONDS + YELLOW_SECONDS + CLEARANCE_SECONDS;
  const crossingEnd = crossingStart + walkTime + 5;
  return { path, crossingStart, crossingEnd, period: crossingEnd + CLEARANCE_SECONDS,
    clock: 0, cars, walkers, signal: "red", leftSignal: false, walkSignal: false };
}

export function pedestrianPose(walker) {
  if (walker.direction === 1) return roadPose(walker.path, walker.distance);
  return roadPose(walker.path, walker.path.length - walker.distance, -1);
}

function nextGate(car) {
  return car.gates.find(gate => car.distance < gate.clear) ?? car.gates[0];
}

function entered(car, gate = nextGate(car)) {
  return car.distance > gate.stop && car.distance < gate.clear;
}

function forwardDistance(car, station) {
  return wrap(station - car.distance, car.path.length);
}

function permitted(motion, car, gate) {
  if (motion.walkSignal || motion.walkers.some(walker => walker.stage === "crossing")) return false;
  if (motion.cars.some(other => other !== car && entered(other))) return false;
  if (gate.mode === "left" || gate.mode === "uturn") return motion.leftSignal;
  if (motion.signal !== "green") return false;
  if (gate.mode !== "permissive") return true;
  return motion.cars.every(other => {
    if (other === car || other.direction === car.direction) return true;
    const opposing = nextGate(other);
    return !["straight", "right"].includes(opposing.mode)
      || forwardDistance(other, opposing.stop) > Math.max(14, other.speed * 4.2);
  });
}

function moveWalker(walker, cycle, walkSignal, timeLeft, dt) {
  const { path, direction } = walker;
  const near = direction === 1 ? path.stations[1] : path.stations[2];
  const far = direction === 1 ? path.stations[2] : path.stations[1];
  const step = WALK_SPEED * dt;
  if (walker.stage === "approach") {
    walker.distance = direction === 1 ? Math.min(near, walker.distance + step) : Math.max(near, walker.distance - step);
    if (walker.distance === near) walker.stage = "wait";
  } else if (walker.stage === "wait") {
    if (walkSignal && walker.cycle !== cycle && timeLeft >= Math.abs(far - near) / WALK_SPEED + dt) {
      walker.cycle = cycle;
      walker.stage = "crossing";
    }
  } else if (walker.stage === "crossing") {
    walker.distance = direction === 1 ? Math.min(far, walker.distance + step) : Math.max(far, walker.distance - step);
    if (walker.distance === far) walker.stage = "leave";
  } else {
    const end = direction === 1 ? path.length : 0;
    walker.distance = direction === 1 ? Math.min(end, walker.distance + step) : Math.max(end, walker.distance - step);
    if (walker.distance === end) {
      walker.direction *= -1;
      walker.stage = "approach";
    }
  }
}

// Test the two oriented vehicle footprints on both of their axes.
function overlap(a, b) {
  const displacement = [b.x - a.x, b.z - a.z];
  if (Math.hypot(...displacement) > 4.9) return false;
  const axes = angle => [[Math.sin(angle), Math.cos(angle)], [Math.cos(angle), -Math.sin(angle)]];
  const dot = (p, q) => p[0] * q[0] + p[1] * q[1];
  const sides = [axes(a.heading), axes(b.heading)];
  return sides.flat().every(axis => Math.abs(dot(displacement, axis)) <
    sides.reduce((sum, [along, across]) => sum + 2.19 * Math.abs(dot(along, axis)) + .93 * Math.abs(dot(across, axis)), 0));
}

function moveCar(motion, car, dt) {
  const gate = nextGate(car);
  const remaining = entered(car, gate) || permitted(motion, car, gate)
    ? Infinity : forwardDistance(car, gate.stop);
  const here = carPose(car).heading;
  const ahead = carPose(car, car.distance + 4).heading;
  const curvature = Math.abs(Math.atan2(Math.sin(ahead - here), Math.cos(ahead - here)));
  const desired = Math.min(car.cruise / (1 + curvature * 1.3), Math.sqrt(7.2 * remaining));
  const speed = car.speed + Math.max(-5 * dt, Math.min(2.8 * dt, desired - car.speed));
  const step = Math.min(remaining, speed * dt);
  const next = remaining <= speed * dt ? gate.stop : wrap(car.distance + step, car.path.length);
  const pose = carPose(car, next);
  if (motion.cars.some(other => other !== car && overlap(pose, carPose(other)))) {
    car.speed = 0;
    return;
  }
  car.speed = step < speed * dt ? 0 : speed;
  car.distance = next;
}

export function advanceMotion(motion, dt) {
  motion.clock += dt;
  const cycle = Math.floor(motion.clock / motion.period);
  const time = motion.clock - cycle * motion.period;
  const occupied = motion.cars.some(car => entered(car));
  const crossing = motion.walkers.some(walker => walker.stage === "crossing");
  const leftPhase = motion.cars.some(car => car.gates.some(gate => ["left", "uturn"].includes(gate.mode)));
  motion.walkSignal = motion.walkers.length > 0 && !occupied && time >= motion.crossingStart && time < motion.crossingEnd;
  motion.leftSignal = leftPhase && time < LEFT_SECONDS && !crossing;
  motion.signal = motion.leftSignal || crossing ? "red" : time < GREEN_SECONDS ? "green"
    : time < GREEN_SECONDS + YELLOW_SECONDS ? "yellow" : "red";
  for (const walker of motion.walkers) {
    moveWalker(walker, cycle, motion.walkSignal, motion.crossingEnd - time, dt);
  }
  // Give oncoming through traffic first choice when the left turn is permissive.
  for (const car of motion.cars.filter(car => nextGate(car).mode !== "permissive")) moveCar(motion, car, dt);
  for (const car of motion.cars.filter(car => nextGate(car).mode === "permissive")) moveCar(motion, car, dt);
}
