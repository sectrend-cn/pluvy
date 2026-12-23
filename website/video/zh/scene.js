const { FPS, clamp, progress, easeOut, easeInOut, hash, scramble, reveal, glitch, typed, drawBackdrop } = window.fx;
const { scenes: SCENES, duration: DURATION, hits: HITS } = window.timeline;

const WIPE = 0.5;
const COMMAND = 'pluvy --base HEAD';
const FINDINGS = [
  ['func.py:9:1', 'size.complexity', 'Function complexity is 14; maximum is 10'],
  ['func.py:9:1', 'type.signature', 'Declare concrete interface types: n, root, return'],
  ['func.py:53:1', 'size.lines', 'Function lines is 64; maximum is 50'],
  ['func.py:93:5', 'type.signature', 'Declare concrete interface types: limit, excluded, include_three, return'],
  ['func.py:98:5', 'size.complexity', 'Function complexity is 12; maximum is 10'],
  ['func.py:98:5', 'size.nesting', 'Function nesting is 4; maximum is 3'],
  ['func.py:98:5', 'type.signature', 'Declare concrete interface types: limit, start, return'],
];

const popped = (t, start) => easeOut(progress(t, start, 0.7));

function applyFrame(root, t, scene, index) {
  const first = index === 0;
  const last = index === SCENES.length - 1;
  if (t < scene.start || t >= scene.end + (last ? 0 : WIPE)) {
    root.style.opacity = 0;
    return false;
  }
  const enter = first ? 1 : easeInOut(progress(t, scene.start, WIPE));
  const leave = last ? 0 : easeInOut(progress(t, scene.end, WIPE));
  root.style.opacity = last ? 1 - progress(t, DURATION - 1.2, 1.1) : 1;
  root.style.clipPath = `inset(0 ${(1 - enter) * 100}% 0 ${leave * 100}%)`;
  root.style.transform = `scale(${1 + 0.03 * easeOut(progress(t, scene.start, scene.end - scene.start))})`;
  return true;
}

function renderIntro(t, root) {
  const logo = root.querySelector('.pluvy-logo');
  const amount = popped(t, 0.1);
  logo.style.opacity = amount;
  logo.style.transform = `scale(${0.8 + 0.2 * amount})`;
  scramble(root.querySelector('h1'), t, 0.6, 0.8);
  glitch(root.querySelector('h1'), t, 1.4, 0.3, 22);
  reveal(root.querySelector('.tagline'), t, 1.5, 20);
}

function renderTitle(t, root, start) {
  const [codex, pluvy] = root.querySelectorAll('[data-scramble]');
  reveal(root.querySelector('.kicker'), t, start + 0.3, 20);
  scramble(codex, t, start + 0.4, 0.7);
  scramble(pluvy, t, start + 0.7, 0.7);
  glitch(root.querySelector('.accent'), t, start + 1.5, 0.3, 22);
  root.querySelectorAll('.stats span').forEach((stat, index) => reveal(stat, t, start + [1.5, 2, 2.5][index], 20));
  root.querySelectorAll('.stats i').forEach((dot, index) => { dot.style.opacity = progress(t, start + [2, 2.5][index], 0.3); });
}

function renderArms(t, root, start) {
  reveal(root.querySelector('h2'), t, start + 0.3);
  root.querySelectorAll('.arm').forEach((arm, index) => reveal(arm, t, start + [1, 2, 3][index], 60));
}

function terminalLines(t, start) {
  const prompt = (text) => `<span class="prompt">$</span> ${text}`;
  const lines = [prompt(typed(COMMAND, t, start + 0.5))];
  FINDINGS.forEach(([path, rule, message], index) => {
    if (t >= start + 1.75 + index * 0.25) lines.push(`<span class="muted">${path}:</span> <span class="rule">${rule}:</span> ${message}`);
  });
  if (t >= HITS.fail - 0.5) lines.push('<span class="muted">Architecture base: 1 files; 7 findings.</span>');
  if (t >= HITS.fail) lines.push('<span class="fail">✗ exit 1</span>');
  if (t >= HITS.fail + 1) lines.push('<span class="note">↳ 问题交还给 Codex · 第 1 轮</span>');
  if (t >= HITS.pass - 2) lines.push('', prompt(typed(COMMAND, t, HITS.pass - 2)));
  if (t >= HITS.pass - 0.5) lines.push('<span class="muted">Architecture base: 1 files; 0 findings.</span>');
  if (t >= HITS.pass) lines.push('<span class="pass">✓ exit 0</span>');
  return lines;
}

function renderTerminal(t, root, start) {
  reveal(root.querySelector('.window'), t, start + 0.1, 50);
  const term = root.querySelector('#term');
  term.innerHTML = terminalLines(t, start).join('\n');
  glitch(term, t, HITS.fail, 0.3, 14);
}

function setBar(row, value) {
  row.querySelector('.fill').style.width = `${(value / 40) * 100}%`;
  row.querySelector('.value').textContent = `${Math.round(value)} / 40`;
}

function renderViolations(t, root, start) {
  reveal(root.querySelector('h2'), t, start + 0.3);
  const row = (arm) => root.querySelector(`.bar-row[data-arm="${arm}"]`);
  const grow = (value, start) => value * easeOut(progress(t, start + start, 1));
  reveal(row('a'), t, start + 0.9, 20);
  reveal(row('c'), t, start + 1.9, 20);
  reveal(row('b'), t, start + 2.9, 20);
  const sweep = easeInOut(progress(t, HITS.drop - 0.7, 0.7));
  setBar(row('a'), grow(25, 1));
  setBar(row('c'), grow(23, 2));
  setBar(row('b'), grow(21, 3) * (1 - sweep));
  const beam = row('b').querySelector('.beam');
  beam.style.opacity = t >= HITS.drop - 0.8 && t < HITS.drop + 0.2 ? 1 : 0;
  beam.style.left = `${(21 / 40) * 100 * (1 - sweep)}%`;
  const done = t >= HITS.drop;
  const phase = root.querySelector('#b-phase');
  phase.textContent = done ? 'Pluvy 反馈一轮之后：0 / 40' : 'Pluvy 反馈组的第一次答案：21 / 40 不合规';
  phase.style.color = done ? 'var(--acid)' : '';
  reveal(phase, t, start + 3.6, 10);
  glitch(row('b').querySelector('.value'), t, HITS.drop, 0.4, 18);
  reveal(root.querySelector('#hero'), t, HITS.drop, 30, 0.2);
  glitch(root.querySelector('#hero'), t, HITS.drop, 0.4, 30);
}

function renderCorrect(t, root, start) {
  const num = root.querySelector('.num');
  num.textContent = `${Math.round(38 * easeOut(progress(t, start + 0.3, 1)))} / 40`;
  reveal(num, t, start + 0.3, 30);
  reveal(root.querySelector('.label'), t, start + 0.6, 20);
  root.querySelectorAll('.checks p').forEach((check, index) => reveal(check, t, start + 1.5 + index * 0.25, 20));
}

function renderCode(t, root, start) {
  reveal(root.querySelector('h2'), t, start + 0.3);
  reveal(root.querySelector('.finding'), t, start + 0.9, 20);
  reveal(root.querySelector('.code'), t, start + 1.4, 20);
  root.querySelectorAll('.code .del').forEach((line, index) => reveal(line, t, start + 1.7 + index * 0.2, 0));
  root.querySelectorAll('.code .ins').forEach((line, index) => reveal(line, t, start + 2.5 + index * 0.25, 0));
}

function renderEnd(t, root, start) {
  root.querySelector('#end-command').textContent = typed(COMMAND, t, start + 0.3, 20);
  root.querySelector('.caret').style.opacity = Math.floor(t * 2.5) % 2 === 0 ? 1 : 0;
  reveal(root.querySelector('.lede'), t, start + 1.2, 20);
}

function renderOutro(t, root, start) {
  reveal(root.querySelector('.project'), t, start + 0.3, 30);
  reveal(root.querySelector('.repo'), t, start + 1, 20);
  glitch(root.querySelector('.repo'), t, start + 1.5, 0.25, 14);
  reveal(root.querySelector('.company'), t, start + 1.8, 20);
}

const RENDERERS = {
  intro: renderIntro,
  title: renderTitle,
  arms: renderArms,
  terminal: renderTerminal,
  violations: renderViolations,
  correct: renderCorrect,
  code: renderCode,
  end: renderEnd,
  outro: renderOutro,
};

function renderOverlay(t) {
  const wipe = document.getElementById('wipe');
  const boundary = SCENES.slice(1).find((scene) => t >= scene.start && t < scene.start + WIPE);
  wipe.style.opacity = boundary ? 1 : 0;
  if (boundary) wipe.style.transform = `translateX(${easeInOut(progress(t, boundary.start, WIPE)) * 1920}px)`;

  const frame = Math.floor(t * FPS + 1e-6);
  const pad = (value) => String(value).padStart(2, '0');
  const seconds = Math.floor(frame / FPS);
  document.getElementById('timecode').textContent = `T+${pad(Math.floor(seconds / 60))}:${pad(seconds % 60)}:${pad(frame % FPS)}`;
  document.querySelector('.hud').style.opacity = 0.75 + 0.25 * hash(Math.floor(t * 6), 11);
}

window.renderAt = (seconds) => {
  const t = clamp(seconds / DURATION) * DURATION;
  drawBackdrop(document.getElementById('backdrop'), t);
  SCENES.forEach((scene, index) => {
    const root = document.getElementById(scene.id);
    if (applyFrame(root, t, scene, index)) RENDERERS[scene.id](t, root, scene.start);
  });
  renderOverlay(t);
};

window.renderAt(Number(new URLSearchParams(location.search).get('t') ?? 0));
