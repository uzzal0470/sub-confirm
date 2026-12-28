// language: JavaScript (ES module), file: public/js/scene.js
// runtime: browser, three.js r170 from jsDelivr (no build step, no addons)
// target: fixed full-screen 3D backdrop — crystal core, gyroscope rings, orbiting link nodes
//
// *Three.js r152+ converts hex colours to linear working space. The custom glow shader therefore
//  ends with <tonemapping_fragment> + <colorspace_fragment>; dropping them makes the glow flat.*

import * as THREE from 'https://cdn.jsdelivr.net/npm/three@0.170.0/build/three.module.js';

const canvas = document.getElementById('scene');

function boot() {
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const timeScale = reduceMotion ? 0.12 : 1;

  const renderer = new THREE.WebGLRenderer({
    canvas,
    antialias: true,
    alpha: true,
    powerPreference: 'high-performance',
  });
  renderer.setClearColor(0x000000, 0);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));

  const scene = new THREE.Scene();
  scene.fog = new THREE.FogExp2(0x05060f, 0.026);

  const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 120);
  camera.position.set(0, 0, 9.6);

  // ---- palette ---------------------------------------------------------
  const C = {
    cyan: new THREE.Color('#4ee1ff'),
    violet: new THREE.Color('#8b6bff'),
    pink: new THREE.Color('#ff5fd2'),
    gold: new THREE.Color('#ffcf5c'),
    green: new THREE.Color('#3ee6a8'),
    deep: new THREE.Color('#0c1030'),
  };
  const CRYSTAL_LOCKED = new THREE.Color('#1b1140');
  const CRYSTAL_OPEN = new THREE.Color('#3d2a00');

  // ---- world group (positioned responsively) ---------------------------
  const world = new THREE.Group();
  scene.add(world);

  const core = new THREE.Group();
  world.add(core);

  // solid faceted crystal
  const crystalMat = new THREE.MeshStandardMaterial({
    color: 0x121a44,
    roughness: 0.22,
    metalness: 0.85,
    flatShading: true,
    emissive: CRYSTAL_LOCKED.clone(),
    emissiveIntensity: 0.9,
    transparent: true,
    opacity: 0.95,
  });
  const crystal = new THREE.Mesh(new THREE.IcosahedronGeometry(1.5, 1), crystalMat);
  core.add(crystal);

  // wireframe overlay, counter-rotates for a gentle parallax shimmer
  const wire = new THREE.Mesh(
    new THREE.IcosahedronGeometry(1.57, 1),
    new THREE.MeshBasicMaterial({
      color: 0x6fe6ff,
      wireframe: true,
      transparent: true,
      opacity: 0.22,
      depthWrite: false,
    })
  );
  core.add(wire);

  // fresnel glow shell (additive)
  const glowUniforms = {
    uColorA: { value: C.cyan.clone() },
    uColorB: { value: C.violet.clone() },
    uIntensity: { value: 1.55 },
  };
  const glow = new THREE.Mesh(
    new THREE.IcosahedronGeometry(1.5, 3),
    new THREE.ShaderMaterial({
      uniforms: glowUniforms,
      vertexShader: /* glsl */ `
        varying vec3 vNormal;
        varying vec3 vViewDir;
        void main() {
          vec4 mv = modelViewMatrix * vec4(position, 1.0);
          vNormal = normalMatrix * normal;
          vViewDir = normalize(-mv.xyz);
          gl_Position = projectionMatrix * mv;
        }
      `,
      fragmentShader: /* glsl */ `
        uniform vec3 uColorA;
        uniform vec3 uColorB;
        uniform float uIntensity;
        varying vec3 vNormal;
        varying vec3 vViewDir;
        void main() {
          float rim = 1.0 - clamp(dot(normalize(vNormal), normalize(vViewDir)), 0.0, 1.0);
          float f = pow(rim, 2.4);
          vec3 col = mix(uColorA, uColorB, f) * f * uIntensity;
          gl_FragColor = vec4(col, f);
          #include <tonemapping_fragment>
          #include <colorspace_fragment>
        }
      `,
      transparent: true,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      side: THREE.FrontSide,
    })
  );
  core.add(glow);

  // ---- gyroscope rings -------------------------------------------------
  const ringSpecs = [
    { r: 2.45, tube: 0.009, tiltX: 1.15, tiltZ: 0.15, color: 0x4ee1ff, opacity: 0.34, speed: 0.14 },
    { r: 2.98, tube: 0.008, tiltX: 1.52, tiltZ: -0.45, color: 0x8b6bff, opacity: 0.26, speed: -0.1 },
    { r: 3.52, tube: 0.007, tiltX: 1.86, tiltZ: 0.6, color: 0xff5fd2, opacity: 0.18, speed: 0.07 },
  ];
  const ringPivots = ringSpecs.map((spec) => {
    const pivot = new THREE.Group();
    pivot.rotation.y = Math.random() * Math.PI * 2;
    pivot.userData.speed = spec.speed;
    const ring = new THREE.Mesh(
      new THREE.TorusGeometry(spec.r, spec.tube, 8, 220),
      new THREE.MeshBasicMaterial({
        color: spec.color,
        transparent: true,
        opacity: spec.opacity,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      })
    );
    ring.rotation.set(spec.tiltX, 0, spec.tiltZ);
    pivot.add(ring);
    world.add(pivot);
    return pivot;
  });

  // ---- orbiting link nodes ----------------------------------------------
  const nodePalette = [C.cyan, C.violet, C.pink, C.gold];
  const nodeGeo = new THREE.IcosahedronGeometry(0.07, 0);
  const nodes = [];
  for (let i = 0; i < 16; i++) {
    const mat = new THREE.MeshBasicMaterial({
      color: nodePalette[i % nodePalette.length].clone(),
      transparent: true,
      opacity: 0.92,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const mesh = new THREE.Mesh(nodeGeo, mat);
    world.add(mesh);
    nodes.push({
      mesh,
      baseColor: nodePalette[i % nodePalette.length].clone(),
      radius: 2.1 + Math.random() * 1.9,
      angle: Math.random() * Math.PI * 2,
      speed: (0.16 + Math.random() * 0.34) * (Math.random() > 0.5 ? 1 : -1),
      yOff: (Math.random() - 0.5) * 1.6,
      wobble: Math.random() * Math.PI * 2,
    });
  }

  // ---- floating "link card" shards --------------------------------------
  const cardGeo = new THREE.BoxGeometry(0.46, 0.3, 0.035);
  const cards = [];
  for (let i = 0; i < 10; i++) {
    const tint = nodePalette[i % 3].clone().lerp(C.deep, 0.3);
    const mat = new THREE.MeshStandardMaterial({
      color: 0x0d1236,
      emissive: tint,
      emissiveIntensity: 0.6,
      roughness: 0.35,
      metalness: 0.4,
      transparent: true,
      opacity: 0.86,
    });
    const mesh = new THREE.Mesh(cardGeo, mat);
    world.add(mesh);
    cards.push({
      mesh,
      radius: 3.15 + Math.random() * 1.35,
      angle: Math.random() * Math.PI * 2,
      speed: (0.05 + Math.random() * 0.11) * (i % 2 ? 1 : -1),
      yOff: (Math.random() - 0.5) * 2.4,
      phase: Math.random() * Math.PI * 2,
    });
  }

  // ---- particle field ---------------------------------------------------
  const starCount = window.innerWidth < 720 ? 650 : 1500;
  const positions = new Float32Array(starCount * 3);
  for (let i = 0; i < starCount; i++) {
    const r = 6 + Math.random() * 12;
    const theta = Math.random() * Math.PI * 2;
    const phi = Math.acos(2 * Math.random() - 1);
    positions[i * 3] = r * Math.sin(phi) * Math.cos(theta);
    positions[i * 3 + 1] = r * Math.cos(phi) * 0.7;
    positions[i * 3 + 2] = r * Math.sin(phi) * Math.sin(theta);
  }
  const starGeo = new THREE.BufferGeometry();
  starGeo.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  const stars = new THREE.Points(
    starGeo,
    new THREE.PointsMaterial({
      color: 0x9db0ff,
      size: 0.055,
      sizeAttenuation: true,
      transparent: true,
      opacity: 0.7,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    })
  );
  scene.add(stars);

  // ---- lights (r155+ physical units: point light intensity is candela-scale) ----
  scene.add(new THREE.AmbientLight(0x5a6cff, 0.55));
  const keyLight = new THREE.DirectionalLight(0xffffff, 2.2);
  keyLight.position.set(5, 6, 7);
  scene.add(keyLight);
  const cyanLight = new THREE.PointLight(0x4ee1ff, 55, 26);
  cyanLight.position.set(-5, 2.5, 4);
  scene.add(cyanLight);
  const pinkLight = new THREE.PointLight(0xff5fd2, 40, 24);
  pinkLight.position.set(5, -2.5, 3);
  scene.add(pinkLight);

  // ---- state ------------------------------------------------------------
  let pointerX = 0;
  let pointerY = 0;
  let smoothX = 0;
  let smoothY = 0;
  let scrollTarget = 0;
  let scrollSmooth = 0;
  let mood = 0;
  let moodTarget = 0;
  const tmpColor = new THREE.Color();

  function readScroll() {
    const max = document.documentElement.scrollHeight - window.innerHeight;
    scrollTarget = max > 0 ? Math.min(1, Math.max(0, window.scrollY / max)) : 0;
  }

  function layout() {
    const w = window.innerWidth;
    const h = window.innerHeight;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    if (w >= 1200) {
      world.position.set(3.3, 0.15, -0.4);
      world.scale.setScalar(1);
    } else if (w >= 900) {
      world.position.set(2.7, 0.2, -0.8);
      world.scale.setScalar(0.84);
    } else {
      world.position.set(0, 2.35, -1.7);
      world.scale.setScalar(0.48);
    }
  }

  window.addEventListener('resize', () => {
    layout();
    readScroll();
  });
  window.addEventListener('scroll', readScroll, { passive: true });
  window.addEventListener('pointermove', (e) => {
    if (e.pointerType === 'touch') return;
    pointerX = (e.clientX / window.innerWidth) * 2 - 1;
    pointerY = (e.clientY / window.innerHeight) * 2 - 1;
  });
  window.addEventListener('vault:unlocked', () => {
    moodTarget = 1;
  });
  window.addEventListener('vault:locked', () => {
    moodTarget = 0;
  });

  layout();
  readScroll();

  // ---- frame loop -------------------------------------------------------
  const clock = new THREE.Clock();
  let elapsed = 0;

  function frame() {
    const dtRaw = Math.min(clock.getDelta(), 0.05);
    const dt = dtRaw * timeScale;
    elapsed += dt;

    // core + wire
    core.rotation.y += dt * 0.28;
    core.rotation.x = Math.sin(elapsed * 0.35) * 0.16;
    wire.rotation.y -= dt * 0.2;
    wire.rotation.z += dt * 0.06;

    // gyroscope rings
    for (const pivot of ringPivots) pivot.rotation.y += dt * pivot.userData.speed;

    // orbiting nodes
    for (const n of nodes) {
      n.angle += dt * n.speed;
      n.mesh.position.set(
        Math.cos(n.angle) * n.radius,
        n.yOff + Math.sin(n.angle * 2 + n.wobble) * 0.24,
        Math.sin(n.angle) * n.radius
      );
      n.mesh.rotation.x += dt * 0.9;
      n.mesh.rotation.y += dt * 1.4;
    }

    // floating link shards
    for (let i = 0; i < cards.length; i++) {
      const c = cards[i];
      c.angle += dt * c.speed;
      c.mesh.position.set(
        Math.cos(c.angle) * c.radius,
        c.yOff + Math.sin(elapsed * 0.5 + c.phase) * 0.18,
        Math.sin(c.angle) * c.radius
      );
      c.mesh.rotation.y = -c.angle + Math.PI / 2;
      c.mesh.rotation.x = 0.25 + Math.sin(elapsed * 0.8 + c.phase) * 0.25;
    }

    // starfield drift
    stars.rotation.y += dt * 0.012;
    stars.rotation.x = Math.sin(elapsed * 0.05) * 0.05;

    // unlocked mood: cyan/violet -> gold/green
    mood += (moodTarget - mood) * Math.min(1, dtRaw * 2.4);
    glowUniforms.uColorA.value.copy(C.cyan).lerp(C.gold, mood);
    glowUniforms.uColorB.value.copy(C.violet).lerp(C.green, mood);
    crystalMat.emissive.copy(CRYSTAL_LOCKED).lerp(CRYSTAL_OPEN, mood);
    for (const n of nodes) {
      tmpColor.copy(n.baseColor).lerp(C.gold, mood * 0.7);
      n.mesh.material.color.copy(tmpColor);
    }

    // pointer parallax + scroll dolly
    smoothX += (pointerX - smoothX) * Math.min(1, dtRaw * 3.6);
    smoothY += (pointerY - smoothY) * Math.min(1, dtRaw * 3.6);
    scrollSmooth += (scrollTarget - scrollSmooth) * Math.min(1, dtRaw * 4.2);

    world.rotation.y = smoothX * 0.24 + scrollSmooth * 1.05;
    world.rotation.x = -smoothY * 0.15;
    camera.position.z = 9.6 - scrollSmooth * 2.6;
    camera.position.y = -scrollSmooth * 0.5;
    camera.lookAt(0, 0, 0);

    renderer.render(scene, camera);
    requestAnimationFrame(frame);
  }

  requestAnimationFrame(frame);
}

if (canvas) {
  try {
    boot();
  } catch (err) {
    // WebGL blocked or context creation failed — the CSS gradient backdrop takes over.
    console.warn('3D scene disabled:', err);
    document.body.classList.add('no-webgl');
  }
}
