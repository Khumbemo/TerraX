/**
 * Phones show TerraX as a computer does, and always in landscape, however the phone is held.
 *
 * TerraX runs in a frame as wide as a small computer screen, scaled down to the phone. While the screen is upright the
 * frame is turned; the first tap also fills the screen and holds it in landscape, where the browser can (Android). It
 * is a frame because the browser then gives the app its size and its touches in the app's own directions: when the page
 * itself was turned, the map moved sideways under the finger.
 */

/** The narrowest width at which the side panels stand beside the map (index.css) is 1201 px. */
const WIDTH = 1216;
const FRAME = 'landscape';

type LockableOrientation = ScreenOrientation & {
  lock?: (to: 'landscape') => Promise<void>;
};

/** A touch screen whose short side is a phone's, outside the frame made here. */
export function isPhone() {
  return (
    window.frameElement?.id !== FRAME &&
    window.matchMedia('(pointer: coarse)').matches &&
    Math.min(screen.width, screen.height) < 600
  );
}

export function showLandscape() {
  const box = document.createElement('div');
  box.className = 'landscape-box';
  const frame = document.createElement('iframe');
  frame.id = FRAME;
  frame.title = 'TerraX';
  frame.allow = 'fullscreen; geolocation; clipboard-write';
  frame.src = window.location.href; // with what a link from an e-mail or a sign-in brings along
  if (window.location.search)
    window.history.replaceState(
      null,
      '',
      window.location.pathname + window.location.hash,
    ); // a token must not stay here

  let upright = false;
  const fit = () => {
    const w = box.clientWidth;
    const h = box.clientHeight;
    if (!w || !h) return;
    upright = h > w;
    const scale = Math.max(w, h) / WIDTH;
    frame.style.width = `${WIDTH}px`;
    frame.style.height = `${Math.min(w, h) / scale}px`;
    frame.style.transform = upright
      ? `translateX(${w}px) rotate(90deg) scale(${scale})`
      : `scale(${scale})`;
  };

  let asked = false;
  const hold = async () => {
    // Asked again only while the phone is upright: whoever left the full screen in landscape keeps the browser's bars.
    if (document.fullscreenElement || (asked && !upright)) return;
    const orientation = screen.orientation as LockableOrientation | undefined;
    if (!orientation?.lock || !document.documentElement.requestFullscreen)
      return;
    asked = true;
    try {
      await document.documentElement.requestFullscreen({
        navigationUI: 'hide',
      });
      await orientation.lock('landscape');
    } catch {
      // Not allowed here: the turned frame shows landscape all the same.
    }
  };
  frame.addEventListener('load', () =>
    frame.contentWindow?.addEventListener('click', () => void hold()),
  );

  box.append(frame);
  document.body.append(box);
  new ResizeObserver(fit).observe(box);
  fit();
}
