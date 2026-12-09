const DURATION = 30;
const FADE = 0.5;

const SCENES = [
  { id: 'title', start: 0, end: 4 },
  { id: 'arms', start: 4, end: 9.5 },
  { id: 'violations', start: 9.5, end: 17.5 },
  { id: 'correct', start: 17.5, end: 22.5 },
  { id: 'code', start: 22.5, end: 27.5 },
  { id: 'end', start: 27.5, end: 30 },
];

const clamp = (value) => Math.min(1, Math.max(0, value));
const progress = (t, start, length) => clamp((t - start) / length);
const easeOut = (value) => 1 - (1 - value) ** 3;

function sceneOpacity(t, scene, index) {
  const fadeIn = index === 0 ? progress(t, scene.start, FADE * 1.6) : progress(t, scene.start, FADE);
  const last = index === SCENES.length - 1;
  const fadeOut = 1 - progress(t, scene.end - (last ? FADE * 1.6 : FADE), last ? FADE * 1.6 : FADE);
  return Math.min(fadeIn, fadeOut);
}

function reveal(element, t, start, rise = 40) {
  const amount = easeOut(progress(t, start, 0.6));
  element.style.opacity = amount;
  element.style.transform = `translateY(${(1 - amount) * rise}px)`;
}

function renderTitle(t, root) {
  reveal(root.querySelector('.kicker'), t, 0.2);
  reveal(root.querySelector('h1'), t, 0.5);
  reveal(root.querySelector('.lede'), t, 1.3);
}

function renderArms(t, root, start) {
  reveal(root.querySelector('h2'), t, start + 0.2);
  root.querySelectorAll('.arm').forEach((arm, index) => reveal(arm, t, start + 0.9 + index * 0.7));
}

function renderBars(t, root, start, calloutAt) {
  reveal(root.querySelector('h2'), t, start + 0.2);
  const max = Number(root.querySelector('.bars').dataset.max);
  root.querySelectorAll('.bar-row').forEach((row, index) => {
    const rowStart = start + 0.9 + index * 0.45;
    reveal(row, t, rowStart, 20);
    const value = Number(row.dataset.value);
    const grown = easeOut(progress(t, rowStart + 0.2, 1.4));
    row.querySelector('.fill').style.width = `${(value / max) * 100 * grown}%`;
    row.querySelector('.value').textContent = `${Math.round(value * grown)} / ${max}`;
  });
  reveal(root.querySelector('.callout'), t, start + calloutAt);
}

function renderCode(t, root, start) {
  reveal(root.querySelector('h2'), t, start + 0.2);
  reveal(root.querySelector('#finding'), t, start + 0.8, 20);
  reveal(root.querySelector('.ctx'), t, start + 1.4, 0);
  ['#del1', '#del2'].forEach((id, index) => reveal(root.querySelector(id), t, start + 1.7 + index * 0.2, 0));
  ['#ins1', '#ins2'].forEach((id, index) => reveal(root.querySelector(id), t, start + 2.5 + index * 0.2, 0));
  reveal(root.querySelector('#code-note'), t, start + 3.2, 0);
}

function renderEnd(t, root, start) {
  reveal(root.querySelector('.command'), t, start + 0.1);
  reveal(root.querySelector('.lede'), t, start + 0.5);
  reveal(root.querySelector('.url'), t, start + 0.8);
}

window.renderAt = (seconds) => {
  const t = ((seconds % DURATION) + DURATION) % DURATION;
  SCENES.forEach((scene, index) => {
    const root = document.getElementById(scene.id);
    root.style.opacity = sceneOpacity(t, scene, index);
    if (scene.id === 'title') renderTitle(t, root);
    if (scene.id === 'arms') renderArms(t, root, scene.start);
    if (scene.id === 'violations') renderBars(t, root, scene.start, 3.8);
    if (scene.id === 'correct') renderBars(t, root, scene.start, 2.8);
    if (scene.id === 'code') renderCode(t, root, scene.start);
    if (scene.id === 'end') renderEnd(t, root, scene.start);
  });
};

window.sceneDuration = DURATION;
window.renderAt(new URLSearchParams(location.search).has('t') ? Number(new URLSearchParams(location.search).get('t')) : 0);

if (!new URLSearchParams(location.search).has('t') && !navigator.webdriver) {
  const origin = performance.now();
  const tick = (now) => {
    window.renderAt((now - origin) / 1000);
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}
