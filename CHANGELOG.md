# Changelog

The current version is in the `VERSION` file. It stays until the owner asks for a new one; changes made in the meantime are
added to the entry of the current version.

## 0.9.4 (pre-release)

Resilience patch: updates are noticed and no longer put your work at risk.

- **Copy before an update:** The first start of a new version copies libraries, projects, drafts and Limit Tester results
  (no media files) to `backups/`. The last five copies stay. The README describes how to go back to an older version.
- **Page and studio do not match:** After an update without a restart, a bar at the top says what to do. Until then the
  editor keeps your changes in the browser and hands them over afterwards. If the project was changed elsewhere in the
  meantime, your work becomes a project of its own marked "(rescued)".
- **Last changes:** An edit made right before closing the page is kept even when the studio has stopped, for projects and
  for the draft in Create. Several windows no longer replace each other's kept work.
- **Projects of a newer version:** An older studio (from 0.9.4 on) refuses them with a clear message instead of dropping
  what it does not know.
- **Studio trash:** An interruption while files are moved no longer costs the place they came from. From a damaged trash
  index everything still legible is taken over, and the damaged one is kept. Files whose place is lost stay in the trash
  for the full time instead of being deleted at the next start.
- **Export:** A waiting export renders the project as it was when you started it. It no longer starts when the current
  version could not be saved; renaming and duplicating a project wait for the save as well.
- **Files in use or damaged:** Saving is tried again when a virus scanner or backup program holds a file for a moment, and
  the start no longer fails because of it. Projects and drafts are written as safely as the libraries. A damaged project
  stays in the list as "not readable" instead of vanishing, and a window that still has it open saves it whole again. A
  draft that cannot be read at the start is no longer taken for an empty one.
- **Deleting media:** Every delete dialog now names all editor projects that use the item, not only the open one.
- **New versions:** The studio asks GitHub at most once a day for a newer release and shows a dot at the version number.
  No data from the studio is sent, and the settings have a switch for it. A new version that was unpacked one folder too
  deep is named as well.

## 0.9.3 (pre-release)

Bug fixes after a full review of the code. Updating is recommended: some of them could lose data.

- **Your data:** A library file that cannot be read is no longer treated as empty and written over. A damaged one is kept
  next to the new one as `<name>.damaged-<date>`, a blocked one is left alone until it can be read again, and the cleanup
  deletes no uploads while that is unclear. Unreadable settings delete nothing. Projects retry a failed save by
  themselves, the last change survives closing the page, and an outdated window no longer replaces a newer draft. Long
  queues keep their waiting jobs, finished images stay when the face swap after them fails, and a full pose library says
  so instead of dropping the oldest pose.
- **Face swap:** GFPGAN and CodeFormer now restore faces like the original networks; before, they came out grey or blurred.
- **Video:** A continuation without sound keeps the sound of the video before it. VP8 videos and videos with an odd width
  or height can be imported.
- **Image Studio:** A seed, LoRA strength or guidance of 0 is sent as 0.
- **Editor:** Locked tracks stay untouched by every edit. Ripple delete moves linked picture and sound together, removing
  a track keeps linked clips on other tracks, and a change of the frame rate no longer opens gaps or overlaps. The beat
  grid view keeps its analysis and waveform, title clips show their text in the overview, and the curve view follows the
  selected clip.
- **Limit Tester:** Only memory errors, crashes and timeouts count as a hardware limit, and a new sweep waits until the
  old one has shut down ComfyUI.
- **Studio and installer:** The status no longer blocks the studio while ComfyUI is slow to answer, and a ComfyUI that
  does not start in time is stopped. The defaults button in the settings also takes back "never". The installer notices
  ports used on all addresses and repairs pip on Linux too.
- **Linux:** The Image Studio is now tested as well (Ubuntu 24.04 under WSL2).

## 0.9.2 (pre-release)

Hotfix for picture and sound alignment in the editor.

- **Editor alignment & takes:** Continue with audio from the editor now starts from the last frame the clip shows (trimmed clips included) and starts its sound at that picture's time; before, the sound began one frame after the start image and the result landed after the untrimmed end, which left a gap. The result is placed right after the clip without the repeated frame. Every take of a range or continuation goes onto the timeline, further takes on tracks of their own (`Take n`). A synced video whose sound starts before the timeline loses its head instead of shifting. a2v durations are kept to 4 decimals, so a continuation no longer generates 73 frames for a 65 frame result. The player follows the heard sound (output latency) and steers video speed by the frames really shown, so the picture stays within about a frame of the music; the beat grid metronome follows along.
- **Bug reports:** GitHub issues now open with a bug report form that asks for the version, system, GPU and RAM, the
  steps and the diagnostics ZIP.

## 0.9.1 (pre-release)

Portable installer profiles, Google Colab support, and UI polish.

- **Headless installer profiles & Colab:** The installer now exports a secret-free `vs1:...` profile token on the completion screen (`installer/profile.py`) and supports `--apply-profile <token|json|path>` via `install.sh` or `installer/server.py` to repeat setups headlessly. Added `tools/colab.ipynb` with `INSTALL_PROFILE`, `USE_GOOGLE_DRIVE`, and live log streaming, and documented the workflow in `README.md` and `README.de.md`.
- **Queue, Lineage & Error hints:** Video job queue badges now show the input type and pose status (e.g. `Video <- Image + Pose`). Clicking `Pose (editor)` in the library lineage strip opens the saved keyframe sequence in `PoseEditor`. RAM out of memory hints are split between video and image generation (`err.hint_ram_oom` vs `err.hint_ram_oom_image`).
- **Installer system check:** The CPU card shows a warning instead of "Missing" when fewer than 4 threads are detected on 64-bit systems, and the unsupported tier banner lists the specific reasons (`no_gpu`, `not_64bit`, `low_vram`, `low_ram`).

## 0.9.0 (pre-release)

Everything since 0.8.5: the studio now runs on Linux.

The music import now only lists the songs of the music models in ComfyUI (MiniMax, YuE2); the separate source, its
`.env` key and the source filter are gone.

### Linux (preview)

- **New:** the studio and the installer also run on Linux x86_64. `./install.sh` does what `install.bat` does: it
  fetches its own Python when needed, never uses `sudo`, and opens the wizard in the browser, or only prints the address
  when there is no desktop. The installer writes `start_video_studio.sh`, and releases also come as `.tar.gz`, which
  keeps the executable bits. So far this is tested on Ubuntu 24.04 under WSL2 with an RTX 4090: installation and venv
  repair to CUDA PyTorch, video generation with LTX 2.3, the editor with export, the media library, cleanup and the
  trash, diagnostics and all tests. The Image Studio, face swap and SeedVR2 are not yet tried on Linux.
- **Platform details:** venvs use `bin/python`, the studio and ComfyUI run in their own process group and stop together,
  the folder picker uses zenity or kdialog, the installer shows Linux hints for missing tools and the NVIDIA driver,
  and the disk space note names the mount point. Diagnostics hide the user name under `/home` as well. The GPU is also
  found under WSL when `nvidia-smi` is not on the PATH (`su -`, services). PyTorch on Linux needs a C compiler and the
  Python headers on the first GPU run: the installer checks for them, and the error in the studio now says what to
  install instead of a raw message.
- **Fixes found on the way, which help on Windows too:** on a slow connection large packages such as the CUDA
  libraries no longer time out and start again from zero (fewer parallel downloads, more patience), exports work with FFmpeg 6 (older FFmpeg needs a different
  option for long filter scripts), uploads named with a full Windows path keep only the file name, library entries
  with backslashes are found again, and texts no longer speak of "Windows" or show `\` paths where they mean any system.
- **Tests:** `tests/run_tests.sh` with `--ui` and `--only-ui` runs the same suite on Linux, the browser tests use
  Chromium there. A test that wrote into the real studio folder and a hidden order dependency between two browser tests
  are fixed.

## 0.8.5 (pre-release)

Everything since 0.8.0.

### Installer

- **Visual installer:** `install.bat` sets up its own small Python and opens a wizard in the browser for a fresh install,
  settings only, venv repair, or choosing components and models. Paths, ports and options live in `.env`, which the
  studio, the Image Studio and face swap all read.
- **Safe and self-repairing:** only real venvs are ever replaced, and the old one comes back if something fails. Every
  package is really imported, so emptied package folders, deleted files and cut-off model files are found and reinstalled.
  CPU-only PyTorch, a doubled ONNX Runtime and outdated requirements are fixed; requirement files can no longer swap out
  the installed PyTorch, and venvs with an unsupported Python are refused. A new or repaired venv also gets what ComfyUI
  and its known custom nodes need. A health check at the end says what is still missing.
- **Downloads** are checked, resume only when that is safe and never pass the HuggingFace token on to other hosts.
- **Models:** the Gemma 3 text encoder is preselected like the main checkpoint (nothing renders without it), and another
  Gemma quantisation in `text_encoders` counts as found. Every model shows where it comes from, its license with a link,
  and whether that license is open, comes with conditions or is non-commercial only (FLUX.2 Klein 9B, the InsightFace
  face swap models and CodeFormer). The credits name the current LTX-2 and FLUX.2 licenses.
- **Face swap, restore and upscale models** (INSwapper, the buffalo_l detector and recognizer, GFPGAN, CodeFormer,
  Real-ESRGAN x2 and x4) can now be downloaded too, straight from the publishers' GitHub releases and checked against a
  pinned size and SHA256. Models that are licensed for non-commercial use only say so next to the download box and in
  the summary before the installation starts.
- **Cleanup suggestion:** the "Output & ports" step suggests the cleanup values of the settings page, with their defaults
  and a note that they can be changed later. Every rule can also be switched to "Don't delete automatically" ("Keep
  all" for the history), here and on the settings page. The installer only creates `settings.json` when there is none and never
  goes below the defaults; shorter periods are only possible on the settings page, with a preview and the trash.
- **Handling:** the installer warns before its page is closed while unfinished and ends together with the page. A new
  ComfyUI folder shows where it goes instead of an error, models without a download source say which folder they belong
  in, the summary shows translated values, long paths wrap, and the remaining English labels and dialogs are translated.

### Start, configuration and security

- **Sturdier start:** `.env` is read correctly however it was saved (UTF-16, spaces around `=`, inline comments), a second
  start only opens the running studio, a busy port is explained, the browser opens once the studio answers, a broken
  Python leads to the installer, and a `COMFYUI_DIR` without ComfyUI in it is named as such (with the installer as the
  fix) instead of a bare "ComfyUI failed to start". Re-run the installer once to get the new `start_video_studio.bat`.
- **No paths of the developer's machine:** the Image Studio finds its Python only through `STUDIO_FLUX_PYTHON` (a venv
  folder works too), the HuggingFace cache through `HF_HOME` / `MODEL_SEARCH_PATHS`, ffmpeg through the current user's
  winget folder. New `.env` keys `FACESWAP_MODEL_DIRS` (face swap, restore and upscale models from an A1111 / Forge
  "models" folder or the insightface models). The unused keys `STUDIO_HOST` and
  `STUDIO_*_DIR` (except `STUDIO_OUTPUT_DIR`) are dropped on the next installer run. Face swap, restore and upscale
  models are also found in ComfyUI's own `models` folder.
- The Create tab and the Limit Tester follow the configured port, arguments, model paths and output folder.
  `COMFYUI_EXTRA_ARGS` keeps Windows paths intact (`D:\out` used to arrive as `D:out`), and only the newest three `.env`
  backups are kept.
- **Settings page (⚙):** cleanup rules (unused uploads, helper files in ComfyUI's `input`, history entries, editor proxies,
  studio trash), the studio trash with restore, and the `.env` values. A change that would delete files which stayed so
  far shows them first (count, size, examples) and moves them into the studio trash; restored files start a new grace
  period. `.env` changes are checked (ports, folders, ffmpeg answering) and shown with their consequences (restart, new
  address, library videos left in the old output folder, `extra_model_paths.yaml`, ComfyUI reachable from the network)
  before anything is written, with a backup. Python paths and the ComfyUI folder stay in the installer; the HuggingFace
  token is never sent to the page.
- **Security:** the studio only answers its own pages. Requests from other web pages (Origin) and through foreign host
  names (DNS rebinding) are refused; before, any open web page could delete library items or start ComfyUI with its own
  arguments. Scripts on the same machine work as before.
- The automatic cleanup in ComfyUI's `input` folder only removes the studio's own helper files (exact names), not the
  user's files that happen to start with `pose_`, `motion_` and the like; the studio's `cont_` and `up_` copies are cleaned
  up too now. Files the studio reuses count as used again, so a cleanup cannot take them from a job.

### Create and Image Studio

- **Pose control** with OpenPose skeletons: a pose editor (presets, hands, several figures, keyframes, saved poses,
  tracing, pose pictures, OpenPose JSON, pose detection from photos, "Show all", "Fit figure", resolution presets, a
  movable underlay). Videos follow a pose, a pose picture or the motion of another video through the LTX-2.3
  union-control IC-LoRA; images get the skeleton as an extra FLUX.2 Klein reference picture. Not together with 2-stage
  upscale or video continuation; motion and photo detection read one person.
- Pose guidance options: a "Head" switch leaves out the face points, so in Audio → Video expression and lips follow the
  sound while the arms follow the pose; "Keyframes only" (with a "Legs" switch) gives the legs more freedom for dance and
  music; "Hand tracks" (optional Motion Track Control IC-LoRA) drives only the wrists along the keyframes.
- **Wide panel:** a button in the panel header lets the Create and Image Studio panel take over the center, with the form
  flowing into several columns. Generating or opening a library item switches back so progress and result are visible;
  a finished job does not.
- The negative prompt sits right under the prompt, with a hint when it has no effect (at CFG 1, the distilled default).
- Without a Gemma text encoder the prompt optimizer switches off with a hint and a button to check again.
- When the GPU cannot be read, the size advisor plans for a small card instead of a fixed 24 GB.

### Media and origin

- Origin and links everywhere: the video details show every keyframe, start and end image, pose and sound in time order
  (click jumps there); videos, images and audio have an "Origin" card ("Made from" / "Used in"); right-clicking any picture
  offers "Show in media library", "Show in Image Studio", "Show source video" and the rest of its history, with a way back.
- Some valid WAV files (48 kHz, starting with a loud tone) were taken for another format and failed with "End of file":
  no waveform, no beat grid, no length, and an editor export that used them stopped. Audio is now read with the format
  named by its file extension when the automatic guess fails.

### Video editor

- **Beat grid that follows live recordings:** songs are analysed into anchors (tempo steps and drift; steady songs get one
  constant grid), the ruler shows bar.beat with graded lines and tempo / meter flags, snapping at a chosen resolution (bar
  to 1/16, triplets), Q quantizes selected clips. A grid editor (G) sets and drags anchors onto transients, locks them,
  changes tempo per section (×2, ÷2, typed, tap), downbeat, meter, inserts or removes beats, re-analyses a section and
  plays a metronome click. Grids belong to the song and are shared by every project; a project can also have a free grid.
- Own export start / end markers (Shift+I / Shift+O, draggable flags on the ruler) replace "range only".
- **Several clips in one picture** (split screen, quarters, picture in picture): clips can be cropped edge by edge and
  rotated, both animated, on the monitor with grips (hold C or the crop button) or as numbers in the inspector (drag a
  field's name to change it). Snapping also catches the other pictures, thirds and a project gap; "Fill cell" puts a clip
  into a half, quarter or third; several pictures can be aligned and distributed. In / out effects of a moved or scaled
  clip run inside its own frame, and motion presets (fly in / out, zoom, pop) add ordinary keyframes.
- Tiles can have rounded corners, a border (inside, in any colour) and a soft drop shadow; the shadow falls the same way
  on screen even when the tile is turned.
- "Overview" shows the whole project as a tree (tracks, clips, their material and its predecessors).

### Look and feel

- GUI settings survive a restart: open and closed sections, the last tab, panel widths and the wide panel join the
  layout values the browser already kept, and all of them are also stored in the studio, so they come back in another
  browser or after the browser data was cleared.
- Consistent controls: buttons, fields and pills follow two heights (34 px regular, 28 px in compact rows); the mode pill
  in the video details is full size again.
- Tooltips filled in across the app; the sidebar footer wraps instead of being cut off; mode names are the same everywhere
  ("First + Last"); texts no longer use dashes as punctuation.
- The unused legacy `index.html` in the project root is removed.

### Beta, license and bug reports

- **Diagnostics:** "Save diagnostics" on the settings page (section "Bug report & info") and in the installer (sidebar
  link, and next to errors) saves a ZIP for bug reports: versions, Windows, GPU and driver, Python packages, the `.env`
  without secrets, cleanup settings and the latest log lines of studio, ComfyUI and installer. No token, no prompts, no
  media, and the Windows user name is replaced in paths. Nothing is sent.
- **License:** the studio is now under the Apache License 2.0 with a `NOTICE` file that keeps the original credits and
  the link to the project. `codeformer_clean.py` stays under the S-Lab License 1.0 (non-commercial) as an exception;
  ported code from GFPGAN, BasicSR, stylegan2-pytorch, Real-ESRGAN and InsightFace is listed with its licenses in
  `THIRD_PARTY_NOTICES.md`.
- **README** for testers in English and German: requirements, installation, first steps, updating and reporting problems.
- **Updating:** release ZIPs never contain user files, so a new ZIP can be unpacked over an existing install (or use
  `git pull`), then the installer's "Check & Repair Venv" brings requirements and launcher up to date.
- **Tests for everyone who clones:** `tests\run_tests.ps1` runs the Python, JavaScript and translation tests, `-Ui`
  adds browser tests (Playwright in Microsoft Edge) that click through every tab in English and German at three window
  sizes and through the main flows, on a throwaway copy of the studio with tiny test media. The README explains which
  download contains the tests (only a Git clone, not the ZIP) and how to run them.

## 0.8.0 (pre-release)

First numbered version. Everything built so far:

- **Create:** LTX-2.3 text, image, first/last frame and audio to video, takes and stacks, beat-grid loop detection, gapless loop player.
- **Limit Tester:** measures what the machine can render.
- **Image Studio:** image generation with a job queue.
- **Media Library:** videos, images and audio with categories, tags, ratings and compare; video and music import; SeedVR2 upscaling.
- **Video editor:** timeline with tracks, transitions, effects, curves, titles, free picture placement, proxies and export.
- **Range → Audio → Video:** generate a clip for a timeline range from its own sound.

Added since the version number was introduced:

- Video players no longer rebuild themselves right after a take is opened for the first time.
- Players recover after errors and after a stay in another browser tab, and show the thumbnail while loading.
- Hover preview in the Media Library, as in the sidebar.
- The version is shown at the bottom of the sidebar.
- Titles: the size is the height of the text; long text wraps instead of shrinking. S / M / L / XL, dragging a corner on the
  monitor sets the size, and one title's style can be applied to all. Existing titles keep their look.
- Every transition is previewed like the export, and resting on one in the effect list shows it in motion.
