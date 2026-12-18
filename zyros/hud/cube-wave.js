// Zyros 3D CubeWave Arka Planı — Siyah & Altın metalik radyal küp dalgası (çevrimdışı WebGL1, tek draw-call)
// Temel matematik: 16x16 küp ızgarası, y = sin(d * 0.9 - t * 2.1) * 0.45, kamera [8, 7, 8], fov 32.
(() => {
  const canvas = document.getElementById("bg-wave");
  if (!canvas) return;

  let gl = null;
  try {
    gl = canvas.getContext("webgl", { alpha: true, antialias: true, powerPreference: "low-power" });
  } catch {
    return;
  }
  if (!gl) return;

  const GRID = 16;
  const GAP = 0.75;
  const HALF_CUBE = 0.31; // 0.62 / 2
  const SPEED = 0.85;
  const HALF_GRID = (GRID - 1) / 2;

  const VS =
    "attribute vec3 aPos;" +
    "attribute vec3 aNorm;" +
    "attribute float aDist;" +
    "uniform mat4 uViewProj;" +
    "uniform float uTime;" +
    "varying vec3 vNorm;" +
    "varying vec3 vWorld;" +
    "varying float vCrest;" +
    "varying float vRadial;" +
    "void main(){" +
    "  float y = sin(aDist * 0.9 - uTime * 2.1) * 0.45;" +
    "  vec3 pos = vec3(aPos.x, aPos.y + y, aPos.z);" +
    "  vNorm = aNorm;" +
    "  vWorld = pos;" +
    "  vCrest = clamp((y + 0.45) / 0.9, 0.0, 1.0);" +
    "  vRadial = aDist;" +
    "  gl_Position = uViewProj * vec4(pos, 1.0);" +
    "}";

  const FS =
    "precision mediump float;" +
    "varying vec3 vNorm;" +
    "varying vec3 vWorld;" +
    "varying float vCrest;" +
    "varying float vRadial;" +
    "void main(){" +
    "  vec3 N = normalize(vNorm);" +
    "  vec3 V = normalize(vec3(8.0, 7.0, 8.0) - vWorld);" +
    "  vec3 L1 = normalize(vec3(0.55, 0.9, 0.35));" +
    "  vec3 L2 = normalize(vec3(-0.7, 0.35, -0.5));" +
    "  float diff1 = max(dot(N, L1), 0.0);" +
    "  float diff2 = max(dot(N, L2), 0.0);" +
    "  vec3 H1 = normalize(L1 + V);" +
    "  float spec = pow(max(dot(N, H1), 0.0), 34.0);" +
    "  vec3 trough = vec3(0.11, 0.085, 0.045);" +
    "  vec3 crest = vec3(0.91, 0.77, 0.43);" +
    "  vec3 base = mix(trough, crest, vCrest);" +
    "  vec3 col = base * (0.24 + 0.72 * diff1 + 0.28 * diff2) + vec3(1.0, 0.90, 0.62) * (spec * 0.48);" +
    "  float edgeFade = 1.0 - smoothstep(4.2, 8.2, vRadial);" +
    "  col = mix(vec3(0.027, 0.027, 0.035), col, edgeFade);" +
    "  gl_FragColor = vec4(col, edgeFade * 0.92);" +
    "}";

  function compile(type, src) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    return sh;
  }

  const prog = gl.createProgram();
  gl.attachShader(prog, compile(gl.VERTEX_SHADER, VS));
  gl.attachShader(prog, compile(gl.FRAGMENT_SHADER, FS));
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return;
  gl.useProgram(prog);

  // Bir küpün 6 yüzeyi (CCW dışa dönük)
  const h = HALF_CUBE;
  const FACES = [
    { n: [0, 0, 1], v: [[-h, -h, h], [h, -h, h], [h, h, h], [-h, h, h]] },
    { n: [0, 0, -1], v: [[h, -h, -h], [-h, -h, -h], [-h, h, -h], [h, h, -h]] },
    { n: [1, 0, 0], v: [[h, -h, h], [h, -h, -h], [h, h, -h], [h, h, h]] },
    { n: [-1, 0, 0], v: [[-h, -h, -h], [-h, -h, h], [-h, h, h], [-h, h, -h]] },
    { n: [0, 1, 0], v: [[-h, h, h], [h, h, h], [h, h, -h], [-h, h, -h]] },
    { n: [0, -1, 0], v: [[-h, -h, -h], [h, -h, -h], [h, -h, h], [-h, -h, h]] },
  ];
  const QUAD_IDX = [0, 1, 2, 0, 2, 3];
  const STRIDE_FLOATS = 7; // x, y, z, nx, ny, nz, dist
  const VERTS_PER_CUBE = 36;
  const data = new Float32Array(GRID * GRID * VERTS_PER_CUBE * STRIDE_FLOATS);
  let ptr = 0;

  for (let gx = 0; gx < GRID; gx++) {
    for (let gz = 0; gz < GRID; gz++) {
      const dx = gx - HALF_GRID;
      const dz = gz - HALF_GRID;
      const dist = Math.sqrt(dx * dx + dz * dz);
      const cx = dx * GAP;
      const cz = dz * GAP;
      for (const f of FACES) {
        for (const vi of QUAD_IDX) {
          const p = f.v[vi];
          data[ptr++] = cx + p[0];
          data[ptr++] = p[1];
          data[ptr++] = cz + p[2];
          data[ptr++] = f.n[0];
          data[ptr++] = f.n[1];
          data[ptr++] = f.n[2];
          data[ptr++] = dist;
        }
      }
    }
  }

  const vbo = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
  gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);

  const strideBytes = STRIDE_FLOATS * 4;
  const aPos = gl.getAttribLocation(prog, "aPos");
  const aNorm = gl.getAttribLocation(prog, "aNorm");
  const aDist = gl.getAttribLocation(prog, "aDist");
  gl.enableVertexAttribArray(aPos);
  gl.enableVertexAttribArray(aNorm);
  gl.enableVertexAttribArray(aDist);
  gl.vertexAttribPointer(aPos, 3, gl.FLOAT, false, strideBytes, 0);
  gl.vertexAttribPointer(aNorm, 3, gl.FLOAT, false, strideBytes, 12);
  gl.vertexAttribPointer(aDist, 1, gl.FLOAT, false, strideBytes, 24);

  const uViewProj = gl.getUniformLocation(prog, "uViewProj");
  const uTime = gl.getUniformLocation(prog, "uTime");

  gl.enable(gl.DEPTH_TEST);
  gl.enable(gl.CULL_FACE);

  function perspective(fovDeg, aspect, near, far) {
    const f = 1.0 / Math.tan((fovDeg * Math.PI) / 360);
    const nf = 1 / (near - far);
    return new Float32Array([
      f / aspect, 0, 0, 0,
      0, f, 0, 0,
      0, 0, (far + near) * nf, -1,
      0, 0, 2 * far * near * nf, 0,
    ]);
  }

  function lookAt(eye, center, up) {
    let zx = eye[0] - center[0];
    let zy = eye[1] - center[1];
    let zz = eye[2] - center[2];
    let len = Math.hypot(zx, zy, zz) || 1;
    zx /= len; zy /= len; zz /= len;

    let xx = up[1] * zz - up[2] * zy;
    let xy = up[2] * zx - up[0] * zz;
    let xz = up[0] * zy - up[1] * zx;
    len = Math.hypot(xx, xy, xz) || 1;
    xx /= len; xy /= len; xz /= len;

    const yx = zy * xz - zz * xy;
    const yy = zz * xx - zx * xz;
    const yz = zx * xy - zy * xx;

    return new Float32Array([
      xx, yx, zx, 0,
      xy, yy, zy, 0,
      xz, yz, zz, 0,
      -(xx * eye[0] + xy * eye[1] + xz * eye[2]),
      -(yx * eye[0] + yy * eye[1] + yz * eye[2]),
      -(zx * eye[0] + zy * eye[1] + zz * eye[2]),
      1,
    ]);
  }

  function mul4(a, b) {
    const out = new Float32Array(16);
    for (let col = 0; col < 4; col++) {
      for (let row = 0; row < 4; row++) {
        out[col * 4 + row] =
          a[row] * b[col * 4] +
          a[4 + row] * b[col * 4 + 1] +
          a[8 + row] * b[col * 4 + 2] +
          a[12 + row] * b[col * 4 + 3];
      }
    }
    return out;
  }

  const view = lookAt([8, 7, 8], [0, -0.35, 0], [0, 1, 0]);
  let viewProj = view;

  function resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    const w = Math.max(1, Math.round(window.innerWidth * dpr));
    const h = Math.max(1, Math.round(window.innerHeight * dpr));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    gl.viewport(0, 0, w, h);
    const proj = perspective(32, w / Math.max(1, h), 0.1, 100);
    viewProj = mul4(proj, view);
  }

  const vertexCount = GRID * GRID * VERTS_PER_CUBE;
  const media = window.matchMedia("(prefers-reduced-motion: reduce)");
  let startMs = 0;
  let raf = 0;

  function renderFrame(t) {
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.uniformMatrix4fv(uViewProj, false, viewProj);
    gl.uniform1f(uTime, t);
    gl.drawArrays(gl.TRIANGLES, 0, vertexCount);
  }

  function tick(now) {
    if (!startMs) startMs = now;
    if (!document.hidden && !media.matches) {
      if (!document.body.classList.contains("voice-mode")) renderFrame(((now - startMs) / 1000) * SPEED);
      raf = requestAnimationFrame(tick);
    } else {
      raf = 0;
    }
  }

  function start() {
    cancelAnimationFrame(raf);
    if (media.matches) renderFrame(0.8);
    else if (!document.hidden) raf = requestAnimationFrame(tick);
  }

  window.addEventListener("resize", () => {
    resize();
    if (media.matches) renderFrame(0.8);
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) start();
  });
  media.addEventListener("change", start);

  resize();
  start();
})();
