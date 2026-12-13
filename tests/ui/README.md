# Browser tests (Playwright)

Automated checks of the studio's web page. They start their own throwaway copy of the studio, so your
library, drafts, settings and your running studio are never touched, and nothing is generated.
The simplest way to run them is `tests\run_tests.ps1 -OnlyUi` from the studio folder (see the main README).

## Needs

- the studio set up once with `install.bat` (its Python is read from `.env`, `STUDIO_PYTHON`),
- [Node.js](https://nodejs.org) (LTS),
- Microsoft Edge (part of Windows). Set `UI_BROWSER=chromium` to use Playwright's Chromium instead
  (then run `npm run ui:install` once).

## Commands (in this folder)

```powershell
npm install                  # once: installs Playwright (about 20 MB, only into node_modules here)
npm run ui                   # all tests, invisible, about 1 minute
npm run ui:headed            # the same, with visible browser windows
npx playwright test editor   # only the files whose name contains "editor"
npx playwright test -g "F1"  # only tests whose title contains "F1"
npm run ui:report            # open the report of the last run (screenshots and recordings of failures)
```

Against a copy of your real library (800+ entries, only the lists and thumbnails, not the media files; only the
smoke checks run in this mode):

```powershell
$env:UI_LIB = "real"; npm run ui; Remove-Item Env:UI_LIB
```

`UI_WORKERS=2` runs fewer tests at the same time on slower machines.

## What is checked

- `smoke.spec.mjs`: every tab in English and German at 1024, 1280 and 1440 px: it opens, shows no raw
  translation keys, does not scroll sideways, leaves no English text on the German page and labels its icon
  buttons. Plus a check that the mute guard works.
- `scanners.spec.mjs`: plants one problem of each kind and expects the scans to find it.
- `media`, `create`, `settings`, `editor`, `shell`: filters and search, menus, the draft status, the modes,
  the settings check and save, editor undo and redo, toolbar fit, export, missing file message, F1, the
  shortcuts, Alt+1 to Alt+6 and the language switch.

## How it works

- `global-setup.mjs` makes tiny test media with ffmpeg once (cached in `%TEMP%\reats-studio-ui-tests`).
- Every worker starts its own studio copy (`lib/studio.mjs`) in that temp folder, with its own `.env` (free port,
  empty dummy folders for ComfyUI and the output, ComfyUI never started), and fills it through the studio's own
  upload endpoints (`lib/media.mjs`). The studio stores the language and layout itself, so a shared copy would let
  parallel tests disturb each other. The copy is deleted at the end; a copy left by an aborted run is recognised by
  its marker file and removed by the next run.
- `lib/test.mjs` mutes every page before its scripts run (plus `--mute-audio`), fails a test on any console error
  it does not expect, and offers small helpers (`app.open`, `app.tab`, `app.lang`, `app.settle`).
- `lib/scan.mjs` holds the scans that run inside the page.
