const { FPS, clamp, progress, easeOut, easeInOut, hash, scramble, reveal, glitch, typed, drawBackdrop } = window.fx;

const DURATION = 37.5;
const WIPE = 0.5;
const SCENES = [
  { id: 'title', start: 0, end: 4.5 },
  { id: 'arms', start: 4.5, end: 9.5 },
  { id: 'terminal', start: 9.5, end: 18 },
  { id: 'violations', start: 18, end: 26 },
  { id: 'correct', start: 26, end: 30 },
  { id: 'code', start: 30, end: 34 },
  { id: 'end', start: 34, end: DURATION },
];

const FINDINGS = [
  ['func.py:9:1', 'size.complexity', 'Function complexity is 14; maximum is 10'],
  ['func.py:9:1', 'type.signature', 'Declare concrete interface types: n, root, return'],
  ['func.py:53:1', 'size.lines', 'Function lines is 64; maximum is 50'],
  ['func.py:93:5', 'type.signature', 'Declare concrete interface types: limit, excluded, include_three, return'],
  ['func.py:98:5', 'size.complexity', 'Function complexity is 12; maximum is 10'],
  ['func.py:98:5', 'size.nesting', 'Function nesting is 4; maximum is 3'],
  ['func.py:98:5', 'type.signature', 'Declare concrete interface types: limit, start, return'],
];
const COMMAND = 'pluvy --base HEAD';
const params = new URLSearchParams(location.search);
const AGENT_VARIANT = params.get('variant') === 'agent';
const AGENT_NAME = AGENT_VARIANT ? 'the agent' : 'Codex';

if (AGENT_VARIANT) {
  for (const element of document.querySelectorAll('[data-agent-text]')) {
    if (element.dataset.scramble) element.dataset.scramble = element.dataset.agentText;
    else element.textContent = element.dataset.agentText;
  }
}

const escapeHtml = (text) => text.replace(/&/g, '&amp;').replace(/</g, '&lt;');

function sceneFrame(t, scene, index) {
  const first = index === 0;
  const last = index === SCENES.length - 1;
  const opacity = first ? progress(t, 0, 0.8) : last ? 1 - progress(t, DURATION - 0.9, 0.9) : 1;
  const enter = first ? 1 : easeInOut(progress(t, scene.start, WIPE));
  const leave = last ? 0 : easeInOut(progress(t, scene.end, WIPE));
  const visible = t >= scene.start && t < scene.end + (last ? 0 : WIPE);
  return { visible, opacity, enter, leave };
}

function applyFrame(root, frame, t, scene) {
  if (!frame.visible) {
    root.style.opacity = 0;
    return;
  }
  const push = 1 + 0.035 * easeOut(progress(t, scene.start, scene.end - scene.start));
  root.style.opacity = frame.opacity;
  root.style.clipPath = `inset(0 ${(1 - frame.enter) * 100}% 0 ${frame.leave * 100}%)`;
  root.style.transform = `scale(${push})`;
}

function renderWipe(t) {
  const wipe = document.getElementById('wipe');
  const boundary = SCENES.slice(1).find((scene) => t >= scene.start && t < scene.start + WIPE);
  if (!boundary) {
    wipe.style.opacity = 0;
    return;
  }
  const position = easeInOut(progress(t, boundary.start, WIPE));
  wipe.style.opacity = 1;
  wipe.style.transform = `translateX(${position * 1920}px)`;
}

function renderTitle(t, root) {
  const [kicker, agent, pluvy, ...stats] = root.querySelectorAll('[data-scramble]');
  scramble(kicker, t, 0.3, 0.9);
  scramble(agent, t, 0.6, 1.0);
  scramble(pluvy, t, 1.0, 1.0);
  stats.forEach((element, index) => scramble(element, t, 1.8 + index * 0.25, 0.7));
  root.querySelectorAll('.stats i').forEach((dot, index) => { dot.style.opacity = progress(t, 2.0 + index * 0.25, 0.3); });
  glitch(root.querySelector('.accent'), t, 2.2, 0.3, 22);
}

function renderArms(t, root, start) {
  reveal(root.querySelector('h2'), t, start + 0.4);
  root.querySelectorAll('.arm').forEach((arm, index) => reveal(arm, t, start + 1.0 + index * 0.5, 60));
}

function terminalLines(t, start) {
  const lines = [];
  const prompt = (text) => `<span class="prompt">$</span> ${escapeHtml(text)}`;
  lines.push(prompt(typed(COMMAND, t, start + 0.3)));
  FINDINGS.forEach(([path, rule, message], index) => {
    if (t >= start + 1.3 + index * 0.13) lines.push(`<span class="muted">${path}:</span> <span class="rule">${rule}:</span> ${escapeHtml(message)}`);
  });
  if (t >= start + 2.4) lines.push('<span class="muted">Architecture base: 1 files; 7 findings.</span>');
  if (t >= start + 2.8) lines.push('<span class="fail">✗ exit 1</span>');
  if (t >= start + 3.6) lines.push(`<span class="note">↳ findings sent back to ${AGENT_NAME} · round 1</span>`);
  if (t >= start + 4.6) lines.push('', prompt(typed(COMMAND, t, start + 4.6)));
  if (t >= start + 5.6) lines.push('<span class="muted">Architecture base: 1 files; 0 findings.</span>');
  if (t >= start + 6.0) lines.push('<span class="pass">✓ exit 0</span>');
  return lines;
}

function renderTerminal(t, root, start) {
  reveal(root.querySelector('.window'), t, start + 0.1, 50);
  const term = root.querySelector('#term');
  term.innerHTML = terminalLines(t, start).join('\n');
  glitch(term, t, start + 2.8, 0.25, 10);
}

function setBar(row, value, max) {
  row.querySelector('.fill').style.width = `${(value / max) * 100}%`;
  row.querySelector('.value').textContent = `${Math.round(value)} / ${max}`;
}

function renderViolations(t, root, start) {
  reveal(root.querySelector('h2'), t, start + 0.3);
  const rows = Object.fromEntries([...root.querySelectorAll('.bar-row')].map((row) => [row.dataset.arm, row]));
  ['a', 'c', 'b'].forEach((arm, index) => reveal(rows[arm], t, start + 0.6 + index * 0.3, 20));
  setBar(rows.a, 25 * easeOut(progress(t, start + 0.9, 1.2)), 40);
  setBar(rows.c, 23 * easeOut(progress(t, start + 1.2, 1.2)), 40);
  const sweep = easeInOut(progress(t, start + 3.4, 0.9));
  const firstAnswer = 21 * easeOut(progress(t, start + 1.5, 1.2));
  const b = firstAnswer * (1 - sweep);
  setBar(rows.b, b, 40);
  const beam = rows.b.querySelector('.beam');
  beam.style.opacity = t >= start + 3.3 && t < start + 4.5 ? 1 : 0;
  beam.style.left = `${(21 / 40) * 100 * (1 - sweep)}%`;
  const phase = root.querySelector('#b-phase');
  const done = t >= start + 4.3;
  phase.textContent = done ? 'ARM B · after one round of Pluvy feedback: 0 / 40' : 'ARM B · first answers failing: 21 / 40';
  phase.style.color = done ? 'var(--acid)' : '';
  reveal(phase, t, start + 2.2, 10);
  glitch(rows.b.querySelector('.value'), t, start + 4.3, 0.3, 18);
  reveal(root.querySelector('#hero'), t, start + 4.6, 30);
  glitch(root.querySelector('#hero'), t, start + 4.6, 0.3, 26);
}

function renderCorrect(t, root, start) {
  const count = Math.round(38 * easeOut(progress(t, start + 0.3, 1.0)));
  const num = root.querySelector('.num');
  num.textContent = `${count} / 40`;
  reveal(num, t, start + 0.2, 30);
  reveal(root.querySelector('.label'), t, start + 0.8, 20);
  root.querySelectorAll('.checks p').forEach((check, index) => reveal(check, t, start + 1.3 + index * 0.25, 20));
  reveal(root.querySelector('.callout'), t, start + 2.3, 10);
}

function renderCode(t, root, start) {
  reveal(root.querySelector('h2'), t, start + 0.3);
  reveal(root.querySelector('.finding'), t, start + 0.8, 20);
  glitch(root.querySelector('.finding'), t, start + 0.8, 0.25, 10);
  reveal(root.querySelector('.code'), t, start + 1.3, 20);
  root.querySelectorAll('.code .del').forEach((line, index) => reveal(line, t, start + 1.6 + index * 0.2, 0));
  root.querySelectorAll('.code .ins').forEach((line, index) => reveal(line, t, start + 2.3 + index * 0.2, 0));
}

function renderEnd(t, root, start) {
  root.querySelector('#end-command').textContent = typed(COMMAND, t, start + 0.3, 22);
  root.querySelector('.caret').style.opacity = Math.floor(t * 2.5) % 2 === 0 ? 1 : 0;
  reveal(root.querySelector('.lede'), t, start + 1.4, 20);
  reveal(root.querySelector('.url'), t, start + 1.9, 10);
}

const RENDERERS = {
  title: renderTitle,
  arms: renderArms,
  terminal: renderTerminal,
  violations: renderViolations,
  correct: renderCorrect,
  code: renderCode,
  end: renderEnd,
};

function renderHud(t) {
  const frame = Math.floor(t * FPS);
  const seconds = Math.floor(t);
  const fraction = String(frame % FPS).padStart(2, '0');
  document.getElementById('timecode').textContent = `T+00:${String(seconds).padStart(2, '0')}:${fraction} · FRAME ${String(frame).padStart(4, '0')}`;
  document.querySelector('.hud').style.opacity = 0.75 + 0.25 * hash(Math.floor(t * 6), 11);
}

window.renderAt = (seconds) => {
  const t = clamp(((seconds % DURATION) + DURATION) % DURATION / DURATION) * DURATION;
  drawBackdrop(document.getElementById('backdrop'), t);
  SCENES.forEach((scene, index) => {
    const root = document.getElementById(scene.id);
    const frame = sceneFrame(t, scene, index);
    applyFrame(root, frame, t, scene);
    if (frame.visible) RENDERERS[scene.id](t, root, scene.start);
  });
  renderWipe(t);
  renderHud(t);
};

window.sceneDuration = DURATION;
window.posterTime = 23.4;

window.renderAt(params.has('t') ? Number(params.get('t')) : 0);
if (!params.has('t') && !navigator.webdriver) {
  const origin = performance.now();
  const tick = (now) => {
    window.renderAt((now - origin) / 1000);
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}
