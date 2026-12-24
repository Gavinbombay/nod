import { BrowserActionError, type BrowserViewFrame, type Computer } from '../ports/computer.ts';

function unavailable(): never {
  throw new BrowserActionError(
    'browser_start_failed',
    'Container browser is disabled in dockerless mode (set NOD_BROWSER_MODE=docker to enable).',
  );
}

export function createDisabledBrowserComputer(): Computer {
  return {
    async act() {
      unavailable();
    },
    async download() {
      unavailable();
    },
    async upload() {
      unavailable();
    },
    async screenshot() {
      return null;
    },
    async control() {
      unavailable();
    },
    async *view(): AsyncIterable<BrowserViewFrame> {},
    screenStatus() {
      return { state: 'unavailable' };
    },
    async injectCredentials() {
      unavailable();
    },
    async fillCard() {
      unavailable();
    },
    async cardDestinations() {
      unavailable();
    },
    async checkoutImage() {
      unavailable();
    },
    async currentPage() {
      unavailable();
    },
    async hold() {},
    async close() {},
    async clear() {},
    async discard() {},
    async dispose() {},
  };
}
