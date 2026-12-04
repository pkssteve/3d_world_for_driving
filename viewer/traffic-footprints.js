export const VEHICLE_TYPES = [
  { name: "승용차", length: 4.28, width: 1.78, height: 1.46, speed: 1 },
  { name: "SUV", length: 4.85, width: 1.97, height: 1.85, speed: .96 },
  { name: "트럭", length: 6.65, width: 2.18, height: 2.77, speed: .83 },
  { name: "버스", length: 8.55, width: 2.33, height: 3.15, speed: .81 },
];

const CELL = 10;

export function trafficFootprint(x, z, dx, dz, type) {
  const halfLength = type.length / 2 + .09, halfWidth = type.width / 2 + .07;
  return { x, z, dx, dz, halfLength, halfWidth, radius: Math.sqrt(halfLength ** 2 + halfWidth ** 2) };
}

export function footprintsOverlap(a, b) {
  const x = b.x - a.x, z = b.z - a.z;
  if (x * x + z * z > (a.radius + b.radius) ** 2) return false;
  const along = Math.abs(a.dx * b.dx + a.dz * b.dz);
  const across = Math.abs(a.dx * b.dz - a.dz * b.dx);
  return Math.abs(x * a.dx + z * a.dz) < a.halfLength + b.halfLength * along + b.halfWidth * across
    && Math.abs(x * a.dz - z * a.dx) < a.halfWidth + b.halfLength * across + b.halfWidth * along
    && Math.abs(x * b.dx + z * b.dz) < b.halfLength + a.halfLength * along + a.halfWidth * across
    && Math.abs(x * b.dz - z * b.dx) < b.halfWidth + a.halfLength * across + a.halfWidth * along;
}

export function footprintIndex() {
  const map = new Map();
  const key = (x, z) => x * 8192 + z;
  function remove(car) {
    if (car.trafficCell === undefined) return;
    const set = map.get(car.trafficCell);
    if (set) set.delete(car);
    car.trafficCell = undefined;
  }
  return {
    remove,
    occupied(pose, car) {
      const x = Math.floor(pose.x / CELL), z = Math.floor(pose.z / CELL);
      for (let dx = -1; dx <= 1; dx++) for (let dz = -1; dz <= 1; dz++) {
        const set = map.get(key(x + dx, z + dz));
        if (!set) continue;
        for (const other of set) {
          if (other !== car && footprintsOverlap(pose, other.footprint)) return true;
        }
      }
      return false;
    },
    place(car, pose) {
      const next = key(Math.floor(pose.x / CELL), Math.floor(pose.z / CELL));
      if (next !== car.trafficCell) {
        remove(car);
        if (!map.has(next)) map.set(next, new Set());
        map.get(next).add(car);
        car.trafficCell = next;
      }
      car.footprint = pose;
    },
  };
}
