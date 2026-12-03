# Changelog

The current version is in the `VERSION` file. It stays until the owner asks for a new one; changes made in the meantime are
added to the entry of the current version.

## 0.8.0 (pre-release)

First numbered version. Everything built so far:

- **Create:** LTX-2.3 text, image, first/last frame and audio to video, takes and stacks, beat-grid loop detection, gapless loop player.
- **Limit Tester:** measures what the machine can render.
- **Image Studio:** image generation with a job queue.
- **Media Library:** videos, images and audio with categories, tags, ratings and compare; video and music import; SeedVR2 upscaling.
- **Video editor:** timeline with tracks, transitions, effects, curves, titles, free picture placement, proxies and export.
- **Range → Audio → Video:** generate a clip for a timeline range from its own sound.
- **Consistent controls:** buttons, fields and pills follow two heights (34 px regular, 28 px in compact rows); the mode pill in the video details is full size again.

Added since the version number was introduced:

- Video players no longer rebuild themselves right after a take is opened for the first time.
- Players recover after errors and after a stay in another browser tab, and show the thumbnail while loading.
- Hover preview in the Media Library, as in the sidebar.
- The version is shown at the bottom of the sidebar.
- Titles: the size is the height of the text; long text wraps instead of shrinking. S / M / L / XL, dragging a corner on the
  monitor sets the size, and one title's style can be applied to all. Existing titles keep their look.
- Every transition is previewed like the export, and resting on one in the effect list shows it in motion.
