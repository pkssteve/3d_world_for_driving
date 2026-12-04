import * as THREE from "three";

export const DETAIL_ALTITUDE = 1900;

export function cityViewPose(bounds, aspect, fov) {
  const [west, south, east, north] = bounds;
  const width = east - west, depth = north - south;
  const tangent = Math.tan(THREE.MathUtils.degToRad(fov / 2));
  const height = .66 * Math.max(width / Math.max(aspect, .28), depth) / tangent;
  const pitch = -1.48;
  return { position: [(west + east) / 2, height, (south + north) / 2 + height / Math.tan(-pitch)],
    pitch, yaw: 0 };
}

export function attachCityOverview(group) {
  const { minCol, minRow, maskWidth, maskHeight, tileCount } = group.userData;
  if (![minCol, minRow, maskWidth, maskHeight, tileCount].every(Number.isInteger) ||
      maskWidth < 1 || maskHeight < 1 || tileCount < 1) {
    throw new Error("Invalid Seoul overview tile mask");
  }
  const values = new Uint8Array(maskWidth * maskHeight);
  const mask = new THREE.DataTexture(values, maskWidth, maskHeight, THREE.RedFormat);
  mask.needsUpdate = true;
  group.traverse(mesh => {
    if (!mesh.isMesh) return;
    mesh.material.onBeforeCompile = shader => {
      shader.uniforms.detailedTiles = { value: mask };
      shader.vertexShader = shader.vertexShader.replace("#include <common>",
        "#include <common>\nvarying vec2 overviewTile;").replace("#include <begin_vertex>",
        "#include <begin_vertex>\noverviewTile = uv;");
      shader.fragmentShader = shader.fragmentShader.replace("#include <common>",
        "#include <common>\nuniform sampler2D detailedTiles;\nvarying vec2 overviewTile;")
        .replace("#include <clipping_planes_fragment>",
          "#include <clipping_planes_fragment>\nif (texture2D(detailedTiles, overviewTile).r > .5) discard;");
    };
    mesh.material.customProgramCacheKey = () => "seoul-overview-mask";
    mesh.material.needsUpdate = true;
  });
  return {
    group, tileCount,
    setDetailed(key, detailed) {
      const [col, row] = key.split("_").map(Number);
      const i = col - minCol, j = row - minRow;
      if (i < 0 || i >= maskWidth || j < 0 || j >= maskHeight) return;
      const slot = j * maskWidth + i, value = detailed ? 255 : 0;
      if (values[slot] === value) return;
      values[slot] = value;
      mask.needsUpdate = true;
    },
  };
}
