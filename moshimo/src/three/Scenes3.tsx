// 追加シーン: 砂漠 / 南極 / 火山 / 森 / 海辺 / 星空
import React, {useMemo} from 'react';
import * as THREE from 'three';
import {Cam, Person, Stars} from './common';
import {Affected, Outdoor, eventAt, freezeK, iced} from './events';
import {Ground, Tree} from './models';
import type {SceneProps} from './Scenes';
import {Style, ease, lerp, prog, rnd} from '../lib';

type V3 = [number, number, number];
const camPath = (variant: number, paths: [V3, V3, V3][], frame: number, frames: number) => {
  const [a, b, look] = paths[variant % paths.length];
  const t = ease(prog(frame, 0, frames));
  return {pos: [lerp(a[0], b[0], t), lerp(a[1], b[1], t), lerp(a[2], b[2], t)] as V3, look};
};
const mix = (a: string, b: string, k: number) => '#' + new THREE.Color(a).lerp(new THREE.Color(b), Math.max(0, Math.min(1, k))).getHexString();
/** 空の色だけ差し替えた Style */
const skyStyle = (style: Style, top: string, bottom: string, k = 1): Style => ({
  ...style,
  sky: {top: mix(style.sky.top, top, k), bottom: mix(style.sky.bottom, bottom, k)},
});
const NIGHT: Style['sky'] = {top: '#050816', bottom: '#1b2650'};
const add = {transparent: true, blending: THREE.AdditiveBlending, depthWrite: false} as const;

/** 起伏のある地面(砂丘・雪原) */
const useDunes = (size: number, seg: number, amp: number, seed: string) =>
  useMemo(() => {
    const g = new THREE.PlaneGeometry(size, size, seg, seg);
    const p = g.attributes.position as THREE.BufferAttribute;
    const o = rnd(seed) * 10;
    for (let i = 0; i < p.count; i++) {
      const x = p.getX(i), y = p.getY(i);
      const far = Math.min(1, Math.max(0, (-y - 2) / 10)); // 手前は平ら、奥ほど起伏
      p.setZ(i, (Math.sin(x * 0.18 + o) * 1.4 + Math.sin(x * 0.07 + y * 0.12 + o) * 2 + Math.cos(y * 0.2 + o) * 0.8) * amp * far);
    }
    g.computeVertexNormals();
    return g;
  }, [size, seg, amp, seed]);

/** 陽炎(ゆらゆらした熱気) */
const HeatHaze: React.FC<{frame: number; k: number}> = ({frame, k}) => (
  <>
    {new Array(8).fill(0).map((_, i) => (
      <mesh key={i} position={[Math.sin(frame * 0.05 + i) * 2, 0.6 + Math.sin(frame * 0.13 + i * 1.7) * 0.3, -3 - i * 2.5]} rotation={[0, 0, Math.sin(frame * 0.08 + i) * 0.05]}>
        <planeGeometry args={[40, 0.5 + (i % 3) * 0.3]} />
        <meshBasicMaterial color="#fff1c9" opacity={0.12 * k} {...add} />
      </mesh>
    ))}
  </>
);

/** 大きな太陽(heat で大きく白く) */
const BigSun: React.FC<{k: number; pos?: V3}> = ({k, pos = [8, 12, -45]}) => (
  <group position={pos}>
    <mesh scale={1 + k * 1.6}>
      <sphereGeometry args={[3, 32, 24]} />
      <meshBasicMaterial color={mix('#ffe08a', '#ffffff', k)} fog={false} />
    </mesh>
    <mesh scale={1.8 + k * 2.6}>
      <sphereGeometry args={[3, 32, 24]} />
      <meshBasicMaterial color="#ffb347" opacity={0.25 + k * 0.2} fog={false} {...add} />
    </mesh>
  </group>
);

/** 舞い上がる砂・灰などの粒 */
const Particles: React.FC<{frame: number; k: number; color: string; count?: number; speed?: number; size?: number; up?: boolean}> = ({frame, k, color, count = 160, speed = 1, size = 0.12, up}) => {
  const ps = useMemo(() => new Array(count).fill(0).map((_, i) => ({y: rnd(`py${i}`) * 9, z: (rnd(`pz${i}`) - 0.5) * 26, o: rnd(`po${i}`) * 60, s: 0.5 + rnd(`ps${i}`)})), [count]);
  if (k <= 0) return null;
  return (
    <>
      {ps.map((p, i) => {
        const x = up ? (rnd(`px${i}`) - 0.5) * 30 : ((frame * 0.9 * speed * p.s + p.o) % 60) - 30;
        const y = up ? (p.y + frame * 0.04 * speed * p.s) % 12 : p.y + Math.sin(frame * 0.1 + i) * 0.3;
        return (
          <mesh key={i} position={[x, y, p.z]} scale={size * p.s}>
            <icosahedronGeometry args={[1, 0]} />
            <meshBasicMaterial color={color} transparent opacity={0.8 * k} />
          </mesh>
        );
      })}
    </>
  );
};

// ───────── 砂漠 ─────────
// event: heat 灼熱・陽炎 / wind 砂あらし / rain 雨で花が咲く / dark / none
export const Desert: React.FC<SceneProps> = ({frame, frames, style, event = 'none', variant}) => {
  const at = eventAt(frames);
  const hk = event === 'heat' ? ease(prog(frame, at, at + 40)) : 0;
  const sk = event === 'wind' ? ease(prog(frame, at, at + 25)) : 0;
  const bloom = event === 'rain' ? ease(prog(frame, at + 25, at + 70)) : 0;
  const dunes = useDunes(140, 90, 1, `${style.seed}dn`);
  const cacti = useMemo(() => new Array(9).fill(0).map((_, i) => ({x: (rnd(`cx${i}`) - 0.5) * 22, z: -2 - rnd(`cz${i}`) * 14, s: 0.7 + rnd(`cs${i}`) * 0.8, arms: rnd(`ca${i}`) > 0.4})), []);
  const flowers = useMemo(() => new Array(60).fill(0).map((_, i) => ({x: (rnd(`dfx${i}`) - 0.5) * 18, z: 2 - rnd(`dfz${i}`) * 12, c: ['#f472b6', '#facc15', '#fb923c', '#c084fc'][i % 4], d: rnd(`dfd${i}`) * 0.6})), []);
  const st = hk > 0 ? skyStyle(style, '#ff8a3d', '#fff0c2', hk) : sk > 0 ? skyStyle(style, '#a0703a', '#d9b27a', sk) : skyStyle(style, '#4aa3ff', '#ffe6b8', style.tod === 'day' ? 0.5 : 0);
  const c = camPath(variant, [
    [[0, 2.2, 8], [0, 2.6, 5.5], [0, 1.2, -6]],
    [[-7, 1.6, 4], [-4, 2, 3], [0, 1.4, -5]],
    [[2, 9, 8], [1, 7, 6], [0, 0, -6]],
  ], frame, frames);
  const sand = mix('#e0b97c', '#c9824a', hk * 0.6);
  return (
    <>
      <Outdoor style={st} frame={frame} at={at} event={event === 'heat' ? 'none' : event} fogNear={sk > 0 ? lerp(25, 4, sk) : 25} fogFar={sk > 0 ? lerp(90, 22, sk) : 90} />
      <Cam pos={c.pos} look={c.look} fov={52} />
      {style.tod !== 'night' && <BigSun k={hk} />}
      <mesh geometry={dunes} rotation={[-Math.PI / 2, 0, 0]} position={[0, -0.05, -30]}>
        <meshStandardMaterial color={sand} roughness={1} />
      </mesh>
      {cacti.map((cc, i) => (
        <Affected key={i} event={event === 'wind' ? 'wind' : undefined} frame={frame} at={at + 10} id={`cac${i}`} position={[cc.x, 0, cc.z]} power={0.08}>
          <group scale={cc.s}>
            <mesh position={[0, 1, 0]}>
              <capsuleGeometry args={[0.22, 1.6, 6, 12]} />
              <meshStandardMaterial color={mix('#3f7d3a', '#8a7a3a', hk * 0.7)} roughness={0.8} />
            </mesh>
            {cc.arms &&
              [-1, 1].map((sd) => (
                <group key={sd} position={[sd * 0.38, 1.1 + sd * 0.2, 0]}>
                  <mesh rotation={[0, 0, Math.PI / 2]}>
                    <capsuleGeometry args={[0.13, 0.3, 4, 8]} />
                    <meshStandardMaterial color={mix('#3f7d3a', '#8a7a3a', hk * 0.7)} roughness={0.8} />
                  </mesh>
                  <mesh position={[sd * 0.2, 0.35, 0]}>
                    <capsuleGeometry args={[0.13, 0.5, 4, 8]} />
                    <meshStandardMaterial color={mix('#3f7d3a', '#8a7a3a', hk * 0.7)} roughness={0.8} />
                  </mesh>
                </group>
              ))}
            {bloom > 0 && (
              <mesh position={[0, 2.05, 0]} scale={bloom}>
                <sphereGeometry args={[0.18, 10, 8]} />
                <meshStandardMaterial color="#f472b6" />
              </mesh>
            )}
          </group>
        </Affected>
      ))}
      {bloom > 0 &&
        flowers.map((f, i) => {
          const s = ease(Math.max(0, Math.min(1, (bloom - f.d) * 3)));
          return (
            <mesh key={i} position={[f.x, 0.1, f.z]} scale={0.16 * s}>
              <sphereGeometry args={[1, 8, 6]} />
              <meshStandardMaterial color={f.c} />
            </mesh>
          );
        })}
      {/* 岩 */}
      {[[-5, -6, 1.2], [6, -9, 1.8], [3, -3, 0.6]].map(([x, z, s], i) => (
        <mesh key={i} position={[x, s * 0.3, z]} scale={s}>
          <dodecahedronGeometry args={[0.8, 0]} />
          <meshStandardMaterial color="#a4703f" flatShading roughness={1} />
        </mesh>
      ))}
      <Person position={[1.2, 0, 1]} rotationY={-0.5} color={style.people[0]} headShake={hk > 0.3 ? Math.sin(frame * 0.2) * 0.12 : 0} pose={sk > 0.4 ? 'ears' : undefined} />
      <Particles frame={frame} k={sk} color="#c99a5b" count={220} speed={1.4} />
      {hk > 0 && <HeatHaze frame={frame} k={hk} />}
    </>
  );
};

/** ペンギン */
const Penguin: React.FC<{frame: number; i: number; shiver?: number}> = ({frame, i, shiver = 0}) => {
  const waddle = Math.sin(frame * 0.25 + i) * 0.12;
  return (
    <group rotation={[0, 0, waddle + Math.sin(frame * 2.3 + i) * 0.05 * shiver]}>
      <mesh position={[0, 0.45, 0]} scale={[1, 1.5, 0.9]}>
        <sphereGeometry args={[0.3, 16, 12]} />
        <meshStandardMaterial color="#111827" roughness={0.6} />
      </mesh>
      <mesh position={[0, 0.42, 0.13]} scale={[0.8, 1.3, 0.7]}>
        <sphereGeometry args={[0.28, 16, 12]} />
        <meshStandardMaterial color="#f8fafc" roughness={0.6} />
      </mesh>
      <mesh position={[0, 0.98, 0.02]}>
        <sphereGeometry args={[0.2, 14, 10]} />
        <meshStandardMaterial color="#111827" roughness={0.6} />
      </mesh>
      <mesh position={[0, 0.95, 0.22]} rotation={[Math.PI / 2, 0, 0]}>
        <coneGeometry args={[0.05, 0.16, 8]} />
        <meshStandardMaterial color="#f59e0b" />
      </mesh>
      {[-0.08, 0.08].map((x) => (
        <mesh key={x} position={[x, 1.02, 0.17]}>
          <sphereGeometry args={[0.03, 8, 6]} />
          <meshBasicMaterial color="#ffffff" />
        </mesh>
      ))}
      {[-0.1, 0.1].map((x) => (
        <mesh key={`f${x}`} position={[x, 0.02, 0.1]} scale={[1, 0.3, 1.4]}>
          <sphereGeometry args={[0.08, 8, 6]} />
          <meshStandardMaterial color="#f59e0b" />
        </mesh>
      ))}
    </group>
  );
};

/** オーロラ(上下がぼけた光のカーテン) */
const Aurora: React.FC<{frame: number; k: number}> = ({frame, k}) => {
  const tex = useMemo(() => {
    const c = document.createElement('canvas');
    c.width = 4;
    c.height = 128;
    const g = c.getContext('2d')!;
    const gr = g.createLinearGradient(0, 0, 0, 128);
    gr.addColorStop(0, 'rgba(255,255,255,0)');
    gr.addColorStop(0.55, 'rgba(255,255,255,0.55)');
    gr.addColorStop(0.85, 'rgba(255,255,255,1)');
    gr.addColorStop(1, 'rgba(255,255,255,0)');
    g.fillStyle = gr;
    g.fillRect(0, 0, 4, 128);
    return new THREE.CanvasTexture(c);
  }, []);
  const geos = useMemo(() => [0, 1, 2].map(() => new THREE.PlaneGeometry(160, 30, 80, 1)), []);
  if (k <= 0) return null;
  return (
    <>
      {geos.map((g, j) => {
        const p = g.attributes.position as THREE.BufferAttribute;
        for (let i = 0; i < p.count; i++) {
          const x = p.getX(i);
          p.setZ(i, Math.sin(x * 0.05 + frame * 0.02 + j * 2) * 12 + Math.sin(x * 0.13 - frame * 0.04 + j) * 3);
        }
        p.needsUpdate = true;
        return (
          <mesh key={j} geometry={g} position={[j * 10 - 10, 26 + j * 4, -75 - j * 10]}>
            <meshBasicMaterial map={tex} color={['#34f5a0', '#2dd4bf', '#a78bfa'][j]} opacity={(0.75 - j * 0.18) * k} side={THREE.DoubleSide} fog={false} {...add} />
          </mesh>
        );
      })}
    </>
  );
};

// ───────── 南極(氷の大地) ─────────
// event: melt 氷がとける / aurora オーロラ / freeze 吹雪 / wind / dark / none
export const Polar: React.FC<SceneProps> = ({frame, frames, style, event = 'none', variant}) => {
  const at = eventAt(frames);
  const mk = event === 'melt' ? ease(prog(frame, at, at + frames * 0.5)) : 0;
  const ak = event === 'aurora' ? ease(prog(frame, at, at + 40)) : 0;
  const bergs = useMemo(() => new Array(10).fill(0).map((_, i) => ({x: (rnd(`ibx${i}`) - 0.5) * 40, z: -10 - rnd(`ibz${i}`) * 25, s: 0.8 + rnd(`ibs${i}`) * 2.2, r: rnd(`ibr${i}`) * 3})), []);
  const st = event === 'aurora' || style.tod === 'night' ? {...style, tod: 'night' as const, sky: NIGHT, sun: {color: '#9db4ff', intensity: 0.7, ambient: 0.45}} : skyStyle(style, '#7fb8e6', '#f1f8ff', 0.7);
  const c = camPath(variant, [
    [[0, 2.4, 9], [0, 2.8, 6.5], [0, 1, -6]],
    [[-8, 3, 6], [-6, 3.5, 5], [0, 0.5, -6]],
    [[3, 11, 9], [2, 9, 7], [0, 0, -8]],
  ], frame, frames);
  const sea = mk * 0.35;
  return (
    <>
      <Outdoor style={st} frame={frame} at={at} event={event === 'melt' || event === 'aurora' ? 'none' : event} fogNear={30} fogFar={110} />
      <Cam pos={c.pos} look={c.look} fov={52} />
      <Aurora frame={frame} k={ak} />
      {/* 海 */}
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, -0.3 + sea, 0]}>
        <planeGeometry args={[200, 200]} />
        <meshStandardMaterial color="#12406b" roughness={0.15} metalness={0.2} />
      </mesh>
      {/* 氷の大地: melt で小さく・低くなる */}
      <mesh position={[0, -0.2 - mk * 0.15, -2]} scale={[1 - mk * 0.5, 1, 1 - mk * 0.5]}>
        <cylinderGeometry args={[9, 9.4, 0.8, 40]} />
        <meshStandardMaterial color={mix('#f8fcff', '#b9d6ea', mk)} roughness={0.5} />
      </mesh>
      {/* 奥の雪山 */}
      {[-30, -14, 4, 20, 34].map((x, i) => (
        <mesh key={i} position={[x, 5 - mk * 3, -55 - (i % 2) * 8]} scale={1 - mk * 0.3}>
          <coneGeometry args={[9 + (i % 3) * 2, 12 + (i % 2) * 5, 6]} />
          <meshStandardMaterial color={mix('#eef6fc', '#5b6b78', mk)} flatShading roughness={0.7} />
        </mesh>
      ))}
      {bergs.map((b, i) => (
        <group key={i} position={[b.x, -0.3 + sea - mk * b.s * 0.6, b.z]} rotation={[0, b.r, 0]} scale={b.s * (1 - mk * 0.6)}>
          <mesh position={[0, 0.5, 0]}>
            <dodecahedronGeometry args={[1, 0]} />
            <meshStandardMaterial color="#e0f2fe" flatShading roughness={0.3} />
          </mesh>
        </group>
      ))}
      {/* とけ水のしずく */}
      {mk > 0 &&
        new Array(24).fill(0).map((_, i) => {
          const t = (frame * 0.03 + i / 24) % 1;
          const a = (i / 24) * Math.PI * 2;
          const r = 9 * (1 - mk * 0.55);
          return (
            <mesh key={i} position={[Math.cos(a) * r, 0.15 - t * 0.5, Math.sin(a) * r - 2]} scale={0.08}>
              <sphereGeometry args={[1, 6, 6]} />
              <meshBasicMaterial color="#bfe4ff" transparent opacity={1 - t} />
            </mesh>
          );
        })}
      {new Array(6).fill(0).map((_, i) => (
        <Affected key={i} event={event === 'wind' ? 'wind' : undefined} frame={frame} at={at} id={`pg${i}`} position={[(-2.5 + i * 1 + (i % 2) * 0.3) * (1 - mk * 0.45), 0.2 - mk * 0.15, (1.2 - (i % 3) * 0.9) * (1 - mk * 0.4) - mk * 1]} rotation={[0, -0.3 + i * 0.1, 0]} power={0.4}>
          <Penguin frame={frame} i={i} shiver={event === 'freeze' ? freezeK(frame, at) : 0} />
        </Affected>
      ))}
    </>
  );
};

// ───────── 火山 ─────────
// event: erupt 噴火 / freeze 雪 / dark / rain / none
export const Volcano: React.FC<SceneProps> = ({frame, frames, style, event = 'none', variant}) => {
  const at = eventAt(frames);
  const ek = event === 'erupt' ? ease(prog(frame, at, at + 20)) : 0;
  const flow = event === 'erupt' ? ease(prog(frame, at + 10, at + frames * 0.55)) : 0;
  const lava = useMemo(() => new Array(70).fill(0).map((_, i) => ({a: rnd(`la${i}`) * Math.PI * 2, v: 0.25 + rnd(`lv${i}`) * 0.35, up: 0.7 + rnd(`lu${i}`) * 0.6, o: rnd(`lo${i}`)})), []);
  const ash = useMemo(() => new Array(26).fill(0).map((_, i) => ({x: (rnd(`ax${i}`) - 0.5) * 6, o: rnd(`ao${i}`), s: 1 + rnd(`as${i}`) * 1.5})), []);
  const houses = useMemo(() => new Array(10).fill(0).map((_, i) => ({x: -12 + i * 2.6 + rnd(`hx${i}`), z: 6 + rnd(`hz${i}`) * 4, c: style.buildings[i % style.buildings.length]})), [style]);
  const st = ek > 0 ? skyStyle(style, '#2a1410', '#c2541f', ek * 0.85) : style;
  const fz = event === 'freeze' ? freezeK(frame, at) : 0;
  const c = camPath(variant, [
    [[0, 5, 34], [0, 6, 27], [0, 8, -14]],
    [[-24, 7, 22], [-19, 8, 18], [0, 8, -14]],
    [[14, 3, 28], [10, 4, 23], [0, 9, -14]],
  ], frame, frames);
  const top: V3 = [0, 13.4, -14];
  return (
    <>
      <Outdoor style={st} frame={frame} at={at} event={event === 'erupt' ? 'none' : event} fogNear={30} fogFar={110} />
      <Cam pos={c.pos} look={c.look} fov={50} />
      <Ground color={iced(style.ground, fz)} size={200} />
      {/* 火山本体 */}
      <mesh position={[0, 7, -14]}>
        <cylinderGeometry args={[2.4, 13, 14, 28, 1, true]} />
        <meshStandardMaterial color={iced('#6b5446', fz)} flatShading roughness={1} side={THREE.DoubleSide} />
      </mesh>
      <mesh position={[0, 13.9, -14]} rotation={[-Math.PI / 2, 0, 0]}>
        <circleGeometry args={[2.4, 24]} />
        <meshBasicMaterial color={ek > 0 ? '#ff7a1a' : '#3b2a20'} />
      </mesh>
      {/* 雪をかぶった周りの山 */}
      {[[-22, -30, 10], [20, -32, 12], [-8, -40, 8], [34, -24, 7]].map(([x, z, h], i) => (
        <group key={i} position={[x, h / 2, z]}>
          <mesh>
            <coneGeometry args={[h * 0.9, h, 7]} />
            <meshStandardMaterial color={iced('#5c6b5a', fz)} flatShading />
          </mesh>
          <mesh position={[0, h * 0.32, 0]}>
            <coneGeometry args={[h * 0.33, h * 0.36, 7]} />
            <meshStandardMaterial color="#f8fafc" flatShading />
          </mesh>
        </group>
      ))}
      {/* ふもとの家と木 */}
      {houses.map((h, i) => (
        <group key={i} position={[h.x, 0, h.z]}>
          <mesh position={[0, 0.45, 0]}>
            <boxGeometry args={[1.1, 0.9, 1]} />
            <meshStandardMaterial color={iced(h.c, fz)} />
          </mesh>
          <mesh position={[0, 1.15, 0]} rotation={[0, Math.PI / 4, 0]}>
            <coneGeometry args={[0.9, 0.6, 4]} />
            <meshStandardMaterial color="#9a3412" />
          </mesh>
        </group>
      ))}
      {[-15, -9, 9, 14].map((x, i) => (
        <group key={i} position={[x, 0, 2 + (i % 2) * 2]}>
          <Tree color={iced('#2f8f3a', fz)} seed={`vt${i}`} />
        </group>
      ))}
      {/* 溶岩の流れ(山肌の細い帯) */}
      {flow > 0 &&
        [0.3, 1.5, 2.6].map((th, i) => {
          const f = Math.min(1, flow * (1.2 - i * 0.15));
          return (
            <mesh key={i} position={[0, 14 - 7 * f, -14]}>
              <cylinderGeometry args={[2.46, lerp(2.46, 13.05, f), 14 * f, 10, 1, true, th, 0.22]} />
              <meshBasicMaterial color="#ff5a1a" side={THREE.DoubleSide} />
            </mesh>
          );
        })}
      {/* 噴き上がる溶岩 */}
      {ek > 0 &&
        lava.map((l, i) => {
          const t = ((frame - at) * 0.022 + l.o) % 1;
          const r = t * 6 * l.v * 2;
          const y = top[1] + t * 16 * l.up - t * t * 14;
          return (
            <mesh key={i} position={[Math.cos(l.a) * r, y, top[2] + Math.sin(l.a) * r]} scale={0.25 + (1 - t) * 0.25}>
              <icosahedronGeometry args={[1, 0]} />
              <meshBasicMaterial color={mix('#ffe14a', '#ff3b1a', t)} />
            </mesh>
          );
        })}
      {/* 灰の雲 */}
      {ek > 0 &&
        ash.map((a, i) => {
          const t = ((frame - at) * 0.008 + a.o) % 1;
          return (
            <mesh key={`a${i}`} position={[a.x * (1 + t * 3), top[1] + 2 + t * 26, top[2] - t * 4]} scale={a.s * (1 + t * 3) * ek}>
              <sphereGeometry args={[1, 14, 10]} />
              <meshStandardMaterial color="#4b4541" transparent opacity={0.85 * (1 - t * 0.6)} roughness={1} depthWrite={false} />
            </mesh>
          );
        })}
      {ek > 0 && <pointLight position={[0, 16, -14]} color="#ff6a1a" intensity={300 * ek} distance={60} />}
    </>
  );
};

// ───────── 森 ─────────
// event: burn 森が燃える / wither 枯れる / vanish 木が消える / wind / rain / freeze / dark / none
export const Forest: React.FC<SceneProps> = ({frame, frames, style, event = 'none', variant}) => {
  const at = eventAt(frames);
  const fz = event === 'freeze' ? freezeK(frame, at) : 0;
  const wk = event === 'wither' ? ease(prog(frame, at, at + frames * 0.45)) : 0;
  const bk = event === 'burn' ? ease(prog(frame, at + 10, at + frames * 0.5)) : 0;
  const trees = useMemo(() => {
    const out: {x: number; z: number; s: number; d: number; pine: boolean}[] = [];
    for (let i = 0; i < 46; i++) {
      const x = (rnd(`fx${i}`) - 0.5) * 34;
      const z = -3 - rnd(`fz${i}`) * 26;
      if (Math.abs(x) < 2.2) continue; // 川
      out.push({x, z, s: 0.8 + rnd(`fs${i}`) * 0.9, d: rnd(`fd${i}`), pine: rnd(`fp${i}`) > 0.5});
    }
    return out;
  }, []);
  const deer = useMemo(() => [{x: 3.5, z: 1}, {x: 5, z: -1}], []);
  const birds = useMemo(() => new Array(8).fill(0).map((_, i) => ({o: rnd(`bo${i}`) * 40, y: 7 + rnd(`by${i}`) * 3, z: -6 - rnd(`bz${i}`) * 8})), []);
  const c = camPath(variant, [
    [[0, 3, 9], [0, 2.4, 5], [0, 1.5, -10]],
    [[-6, 6, 7], [-4, 5, 5], [0, 1, -8]],
    [[0.1, 20, 8], [0.1, 17, 5], [0, 0, -10]],
  ], frame, frames);
  const leaf = (d: number) => {
    let col = '#2f8f3a';
    if (wk > 0) col = mix(col, '#9a6b2f', Math.min(1, wk * 1.3 - d * 0.3));
    if (bk > 0) col = mix(col, '#1c1917', Math.min(1, Math.max(0, bk * 1.6 - d * 0.6)));
    return iced(col, fz);
  };
  const vanishK = (d: number) => (event === 'vanish' ? 1 - ease(prog(frame, at + d * 30, at + d * 30 + 10)) : 1);
  return (
    <>
      <Outdoor style={style} frame={frame} at={at} event={event === 'wither' || event === 'vanish' ? 'none' : event} fogNear={14} fogFar={55} />
      <Cam pos={c.pos} look={c.look} fov={52} />
      <Ground color={iced(wk > 0 ? mix('#4d7c33', '#9a8a5a', wk) : bk > 0 ? mix('#4d7c33', '#2b2522', bk) : '#4d7c33', fz)} size={160} />
      {/* 川 */}
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.02, -12]}>
        <planeGeometry args={[3.2, 40]} />
        <meshStandardMaterial color={iced('#3b82c4', fz)} roughness={0.15} metalness={0.15} />
      </mesh>
      {trees.map((t, i) => {
        const vk = vanishK(t.d);
        if (vk <= 0) return null;
        return (
          <Affected key={i} event={event === 'wind' ? 'wind' : undefined} frame={frame} at={at} id={`ft${i}`} position={[t.x, 0, t.z]} power={0.05}>
            <group scale={[t.s * vk, t.s * vk * (1 - wk * 0.15), t.s * vk]} rotation={[0, 0, wk * 0.15 * (i % 2 ? 1 : -1)]}>
              {t.pine ? (
                <>
                  <mesh position={[0, 0.8, 0]}>
                    <cylinderGeometry args={[0.12, 0.18, 1.6, 8]} />
                    <meshStandardMaterial color={bk > 0.5 ? '#1c1917' : '#5b3a1e'} />
                  </mesh>
                  {[0, 1, 2].map((j) => (
                    <mesh key={j} position={[0, 1.6 + j * 0.8, 0]} scale={1 - wk * 0.4}>
                      <coneGeometry args={[1.2 - j * 0.3, 1.4, 9]} />
                      <meshStandardMaterial color={leaf(t.d)} flatShading roughness={0.8} />
                    </mesh>
                  ))}
                </>
              ) : (
                <Tree color={leaf(t.d)} seed={`ftr${i}`} />
              )}
            </group>
          </Affected>
        );
      })}
      {/* 落ち葉 */}
      {wk > 0 &&
        new Array(50).fill(0).map((_, i) => {
          const t = ((frame - at) * 0.012 + rnd(`lf${i}`)) % 1;
          return (
            <mesh key={i} position={[(rnd(`lfx${i}`) - 0.5) * 16 + Math.sin(frame * 0.1 + i) * 0.5, 4.5 - t * 4.5, -2 - rnd(`lfz${i}`) * 10]} rotation={[frame * 0.1 + i, i, 0]}>
              <planeGeometry args={[0.18, 0.12]} />
              <meshStandardMaterial color={['#b45309', '#d97706', '#92400e'][i % 3]} side={THREE.DoubleSide} />
            </mesh>
          );
        })}
      {/* シカ */}
      {deer.map((d, i) => {
        const run = (event === 'burn' || event === 'wind') && frame > at ? (frame - at) * 0.15 : 0;
        return (
          <group key={i} position={[d.x + run, 0, d.z + run * 0.3]} rotation={[0, run > 0 ? -Math.PI / 2 : -0.8, 0]}>
            <mesh position={[0, 0.9, 0]} scale={[1, 0.8, 1.6]}>
              <sphereGeometry args={[0.35, 14, 10]} />
              <meshStandardMaterial color="#9a6a3a" roughness={0.8} />
            </mesh>
            <mesh position={[0, 1.35, 0.55]}>
              <sphereGeometry args={[0.18, 12, 10]} />
              <meshStandardMaterial color="#9a6a3a" roughness={0.8} />
            </mesh>
            {[-0.12, 0.12].map((x) => (
              <mesh key={x} position={[x, 1.6, 0.5]} rotation={[0, 0, x * 3]}>
                <cylinderGeometry args={[0.02, 0.02, 0.35, 5]} />
                <meshStandardMaterial color="#5b3a1e" />
              </mesh>
            ))}
            {[[-0.15, 0.3], [0.15, 0.3], [-0.15, -0.3], [0.15, -0.3]].map(([x, z], j) => (
              <mesh key={j} position={[x, 0.35 + (run > 0 ? Math.sin(frame * 0.8 + j) * 0.1 : 0), z]}>
                <cylinderGeometry args={[0.04, 0.04, 0.7, 6]} />
                <meshStandardMaterial color="#7a5230" />
              </mesh>
            ))}
          </group>
        );
      })}
      {/* 鳥 */}
      {birds.map((b, i) => {
        const x = ((frame * 0.12 + b.o) % 40) - 20;
        const flap = Math.sin(frame * 0.6 + i) * 0.5;
        return (
          <group key={i} position={[x, b.y, b.z]}>
            {[-1, 1].map((s) => (
              <mesh key={s} position={[0, 0, s * 0.18]} rotation={[s * flap, 0, 0]}>
                <boxGeometry args={[0.12, 0.02, 0.36]} />
                <meshStandardMaterial color="#1f2937" />
              </mesh>
            ))}
          </group>
        );
      })}
    </>
  );
};

// ───────── 海辺の町 ─────────
// event: rise 海面上昇 / tsunami / vanish 海が引く / heat 猛暑 / rain / wind / none
export const Beach: React.FC<SceneProps> = ({frame, frames, style, event = 'none', variant}) => {
  const at = eventAt(frames);
  const rk = event === 'rise' ? ease(prog(frame, at, at + frames * 0.5)) : 0;
  const vk = event === 'vanish' ? ease(prog(frame, at, at + frames * 0.45)) : 0;
  const hk = event === 'heat' ? ease(prog(frame, at, at + 40)) : 0;
  const level = -0.25 + rk * 1.6 - vk * 3;
  const geo = useMemo(() => new THREE.PlaneGeometry(120, 60, 60, 30), []);
  const p = geo.attributes.position as THREE.BufferAttribute;
  for (let i = 0; i < p.count; i++) p.setZ(i, Math.sin(p.getX(i) * 0.4 + frame * 0.1) * 0.12 + Math.cos(p.getY(i) * 0.5 + frame * 0.08) * 0.1);
  p.needsUpdate = true;
  geo.computeVertexNormals();
  const st = hk > 0 ? skyStyle(style, '#ff9a4a', '#fff2cc', hk * 0.8) : style;
  const umbrellas = useMemo(() => new Array(6).fill(0).map((_, i) => ({x: -9 + i * 3.4 + rnd(`ux${i}`), z: -1 - rnd(`uz${i}`) * 2.5, c: ['#ef4444', '#3b82f6', '#facc15', '#22c55e', '#ec4899', '#f97316'][i]})), []);
  const houses = useMemo(() => [-19, -15.5, -12, -8.5, 8.5, 12, 15.5, 19].map((x, i) => ({x, z: 5 + (i % 2) * 1.5, h: 1.2 + rnd(`bh${i}`) * 1.4, c: style.buildings[i % style.buildings.length]})), [style]);
  const c = camPath(variant, [
    [[0, 4, 14], [0, 3.4, 11], [0, 0, -6]],
    [[-12, 3, 9], [-9, 2.6, 8], [0, 0.4, -4]],
    [[4, 12, 14], [3, 10, 11], [0, 0, -4]],
  ], frame, frames);
  return (
    <>
      <Outdoor style={st} frame={frame} at={at} event={event === 'rise' || event === 'vanish' || event === 'heat' ? 'none' : event} fogNear={30} fogFar={110} />
      <Cam pos={c.pos} look={c.look} fov={50} />
      {hk > 0 && <BigSun k={hk} pos={[-10, 14, -50]} />}
      {/* 砂浜(手前ほど高い坂) */}
      <mesh rotation={[-Math.PI / 2 + 0.06, 0, 0]} position={[0, -0.5, -4]}>
        <planeGeometry args={[120, 40]} />
        <meshStandardMaterial color={mix('#ead2a0', '#d9a46a', hk * 0.5)} roughness={1} />
      </mesh>
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.2, 10]}>
        <planeGeometry args={[120, 12]} />
        <meshStandardMaterial color={style.ground} roughness={1} />
      </mesh>
      {/* 海 */}
      <mesh geometry={geo} rotation={[-Math.PI / 2, 0, 0]} position={[0, level, -32 + rk * 22]}>
        <meshStandardMaterial color="#1f7fd1" transparent opacity={0.9} roughness={0.12} metalness={0.1} />
      </mesh>
      {umbrellas.map((u, i) => (
        <Affected key={i} event={event === 'wind' || event === 'tsunami' ? event : undefined} frame={frame} at={at} id={`um${i}`} position={[u.x, 0, u.z]} power={0.5}>
          <mesh position={[0, 0.9, 0]}>
            <cylinderGeometry args={[0.04, 0.04, 1.8, 6]} />
            <meshStandardMaterial color="#f5f5f4" />
          </mesh>
          <mesh position={[0, 1.8, 0]}>
            <coneGeometry args={[1, 0.45, 12, 1, true]} />
            <meshStandardMaterial color={u.c} side={THREE.DoubleSide} />
          </mesh>
        </Affected>
      ))}
      {/* ヤシの木 */}
      {[-13, -6, 8, 13].map((x, i) => (
        <group key={i} position={[x, 0, 3 + (i % 2)]} rotation={[0, 0, (i % 2 ? 0.1 : -0.1) + (event === 'wind' && frame > at ? Math.sin(frame * 0.3) * 0.15 : 0)]}>
          <mesh position={[0, 1.8, 0]}>
            <cylinderGeometry args={[0.12, 0.2, 3.6, 8]} />
            <meshStandardMaterial color="#8b5a2b" />
          </mesh>
          {new Array(6).fill(0).map((_, j) => (
            <mesh key={j} position={[0, 3.6, 0]} rotation={[0, (j / 6) * Math.PI * 2, 0.9]}>
              <boxGeometry args={[0.25, 0.04, 1.8]} />
              <meshStandardMaterial color="#2f8f3a" />
            </mesh>
          ))}
        </group>
      ))}
      {houses.map((h, i) => (
        <Affected key={i} event={event === 'tsunami' ? 'tsunami' : undefined} frame={frame} at={at + 6} id={`bhs${i}`} position={[h.x, 0.2, h.z]} power={0.3}>
          <mesh position={[0, h.h / 2, 0]}>
            <boxGeometry args={[2.2, h.h, 1.8]} />
            <meshStandardMaterial color={h.c} />
          </mesh>
          <mesh position={[0, h.h + 0.35, 0]} rotation={[0, Math.PI / 4, 0]}>
            <coneGeometry args={[1.6, 0.7, 4]} />
            <meshStandardMaterial color="#1d4ed8" />
          </mesh>
        </Affected>
      ))}
      {new Array(4).fill(0).map((_, i) => (
        <Affected key={i} event={event === 'wind' || event === 'tsunami' ? event : undefined} frame={frame} at={at} id={`bp${i}`} position={[-6 + i * 4, 0, 0.5 + (i % 2)]}>
          <Person color={style.people[i % style.people.length]} scale={0.8} pose={rk > 0.3 || vk > 0.3 ? 'ears' : undefined} headShake={hk > 0.3 ? Math.sin(frame * 0.2 + i) * 0.12 : 0} />
        </Affected>
      ))}
      {hk > 0 && <HeatHaze frame={frame} k={hk} />}
    </>
  );
};

// ───────── 星空 ─────────
// event: aurora オーロラ / meteor 流れ星 / vanish 星が消える / dark 月が消える / none
export const StarSky: React.FC<SceneProps> = ({frame, frames, style, event = 'none', variant}) => {
  const at = eventAt(frames);
  const ak = event === 'aurora' ? ease(prog(frame, at, at + 40)) : 0;
  const sv = event === 'vanish' ? ease(prog(frame, at, at + 30)) : 0;
  const mv = event === 'dark' ? ease(prog(frame, at, at + 20)) : 0;
  const stars = useMemo(() => {
    const g = new THREE.BufferGeometry();
    const n = 4200, pts = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
      // 天の川: 帯に集める
      const band = i % 2 === 0;
      const th = rnd(`ss${i}a`) * Math.PI * 2;
      const u = band ? (rnd(`ss${i}b`) - 0.5) * 0.25 : rnd(`ss${i}b`) * 2 - 1;
      const r = Math.sqrt(1 - u * u);
      const v = new THREE.Vector3(r * Math.cos(th), u, r * Math.sin(th)).applyAxisAngle(new THREE.Vector3(1, 0, 0.4).normalize(), 1.1).multiplyScalar(90);
      if (v.y < -5) v.y = -v.y;
      pts.set([v.x, v.y, v.z], i * 3);
    }
    g.setAttribute('position', new THREE.BufferAttribute(pts, 3));
    return g;
  }, []);
  const shooting = useMemo(() => new Array(8).fill(0).map((_, i) => ({o: rnd(`sh${i}`) * 50, x: (rnd(`shx${i}`) - 0.5) * 60, y: 30 + rnd(`shy${i}`) * 20})), []);
  const c = camPath(variant, [
    [[0, 2.2, 7], [0, 2, 5.5], [0, 5, -20]],
    [[-4, 1.8, 5.5], [-3, 1.7, 4.5], [2, 6, -20]],
    [[3, 2.6, 7.5], [2, 2.3, 6], [-2, 7, -20]],
  ], frame, frames);
  const night: Style = {...style, tod: 'night', sky: {top: '#02030c', bottom: '#14204a'}, sun: {color: '#9db4ff', intensity: 0.5, ambient: 0.35}};
  return (
    <>
      <Outdoor style={night} frame={frame} at={at} event="none" fogNear={40} fogFar={140} />
      <Cam pos={c.pos} look={c.look} fov={60} />
      <points geometry={stars}>
        <pointsMaterial color="#ffffff" size={0.55} sizeAttenuation transparent opacity={1 - sv} fog={false} />
      </points>
      {/* 月 */}
      {mv < 1 && (
        <mesh position={[18, 30, -60]} scale={1 - mv}>
          <sphereGeometry args={[3, 32, 24]} />
          <meshBasicMaterial color="#f5f1dc" fog={false} />
        </mesh>
      )}
      <Aurora frame={frame} k={ak} />
      {event === 'meteor' &&
        frame > at &&
        shooting.map((s, i) => {
          const t = ((frame - at) * 0.03 + s.o / 50) % 1;
          return (
            <mesh key={i} position={[s.x + t * 30, s.y - t * 18, -60]} rotation={[0, 0, -0.55]}>
              <boxGeometry args={[7 * (1 - t * 0.5), 0.22, 0.22]} />
              <meshBasicMaterial color="#ffffff" transparent opacity={1 - t} fog={false} />
            </mesh>
          );
        })}
      {/* 丘と人 */}
      <mesh position={[0, -12, -6]}>
        <sphereGeometry args={[13, 48, 24]} />
        <meshStandardMaterial color="#1c2b25" roughness={1} />
      </mesh>
      <mesh position={[-25, -8, -45]}>
        <sphereGeometry args={[20, 32, 16]} />
        <meshStandardMaterial color="#0f1a18" roughness={1} />
      </mesh>
      <mesh position={[28, -10, -50]}>
        <sphereGeometry args={[24, 32, 16]} />
        <meshStandardMaterial color="#0f1a18" roughness={1} />
      </mesh>
      <Person position={[-0.6, 0.85, -1.5]} rotationY={Math.PI} color={style.people[0]} armUp={event === 'meteor' || ak > 0.5 ? 0.8 : 0} />
      <Person position={[0.6, 0.85, -1.3]} rotationY={Math.PI} color={style.people[1]} headShake={sv > 0.3 || mv > 0.3 ? Math.sin(frame * 0.25) * 0.15 : 0} />
      <ambientLight intensity={0.9 + ak * 0.6} color={ak > 0 ? '#6ee7b7' : '#9db4ff'} />
      <directionalLight position={[0, 6, -10]} intensity={1.2} color="#c7d2fe" />
    </>
  );
};

