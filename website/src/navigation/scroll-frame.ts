/** Runs the updates once now and then at most once per animation frame on scroll and resize. */
export function runOnScrollFrame(updates: Array<() => void>): void {
  let frameRequested = false;
  const update = (): void => {
    frameRequested = false;
    updates.forEach((run) => run());
  };
  const requestUpdate = (): void => {
    if (frameRequested) return;
    frameRequested = true;
    requestAnimationFrame(update);
  };
  window.addEventListener('scroll', requestUpdate, { passive: true });
  window.addEventListener('resize', requestUpdate);
  update();
}
