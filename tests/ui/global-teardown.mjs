// The workers stop their own studios; this only removes what an interrupted worker may have left.
import { cleanupStale } from "./lib/studio.mjs";

export default async function globalTeardown() {
  cleanupStale();
}
