import * as THREE from "three";

const CHUNK = 32;
const grass = new THREE.Color(0x758351);
const city = new THREE.Color(0xa6a288);
const highland = new THREE.Color(0x374d33);
const groundColor = new THREE.Color((171 / 255), (171 / 255), (143 / 255));
const tan = new THREE.Color(0x89816a);
const tint = new THREE.Color();

export function decodeRelief(buffer) {
  const h = new DataView(buffer);
  if (h.byteLength < 24 || h.getUint32(0) !== 0x534c5231) throw new Error("Invalid Seoul terrain file");
  const originX = h.getFloat32(4, true), originZ = h.getFloat32(8, true), step = h.getFloat32(12, true);
  const width = h.getUint16(20, true), height = h.getUint16(22, true), size = width * height;
  if (width < 2 || height < 2 || step <= 0 || buffer.byteLength !== 24 + size * 3) {
    throw new Error("Invalid Seoul elevation grid");
  }
  const grid = new Uint16Array(buffer, 24, size);
  const flags = new Uint8Array(buffer, 24 + size * 2, size);
  const uv = (x, z) => [(x - originX) / step, (z - originZ) / step];
  const at = (col, row) => row * width + col;
  return {
    originX, originZ, step, width, height, grid, flags,
    heightAt(x, z) {
      const [u, v] = uv(x, z);
      const col = Math.floor(u), row = Math.floor(v);
      if (col < 0 || row < 0 || col >= width - 1 || row >= height - 1) return 0;
      const p = at(col, row);
      const fx = u - col, fz = v - row;
      const a = grid[p], b = grid[p + 1], c = grid[p + width], d = grid[p + width + 1];
      // Use the same diagonal and planar triangles as the display mesh.
      return (fx + fz <= 1
        ? a + (b - a) * fx + (c - a) * fz
        : d + (c - d) * (1 - fx) + (b - d) * (1 - fz)) / 10;
    },
    parkAt(x, z) {
      const [u, v] = uv(x, z);
      const col = Math.round(u), row = Math.round(v);
      return col >= 0 && col < width && row >= 0 && row < height && Boolean(flags[at(col, row)] & 2);
    },
  };
}

export function terrainLayer(relief) {
  const group = new THREE.Group();
  group.name = "Seoul ground relief";
  const surface = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 1 });
  const { originX, originZ, step, width, height, grid, flags } = relief;
  for (let top = 0; top < height - 1; top += CHUNK) {
    for (let left = 0; left < width - 1; left += CHUNK) {
      const rows = Math.min(CHUNK, height - 1 - top), cols = Math.min(CHUNK, width - 1 - left);
      const indices = [], stride = cols + 1;
      for (let row = 0; row < rows; row++) for (let col = 0; col < cols; col++) {
        const p = (top + row) * width + left + col, a = row * stride + col;
        if ((flags[p] & flags[p + 1] & flags[p + width]) & 1) indices.push(a, a + stride, a + 1);
        if ((flags[p + 1] & flags[p + width] & flags[p + width + 1]) & 1) {
          indices.push(a + 1, a + stride, a + stride + 1);
        }
      }
      if (!indices.length) continue;
      const positions = [], colors = [], normals = [];
      for (let row = 0; row <= rows; row++) for (let col = 0; col <= cols; col++) {
        const p = (top + row) * width + left + col, y = grid[p] / 10;
        positions.push(originX + (left + col) * step, y - .18, originZ + (top + row) * step);
        tint.copy(flags[p] & 2 ? grass : city).lerp(highland, THREE.MathUtils.smoothstep(y, 45, 390));
        colors.push(tint.r, tint.g, tint.b);
        const grad = (negative, positive) => {
          const a = flags[negative] & 1 ? grid[negative] : grid[p];
          const b = flags[positive] & 1 ? grid[positive] : grid[p];
          return (b - a) / (20 * step);
        };
        const dx = grad(p - 1, p + 1), dz = grad(p - width, p + width);
        const size = Math.hypot(dx, 1, dz);
        normals.push(-dx / size, 1 / size, -dz / size);
      }
      const mesh = new THREE.BufferGeometry();
      mesh.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
      mesh.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
      mesh.setAttribute("normal", new THREE.Float32BufferAttribute(normals, 3));
      mesh.setIndex(indices);
      group.add(new THREE.Mesh(mesh, surface));
    }
  }
  return group;
}

function clipPolygon(points, signedDistance) {
  if (!points.length) return points;
  const clipped = [];
  let from = points.at(-1), start = signedDistance(from);
  for (const to of points) {
    const end = signedDistance(to);
    if ((start > 0) !== (end > 0) && start !== 0 && end !== 0) {
      const t = start / (start - end);
      clipped.push(from.map((coordinate, axis) => coordinate + t * (to[axis] - coordinate)));
    }
    if (end >= 0) clipped.push(to);
    from = to;
    start = end;
  }
  return clipped;
}

function drapeSurface(geometry, relief) {
  const source = geometry.attributes.position, index = geometry.index;
  if (!index) return geometry;
  const positions = [], indices = [], used = new Map();
  const { originX, originZ, step } = relief;
  const point = i => [(source.getX(i) - originX) / step, (source.getZ(i) - originZ) / step, source.getY(i)];
  function add([u, v, height]) {
    const x = originX + u * step, z = originZ + v * step;
    const tag = `${x.toFixed(4)},${z.toFixed(4)},${height.toFixed(4)}`;
    if (!used.has(tag)) {
      used.set(tag, positions.length / 3);
      positions.push(x, height + relief.heightAt(x, z), z);
    }
    return used.get(tag);
  }
  function triangles(polygon) {
    if (polygon.length < 3) return;
    const [first, ...tail] = polygon.map(add);
    for (let j = 1; j < tail.length; j++) {
      if (first !== tail[j - 1] && first !== tail[j] && tail[j] !== tail[j - 1]) {
        indices.push(first, tail[j - 1], tail[j]);
      }
    }
  }
  for (let i = 0; i < index.count; i += 3) {
    const face = [point(index.getX(i)), point(index.getX(i + 1)), point(index.getX(i + 2))];
    const u = face.map(p => p[0]), v = face.map(p => p[1]);
    const minX = Math.floor(Math.min(...u)), maxX = Math.floor(Math.max(...u));
    const minZ = Math.floor(Math.min(...v)), maxZ = Math.floor(Math.max(...v));
    if (minX === maxX && minZ === maxZ) {
      const diagonal = minX + minZ + 1;
      if (face.every(p => p[0] + p[1] <= diagonal) || face.every(p => p[0] + p[1] >= diagonal)) {
        triangles(face);
        continue;
      }
    }
    // Intersect with the individual planes of the same 60 m grid beneath the road.
    for (let row = minZ; row <= maxZ; row++) {
      const band = clipPolygon(clipPolygon(face, p => p[1] - row), p => row + 1 - p[1]);
      if (band.length < 3) continue;
      for (let col = minX; col <= maxX; col++) {
        const cell = clipPolygon(clipPolygon(band, p => p[0] - col), p => col + 1 - p[0]);
        if (cell.length < 3) continue;
        const diagonal = p => col + row + 1 - p[0] - p[1];
        triangles(clipPolygon(cell, diagonal));
        triangles(clipPolygon(cell, p => -diagonal(p)));
      }
    }
  }
  const result = new THREE.BufferGeometry();
  result.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  result.setIndex(indices);
  result.computeVertexNormals();
  geometry.dispose();
  return result;
}

export function placeOnTerrain(group, relief, overview = false) {
  group.traverse(mesh => {
    if (!mesh.isMesh) return;
    if (mesh.name === "Ground") {
      mesh.visible = false;
      return;
    }
    const geometry = mesh.geometry;
    const positions = geometry.attributes.position;
    if (overview) {
      // The new shared ground replaces the brown built-in panorama ground at every level of detail.
      const colors = geometry.attributes.color, indices = geometry.index;
      const visibleIndices = [];
      for (let i = 0; i < indices.count; i += 3) {
        const t = indices.getX(i);
        const isGround = Math.abs(colors.getX(t) - groundColor.r) < .002 &&
          Math.abs(colors.getY(t) - groundColor.g) < .002 && Math.abs(colors.getZ(t) - groundColor.b) < .002;
        if (!isGround) visibleIndices.push(t, indices.getX(i + 1), indices.getX(i + 2));
      }
      geometry.setIndex(visibleIndices);
    }
    if (!overview && !["Buildings", "MunicipalMounts", "MunicipalPedestrianSignals"].includes(mesh.name)) {
      mesh.geometry = drapeSurface(geometry, relief);
    } else {
      for (let i = 0; i < positions.count; i++) {
        positions.setY(i, positions.getY(i) + relief.heightAt(positions.getX(i), positions.getZ(i)));
      }
      positions.needsUpdate = true;
      geometry.computeBoundingBox();
      geometry.computeBoundingSphere();
    }
    if (!overview && (mesh.name === "Vegetation" || mesh.name === "Sidewalk")) {
      const attribute = mesh.geometry.attributes.position;
      const colors = [];
      for (let i = 0; i < attribute.count; i++) {
        tint.setRGB(1, 1, 1);
        if (relief.parkAt(attribute.getX(i), attribute.getZ(i))) {
          if (mesh.name === "Sidewalk") tint.copy(tan).multiplyScalar(1.8);
          else tint.setRGB(1.29, 1.20, .91);
        }
        colors.push(tint.r, tint.g, tint.b);
      }
      mesh.geometry.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
      mesh.material = mesh.material.clone();
      mesh.material.vertexColors = true;
    }
  });
}
