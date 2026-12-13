// Broadcast state loader for the docich-owned shared overlay service.
// docich owns the canonical state builder (overlays/direct_broadcast_overlay_state.mjs);
// the soviet_now-era self-contained builder stays as a fail-open fallback so a
// partially deployed checkout still renders the sidebar.
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { buildDirectBroadcastOverlayState as legacyStateBuilder } from './direct_broadcast_overlay_legacy.mjs';

const OVERLAY_DIR = path.dirname(fileURLToPath(import.meta.url));
const STATE_ROUTE = '/__soren_overlay/broadcast/state';

export async function loadBroadcastStateBuilder() {
  const candidate = path.resolve(OVERLAY_DIR, 'direct_broadcast_overlay_state.mjs');
  try {
    const module = await import(pathToFileURL(candidate).href);
    if (module.DIRECT_BROADCAST_STATE_ROUTE !== STATE_ROUTE
        || module.DIRECT_BROADCAST_VERSION !== 1
        || typeof module.buildDirectBroadcastOverlayState !== 'function') {
      throw new Error('docich broadcast-state contract mismatch');
    }
    return module.buildDirectBroadcastOverlayState;
  } catch {
    // A damaged canonical module must not break the service; the established
    // local builder keeps the sidebar alive.
  }
  return legacyStateBuilder;
}
