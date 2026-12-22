import { useEffect, useMemo, useRef, type RefObject } from "react";
import { useFrame } from "@react-three/fiber";
import { Html } from "@react-three/drei";
import * as T from "three";
import type { OrderStatus } from "@/lib/types";
import { block, roof } from "./CityBlocks";

function Scooter() {
  return (
    <group scale={2.4}>
      <mesh rotation={[-Math.PI / 2, 0, 0]} scale={[1, 0.52, 1]}>
        <ringGeometry args={[0.58, 0.85, 48]} />
        <meshBasicMaterial color="#291608" transparent opacity={0.26} depthWrite={false} />
      </mesh>
      {[-0.46, 0.46].map((x) => (
        <group key={x} position={[x, 0.215, 0]}>
          <mesh rotation={[Math.PI / 2, 0, 0]}>
            <cylinderGeometry args={[0.21, 0.21, 0.18, 20]} />
            <meshStandardMaterial color="#221e1b" />
          </mesh>
          <mesh rotation={[Math.PI / 2, 0, 0]}>
            <cylinderGeometry args={[0.104, 0.104, 0.2, 16]} />
            <meshStandardMaterial color="#ffecd0" />
          </mesh>
        </group>
      ))}
      <mesh position={[0, 0.32, 0]}>
        <boxGeometry args={[0.94, 0.11, 0.4]} />
        <meshStandardMaterial color="#ff6108" />
      </mesh>
      <mesh position={[-0.32, 0.45, 0]} scale={[0.46, 0.26, 0.26]}>
        <sphereGeometry />
        <meshStandardMaterial color="#ff5800" />
      </mesh>
      <mesh position={[-0.18, 0.67, 0]} scale={[0.33, 0.085, 0.24]}>
        <sphereGeometry />
        <meshStandardMaterial color="#3a2320" />
      </mesh>
      <mesh
        position={[0.42, 0.57, 0]}
        rotation={[0, 0, 0.18]}
        scale={[0.15, 0.35, 0.24]}
      >
        <sphereGeometry />
        <meshStandardMaterial color="#ff6300" />
      </mesh>
      <mesh position={[0.36, 0.89, 0]}>
        <boxGeometry args={[0.11, 0.08, 0.59]} />
        <meshStandardMaterial color="#2d2019" />
      </mesh>
      <mesh position={[0.48, 0.86, 0]}>
        <sphereGeometry args={[0.124]} />
        <meshBasicMaterial color="#fffacd" />
      </mesh>
      {/* Insulated delivery box and contrasting lid. */}
      <mesh position={[-0.62, 0.91, 0]}>
        <boxGeometry args={[0.48, 0.52, 0.56]} />
        <meshStandardMaterial color="#fffdf9" />
      </mesh>
      <mesh position={[-0.62, 1.14, 0]}>
        <boxGeometry args={[0.51, 0.12, 0.59]} />
        <meshStandardMaterial color="#ff5a1f" />
      </mesh>
      <mesh position={[-0.62, 0.88, 0]}>
        <boxGeometry args={[0.49, 0.095, 0.57]} />
        <meshStandardMaterial color="#ff5a1f" />
      </mesh>
      {/* Seated rider, reaching forward to the handlebars. */}
      <mesh position={[-0.08, 0.96, 0]} rotation-z={-0.24} scale={[0.2, 0.31, 0.2]}>
        <sphereGeometry args={[1, 16, 12]} />
        <meshStandardMaterial color="#ff5a1f" />
      </mesh>
      {[-1, 1].map((side) => (
        <group key={side} position-z={side * 0.18}>
          <mesh position={[0.13, 1, 0]} rotation-z={1.12}>
            <capsuleGeometry args={[0.062, 0.34, 4, 10]} />
            <meshStandardMaterial color="#fffaf4" />
          </mesh>
          <mesh position={[0.075, 0.69, 0]} rotation-z={1.34}>
            <capsuleGeometry args={[0.09, 0.24, 4, 10]} />
            <meshStandardMaterial color="#302b32" />
          </mesh>
          <mesh position={[0.17, 0.52, 0]}>
            <capsuleGeometry args={[0.075, 0.19, 4, 10]} />
            <meshStandardMaterial color="#302b32" />
          </mesh>
        </group>
      ))}
      <mesh position={[0.02, 1.35, 0]}>
        <sphereGeometry args={[0.225, 24, 16]} />
        <meshStandardMaterial color="#ffffff" />
      </mesh>
      <mesh position={[0.02, 1.35, 0]}>
        <sphereGeometry args={[0.23, 24, 12, 0, Math.PI * 2, 0, Math.PI / 2]} />
        <meshStandardMaterial color="#ff5a1f" />
      </mesh>
      <mesh position={[0.155, 1.33, 0]} scale={[0.13, 0.093, 0.21]}>
        <sphereGeometry args={[1, 16, 12]} />
        <meshStandardMaterial color="#233341" roughness={0.18} />
      </mesh>
    </group>
  );
}

// Round each right angle without cutting across the surrounding buildings.
function street(x: number, z: number) {
  const side = x < 0 ? -3 : 3;
  const points = [
    [x + 0.68, z + 3],
    [side, z + 3],
    [side, 3],
    [0, 3],
  ]
    .map(([u, v]) => new T.Vector3(u, 0.074, v))
    .filter((p, i, all) => !i || !p.equals(all[i - 1]));
  const curve = new T.CurvePath<T.Vector3>();
  let start = points[0];
  for (let i = 1; i < points.length - 1; i++) {
    const at = points[i];
    const before = at.clone().lerp(start, 0.55 / at.distanceTo(start));
    const after = at
      .clone()
      .lerp(points[i + 1], 0.55 / at.distanceTo(points[i + 1]));
    curve.add(new T.LineCurve3(start, before));
    curve.add(new T.QuadraticBezierCurve3(before, at, after));
    start = after;
  }
  curve.add(new T.LineCurve3(start, points.at(-1)!));
  return curve;
}

export function DeliveryRoute({
  lot,
  status,
  portal,
}: {
  lot: number[];
  status?: OrderStatus;
  portal: RefObject<HTMLDivElement>;
}) {
  const [a, b] = lot,
    x = a * block,
    z = b * block;
  const route = useMemo(() => street(x, z), [x, z]);
  const bike = useRef<T.Group>(null);
  const awning = useRef<T.MeshBasicMaterial>(null);
  const ring = useRef<T.Mesh>(null);
  const dash = useRef<T.MeshBasicMaterial>(null);
  const transitSeconds = useRef(0);
  const texture = useMemo(() => {
    const pixels = new Uint8Array(32 * 4).fill(255);
    for (let i = 0; i < 12; i++) pixels[i * 4 + 3] = 0;
    const data = new T.DataTexture(pixels, 32, 1);
    data.wrapS = T.RepeatWrapping;
    data.repeat.x = Math.ceil(route.getLength() / 0.68);
    data.needsUpdate = true;
    return data;
  }, [route]);
  useEffect(() => () => texture.dispose(), [texture]);
  const arrived = status === "DELIVERED";
  const moving = status === "OUT_FOR_DELIVERY";
  useFrame(({ clock }, delta) => {
    const t = clock.elapsedTime;
    if (awning.current) awning.current.opacity = 0.29 + 0.2 * Math.sin(t * 3);
    if (dash.current?.map) dash.current.map.offset.x -= delta * 0.85;
    if (!bike.current || !ring.current) return;
    // Ease toward home without stopping early or declaring arrival before SSE.
    transitSeconds.current = moving ? transitSeconds.current + delta : 0;
    const progress = arrived ? 1 : Math.tanh(transitSeconds.current / 10);
    const rider = bike.current;
    rider.position.copy(route.getPoint(progress));
    rider.position.y += 0.016 * Math.sin(5 * t);
    // Sample both sides of each bend so heading changes smoothly through it.
    const heading = route.getPoint(Math.min(1, progress + 0.04))
      .sub(route.getPoint(Math.max(0, progress - 0.04)));
    rider.rotation.y = -Math.atan2(heading.z, heading.x);
    ring.current.scale.setScalar(
      1 + 0.28 * Math.sin(t * (status === "PREPARING" ? 5 : 2)),
    );
  });
  return (
    <>
      <mesh>
        <tubeGeometry args={[route, 84, 0.16, 6, false]} />
        <meshBasicMaterial color="#ff6b00" transparent opacity={0.45} />
      </mesh>
      <mesh position-y={0.05}>
        <tubeGeometry args={[route, 84, 0.104, 6, false]} />
        <meshBasicMaterial color="#ff5300" />
      </mesh>
      <mesh position-y={0.113}>
        <tubeGeometry args={[route, 84, 0.061, 6, false]} />
        <meshBasicMaterial
          ref={dash}
          map={texture}
          color="#fff5a4"
          transparent
        />
      </mesh>
      {!arrived && status !== "OUT_FOR_DELIVERY" && (
        <mesh position={[x - 0.5, 1.1, z + 1.5]}>
          <boxGeometry args={[2.36, 0.11, 0.55]} />
          <meshBasicMaterial ref={awning} color="#ffb415" transparent />
        </mesh>
      )}
      <group ref={bike}>
        <Scooter />
        {moving && (
          <Html
            portal={portal}
            center
            position={[0, 4.5, 0]}
            zIndexRange={[11, 10]}
            style={{ pointerEvents: "none" }}
          >
            <span className="block whitespace-nowrap rounded-full bg-white px-2 py-1 text-[10px] font-semibold text-[#a53508] shadow-md">
              On the way
            </span>
          </Html>
        )}
      </group>
      <mesh
        ref={ring}
        rotation={[-Math.PI / 2, 0, 0]}
        position={arrived ? [0, 0.12, 3] : [x - 0.5, roof(a, b) + 0.66, z]}
      >
        <ringGeometry args={[0.85, 1.03, 48]} />
        <meshBasicMaterial
          color={
            arrived ? "#23ec86" : status === "PREPARING" ? "#ffcd36" : "#ff6100"
          }
          transparent
          opacity={0.8}
        />
      </mesh>
    </>
  );
}
