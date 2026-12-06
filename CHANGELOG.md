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
- Pose control with OpenPose skeletons: a pose editor (presets, hands, several figures, keyframes, saved poses, tracing,
  reading pose pictures, OpenPose JSON, pose detection from photos), for videos through the LTX-2.3 union-control IC-LoRA
  (pose, pose picture or motion taken from a video) and for images as an extra FLUX.2 Klein reference picture.
  Not together with 2-stage upscale or video continuation; motion and photo detection read one person.
- Starting the studio is sturdier: `.env` is read correctly however it was saved (UTF-16, spaces around `=`, inline comments),
  a second start only opens the running studio, a busy port is explained, the browser opens once the studio answers, and a
  broken Python leads to the installer. Re-run the installer once to get the new `start_video_studio.bat`.
- Installer hardening: it notices emptied package folders, deleted package files and damaged or cut-off model files, repairs
  CPU-only PyTorch, doubled ONNX Runtime and outdated requirements, resumes downloads only when that is safe, and keeps
  user config files intact whatever encoding they use.
- Pose control: a “Head” switch leaves out nose, eyes, ears and face points (editor and motion from video). In
  Audio → Video the expression and lips then follow the sound while the arms keep following the pose.
- Pose control: guidance “Keyframes only” puts a single pose picture at each keyframe, with a “Legs” switch; the legs are
  freer then (dance, music), the arms hit less exactly, and it is not suited to speech. Measurements and everything
  tried: `docs/pose-steuerung.md`.
- Pose control: guidance “Hand tracks” (optional Motion Track Control IC-LoRA) drives only the wrists along the keyframes;
  with music the legs clearly move along and the arms mostly hit.
- Origin and links everywhere: the video details show every keyframe, start and end image, pose and sound in time order
  (click jumps there); videos, images and audio have an "Origin" card ("Made from" / "Used in"); right-clicking any picture
  offers "Show in media library", "Show in Image Studio", "Show source video" and the rest of its history, with a way back.
- Video editor: "Overview" shows the whole project as a tree (tracks, clips, their material and its predecessors).
- Pose editor: "Show all" and "Fit figure", resolution fields with presets (also applied to the form), a movable underlay.
- Tooltips filled in across the app.
- The installer warns before its page is closed while unfinished, and ends together with the page.
- Beat grid in the editor that follows live recordings: songs are analysed into anchors (tempo steps and drift; steady songs
  get one constant grid), the ruler shows bar.beat with graded lines and tempo / meter flags, snapping at a chosen resolution
  (bar to 1/16, triplets), Q quantizes selected clips. A grid editor (G) sets and drags anchors onto transients, locks them,
  changes tempo per section (×2, ÷2, typed, tap), downbeat, meter, inserts or removes beats, re-analyses a section and plays
  a metronome click. Grids belong to the song and are shared by every project; a project can also have a free grid.
- Own export start / end markers (Shift+I / Shift+O, draggable flags on the ruler) replace "range only".
- Several clips in one picture (split screen, quarters, picture in picture): clips can be cropped (edge by edge, animated)
  and rotated (animated) - on the monitor with edge grips (hold C or the crop button) and a round rotate grip, or as numbers
  in the inspector (drag a field's name to change it). Snapping also catches the other pictures, thirds and a project gap;
  "Fill cell" puts a clip into a half, quarter or third; several pictures can be aligned and distributed. In / out effects
  of a moved or scaled clip now run inside its own frame, and motion presets (fly in / out, zoom, pop) add ordinary keyframes.
- Tiles can have rounded corners, a border (inside, in any colour) and a soft drop shadow, set in the inspector. The shadow
  falls the same way on screen even when the tile is turned.
- No more paths of the developer's machine in the app: the Image Studio finds its Python only through `STUDIO_FLUX_PYTHON`
  (a venv folder works too), the HuggingFace cache through `HF_HOME` / `MODEL_SEARCH_PATHS`, ffmpeg through the current
  user's winget folder. New `.env` key `FACESWAP_MODEL_DIRS` for face swap, restore and upscale models from an
  A1111 / Forge "models" folder or the insightface models, and `MUSIC_STUDIO_DB` for the music import. The unused keys
  `STUDIO_HOST` and `STUDIO_*_DIR` (except `STUDIO_OUTPUT_DIR`) are dropped from `.env` on the next installer run.
- When the GPU cannot be read, the size advisor plans for a small card instead of a fixed 24 GB.
- Texts no longer use dashes as punctuation.
- Installer: on a fresh install the Gemma 3 text encoder is preselected like the main checkpoint (without it nothing
  renders), and another Gemma quantisation in `text_encoders` counts as found. Installing into a new ComfyUI folder shows
  where it goes instead of an error, models without a download source say which folder they belong in, the summary shows
  translated values, long paths wrap, and the remaining English labels, badges and folder dialogs are translated.
- Face swap, restore and upscale models are also found in ComfyUI's own `models` folder, where the installer places them.
- Tooltips for the prompt field, the grid source in the editor and the scale field of "Match format to picture"; the
  sidebar footer wraps instead of being cut off; mode names are the same everywhere ("First + Last").
- The unused legacy `index.html` in the project root is removed.
- Security: the studio only answers its own pages. Requests from other web pages (Origin) and through foreign host
  names (DNS rebinding) are refused; before, any open web page could delete library items or start ComfyUI with its own
  arguments. Scripts on the same machine work as before.
- The automatic cleanup in ComfyUI's `input` folder only removes the studio's own helper files (exact names), not the
  user's files that happen to start with `pose_`, `motion_` and the like; the studio's `cont_` and `up_` copies are
  cleaned up too now. Files the studio reuses count as used again, so a cleanup cannot take them from a job.
- `COMFYUI_EXTRA_ARGS` keeps Windows paths intact (`D:\out` used to arrive as `D:out`).
- Only the newest three `.env` backups are kept.
- Settings page (⚙): cleanup rules (unused uploads, helper files in ComfyUI's `input`, history entries, editor proxies,
  studio trash), the studio trash with restore, and the `.env` values. A change that would delete files which stayed so
  far shows them first (count, size, examples) and moves them into the studio trash; restored files start a new grace
  period. `.env` changes are checked (ports, folders, ffmpeg answering) and shown with their consequences (restart, new
  address, library videos left in the old output folder, `extra_model_paths.yaml`, ComfyUI reachable from the network)
  before anything is written, with a backup. Python paths and the ComfyUI folder stay in the installer; the HuggingFace
  token is never sent to the page.
