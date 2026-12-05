/**
 * The size of the window the app is drawn in: the browser's window, less
 * the strip across its top on a preview of a pull request (`PreviewBanner`),
 * below which the shell and the map start. Everything that sizes or frames
 * the map, the sheet or the stage asks here rather than reading
 * `window.innerHeight`, so the strip is taken off in one place.
 *
 * The chooser is placed against the browser's window itself, so it keeps to
 * `window.innerWidth` and `window.innerHeight`.
 */
export function appViewport(): { width: number; height: number } {
  const banner = document.querySelector<HTMLElement>(".fc-preview");
  return { width: window.innerWidth, height: window.innerHeight - (banner?.offsetHeight ?? 0) };
}
