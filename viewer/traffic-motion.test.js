import assert from "node:assert/strict";
import test from "node:test";
import { advanceMotion, createMotion, roadPose } from "./traffic-motion.js";

test("Vehicles wait behind the stop line while pedestrians cross", () => {
  const site = {
    path: [[0, -50], [0, 0], [8, 47]],
    crossStation: 50, stopOffset: 7,
    walk: [[-8, 0], [8, 0]],
  };
  const motion = createMotion(site);
  const stages = new Set();
  let completedWalks = 0;
  let waited = false;
  for (let step = 0; step < Math.ceil(3 * motion.period / .05); step++) {
    const previous = motion.cars.map(car => car.distance);
    const crossing = motion.walkers.map(person => person.active);
    advanceMotion(motion, .05);
    stages.add(motion.signal);
    if (motion.walkSignal || motion.walkers.some(person => person.active)) {
      assert(motion.cars.every(car => car.distance <= car.stop || car.distance >= car.clear));
    }
    motion.cars.forEach((car, index) => {
      if (previous[index] <= car.stop && car.distance > car.stop) assert.equal(motion.signal, "green");
      if (motion.signal === "red" && car.speed === 0 && car.distance === car.stop) waited = true;
    });
    completedWalks += motion.walkers.filter((person, index) => crossing[index] && !person.active).length;
  }
  assert.deepEqual([...stages].sort(), ["green", "red", "yellow"]);
  assert(waited);
  assert.equal(completedWalks, 6);
  assert.equal(roadPose(motion.path, 0, -1).x, 8);
});
