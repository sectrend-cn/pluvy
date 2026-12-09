(() => {
  const FPS = 30;
  const GLYPHS = 'ABCDEFGHJKLMNPQRSTUVWXYZ0123456789#$%&*<>/=+';

  const clamp = (value) => Math.min(1, Math.max(0, value));
  const progress = (t, start, length) => clamp((t - start) / length);
  const easeOut = (value) => 1 - (1 - value) ** 3;
  const easeInOut = (value) => (value < 0.5 ? 4 * value ** 3 : 1 - (-2 * value + 2) ** 3 / 2);

  function hash(a, b = 0) {
    let h = Math.imul(a ^ 0x9e3779b9, 0x85ebca6b) ^ Math.imul(b + 0x632be5ab, 0xc2b2ae35);
    h ^= h >>> 15;
    h = Math.imul(h, 0x2c1b3c6d);
    h ^= h >>> 12;
    return (h >>> 0) / 4294967296;
  }

  function scramble(element, t, start, length) {
    const text = element.dataset.scramble;
    const frame = Math.floor(t * FPS);
    const solved = Math.floor(easeOut(progress(t, start, length)) * text.length);
    let out = '';
    for (let index = 0; index < text.length; index += 1) {
      const char = text[index];
      if (index < solved || char === ' ') out += char;
      else if (t < start) out += ' ';
      else out += GLYPHS[Math.floor(hash(frame, index) * GLYPHS.length)];
    }
    element.textContent = out;
  }

  function reveal(element, t, start, rise = 40, length = 0.6) {
    const amount = easeOut(progress(t, start, length));
    element.style.opacity = amount;
    element.style.transform = `translateY(${(1 - amount) * rise}px)`;
    return amount;
  }

  function glitch(element, t, start, length = 0.35, strength = 14) {
    const active = t >= start && t < start + length;
    if (!active) {
      element.style.textShadow = '';
      element.style.translate = '';
      return;
    }
    const frame = Math.floor(t * FPS);
    const shift = (hash(frame, 7) - 0.5) * strength;
    element.style.textShadow = `${shift}px 0 rgba(255, 60, 90, 0.85), ${-shift}px 0 rgba(60, 220, 255, 0.85)`;
    element.style.translate = `${(hash(frame, 3) - 0.5) * strength * 0.6}px 0`;
  }

  function typed(text, t, start, cps = 26) {
    const count = Math.max(0, Math.floor((t - start) * cps));
    return text.slice(0, count);
  }

  function drawBackdrop(canvas, t) {
    const ctx = canvas.getContext('2d');
    const { width, height } = canvas;
    const glow = ctx.createRadialGradient(width / 2, height * 0.42, 80, width / 2, height * 0.5, width * 0.75);
    glow.addColorStop(0, '#1a2117');
    glow.addColorStop(1, '#080a08');
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, width, height);

    const horizon = height * 0.62;
    const vanishX = width / 2;
    ctx.lineWidth = 1.5;
    for (let index = -24; index <= 24; index += 1) {
      const x = vanishX + index * 120;
      const alpha = 0.16 * (1 - Math.abs(index) / 26);
      ctx.strokeStyle = `rgba(189, 238, 99, ${alpha})`;
      ctx.beginPath();
      ctx.moveTo(vanishX + index * 6, horizon);
      ctx.lineTo(x * 1.0 + (x - vanishX) * 2.2, height);
      ctx.stroke();
    }
    const scroll = (t * 0.35) % 1;
    for (let index = 0; index < 14; index += 1) {
      const depth = (index + scroll) / 14;
      const y = horizon + (height - horizon) * depth ** 2.4;
      ctx.strokeStyle = `rgba(189, 238, 99, ${0.05 + depth * 0.16})`;
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(width, y);
      ctx.stroke();
    }
    const fade = ctx.createLinearGradient(0, horizon - 120, 0, horizon + 160);
    fade.addColorStop(0, 'rgba(8, 10, 8, 0)');
    fade.addColorStop(0.45, 'rgba(8, 10, 8, 0.85)');
    fade.addColorStop(1, 'rgba(8, 10, 8, 0)');
    ctx.fillStyle = fade;
    ctx.fillRect(0, horizon - 120, width, 280);

    for (let index = 0; index < 90; index += 1) {
      const x = hash(index, 1) * width;
      const drift = (hash(index, 2) * height - t * (8 + hash(index, 3) * 22)) % height;
      const y = drift < 0 ? drift + height : drift;
      const twinkle = 0.25 + 0.75 * Math.abs(Math.sin(t * (0.6 + hash(index, 4)) + index));
      ctx.fillStyle = `rgba(189, 238, 99, ${0.22 * twinkle})`;
      ctx.fillRect(x, y * 0.6, 2, 2);
    }

    const vignette = ctx.createRadialGradient(width / 2, height / 2, height * 0.35, width / 2, height / 2, width * 0.72);
    vignette.addColorStop(0, 'rgba(0, 0, 0, 0)');
    vignette.addColorStop(1, 'rgba(0, 0, 0, 0.7)');
    ctx.fillStyle = vignette;
    ctx.fillRect(0, 0, width, height);
  }

  window.fx = { FPS, clamp, progress, easeOut, easeInOut, hash, scramble, reveal, glitch, typed, drawBackdrop };
})();
