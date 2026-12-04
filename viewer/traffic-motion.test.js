import assert from "node:assert/strict";
import test from "node:test";
import { advanceMotion, carPose, createMotion, pedestrianPose, pedestrianSignalFacing, preferredDistrictTraffic } from "./traffic-motion.js";

const loop = [[-1.6, -40], [-1.6, 40], [-20, 40], [-20, -40], [-1.6, -40]];
const opposite = [[1.6, 40], [1.6, -40], [20, -40], [20, 40], [1.6, 40]];
const route = (path, mode, direction = 1) => ({ path, direction, gates: [{ stop: 34, clear: 46, mode }] });
const site = {
  path: [[0, -40], [0, 40]],
  walkRoutes: [[[-12, 0], [-8, 0], [8, 0], [12, 0]]],
  vehicleRoutes: [route(loop, "straight"), route(opposite, "right", -1)],
};

test("The startup selection prefers the nearest site with both vehicles and pedestrians", () => {
  const signals = [
    { district: "마포구", center: [2, 0], vehicleRoutes: [] },
    { district: "마포구", center: [5, 0], vehicleRoutes: [{}] },
    { district: "마포구", center: [15, 0], ...site },
    { district: "성북구", center: [1, 0], ...site },
  ];
  assert.equal(preferredDistrictTraffic(signals, "마포구", 0, 0), signals[2]);
  assert.equal(preferredDistrictTraffic(signals.slice(0, 2), "마포구", 0, 0), signals[1]);
});

test("Vehicles stop for red and pedestrians stay on route through repeated crossings", () => {
  const motion = createMotion(site);
  const walker = motion.walkers[0];
  const phases = new Set();
  let completed = 0, waited = 0, wrapped = 0;
  for (let step = 0; step < 6000; step++) {
    const previous = motion.cars.map(car => ({ distance: car.distance, pose: carPose(car) }));
    const priorWalker = pedestrianPose(walker);
    const wasCrossing = walker.stage === "crossing";
    advanceMotion(motion, .05);
    phases.add(motion.signal);
    const now = pedestrianPose(walker);
    assert(Math.hypot(now.x - priorWalker.x, now.z - priorWalker.z) <= .073);
    if (Math.abs(now.x) < 7.95) assert.equal(walker.stage, "crossing");
    if (wasCrossing && walker.stage !== "crossing") completed++;
    for (const [i, car] of motion.cars.entries()) {
      const before = previous[i];
      const pose = carPose(car);
      assert(Math.hypot(pose.x - before.pose.x, pose.z - before.pose.z) <= .361);
      if (car.distance < before.distance) wrapped++;
      const gate = car.gates[0];
      if (before.distance <= gate.stop && car.distance > gate.stop && car.distance < gate.clear) {
        if (gate.mode === "right") {
          assert.notEqual(motion.signal, "yellow");
          assert(car.rightStopTime >= .40);
        } else {
          assert.equal(motion.signal, "green");
        }
        assert(!motion.walkSignal);
      }
      if (motion.signal === "red" && car.distance === gate.stop) waited++;
      if (walker.stage === "crossing") assert(car.distance <= gate.stop || car.distance >= gate.clear);
    }
  }
  assert.deepEqual([...phases].sort(), ["green", "red", "yellow"]);
  assert(completed >= 5 && waited > 0 && wrapped > 5);
});

test("Protected turns wait for their arrow, and permissive turns yield to opposing traffic", () => {
  for (const mode of ["left", "uturn"]) {
    const motion = createMotion({ ...site, vehicleRoutes: [route(loop, mode)] });
    const [car] = motion.cars;
    car.distance = car.gates[0].stop;
    motion.clock = 9;
    advanceMotion(motion, .05);
    assert.equal(car.distance, car.gates[0].stop);
    motion.clock = motion.period;
    advanceMotion(motion, .05);
    assert(motion.leftSignal && car.distance > car.gates[0].stop);
  }

  const motion = createMotion({ ...site, vehicleRoutes: [route(loop, "permissive"), route(opposite, "straight", -1)] });
  const [left, opposing] = motion.cars;
  motion.clock = 9;
  left.distance = left.gates[0].stop;
  opposing.distance = opposing.gates[0].stop - 8;
  opposing.speed = 5;
  advanceMotion(motion, .05);
  assert.equal(left.distance, left.gates[0].stop);
  opposing.distance = opposing.gates[0].clear + 1;
  advanceMotion(motion, .05);
  assert(left.distance > left.gates[0].stop);
});

test("The pedestrian signal faces the opposite waiting curb", () => {
  const crosswalk = [[-8, 0], [8, 0]];
  const west = pedestrianSignalFacing(-8, 1, crosswalk);
  const east = pedestrianSignalFacing(8, -1, crosswalk);
  assert(Math.sin(west) > .99 && Math.sin(east) < -.99);
  assert(Math.cos(west) < 0 && Math.cos(east) > 0);
});

test("Three pedestrians complete the same crossing with a continuous queue", () => {
  const motion = createMotion({ ...site, vehicleRoutes: [] });
  assert.equal(motion.walkers.length, 3);
  const cleared = new Set();
  for (let i = 0; i < 2500; i++) {
    advanceMotion(motion, .05);
    const group = motion.walkGroups[0];
    for (let j = 0; j < group.members.length; j++) {
      const walker = group.members[j];
      if (walker.stage === "turn" || walker.stage === "leave") cleared.add(walker);
      if (j) assert((group.members[j - 1].distance - walker.distance) * walker.direction > group.gap - 1e-6);
    }
  }
  assert.equal(cleared.size, 3);
});
