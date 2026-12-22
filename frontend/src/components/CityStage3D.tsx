"use client";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { Billboard, Html, OrbitControls } from "@react-three/drei";
import { Home, Minus, Plus, Utensils } from "lucide-react";
import {
  memo,
  useEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
  type ComponentRef,
} from "react";
import * as T from "three";
import type { OrderStatus, RestaurantSummary } from "@/lib/types";
import { block, CityBlocks, lots, roof } from "./CityBlocks";
import { DeliveryRoute } from "./DeliveryRoute";

interface Props {
  restaurants: RestaurantSummary[];
  city: string;
  matches: string[];
  target: string | null;
  status?: OrderStatus;
  onAsk: (name: string) => void;
  busy: boolean;
}
function Pin({
  portal,
  name,
  lot,
  home = false,
  selected = false,
  highlight = false,
  click,
  disabled,
}: {
  portal: RefObject<HTMLDivElement>;
  name: string;
  lot: number[];
  home?: boolean;
  selected?: boolean;
  highlight?: boolean;
  click?: () => void;
  disabled?: boolean;
}) {
  const [x, z] = lot;
  const top = home ? 0.69 : roof(x, z) + 0.58;
  const glow = useRef<T.Mesh>(null);
  const color = home ? "#139956" : "#ff5416";
  useFrame(({ clock }) => {
    if (glow.current)
      glow.current.scale.setScalar(
        1 + 0.12 * Math.sin(clock.elapsedTime * 2 + x),
      );
  });
  return (
    <group position={[x * block - (home ? 0 : 0.5), top, z * block]}>
      <mesh rotation={[-Math.PI / 2, 0, 0]} ref={glow}>
        <ringGeometry args={[0.23, highlight ? 0.82 : 0.5, 24]} />
        <meshBasicMaterial
          color={color}
          transparent
          opacity={0.63}
          side={T.DoubleSide}
        />
      </mesh>
      <mesh position-y={0.59}>
        <cylinderGeometry args={[0.045, 0.045, 1.18, 10]} />
        <meshBasicMaterial color={color} />
      </mesh>
      <Billboard position-y={1.25}>
        <mesh>
          <sphereGeometry args={[0.29, 16, 12]} />
          <meshBasicMaterial color={color} />
        </mesh>
      </Billboard>
      <Html
        portal={portal}
        center
        position={[0, 1.25, 0]}
        zIndexRange={selected || home ? [9, 8] : [6, 1]}
        style={{ pointerEvents: "none" }}
      >
        {home ? (
          <div className="place home">
            <Home />
            <span>You · {name}</span>
          </div>
        ) : (
          <button
            className={
              "place " + (selected ? "chosen" : highlight ? "match" : "")
            }
            aria-label={"Ask about " + name}
            disabled={disabled}
            onClick={click}
          >
            <Utensils />
            <span className="whitespace-nowrap">{name}</span>
          </button>
        )}
      </Html>
    </group>
  );
}

type Controls = ComponentRef<typeof OrbitControls>;
const eye = new T.Vector3(20, 31, 25);
function Camera({
  command,
  active,
}: {
  command: { action: string };
  active: boolean;
}) {
  const ref = useRef<Controls>(null);
  const { camera, size, invalidate } = useThree();
  const scale = Math.min(size.width / 22, size.height / 20);
  useEffect(() => {
    if (!ref.current || !scale) return;
    const center = active
      ? new T.Vector3(-1.75, size.width < 540 ? -2.9 : -0.52, 1.3)
      : new T.Vector3(0, 1.2, 0);
    ref.current.target.copy(center);
    camera.position.copy(eye).add(center);
    camera.zoom = scale;
    camera.updateProjectionMatrix();
    ref.current.update();
    invalidate();
  }, [camera, size.width, scale, active, invalidate]);
  useEffect(() => {
    const control = ref.current;
    if (!control) return;
    if (command.action === "reset") {
      camera.position.copy(eye).add(control.target);
      camera.zoom = scale;
    } else if (command.action)
      camera.zoom = T.MathUtils.clamp(
        camera.zoom * (command.action === "+" ? 1.24 : 1 / 1.24),
        scale * 0.74,
        scale * 2.3,
      );
    camera.updateProjectionMatrix();
    control.update();
    invalidate();
  }, [command, camera, invalidate, scale]);
  return (
    <OrbitControls
      ref={ref}
      makeDefault
      enableDamping
      enablePan={false}
      minPolarAngle={0.52}
      maxPolarAngle={1.12}
      minZoom={scale * 0.74}
      maxZoom={scale * 2.3}
      rotateSpeed={0.5}
    />
  );
}

function CityStage3D({
  restaurants,
  city,
  matches,
  target,
  status,
  onAsk,
  busy,
}: Props) {
  const portal = useRef<HTMLDivElement>(null!);
  const [command, setCommand] = useState({ action: "" });
  // Project the featured restaurants onto the readable central lots. Keep the
  // selected restaurant on the same lot throughout checkout and delivery.
  const markers = useMemo(() => {
    const featured = restaurants.find((r) => r.id === target);
    const rest = restaurants.filter((r) => r.id !== target && r.is_open);
    rest.sort(
      (a, b) => Number(matches.includes(b.id)) - Number(matches.includes(a.id)),
    );
    return featured ? [featured, ...rest] : rest;
  }, [restaurants, target, matches]);
  const selected = !!target && markers[0]?.id === target;
  return (
    <>
      <div className="scene" ref={portal}>
        <Canvas
          orthographic
          shadows={{
            type: T.PCFShadowMap,
            autoUpdate: false,
            needsUpdate: true,
          }}
          gl={{ antialias: true, toneMapping: T.NoToneMapping }}
          dpr={[1, 1.5]}
          camera={{ position: [20, 26, 25], near: 0.1, far: 140, zoom: 32 }}
        >
          <color attach="background" args={["#ffe7be"]} />
          <hemisphereLight args={["#fffbf7", "#ffe5cc", 1.62]} />
          <directionalLight
            castShadow
            position={[-14, 26, 9]}
            intensity={2.2}
            color="#fff6e9"
            shadow-mapSize={[2048, 2048]}
            shadow-bias={-0.0004}
            shadow-normalBias={0.027}
            shadow-camera-left={-22}
            shadow-camera-right={22}
            shadow-camera-top={22}
            shadow-camera-bottom={-22}
            shadow-camera-far={75}
          />
          <Camera command={command} active={!!target} />
          <CityBlocks />
          {city && <Pin portal={portal} name={city} home lot={[0, 0]} />}
          {markers.slice(0, selected ? 1 : lots.length).map((r, i) => (
            <Pin
              portal={portal}
              key={r.id}
              name={r.name}
              lot={lots[i]}
              disabled={busy}
              selected={r.id === target}
              highlight={matches.includes(r.id)}
              click={() => onAsk(r.name)}
            />
          ))}
          {selected && (
            <DeliveryRoute
              key={target}
              lot={lots[0]}
              status={status}
              portal={portal}
            />
          )}
        </Canvas>
      </div>
      <div className="mapKeys">
        <button
          aria-label="Zoom in"
          onClick={() => setCommand({ action: "+" })}
        >
          <Plus />
        </button>
        <button
          aria-label="Zoom out"
          onClick={() => setCommand({ action: "-" })}
        >
          <Minus />
        </button>
        <button
          aria-label="Reset 3D view"
          onClick={() => setCommand({ action: "reset" })}
        >
          3D
        </button>
      </div>
    </>
  );
}
export default memo(CityStage3D);
