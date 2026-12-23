"use client";
import { Canvas, useFrame } from "@react-three/fiber";
import { useMemo } from "react";
import { Color, MathUtils } from "three";

export type OrbState = "idle" | "voice" | "thinking" | "verified" | "blocked";
const tones = {
  idle: "#ff5506",
  voice: "#ff8208",
  thinking: "#ff9300",
  verified: "#03b774",
  blocked: "#ef1549",
};

// Tetrahedral simplex cells, with a deterministic unit gradient per corner.
const noise = `
vec3 gradient(vec3 p) {
  vec3 h=vec3(dot(p,vec3(127.1,311.7,74.7)),dot(p,vec3(269.5,183.3,246.1)),dot(p,vec3(113.5,271.9,124.6)));
  return normalize(fract(sin(h)*43758.5453)-.5);
}
float simplex(vec3 p){
  vec3 cell=floor(p+dot(p,vec3(1./3.)));
  vec3 a=p-cell+dot(cell,vec3(1./6.));
  vec3 order=step(a.yzx,a);
  vec3 lo=min(order,1.-order.zxy),hi=max(order,1.-order.zxy);
  vec3 b=a-lo+1./6.,c=a-hi+1./3.,d=a-.5;
  vec4 w=max(.6-vec4(dot(a,a),dot(b,b),dot(c,c),dot(d,d)),0.);
  return 32.*dot(w*w*w*w,vec4(dot(a,gradient(cell)),dot(b,gradient(cell+lo)),dot(c,gradient(cell+hi)),dot(d,gradient(cell+1.))));
}`;
const vertexShader =
  noise +
  `
uniform float time, energy;
varying vec3 point;
varying float flow;
void main(){
  vec3 p=position;
  flow=simplex(p*1.45+vec3(0.,time,.3*time));
  float r=1.+(.085+energy*.19)*flow+.032*energy*sin(18.*p.y-time*10.);
  point=p*r;
  gl_Position=projectionMatrix*modelViewMatrix*vec4(point,1.);
}`;
const fragmentShader = `
uniform float time, energy;
uniform vec3 tint;
varying vec3 point;
varying float flow;
void main(){
  vec3 n=normalize(cross(dFdx(point),dFdy(point)));
  float rim=pow(1.-abs(n.z),2.);
  float phase=point.y*7.+point.x*3.+3.4*flow+time*2.+sin(point.z*4.+time);
  float ring=.5+.5*cos(phase);
  float gloss=pow(max(0.,dot(n,normalize(vec3(-.45,.6,.7)))),14.);
  vec3 gold=mix(tint,vec3(1.,.71,.11),smoothstep(.4,.95,tint.r)*.74);
  vec3 color=mix(tint*.72,gold,ring*ring);
  color+=vec3(1.,.84,.5)*(.63*rim+gloss+.65*pow(ring,22.)+.12*energy);
  gl_FragColor=vec4(color,1.);
  #include <colorspace_fragment>
}`;

function Fluid({ state, volume }: { state: OrbState; volume: number }) {
  const uniforms = useMemo(
    () => ({
      time: { value: 0 },
      energy: { value: 0 },
      tint: { value: new Color(tones.idle) },
    }),
    [],
  );
  const target = useMemo(() => new Color(tones[state]), [state]);
  useFrame(({ clock }, dt) => {
    const energy =
      state === "voice"
        ? Math.max(volume, 0.2 + 0.05 * Math.sin(clock.elapsedTime * 3))
        : state === "thinking"
          ? 0.65
          : state === "idle"
            ? 0
            : 0.4;
    uniforms.time.value += Math.min(dt, 0.1) * (0.32 + energy * 2.3);
    uniforms.energy.value = MathUtils.damp(
      uniforms.energy.value,
      energy,
      12,
      dt,
    );
    uniforms.tint.value.lerp(target, 1 - Math.exp(-dt * 6));
  });
  return (
    <mesh>
      <sphereGeometry args={[1, 72, 56]} />
      <shaderMaterial {...{ uniforms, fragmentShader, vertexShader }} />
    </mesh>
  );
}
export default function VoiceOrb3D(props: { state: OrbState; volume: number }) {
  return (
    <Canvas
      style={{ pointerEvents: "none" }}
      resize={{ offsetSize: true }}
      orthographic
      camera={{ position: [0, 0, 4], zoom: 54 }}
      dpr={[1, 2]}
      gl={{ alpha: true, antialias: true }}
    >
      <Fluid {...props} />
    </Canvas>
  );
}
