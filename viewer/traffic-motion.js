const GREEN_SECONDS = 17;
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
  let end = 1;
  while (end < path.stations.length - 1 && path.stations[end] < station) end++;
  const start = end - 1;
  const a = path.points[start], b = path.points[end];
  const length = path.stations[end] - path.stations[start];
  const fraction = length > 0 ? (station - path.stations[start]) / length : 0;
  const dx = length > 0 ? (b[0] - a[0]) / length * direction : 0;
  const dz = length > 0 ? (b[1] - a[1]) / length * direction : direction;
  return { x: a[0] + (b[0] - a[0]) * fraction - dz * side,
           z: a[1] + (b[1] - a[1]) * fraction + dx * side, dx, dz };
}

export function createMotion(site) {
  const path = roadPath(site.path);
  const walkLength = Math.hypot(site.walk[1][0] - site.walk[0][0], site.walk[1][1] - site.walk[0][1]);
  const crossingStart = GREEN_SECONDS + YELLOW_SECONDS + CLEARANCE_SECONDS;
  const crossingEnd = crossingStart + walkLength / WALK_SPEED + 5;
  const cars = [1, -1].map((direction, index) => {
    const station = direction === 1 ? site.crossStation : path.length - site.crossStation;
    return { direction, stop: station - site.stopOffset, clear: station + site.stopOffset,
             distance: 2 + index * 5, speed: 0, cruise: 6.8 - index * .65 };
  });
  return { path, walkLength, crossingStart, crossingEnd, period: crossingEnd + CLEARANCE_SECONDS,
           clock: 0, cars, signal: "green", walkSignal: false,
           walkers: [0, 1].map(index => ({ index, cycle: -1, progress: 0, direction: index ? -1 : 1, active: false })) };
}

function approachSpeed(car, pass, dt) {
  const remaining = Math.max(0, car.stop - car.distance);
  const desired = pass ? car.cruise : Math.min(car.cruise, Math.sqrt(2 * 3.6 * remaining));
  car.speed += Math.max(-5 * dt, Math.min(2.8 * dt, desired - car.speed));
  const distance = car.distance + car.speed * dt;
  if (!pass && distance >= car.stop) {
    car.distance = car.stop;
    car.speed = 0;
  } else {
    car.distance = distance;
  }
}

export function advanceMotion(motion, dt) {
  motion.clock += dt;
  const cycle = Math.floor(motion.clock / motion.period);
  const time = motion.clock - cycle * motion.period;
  const crossingClear = motion.cars.every(car => car.distance <= car.stop || car.distance >= car.clear);
  const inWalkWindow = time >= motion.crossingStart && time < motion.crossingEnd;
  motion.walkSignal = inWalkWindow && crossingClear;
  for (const walker of motion.walkers) {
    const enoughTime = motion.crossingEnd - time >= motion.walkLength / WALK_SPEED;
    if (motion.walkSignal && enoughTime && !walker.active && walker.cycle !== cycle
        && time >= motion.crossingStart + walker.index * 1.1) {
      walker.cycle = cycle;
      walker.progress = 0;
      walker.active = true;
    }
    if (!walker.active) continue;
    walker.progress = Math.min(1, walker.progress + dt * WALK_SPEED / motion.walkLength);
    walker.active = walker.progress < 1;
  }
  const crossing = motion.walkers.some(walker => walker.active);
  motion.signal = crossing ? "red" : time < GREEN_SECONDS ? "green"
    : time < GREEN_SECONDS + YELLOW_SECONDS ? "yellow" : "red";
  for (const car of motion.cars) {
    approachSpeed(car, motion.signal === "green" || car.distance > car.stop, dt);
    if (car.distance >= motion.path.length) {
      car.distance = 0;
      car.speed = Math.min(car.speed, 3);
    }
  }
  for (const walker of motion.walkers) {
    if (walker.progress === 1 && walker.cycle < cycle) {
      walker.direction *= -1;
      walker.progress = 0;
    }
  }
}
