import { useEffect, useMemo } from "react";
import * as T from "three";
import { RoundedBoxGeometry } from "three/examples/jsm/geometries/RoundedBoxGeometry.js";

export const block = 6;
// Restaurants occupy distinct lots. The park at the origin is the delivery address.
export const lots = [
  [-1, 1],
  [1, 0],
  [-1, 0],
  [1, -1],
  [-1, -1],
  [0, -1],
  [1, 1],
  [-2, 0],
];
const palette = [
  "#eb936f",
  "#ffc877",
  "#f9deb4",
  "#e97852",
  "#ffb594",
  "#eabd81",
  "#f8d49e",
];
const leaf = ["#7aa454", "#6b995d", "#9aae55", "#477d56", "#96b954"];
const cream = "#fff0d2",
  road = "#484950";
const pick = (x: number, z: number) =>
  Math.abs(Math.sin(731 * x + 513 * z) * 1000) % 1;
export const roof = (x: number, z: number) =>
  1.5 + Math.floor(pick(x, z) * 3) * 0.82;

function makeCity() {
  const forms = {
    box: new T.BoxGeometry(),
    round: new RoundedBoxGeometry(1, 1, 1, 1, 0.09),
    crown: new T.DodecahedronGeometry(0.5, 0),
    disc: new T.CylinderGeometry(0.5, 0.5, 1, 20),
  };
  type Kind = keyof typeof forms;
  const groups = new Map<Kind, { matrix: T.Matrix4; color: T.Color }[]>();
  const obj = new T.Object3D();
  function put(
    x: number,
    y: number,
    z: number,
    w: number,
    h: number,
    d: number,
    c: string,
    kind: Kind = "box",
    rotation = 0,
  ) {
    obj.position.set(x, y, z);
    obj.rotation.y = rotation;
    obj.scale.set(w, h, d);
    obj.updateMatrix();
    if (!groups.has(kind)) groups.set(kind, []);
    groups
      .get(kind)!
      .push({ matrix: obj.matrix.clone(), color: new T.Color(c) });
  }
  function tree(x: number, z: number, s: number) {
    put(x, 0.208, z, s * 0.78, 0.026, s * 0.78, "#819459", "disc");
    put(x, 0.22 + s * 0.35, z, 0.114, s * 0.75, 0.114, "#975738");
    put(
      x,
      0.22 + s,
      z,
      s,
      s * 1.38,
      s,
      leaf[Math.floor(pick(x, z) * leaf.length)],
      "crown",
      x,
    );
    put(
      x + s * 0.21,
      0.22 + s * 0.91,
      z + s * 0.15,
      s * 0.64,
      s * 0.84,
      s * 0.68,
      "#9fbd59",
      "crown",
      z,
    );
  }
  function house(
    x: number,
    z: number,
    h: number,
    w: number,
    d: number,
    color: string,
    shop: boolean,
  ) {
    const y = 0.2;
    put(x, y + h / 2, z, w, h, d, color, "round");
    put(x, h + y, z, w + 0.12, 0.16, d + 0.12, cream, "round");
    put(x, h + 0.29, z, w - 0.31, 0.06, d - 0.31, "#dcab83", "round");
    put(
      x - 0.23,
      h + 0.42,
      z - 0.25,
      w * 0.39,
      0.28,
      d * 0.34,
      "#ffebc9",
      "round",
    );
    put(x - 0.26, h + 0.57, z - 0.25, w * 0.26, 0.02, d * 0.21, "#b18d72");
    const floors = Math.max(1, Math.round((h - 0.75) / 0.8));
    for (let f = 0; f < floors; f++) {
      const wy = h - 0.34 - f * 0.8;
      if (wy < 0.98 && shop) continue;
      for (let j = -1; j <= 1; j++) {
        const glass = pick(x + j + f, z) < 0.41 ? "#ffdc7a" : "#626066";
        put(x + j * w * 0.28, wy, z + d / 2, w * 0.17, 0.4, 0.046, glass);
        put(
          x + j * w * 0.28,
          wy - 0.22,
          z + d / 2,
          w * 0.21,
          0.07,
          0.16,
          cream,
        );
        put(x + w / 2, wy, z + j * d * 0.28, 0.048, 0.4, d * 0.16, glass);
        put(x + w / 2, wy - 0.22, z + j * d * 0.28, 0.17, 0.07, d * 0.2, cream);
      }
    }
    if (shop) {
      put(x, 0.62, z + d / 2, w * 0.88, 0.82, 0.06, "#57403a");
      for (const i of [-1, 1])
        put(
          x + i * w * 0.26,
          0.65,
          z + d / 2 + 0.04,
          w * 0.29,
          0.54,
          0.045,
          "#ffc55a",
        );
      const stripe = pick(x + 1, z) > 0.28 ? "#ed5426" : "#30877b";
      for (let i = -4; i <= 4; i++) {
        const c = i % 2 ? cream : stripe;
        put(x + (w * i) / 9, 1.02, z + d / 2 + 0.23, w / 9, 0.12, 0.58, c);
        put(
          x + (w * i) / 9,
          0.94,
          z + d / 2 + 0.49,
          w / 9,
          0.21,
          0.105,
          c,
          "round",
        );
      }
    }
  }
  put(0, -0.2, 0, 75, 0.4, 75, road);
  for (let a = -4; a <= 4; a++)
    for (let b = -4; b <= 4; b++) {
      const x = a * block,
        z = b * block;
      const seed = pick(a, b);
      const lot = lots.some(([u, v]) => u === a && v === b);
      const park = (!a && b >= 0 && b <= 2) || (!lot && seed < 0.24);
      put(x, 0.08, z, 4.45, 0.16, 4.45, "#d2ae8d", "round");
      put(x, 0.17, z, 4.31, 0.06, 4.31, "#ffdfb4", "round");
      // Broken centre lines and zebra crossings on both axes
      for (let j = -2; j <= 2; j++) {
        put(x + j * 0.73, 0.008, z + 3, 0.38, 0.012, 0.052, "#ffeac2");
        put(x + 3, 0.008, z + j * 0.73, 0.052, 0.012, 0.38, "#ffeac2");
        if ((a + b) % 2 === 0) {
          put(x + 2.02, 0.009, z + 3 + j * 0.27, 0.34, 0.014, 0.135, cream);
          put(x + 3 + j * 0.27, 0.009, z + 2.02, 0.135, 0.014, 0.34, cream);
        }
      }
      // Keep the loading bay low so the rider stays visible behind the crossing.
      if (a === -1 && b === 2) {
        put(x, 0.21, z, 4, 0.02, 4, "#e9bc89", "round");
        for (const i of [-1, 1]) {
          put(x + i, 0.34, z, 1.48, 0.28, 2.15, "#ffedd2", "round");
          put(x + i, 0.5, z, 1.27, 0.1, 1.95, "#72c0be", "round");
          tree(x + i * 1.6, z + 1.56, 0.85);
        }
        continue;
      }
      if (park) {
        put(x, 0.212, z, 4, 0.05, 4, "#a4bc68", "round");
        put(x, 0.245, z, 4, 0.02, 0.5, cream);
        put(x, 0.245, z, 0.5, 0.02, 4, cream);
        for (const i of [-1, 1])
          for (const j of [-1, 1])
            if (b !== 1 || i !== -1 || j !== -1)
              tree(x + 1.33 * i, z + 1.37 * j, 1 + pick(x + i, z + j) * 0.5);
        if (a || b) {
          for (const i of [-1, 1]) {
            put(x + i, 0.4, z + 0.53, 0.8, 0.32, 0.29, "#b26b42", "round");
            put(x + i, 0.58, z + 0.67, 0.8, 0.39, 0.08, "#d4844b");
          }
          continue;
        }
        put(x, 0.32, z, 2.1, 0.18, 2.1, cream, "disc");
        put(x, 0.42, z, 1.8, 0.04, 1.8, "#59bfbe", "disc");
        put(x, 0.53, z, 0.68, 0.26, 0.68, "#ebdfad", "disc");
        put(x, 0.67, z, 0.89, 0.09, 0.89, "#86e4da", "disc");
      } else {
        const main = lot ? roof(a, b) : 1.4 + seed * 3.4;
        house(
          x - 0.5,
          z + 0.05,
          main,
          2.35,
          2.39,
          palette[Math.floor(seed * palette.length)],
          lot || seed > 0.58,
        );
        house(
          x + 1.26,
          z - 0.87,
          1.18 + pick(b, a) * 2.8,
          1.31,
          1.78,
          palette[Math.floor(pick(b, a) * 7)],
          false,
        );
        tree(x + 1.45, z + 0.72, 0.95 + seed * 0.4);
        tree(x - 1.67, z + 1.62, 0.8);
        put(x + 1.51, 0.37, z + 1.53, 0.93, 0.37, 0.47, "#92a94b", "round");
      }
      if (seed > 0.5 && Math.abs(a) + Math.abs(b) > 1 && b !== 1) {
        put(
          x,
          0.18,
          z + 2.62,
          1.07,
          0.31,
          0.54,
          seed > 0.8 ? "#ef6f3d" : "#ffe9bc",
          "round",
        );
        put(x, 0.41, z + 2.62, 0.64, 0.24, 0.47, "#869597", "round");
        put(x, 0.54, z + 2.62, 0.58, 0.05, 0.44, cream);
      }
    }
  // Batch the static geometry by shape rather than issuing a draw call per window.
  return Array.from(groups, ([kind, parts]) => {
    const mesh = new T.InstancedMesh(
      forms[kind],
      new T.MeshStandardMaterial({ roughness: 0.87, flatShading: true }),
      parts.length,
    );
    parts.forEach(({ matrix, color }, i) => {
      mesh.setMatrixAt(i, matrix);
      mesh.setColorAt(i, color);
    });
    mesh.castShadow = mesh.receiveShadow = true;
    return mesh;
  });
}
export function CityBlocks() {
  const city = useMemo(makeCity, []);
  useEffect(
    () => () => {
      for (const mesh of city) {
        mesh.dispose();
        mesh.geometry.dispose();
        (mesh.material as T.Material).dispose();
      }
    },
    [city],
  );
  return (
    <>
      {city.map((mesh) => (
        <primitive object={mesh} key={mesh.uuid} />
      ))}
    </>
  );
}
