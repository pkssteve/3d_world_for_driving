/** Exercise generated routes, keeping only vehicle pairings that complete laps. */
import assert from "node:assert/strict";
import fs from "node:fs";
import { advanceMotion, carPose, createMotion, pedestrianPose } from "./traffic-motion.js";

const STEP = .065;
const SECONDS = 540;

function exercise(site) {
  const motion = createMotion(site);
  const laps = motion.cars.map(() => 0);
  const result = {
    laps, walks: 0, crossings: {}, signalViolations: 0, simultaneous: 0,
    maxCarStepM: 0, maxWalkStepM: 0,
  };
  for (let t = 0; t < SECONDS; t += STEP) {
    const before = motion.cars.map(car => ({ pose: carPose(car), distance: car.distance }));
    const beforeWalk = motion.walkers.map(walker => ({ pose: pedestrianPose(walker), stage: walker.stage }));
    advanceMotion(motion, STEP);
    for (const [i, car] of motion.cars.entries()) {
      const pose = carPose(car);
      const prev = before[i];
      result.maxCarStepM = Math.max(result.maxCarStepM, Math.hypot(pose.x - prev.pose.x, pose.z - prev.pose.z));
      if (prev.distance - car.distance > .01) laps[i]++;
      for (const gate of car.gates) {
        if (prev.distance > gate.stop || car.distance <= gate.stop || car.distance >= gate.clear) continue;
        result.crossings[gate.mode] = (result.crossings[gate.mode] ?? 0) + 1;
        const protectedTurn = gate.mode === "left" || gate.mode === "uturn";
        if (motion.walkSignal || (protectedTurn ? !motion.leftSignal : motion.signal !== "green")) {
          result.signalViolations++;
        }
      }
    }
    for (const [i, walker] of motion.walkers.entries()) {
      const pose = pedestrianPose(walker);
      const prev = beforeWalk[i];
      result.maxWalkStepM = Math.max(result.maxWalkStepM, Math.hypot(pose.x - prev.pose.x, pose.z - prev.pose.z));
      if (prev.stage === "crossing" && walker.stage === "leave") result.walks++;
    }
    if (motion.walkers.some(walker => walker.stage === "crossing") && motion.cars.some(car =>
      car.gates.some(gate => car.distance > gate.stop && car.distance < gate.clear))) {
      result.simultaneous++;
    }
  }
  return result;
}

function verified(site, result) {
  assert(result.maxCarStepM <= 7.21 * STEP, `${site.id}: vehicle discontinuity`);
  assert(result.maxWalkStepM <= 1.46 * STEP, `${site.id}: pedestrian discontinuity`);
  assert.equal(result.signalViolations, 0, `${site.id}: vehicle entered outside its signal phase`);
  assert.equal(result.simultaneous, 0, `${site.id}: mixed vehicle and pedestrian crossing`);
  return result.laps.every(laps => laps > 0);
}

function selectRoutes(site) {
  const original = exercise(site);
  if (verified(site, original)) return { site, result: original };
  for (const route of site.vehicleRoutes) {
    // A permissive turn needs an opposing approach. Use the protected phase
    // if a pair is incompatible and only one vehicle is kept.
    const gates = route.gates.map(gate => gate.mode === "permissive" ? { ...gate, mode: "left" } : gate);
    const single = { ...site, vehicleRoutes: [{ ...route, gates }] };
    const result = exercise(single);
    if (verified(single, result)) return { site: single, result };
  }
  const empty = { ...site, vehicleRoutes: [] };
  return { site: empty, result: exercise(empty) };
}

const [input, output, reportPath] = process.argv.slice(2);
if (!input || !output || !reportPath) throw new Error("Usage: node verify-traffic-routes.js INPUT OUTPUT REPORT");
const candidates = JSON.parse(fs.readFileSync(input, "utf8"));
const report = {
  sites: candidates.length, vehicleSites: 0, pedestrianSites: 0, cars: 0, walkers: 0,
  wraps: 0, walks: 0, crossings: {}, maxCarStepM: 0, maxWalkStepM: 0,
  signalViolations: 0, simultaneous: 0, adjustedSites: [], secondsPerSite: SECONDS, stepSeconds: STEP,
};
const districts = new Set();
const accepted = candidates.map(candidate => {
  const { site, result } = selectRoutes(candidate);
  assert(verified(site, result));
  if (site !== candidate) report.adjustedSites.push(site.id);
  report.vehicleSites += Number(site.vehicleRoutes.length > 0);
  report.pedestrianSites += Number(site.walkRoutes.length > 0);
  report.cars += site.vehicleRoutes.length;
  report.walkers += site.walkRoutes.length;
  if (site.vehicleRoutes.length && site.walkRoutes.length) districts.add(site.district);
  report.wraps += result.laps.reduce((sum, value) => sum + value, 0);
  report.walks += result.walks;
  report.maxCarStepM = Math.max(report.maxCarStepM, result.maxCarStepM);
  report.maxWalkStepM = Math.max(report.maxWalkStepM, result.maxWalkStepM);
  for (const [mode, count] of Object.entries(result.crossings)) {
    report.crossings[mode] = (report.crossings[mode] ?? 0) + count;
  }
  return site;
});
for (const mode of ["straight", "left", "right", "permissive", "uturn"]) {
  assert(report.crossings[mode] > 0, `No completed movement of type ${mode}`);
}
report.pairedDistricts = districts.size;
fs.writeFileSync(output, JSON.stringify(accepted) + "\n");
fs.writeFileSync(reportPath, JSON.stringify(report, null, 2) + "\n");
console.log(JSON.stringify(report, null, 2));
