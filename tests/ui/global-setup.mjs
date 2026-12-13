// Once per run: clear copies left by an aborted earlier run and make the test media (cached between runs).
import { cleanupStale, tools } from "./lib/studio.mjs";
import { ensureMedia } from "./lib/media.mjs";

export default async function globalSetup() {
  tools();                       // fails early with a clear message when Python is not set up
  cleanupStale();
  ensureMedia();
}
