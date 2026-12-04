import { advanceWalkingNetwork, createWalkingNetwork, WALKING_RANGE } from "./walking-network.js";
import { advanceCityTraffic, cityRightCrossings, cityStopLines, createCityTraffic, renderableTraffic,
  setCityTrafficPeriod, VEHICLE_RANGE } from "./city-traffic.js";

let motion, walking, position, crossings, timer;
const stride = 8, walkingStride = 6;

function tick(now, last) {
  motion.legacySignals = crossings;
  const duration = Math.min(.35, (now - last) / 1000);
  advanceCityTraffic(motion, duration, position);
  advanceWalkingNetwork(walking, duration);
  const entries = [];
  for (const car of motion.fleet) {
    if (car.active && renderableTraffic(car.x, car.z, position, VEHICLE_RANGE + 100)) {
      entries.push(car.seed, car.x, car.z, car.oldX ?? car.x, car.oldZ ?? car.z,
        car.heading, car.oldHeading ?? car.heading, car.type);
    }
  }
  const positions = Float32Array.from(entries);
  const people = [];
  for (const walker of walking?.walkers ?? []) {
    if (renderableTraffic(walker.x, walker.z, position, WALKING_RANGE + 65)) {
      people.push(walker.id, walker.x, walker.z, walker.oldX, walker.oldZ, walker.heading);
    }
  }
  const walkerPositions = Float32Array.from(people);
  self.postMessage({ type: "frame", positions, stride, walkerPositions, walkingStride,
    clock: motion.clock, remainder: motion.accumulator }, [positions.buffer, walkerPositions.buffer]);
}

async function readNetwork(asset) {
  const response = await fetch(`./tiles/${asset}.bin`);
  if (!response.ok || !response.body) throw new Error(`Missing traffic asset ${asset}`);
  return new Response(response.body.pipeThrough(new DecompressionStream("gzip"))).json();
}

async function start(message) {
  const [data, walkingData] = await Promise.all([readNetwork("city-traffic"),
    message.walkingAsset ? readNetwork(message.walkingAsset) : null]);
  motion = createCityTraffic(data, message.period);
  walking = walkingData ? createWalkingNetwork(walkingData) : null;
  position = message.position;
  self.postMessage({ type: "ready", signals: data.signals, profiles: data.profiles,
    stopLines: cityStopLines(motion),
    rightCrossings: cityRightCrossings(motion),
    capacity: motion.fleet.length, walkingCount: walking?.walkers.length ?? 0 });
  let last = performance.now();
  timer = setInterval(() => {
    const now = performance.now();
    tick(now, last);
    last = now;
  }, 70);
}

self.onmessage = ({ data }) => {
  if (data.type === "start") {
    start(data).catch(error => {
      clearInterval(timer);
      self.postMessage({ type: "error", message: error.message });
    });
  } else if (data.type === "view") {
    position = data.position;
    crossings = data.crossings;
  } else if (data.type === "period" && motion) {
    setCityTrafficPeriod(motion, data.period);
  }
};
