// Tablet-only helpers for the Fire tablet copy (#7132, asg 18244). None of this runs in the
// desk app: it is imported for its side effects and does nothing unless MODE === 'web'.
//   - one copy: a newer tutor tab tells older ones to close, so launches don't pile up tabs;
//   - the screen stays on while the tutor is open (playing keys isn't touching the screen);
//   - full screen on the first tap, hiding Chrome's tabs and Android's bottom bar;
//   - a plain banner while the piano's USB cable is in: on the Fire tablet the USB MIDI link
//     hangs on the first note, so the tablet talks to the piano over Bluetooth only.
import { WebMidi } from 'webmidi';

/** The FP-30X as it shows over USB. Over Bluetooth it is "FP-30X MIDI". */
export function isTabletUsbPiano(name: string | undefined): boolean {
  return import.meta.env.MODE === 'web' && /Roland Digital Piano/i.test(name ?? '');
}

/** #8256: the FP-30X over Bluetooth ("FP-30X MIDI"): the tablet listens to it before anything else. */
export function isTabletPiano(name: string | undefined): boolean {
  return import.meta.env.MODE === 'web' && /FP-30X|Roland/i.test(name ?? '') && !isTabletUsbPiano(name);
}

/** WebMidi.js opens every input itself; shut the USB piano's port so its notes never arrive. */
export function closeTabletUsbInputs(): void {
  for (const i of WebMidi.inputs) if (isTabletUsbPiano(i.name)) void i.close();
}

/** The piano's USB link is in (or Web MIDI isn't up yet, so it can't be ruled out). Keeps Web Audio off. */
export function tabletUsbPianoPresent(): boolean {
  return !WebMidi.enabled || WebMidi.inputs.some((i) => isTabletUsbPiano(i.name)) || WebMidi.outputs.some((o) => isTabletUsbPiano(o.name));
}

function oneCopy(): void {
  try {
    const me = `${Date.now()}-${Math.random()}`;
    const ch = new BroadcastChannel('miditutor-tablet');
    ch.onmessage = (e) => {
      if (e.data?.hello && e.data.hello !== me) {
        // A newer copy opened. Close; if Chrome won't let us, let go of the piano and say so.
        if (WebMidi.enabled) void WebMidi.disable();
        window.close();
        document.body.innerHTML =
          '<p style="font-size:28px;padding:40px;text-align:center">This copy of the tutor is closed. ' +
          'Use the newer one (tap the tab button at the top, or tap Piano Tutor again).</p>';
      }
    };
    ch.postMessage({ hello: me });
  } catch (err) {
    console.warn('[web] one-copy check unavailable:', err);
  }
}

let lock: { released: boolean } | null = null;
async function keepAwake(): Promise<void> {
  if (document.visibilityState !== 'visible' || (lock && !lock.released)) return;
  try {
    const wl = (navigator as Navigator & { wakeLock?: { request(t: 'screen'): Promise<{ released: boolean }> } }).wakeLock;
    if (wl) lock = await wl.request('screen');
  } catch (err) {
    console.warn('[web] screen wake lock refused:', err);
  }
}

function goFullScreen(): void {
  void keepAwake(); // some builds only grant the lock after a tap
  if (document.fullscreenElement) return;
  document.documentElement
    .requestFullscreen?.({ navigationUI: 'hide' })
    ?.catch((err) => console.warn('[web] full screen refused:', err));
}

function fullScreenButton(): void {
  const b = document.createElement('button');
  b.id = 'tablet-fullscreen';
  b.textContent = '⛶ Full screen';
  b.style.cssText =
    'position:fixed;right:8px;bottom:8px;z-index:9999;padding:8px 14px;font-size:16px;' +
    'border-radius:8px;border:1px solid #888;background:#fff;opacity:.85';
  b.onclick = (e) => {
    e.stopPropagation();
    goFullScreen();
  };
  const sync = () => (b.style.display = document.fullscreenElement ? 'none' : 'block');
  document.addEventListener('fullscreenchange', sync);
  sync();
  document.body.appendChild(b);
}

function usbBanner(): void {
  const div = document.createElement('div');
  div.id = 'tablet-usb-banner';
  div.textContent =
    "Please unplug the USB cable between the tablet and the piano. The tablet hears the piano over Bluetooth; the cable makes it freeze.";
  div.style.cssText =
    'position:fixed;left:0;right:0;top:0;z-index:10000;padding:18px;font-size:22px;' +
    'background:#b00020;color:#fff;text-align:center;display:none;pointer-events:none';
  document.body.appendChild(div);
  const check = () => {
    const usb = WebMidi.enabled && WebMidi.inputs.some((i) => isTabletUsbPiano(i.name));
    div.style.display = usb ? 'block' : 'none';
  };
  setInterval(check, 2000);
  check();
}

// #8256: the app is exactly as tall as what can be seen. 100vh on the Fire's Chrome is the tall
// viewport (as if the address bar were hidden), so in full screen the page scrolled a little, and with
// the on-screen keyboard up it covered the top dropdowns. visualViewport is the part on screen now.
function fitViewport(): void {
  const vv = window.visualViewport;
  const fit = () => {
    const h = Math.round(vv?.height ?? window.innerHeight);
    document.documentElement.style.setProperty('--app-h', `${h}px`);
    if (vv && vv.offsetTop) window.scrollTo(0, 0); // the keyboard can push the page up: put it back
  };
  document.documentElement.style.overflow = 'hidden';
  vv?.addEventListener('resize', fit);
  window.addEventListener('resize', fit);
  document.addEventListener('fullscreenchange', () => {
    fit();
    setTimeout(fit, 300); // Chrome reports the final size a moment after the switch
  });
  fit();
}

// #8301: the Piano Tutor icon now brings the open tab forward instead of opening a new one, so a
// deploy (new index.html + pieces.js) would go unseen. stamp.js names the build on disk; when the tab
// comes back into view and that is not the build this page loaded, reload.
type StampWindow = Window & { __TUTOR_WEB__?: { builtAt?: string }; __TUTOR_STAMP__?: string };
function reloadWhenRedeployed(): void {
  const w = window as StampWindow;
  const loaded = w.__TUTOR_WEB__?.builtAt;
  if (!loaded) return;
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') return;
    const s = document.createElement('script');
    s.src = `stamp.js?${Date.now()}`; // a fresh read of the file, not a cached one
    s.onload = () => {
      s.remove();
      if (w.__TUTOR_STAMP__ && w.__TUTOR_STAMP__ !== loaded) {
        console.info(`[web] newer tutor on disk (${w.__TUTOR_STAMP__}), reloading`);
        location.reload();
      }
    };
    s.onerror = () => s.remove(); // an older deploy has no stamp.js: keep going
    document.head.appendChild(s);
  });
}

function install(): void {
  fitViewport();
  oneCopy();
  reloadWhenRedeployed();
  void keepAwake();
  document.addEventListener('visibilitychange', () => void keepAwake());
  // 'click', not 'pointerdown': Chrome only counts a finger tap as a user gesture on release.
  document.addEventListener('click', goFullScreen, { capture: true });
  const ready = () => {
    fullScreenButton();
    usbBanner();
  };
  if (document.body) ready();
  else document.addEventListener('DOMContentLoaded', ready);
}

if (import.meta.env.MODE === 'web') install();
