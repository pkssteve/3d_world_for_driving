import { advanceCityTraffic, createCityTraffic, renderableTraffic, setCityTrafficPeriod, VEHICLE_RANGE } from "./city-traffic.js";

let motion, position, crossings, timer;
const stride = 7;

function tick(now, last) {
  motion.legacySignals = crossings;
  advanceCityTraffic(motion, Math.min(.35, (now - last) / 1000), position);
  const entries = [];
  for (const car of motion.fleet) {
    if (car.active && renderableTraffic(car.x, car.z, position, VEHICLE_RANGE + 100)) {
      entries.push(car.seed, car.x, car.z, car.oldX ?? car.x, car.oldZ ?? car.z,
        car.heading, car.oldHeading ?? car.heading);
    }
  }
  const positions = Float32Array.from(entries);
  self.postMessage({ type: "frame", positions, stride, clock: motion.clock, remainder: motion.accumulator },
    [positions.buffer]);
}

async function start(message) {
  const response = await fetch("./tiles/city-traffic.bin");
  if (!response.ok || !response.body) throw new Error("City traffic asset missing");
  const decoded = new Response(response.body.pipeThrough(new DecompressionStream("gzip")));
  const data = await decoded.json();
  motion = createCityTraffic(data, message.period);
  position = message.position;
  self.postMessage({ type: "ready", signals: data.signals, profiles: data.profiles,
    capacity: motion.fleet.length });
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
