// "Toon": the app's own semi-realistic 3D interviewer, drawn with plain WebGL. No libraries, no downloaded models.
// Head, hair and torso are meshes shaped in code; the character stands in an office or a classroom.
// The board text and the office sign are HTML elements laid over the 3D shapes.
//   Toon.start(canvas, "Neha", {scene: "office" | "classroom", board, sign}) -> false if WebGL is unavailable
//   Toon.portrait("Neha") -> a still head shot as a data URL (for the setup screen), or null
//   Toon.talk(on), Toon.level(fn)  mouth: fn() returns loudness 0..1, or null when no audio can be measured
//   Toon.mood("idle" | "listening" | "thinking" | "happy"), Toon.gesture("wave" | "nod" | "thumbs" | "cheer"), Toon.stop()
const Toon = (() => {
  const VS = `attribute vec3 p, n; uniform mat4 vp, m; uniform mat3 nm; varying vec3 vn, vw;
    void main() { vn = nm * n; vec4 w = m * vec4(p, 1.0); vw = w.xyz; gl_Position = vp * w; }`;
  const FS = `precision mediump float; uniform vec3 color, eye, mist; uniform float flatness, gloss, haze; varying vec3 vn, vw;
    void main() {
      vec3 c = color;
      if (flatness < 0.5) {
        vec3 v = normalize(eye - vw), n = normalize(vn);
        if (dot(n, v) < 0.0) n = -n;
        vec3 key = normalize(vec3(-0.45, 0.55, 0.7));
        float d = max((dot(n, key) + 0.4) / 1.4, 0.0), fill = max(dot(n, normalize(vec3(0.8, 0.1, 0.45))), 0.0);
        vec3 light = vec3(0.47, 0.43, 0.45) + vec3(0.52, 0.5, 0.46) * d + vec3(0.07, 0.09, 0.13) * fill;
        float spec = pow(max(dot(n, normalize(key + v)), 0.0), 30.0) * gloss;
        float rim = pow(1.0 - max(dot(n, v), 0.0), 3.0) * 0.1;
        c = color * light + spec + rim;
      }
      gl_FragColor = vec4(mix(c, mist, haze), 1.0);
    }`;
  const hex = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16) / 255);
  const shade = (c, k) => c.map(v => v * k);
  const LOOKS = {
    Neha: {skin: "#d8a07c", hair: "#2b1b13", lips: "#b45a5c", iris: "#4a2c1a", blazer: "#34487c", shirt: "#f3ece2",
      accent: "#d4af37", legs: "#2f3440", width: 0.9, long: true, glasses: false},
    Rahul: {skin: "#c68c66", hair: "#17120f", lips: "#9c5a50", iris: "#33200f", blazer: "#3f4654", shirt: "#eef2f7",
      accent: "#8c2f39", legs: "#252b36", width: 1.02, long: false, glasses: true},
  };

  // ---------- tiny matrix helpers (column major) ----------
  const mul = (a, b) => { const o = new Float32Array(16); for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++)
    o[c * 4 + r] = a[r] * b[c * 4] + a[4 + r] * b[c * 4 + 1] + a[8 + r] * b[c * 4 + 2] + a[12 + r] * b[c * 4 + 3]; return o; };
  const T = (x, y, z) => new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, y, z, 1]);
  const S = (x, y, z) => new Float32Array([x, 0, 0, 0, 0, y, 0, 0, 0, 0, z, 0, 0, 0, 0, 1]);
  const RX = a => new Float32Array([1, 0, 0, 0, 0, Math.cos(a), Math.sin(a), 0, 0, -Math.sin(a), Math.cos(a), 0, 0, 0, 0, 1]);
  const RY = a => new Float32Array([Math.cos(a), 0, -Math.sin(a), 0, 0, 1, 0, 0, Math.sin(a), 0, Math.cos(a), 0, 0, 0, 0, 1]);
  const RZ = a => new Float32Array([Math.cos(a), Math.sin(a), 0, 0, -Math.sin(a), Math.cos(a), 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);
  const chain = (...m) => m.reduce(mul);
  function normalMatrix(m) {  // inverse transpose of the upper 3x3
    const a = m[0], b = m[1], c = m[2], d = m[4], e = m[5], f = m[6], g = m[8], h = m[9], i = m[10];
    const A = e * i - f * h, B = f * g - d * i, C = d * h - e * g, det = a * A + b * B + c * C || 1;
    return new Float32Array([A / det, B / det, C / det, (c * h - b * i) / det, (a * i - c * g) / det, (b * g - a * h) / det,
      (b * f - c * e) / det, (c * d - a * f) / det, (a * e - b * d) / det]);
  }

  // ---------- meshes ----------
  // A surface from fn(u, v) with u, v in 0..1, with smooth normals. `closed` joins v = 0 and v = 1.
  function surface(rows, cols, fn, closed = true) {
    const p = [], idx = [], w = cols + 1;
    for (let r = 0; r <= rows; r++) for (let c = 0; c <= cols; c++) p.push(...fn(r / rows, c / cols));
    for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
      const i = r * w + c;
      idx.push(i, i + w, i + 1, i + 1, i + w, i + w + 1);
    }
    const n = new Array(p.length).fill(0), at = i => [p[i * 3], p[i * 3 + 1], p[i * 3 + 2]];
    for (let t = 0; t < idx.length; t += 3) {
      const [a, b, c] = [at(idx[t]), at(idx[t + 1]), at(idx[t + 2])];
      const e = b.map((v, k) => v - a[k]), f = c.map((v, k) => v - a[k]);
      const cross = [e[1] * f[2] - e[2] * f[1], e[2] * f[0] - e[0] * f[2], e[0] * f[1] - e[1] * f[0]];
      for (const i of [idx[t], idx[t + 1], idx[t + 2]]) for (let k = 0; k < 3; k++) n[i * 3 + k] += cross[k];
    }
    const join = list => { const sum = [0, 1, 2].map(k => list.reduce((s, i) => s + n[i * 3 + k], 0));
      for (const i of list) for (let k = 0; k < 3; k++) n[i * 3 + k] = sum[k]; };
    if (closed) {
      for (let r = 0; r <= rows; r++) join([r * w, r * w + cols]);
      for (const r of [0, rows]) {  // poles collapse to one point: give them one normal
        const [a, b] = [at(r * w), at(r * w + (cols >> 1))];
        if (Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]) < 1e-4) join(Array.from({length: w}, (_, c) => r * w + c));
      }
    }
    return {p, n, idx};
  }
  const unit = (a, b) => [Math.sin(a) * Math.cos(b), Math.cos(a), -Math.sin(a) * Math.sin(b)];  // front is +z
  const sphere = () => surface(18, 24, (u, v) => unit(Math.PI * u, 2 * Math.PI * v));
  const bump = (v, centre, width) => Math.exp(-(((v - centre) / width) ** 2));
  function headPoint([x, y, z], grow = 1) {  // a face: tapered jaw, chin, eye sockets, brow ridge
    let px = x * 0.69, py = y * 0.84, pz = z * 0.7;
    if (y < 0) { px *= 1 - 0.3 * y * y; pz *= 1 - 0.05 * y * y; }
    if (z > 0) pz += z * (0.075 * bump(x, 0, 0.24) * bump(y, -0.8, 0.15) + 0.02 * bump(y, 0.25, 0.08)
      - 0.062 * bump(y, 0.07, 0.12) * (bump(x, 0.36, 0.16) + bump(x, -0.36, 0.16)));
    return [px * grow, py * grow, pz * grow];
  }
  const head = () => surface(40, 48, (u, v) => headPoint(unit(Math.PI * u, 2 * Math.PI * v)));
  function hairCap(long) {  // follows the skull down to a hairline: high on the forehead, low at the back
    return surface(18, 48, (u, v) => {
      const b = 2 * Math.PI * v, front = -Math.sin(b), part = long ? 0.16 * Math.cos(b) * Math.max(0, front) : 0;
      const end = front > 0 ? 1.55 - (long ? 0.66 : 0.56) * Math.pow(front, 0.6) + part : 1.55 - 0.65 * front;
      const n = unit(end * u, b), lift = long ? 0.025 * Math.sin(Math.PI * u) : 0.07 * bump(end * u, 0.55, 0.4) * Math.max(0, front);
      return headPoint(n, 1.075 + lift - 0.035 * u * u);
    });
  }
  const longHair = () => surface(16, 30, (u, v) => {  // falls behind the head to the shoulders
    const a = (v - 0.5) * 3.9, wide = 0.7 + 0.1 * Math.sin(Math.PI * u * 0.9) - 0.06 * u * u + 0.012 * Math.sin(v * 70);
    return [Math.sin(a) * wide, 0.28 - 1.55 * u, -Math.cos(a) * (0.66 - 0.14 * u) - 0.06 - 0.1 * u];
  }, false);
  // torso rings: height, half width, half depth
  const TORSO = [[-0.98, 0.2, 0.18], [-1.09, 0.45, 0.27], [-1.22, 0.84, 0.35], [-1.4, 1.0, 0.41], [-1.68, 0.88, 0.44],
    [-2.02, 0.71, 0.39], [-2.35, 0.68, 0.37], [-2.72, 0.74, 0.4]];
  function ring(y) {
    let i = 0;
    while (i < TORSO.length - 2 && y < TORSO[i + 1][0]) i++;
    const [a, b] = [TORSO[i], TORSO[i + 1]], k = Math.min(1, Math.max(0, (y - a[0]) / (b[0] - a[0])));
    return [a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k];
  }
  const torso = () => surface(28, 32, (u, v) => {
    const y = -0.98 - 1.74 * u, [rx, rz] = ring(y);
    return [rx * Math.cos(2 * Math.PI * v), y, -rz * Math.sin(2 * Math.PI * v) - 0.03];
  });
  const front = (x, y) => { const [rx, rz] = ring(y); return rz * Math.sqrt(Math.max(0, 1 - (x / rx) ** 2)) - 0.03; };
  const vee = () => surface(12, 8, (u, v) => {  // the shirt seen between the lapels
    const y = -1.0 - 0.8 * u, x = (v - 0.5) * 0.56 * (1 - u);
    return [x, y, front(x, y) + 0.014];
  }, false);
  const capsule = () => surface(16, 18, (u, v) => {  // slightly tapered, from y = -1 to 1
    const y = -Math.cos(Math.PI * u), r = Math.pow(Math.max(0, Math.sin(Math.PI * u)), 0.35) * (1 - 0.13 * (y + 1));
    return [r * Math.cos(2 * Math.PI * v), y, -r * Math.sin(2 * Math.PI * v)];
  });
  function box() {
    const p = [], n = [], idx = [];
    for (const [axis, dir] of [[0, 1], [0, -1], [1, 1], [1, -1], [2, 1], [2, -1]]) {
      const start = p.length / 3;
      for (const [u, v] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) {
        const c = [0, 0, 0], m = [0, 0, 0];
        c[axis] = dir; c[(axis + 1) % 3] = u; c[(axis + 2) % 3] = v; m[axis] = dir;
        p.push(...c); n.push(...m);
      }
      idx.push(start, start + 1, start + 2, start, start + 2, start + 3);
    }
    return {p, n, idx};
  }
  // A tube with rounded ends along an arc of radius 1 in the XY plane (eyebrows, lash lines, glasses).
  function arc(from, to, thick, steps = 24, sides = 8) {
    return surface(steps, sides, (u, v) => {
      const a = from + (to - from) * u, round = Math.min(1, 0.35 + 3 * Math.min(u, 1 - u));
      const b = 2 * Math.PI * v, t = thick * round;
      return [Math.cos(a) * (1 + Math.cos(b) * t), Math.sin(a) * (1 + Math.cos(b) * t), Math.sin(b) * t];
    }, false);
  }

  let gl = null, canvas = null, loc = {}, mesh = {}, raf = 0, look = LOOKS.Neha;
  let talking = false, levelFn = null, moodName = "idle", move = null, last = 0, mouth = 0, nextBlink = 0, blinkAt = -9;
  let aim = [0, 0], cur = [0, 0], board = null, sign = null, place = "office", placed = "";
  const AT = {x: 1.15, y: 0.5, size: 0.8};                        // where the character stands
  const BOARD = {x: -1.17, y: 0.28, w: 1.33, h: 0.92, z: -1.0};   // half width and height
  const SIGN = {x: -1.17, y: 1.6, w: 0.98, h: 0.2, z: -1.5};

  function upload(g) {
    const buf = (target, data) => { const b = gl.createBuffer(); gl.bindBuffer(target, b); gl.bufferData(target, data, gl.STATIC_DRAW); return b; };
    return {p: buf(gl.ARRAY_BUFFER, new Float32Array(g.p)), n: buf(gl.ARRAY_BUFFER, new Float32Array(g.n)),
      idx: buf(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(g.idx)), count: g.idx.length};
  }
  function init(c) {
    canvas = c;
    gl = c.getContext("webgl", {antialias: true, alpha: true, powerPreference: "low-power"});
    if (!gl) return false;
    const shader = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s)); return s; };
    const prog = gl.createProgram();
    gl.attachShader(prog, shader(gl.VERTEX_SHADER, VS)); gl.attachShader(prog, shader(gl.FRAGMENT_SHADER, FS));
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error("WebGL link failed");
    gl.useProgram(prog);
    for (const n of ["vp", "m", "nm", "color", "eye", "mist", "flatness", "gloss", "haze"]) loc[n] = gl.getUniformLocation(prog, n);
    loc.p = gl.getAttribLocation(prog, "p"); loc.n = gl.getAttribLocation(prog, "n");
    gl.enableVertexAttribArray(loc.p); gl.enableVertexAttribArray(loc.n);
    const shapes = {box: box(), ball: sphere(), head: head(), capLong: hairCap(true), capShort: hairCap(false),
      longHair: longHair(), torso: torso(), vee: vee(), capsule: capsule(),
      line: arc(Math.PI * 1.3, Math.PI * 1.7, 0.045), brow: arc(Math.PI * 0.29, Math.PI * 0.71, 0.11),
      lid: arc(Math.PI * 0.17, Math.PI * 0.83, 0.1), ring: arc(0, Math.PI * 2, 0.08, 40)};
    mesh = Object.fromEntries(Object.entries(shapes).map(([k, g]) => [k, upload(g)]));
    gl.enable(gl.DEPTH_TEST);
    return true;
  }

  function draw(shape, m, color, gloss = 0.04, flat = false) {
    const g = mesh[shape];
    gl.bindBuffer(gl.ARRAY_BUFFER, g.p); gl.vertexAttribPointer(loc.p, 3, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, g.n); gl.vertexAttribPointer(loc.n, 3, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, g.idx);
    gl.uniformMatrix4fv(loc.m, false, m); gl.uniformMatrix3fv(loc.nm, false, normalMatrix(m));
    gl.uniform1f(loc.gloss, gloss); gl.uniform1f(loc.flatness, flat ? 1 : 0); gl.uniform3fv(loc.color, color);
    gl.drawElements(gl.TRIANGLES, g.count, gl.UNSIGNED_SHORT, 0);
  }
  const part = (parent, color, x, y, z, sx, sy, sz, gloss) => draw("ball", chain(parent, T(x, y, z), S(sx, sy, sz)), color, gloss);

  // a capsule from a to b (arms, fingers, lapels)
  function limb(parent, color, a, b, r, gloss) {
    const d = [b[0] - a[0], b[1] - a[1], b[2] - a[2]], len = Math.hypot(...d) || 1e-3, y = d.map(v => v / len);
    let x = [y[1], -y[0], 0];
    const xl = Math.hypot(...x); x = xl > 1e-4 ? x.map(v => v / xl) : [1, 0, 0];
    const z = [x[1] * y[2] - x[2] * y[1], x[2] * y[0] - x[0] * y[2], x[0] * y[1] - x[1] * y[0]];
    const half = len / 2 + r * 0.5;
    draw("capsule", mul(parent, new Float32Array([x[0] * r, x[1] * r, x[2] * r, 0, y[0] * half, y[1] * half, y[2] * half, 0,
      z[0] * r, z[1] * r, z[2] * r, 0, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2, 1])), color, gloss);
  }
  function hand(base, side, thumbUp) {
    const skin = hex(look.skin);
    part(base, skin, 0, 0.01, 0, 0.115, 0.15, 0.065);
    [-0.075, -0.025, 0.025, 0.075].forEach((x, i) => {
      if (thumbUp) limb(base, skin, [x * 0.3, 0.1 - i * 0.065, 0.03], [x * 0.3 + side * 0.1, 0.1 - i * 0.065, 0.06], 0.032);
      else limb(base, skin, [x, 0.1, 0], [x * 1.25, i === 0 || i === 3 ? 0.26 : 0.29, 0.015], 0.027);
    });
    if (thumbUp) limb(base, skin, [-side * 0.05, 0.08, 0], [-side * 0.07, 0.3, 0], 0.042);
    else limb(base, skin, [-side * 0.08, -0.02, 0.02], [-side * 0.17, 0.12, 0.05], 0.036);
  }
  function arm(root, side, at, turn, thumbUp) {
    const from = [side * 0.82 * look.width, -1.4, -0.03], cloth = hex(look.blazer);
    const mid = [(from[0] + at[0]) / 2 + side * 0.24, (from[1] + at[1]) / 2 - 0.24, (from[2] + at[2]) / 2 - 0.05];
    limb(root, cloth, from, mid, 0.19);
    part(root, cloth, mid[0], mid[1], mid[2], 0.15, 0.15, 0.15);
    const wrist = at.map((v, i) => v + (mid[i] - v) * 0.2);
    limb(root, cloth, mid, wrist, 0.145);
    limb(root, hex(look.shirt), wrist.map((v, i) => v + (mid[i] - v) * 0.08), wrist.map((v, i) => v + (at[i] - v) * 0.2), 0.092);  // cuff
    hand(chain(root, T(...at), RZ(turn)), side, thumbUp);
  }

  const block = (color, x, y, z, w, h, d) => draw("box", chain(T(x, y, z), S(w, h, d)), color, 0.02);
  const books = (x, y, z, colors) => colors.forEach((c, i) =>
    block(hex(c), x + i * 0.16, y + (i % 3) * 0.03, z, 0.065, 0.2 + (i % 3) * 0.03, 0.12));
  function plant(x, y, z) {
    block(hex("#a9583a"), x, y, z, 0.18, 0.24, 0.18);
    for (let i = 0; i < 7; i++) {
      const a = (i - 3) * 0.28;
      draw("ball", chain(T(x - Math.sin(a) * 0.32, y + 0.24 + Math.cos(a) * 0.36, z + (i % 2) * 0.08), RZ(a), S(0.075, 0.34, 0.03)),
        hex(i % 2 ? "#3d7a4e" : "#4c9160"), 0.1);
    }
  }
  function room() {
    const classroom = place === "classroom", B = BOARD;
    block(hex(classroom ? "#efe0bd" : "#ded5c8"), 0, 1.2, -1.6, 9, 4.2, 0.05);                 // wall
    block(hex(classroom ? "#b98a55" : "#9a7857"), 0, -2.75, 0, 9, 0.8, 1.6);                   // floor
    block(hex(classroom ? "#96683a" : "#6f553f"), 0, -1.93, -1.5, 9, 0.07, 0.08);              // skirting
    block(hex(classroom ? "#7d5128" : "#98a2af"), B.x, B.y, B.z - 0.08, B.w + 0.07, B.h + 0.07, 0.05);  // board frame
    block(hex(classroom ? "#24533e" : "#f7f9fb"), B.x, B.y, B.z - 0.03, B.w, B.h, 0.03);       // board
    block(hex(classroom ? "#7d5128" : "#7f8997"), B.x, B.y - B.h - 0.1, B.z + 0.02, B.w + 0.05, 0.028, 0.1);  // tray
    if (classroom) {
      block([1, 1, 1], B.x - 0.5, B.y - B.h - 0.055, B.z + 0.08, 0.12, 0.02, 0.025);            // chalk
      block(hex("#e2972f"), B.x - 0.15, B.y - B.h - 0.055, B.z + 0.08, 0.1, 0.02, 0.025);
      part(T(0, 0, 0), hex("#6d4a2a"), 2.4, 1.35, -1.45, 0.28, 0.28, 0.06, 0.2);                // clock
      part(T(0, 0, 0), [0.97, 0.96, 0.93], 2.4, 1.35, -1.4, 0.24, 0.24, 0.03, 0.2);
      block([0.15, 0.1, 0.1], 2.4, 1.43, -1.36, 0.012, 0.09, 0.01);
      block([0.15, 0.1, 0.1], 2.46, 1.35, -1.36, 0.07, 0.012, 0.01);
      books(2.1, -0.3, -1.4, ["#a84c43", "#3f6390", "#4d7f5b", "#6f5785", "#b99235"]);
      block(hex("#7d5128"), 2.42, -0.57, -1.38, 0.55, 0.04, 0.18);
      for (const x of [-2.2, -0.75]) {                                                          // desks in front of the board
        block(hex("#c08f5c"), x, -1.45, -0.5, 0.52, 0.045, 0.3);
        for (const side of [-1, 1]) block(hex("#5c4a3a"), x + side * 0.42, -1.75, -0.5, 0.03, 0.27, 0.03);
        books(x - 0.2, -1.29, -0.5, ["#3f6390", "#a84c43"]);
      }
    } else {
      block(hex("#f6f3ee"), 1.55, 0.55, -1.55, 1.15, 1.15, 0.03);                               // window
      block(hex("#cbe4f7"), 1.55, 0.55, -1.51, 1.08, 1.08, 0.02);                               // sky
      [[0.7, 0.75], [1.12, 1.2], [1.6, 0.65], [2.05, 1.35], [2.43, 0.9]].forEach(([x, h], i) => {  // city
        block(hex(i % 2 ? "#9db0c6" : "#b3c2d4"), x, -0.52 + h / 2, -1.48, 0.19, h / 2, 0.01);
        for (let y = -0.4; y < -0.62 + h; y += 0.17) block(hex("#dbe7f2"), x, y, -1.46, 0.13, 0.025, 0.002);
      });
      for (const x of [0.83, 1.55, 2.27]) block(hex("#f6f3ee"), x, 0.55, -1.44, 0.02, 1.08, 0.01);
      block(hex("#5b4332"), SIGN.x, SIGN.y, SIGN.z, SIGN.w, SIGN.h, 0.03);                      // company sign
      block(hex("#85664b"), -1.6, -1.52, -1.25, 0.95, 0.42, 0.22);                              // low bookshelf
      block(hex("#4d3a2c"), -1.6, -1.52, -1.02, 0.87, 0.33, 0.01);
      books(-2.35, -1.6, -0.98, ["#b4695a", "#3d5776", "#6f9482", "#c4a773", "#6a5a77", "#b4695a", "#3d5776"]);
      plant(-0.35, -1.68, -0.9);
      plant(2.62, -1.68, -0.8);
    }
  }
  // keep the HTML texts exactly on their 3D shapes
  function placeText(w, h, f, aspect, dist) {
    if (placed === w + "x" + h) return;
    placed = w + "x" + h;
    for (const [el, r, lines] of [[board, BOARD, 14], [sign, SIGN, 13]]) {
      if (!el) continue;
      const k = dist - r.z, px = x => (f / aspect * x / k + 1) / 2 * 100, py = y => (1 - f * y / k) / 2 * 100;
      Object.assign(el.style, {left: px(r.x - r.w) + "%", top: py(r.y + r.h) + "%",
        width: px(r.x + r.w) - px(r.x - r.w) + "%", height: py(r.y - r.h) - py(r.y + r.h) + "%",
        fontSize: Math.max(9, (px(r.x + r.w) - px(r.x - r.w)) / 100 * canvas.clientWidth / lines) + "px"});
    }
  }

  function face(h, t, state) {
    const {blink, happy, thinking} = state;
    const skin = hex(look.skin), hair = hex(look.hair), lips = hex(look.lips), dark = [0.12, 0.07, 0.06];
    if (look.long) draw("longHair", h, shade(hair, 0.9), 0.14);
    draw("head", h, skin, 0.045);
    for (const side of [-1, 1]) {
      part(h, shade(skin, 0.96), side * 0.65, -0.02, -0.06, 0.065, 0.15, 0.1);                  // ears
      part(h, shade(skin, 0.75), side * 0.69, -0.02, -0.02, 0.025, 0.075, 0.045);
      if (look.long) {
        part(h, hex(look.accent), side * 0.685, -0.2, 0.01, 0.032, 0.032, 0.032, 0.9);          // earrings
        limb(h, hair, [side * 0.52, 0.55, 0.3], [side * 0.69, -0.04, 0.03], 0.085, 0.14);       // strands by the face
        limb(h, hair, [side * 0.69, -0.04, 0.03], [side * 0.63, -0.85, -0.02], 0.09, 0.14);
      }
    }
    draw(look.long ? "capLong" : "capShort", h, hair, look.long ? 0.16 : 0.1);

    const lift = (thinking ? 0.025 : 0) + (happy ? 0.015 : 0) + mouth * 0.018;
    for (const side of [-1, 1]) {
      const x = side * 0.235, y = 0.058, gx = cur[0] * 0.022, gy = cur[1] * 0.014, open = blink * (happy ? 0.82 : 1);
      part(h, [0.93, 0.91, 0.89], x, y, 0.552, 0.108, 0.059 * open + 0.002, 0.07, 0.25);        // eyeball
      if (open > 0.35) {
        part(h, hex(look.iris), x + gx, y + gy, 0.61, 0.049, 0.049 * open, 0.017, 0.7);
        part(h, dark, x + gx, y + gy, 0.626, 0.023, 0.023 * open, 0.006, 0.9);
        part(h, [1, 1, 1], x + gx + 0.016, y + gy + 0.016, 0.633, 0.008, 0.008, 0.004, 0);
      }
      draw("lid", chain(h, T(x, y - 0.05 * open - 0.004, 0.622), S(0.122, 0.122 * open + 0.012, 0.1)), shade(skin, 0.45), 0, true);  // lash line
      draw("brow", chain(h, T(x, 0.04 + lift + (thinking && side > 0 ? 0.03 : 0), 0.668), RZ(-side * 0.05), S(0.175, 0.175, 0.13)),
        shade(hair, 1.15), 0.05);
      if (look.glasses) {
        draw("ring", chain(h, T(x, y, 0.7), S(0.15, 0.12, 0.1)), dark, 0.5);
        limb(h, dark, [side * 0.385, y + 0.02, 0.69], [side * 0.66, 0.05, 0.28], 0.012, 0.4);
        limb(h, dark, [side * 0.66, 0.05, 0.28], [side * 0.7, 0.04, -0.06], 0.012, 0.4);
      }
    }
    if (look.glasses) limb(h, dark, [-0.085, y0, 0.71], [0.085, y0, 0.71], 0.011, 0.4);

    limb(h, skin, [0, 0.07, 0.645], [0, -0.15, 0.712], 0.036, 0.1);                             // nose
    part(h, skin, 0, -0.17, 0.695, 0.062, 0.05, 0.06, 0.12);
    for (const side of [-1, 1]) {
      part(h, skin, side * 0.05, -0.184, 0.668, 0.042, 0.037, 0.045, 0.08);
      part(h, shade(skin, 0.5), side * 0.033, -0.212, 0.7, 0.017, 0.009, 0.014, 0);
    }

    const gap = mouth * 0.085, wide = 0.145 - mouth * 0.025;
    if (mouth > 0.07) {  // open mouth: dark inside with teeth
      part(h, [0.24, 0.06, 0.07], 0, -0.398 - gap * 0.35, 0.592, wide * 0.92, 0.012 + gap * 0.85, 0.04, 0);
      part(h, [0.9, 0.87, 0.82], 0, -0.385 + gap * 0.18, 0.62, wide * 0.66, 0.017, 0.016, 0.2);
    } else {
      const r = happy ? 0.2 : 0.4;
      draw("line", chain(h, T(0, -0.402 + r, 0.65), S(r * (happy ? 1.25 : 0.62), r, 0.2)), shade(lips, 0.55), 0, true);
    }
    part(h, lips, 0, -0.38 + gap * 0.25, 0.602, wide, 0.022, 0.048, 0.22);                      // upper lip
    part(h, shade(lips, 1.08), 0, -0.428 - gap, 0.595, wide * 0.85, 0.031, 0.05, 0.3);          // lower lip
  }
  const y0 = 0.075;  // bridge of the glasses

  function body(root) {
    const skin = hex(look.skin), blazer = hex(look.blazer), shirt = hex(look.shirt), w = look.width;
    const b = mul(root, S(w, 1, 1));
    draw("torso", b, blazer, 0.04);
    draw("vee", b, shirt, 0.06);
    limb(root, shade(skin, 0.9), [0, -0.55, -0.02], [0, -1.08, -0.02], 0.2);                    // neck
    for (const side of [-1, 1]) {
      limb(b, shade(shirt, 0.93), [side * 0.2, -0.99, 0.17], [side * 0.1, -1.1, 0.28], 0.027);             // collar
      const dim = shade(blazer, 0.8);                                                           // lapels
      limb(b, dim, [side * 0.25, -1.04, 0.2], [side * 0.2, -1.36, front(0.2, -1.36) + 0.02], 0.045);
      limb(b, dim, [side * 0.2, -1.36, front(0.2, -1.36) + 0.02], [0, -1.82, front(0, -1.82) + 0.02], 0.045);
    }
    if (!look.long) {  // tie
      part(b, hex(look.accent), 0, -1.12, 0.3, 0.055, 0.05, 0.04, 0.2);
      limb(b, hex(look.accent), [0, -1.16, 0.31], [0, -1.4, front(0, -1.4) + 0.025], 0.05, 0.2);
      limb(b, hex(look.accent), [0, -1.4, front(0, -1.4) + 0.025], [0, -1.7, front(0, -1.7) + 0.025], 0.062, 0.2);
    } else part(b, hex(look.accent), 0, -1.27, front(0, -1.27) + 0.025, 0.034, 0.042, 0.02, 0.9);  // pendant
    part(b, shade(blazer, 0.55), 0, -2.02, front(0, -2.02) + 0.012, 0.04, 0.04, 0.02, 0.4);     // button
  }

  function scene(t, bare) {
    const age = move ? (t - move.at) / move.for : 1;
    if (age >= 1) move = null;
    const kind = move ? move.kind : "", ease = move ? Math.min(1, Math.min(age, 1 - age) * 4) : 0;
    const thinking = moodName === "thinking", happy = moodName === "happy" || kind === "cheer" || kind === "thumbs" || kind === "wave";

    if (t > nextBlink) { blinkAt = t; nextBlink = t + 2.5 + Math.random() * 3.5; }
    const blink = t - blinkAt < 0.16 ? Math.max(0.05, Math.abs((t - blinkAt) / 0.08 - 1)) : 1;
    let loud = 0;
    if (talking) {
      const measured = levelFn && levelFn();
      loud = measured ?? Math.max(0, 0.45 * Math.sin(t * 13) + 0.35 * Math.sin(t * 7.3 + 1) + 0.3);
    }
    mouth += (loud - mouth) * 0.5;

    // body language
    const breathe = Math.sin(t * 1.5) * 0.008;
    const nod = kind === "nod" ? Math.sin(age * Math.PI * 4) * 0.13 * ease : 0;
    aim = thinking ? [0.6, 0.8] : moodName === "listening" ? [0, 0] : [Math.sin(t * 0.37) * 0.16, Math.sin(t * 0.53) * 0.07];
    cur = [cur[0] + (aim[0] - cur[0]) * 0.1, cur[1] + (aim[1] - cur[1]) * 0.1];
    const tilt = (thinking ? 0.07 : moodName === "listening" ? -0.06 : Math.sin(t * 0.6) * 0.022) + (talking ? Math.sin(t * 2.1) * 0.018 : 0);

    if (!bare) { gl.uniform1f(loc.haze, 0.17); room(); }  // a soft, slightly washed-out background gives depth
    gl.uniform1f(loc.haze, 0);
    const standing = chain(T(AT.x, AT.y, 0), S(AT.size, AT.size, AT.size));
    for (const side of [-1, 1]) limb(standing, hex(look.legs), [side * 0.34, -2.6, 0], [side * 0.38, -4.0, 0], 0.3);
    const root = mul(standing, T(0, breathe, 0));
    body(root);
    face(chain(root, T(0, -0.7, 0), RY(cur[0] * 0.2 + Math.sin(t * 0.8) * 0.018), RX(-cur[1] * 0.09 + nod + mouth * 0.022), RZ(tilt), T(0, 0.7, 0)),
      t, {blink, happy, thinking});

    // arms: relaxed at the sides; gestures lift a hand
    const home = side => [side * 1.12 * look.width, -2.5, 0.2];
    const rest = side => arm(root, side, home(side), Math.PI - side * 0.1, false);
    const reach = (side, to, turn, amount, thumbUp) => {
      const from = home(side);
      arm(root, side, from.map((v, i) => v + (to[i] - v) * amount), (Math.PI - side * 0.1) * (1 - amount) + turn * amount, thumbUp);
    };
    if (kind === "wave") { rest(-1); reach(1, [1.38, -0.55, 0.45], Math.sin(t * 9) * 0.28 - 0.1, ease); }
    else if (kind === "thumbs") { rest(-1); reach(1, [0.95, -1.15, 0.78], 0, ease, true); }
    else if (kind === "cheer") {  // applause
      const clap = 0.07 + Math.abs(Math.sin(t * 9)) * 0.17;
      for (const side of [-1, 1]) reach(side, [side * clap, -1.42, 0.82], side * 0.25, ease);
    } else if (thinking) { rest(-1); reach(1, [0.14, -0.93, 0.7], 0.45, 1, true); }
    else {
      const g = talking ? Math.min(1, Math.max(0, Math.sin(t * 1.0) * 2 - 0.3)) : 0;  // now and then, point at the board
      reach(-1, [-1.6, -1.05 + Math.sin(t * 4) * 0.04, 0.35], 1.2, g);
      rest(1);
    }
  }

  function setCamera(vp, ex, ey, ez) {
    gl.uniformMatrix4fv(loc.vp, false, vp); gl.uniform3f(loc.eye, ex, ey, ez);
    gl.uniform3fv(loc.mist, hex(place === "classroom" ? "#efe0bd" : "#ded5c8"));
  }
  const projection = (f, aspect, near = 0.1, far = 40) =>
    new Float32Array([f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) / (near - far), -1, 0, 0, 2 * far * near / (near - far), 0]);

  function frame(now) {
    raf = requestAnimationFrame(frame);
    if (now - last < 31 || !canvas.clientWidth) return;  // about 30 fps is plenty
    last = now;
    const dpr = Math.min(1.5, window.devicePixelRatio || 1);
    const w = Math.round(canvas.clientWidth * dpr), h = Math.round(canvas.clientHeight * dpr);
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    gl.viewport(0, 0, w, h); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    // camera looking straight ahead; the whole scene stays in view at any shape
    const aspect = w / h, dist = 7.9 * Math.max(1, 1.3 / aspect), f = 1 / Math.tan(0.25);
    setCamera(mul(projection(f, aspect), T(0, 0, -dist)), 0, 0, dist);
    placeText(w, h, f, aspect, dist);
    scene(now / 1000);
  }

  function start(c, name, options = {}) {
    try {
      if (!gl || canvas !== c) { if (!init(c)) return false; }
    } catch (e) { console.warn("3D interviewer unavailable:", e.message); gl = null; return false; }
    look = LOOKS[name] || LOOKS.Neha;
    place = options.scene === "classroom" ? "classroom" : "office";
    board = options.board || null; sign = options.sign || null; placed = "";
    talking = false; moodName = "idle"; move = null; mouth = 0;
    cancelAnimationFrame(raf); raf = requestAnimationFrame(frame);
    return true;
  }
  function portrait(name) {  // one still frame on a temporary canvas; only while the character is not on screen
    if (raf) return null;
    const c = document.createElement("canvas"); c.width = c.height = 192;
    try {
      if (!init(c)) return null;
      look = LOOKS[name] || LOOKS.Neha; talking = false; moodName = "idle"; move = null; mouth = 0; cur = [0, 0];
      nextBlink = Infinity; blinkAt = -9;
      const dist = 3.6, y = AT.y - 0.12;
      gl.viewport(0, 0, c.width, c.height); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      setCamera(mul(projection(1 / Math.tan(0.25), 1), T(-AT.x, -y, -dist)), AT.x, y, dist);
      scene(0, true);
      return c.toDataURL();
    } catch (e) {
      return null;
    } finally {
      gl && gl.getExtension("WEBGL_lose_context")?.loseContext();
      gl = null; canvas = null; nextBlink = 0;
    }
  }
  function stop() { cancelAnimationFrame(raf); raf = 0; talking = false; move = null; }
  function gesture(kind) {
    const secs = {wave: 2.8, nod: 1.1, thumbs: 3, cheer: 3.2}[kind];
    if (secs) move = {kind, at: performance.now() / 1000, for: secs};
  }
  return {start, stop, gesture, portrait, talk: on => { talking = on; }, level: fn => { levelFn = fn; }, mood: m => { moodName = m; },
    get running() { return !!raf; }, get state() { return {talking, mood: moodName, gesture: move && move.kind, mouth}; }};
})();
