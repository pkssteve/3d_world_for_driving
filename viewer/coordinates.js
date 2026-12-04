const decimal = "[+-]?(?:\\d+(?:\\.\\d+)?|\\.\\d+)";

export function parseMapCoordinates(text) {
  const value = text.trim().replaceAll("−", "-").replace(/^3D\s*좌표[\s·:]*/i, "");
  const named = [...value.matchAll(new RegExp(`([XYZ])\\s*[:=]?\\s*(${decimal})\\s*m?`, "gi"))];
  if (named.length) {
    const rest = value.replace(new RegExp(`([XYZ])\\s*[:=]?\\s*(${decimal})\\s*m?`, "gi"), "");
    const fields = new Map(named.map(([, axis, number]) => [axis.toUpperCase(), Number(number)]));
    if (!/^[\s,·/]*$/.test(rest) || fields.size !== named.length || !fields.has("X") || !fields.has("Z")) return null;
    return { x: fields.get("X"), y: fields.get("Y"), z: fields.get("Z") };
  }
  const numbers = value.split(/[\s,·/]+/);
  if (numbers.length < 2 || numbers.length > 3 || numbers.some(number => !new RegExp(`^${decimal}$`).test(number))) return null;
  const [x, second, third] = numbers.map(Number);
  return numbers.length === 2 ? { x, z: second } : { x, y: second, z: third };
}
