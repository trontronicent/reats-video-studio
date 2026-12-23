# Reat's Video Studio

[Deutsch](README.de.md)

A local web app for AI video and images on Windows and Linux, built on ComfyUI and LTX 2.3.
Everything runs on your own computer: no account, no cloud, no upload. The daily check for new versions can be switched off.

**Status: beta (0.9.4).** Things can still break. Please report what you run into
(see [Reporting a problem](#reporting-a-problem)).

## What it does

- **Video Studio:** text to video, image to video, first and last frame, continuing a clip,
  audio to video, pose control (OpenPose for videos and images) and upscaling.
- **Image Studio:** images and image edits with FLUX.2 Klein, face swap with face restoration,
  upscaling.
- **Media library:** every video, image and sound with its origin (prompt, settings, source clips).
- **Editor:** cut clips on a timeline with a beat grid, tiles with several clips, export to MP4.
- **Limit tester:** finds out which length and size your computer can handle.
- **Settings:** cleanup rules for old uploads, history and trash, plus a diagnostics export.

## Requirements

| | Minimum | Recommended |
|---|---|---|
| System | Windows 10 or 11, 64 bit, or Linux x86_64 | Windows 11 or Ubuntu 24.04 |
| GPU | NVIDIA with 12 GB VRAM (8 GB works, but tight) | 24 GB VRAM (16 GB is good) |
| Driver | NVIDIA 550 or newer | 580 or newer |
| RAM | 32 GB | 64 GB (RAM is the real limit for long videos) |
| Disk | about 60 GB (required models, ComfyUI, Python) | about 104 GB more for all optional models |

You also need an internet connection for the installation (models are downloaded from HuggingFace)
and a few system tools:

- **Windows:** [Git for Windows](https://git-scm.com/download/win) if the installer sets up ComfyUI
  or custom nodes for you. **FFmpeg** is recommended (`winget install Gyan.FFmpeg`); without it the
  studio falls back to a bundled FFmpeg, which is slower for some exports.
- **Linux:** install once with your package manager, the NVIDIA driver must already work (`nvidia-smi`):
  ```bash
  sudo apt install git ffmpeg curl build-essential python3-dev      # Ubuntu, Debian
  sudo dnf install git ffmpeg curl gcc python3-devel                # Fedora
  ```
  The compiler and the Python headers are needed because PyTorch on Linux builds a small module on
  the first GPU run. Without them every generation stops with "Failed to find C compiler".

Measured on an RTX 4090 (24 GB) with 64 GB RAM: 1280x704 up to 16 seconds per clip,
768x448 and 960x544 up to 20 seconds.

Linux support is new. It has been tested on Ubuntu 24.04 under WSL2 with an RTX 4090: installer,
video generation, the Image Studio, editor with export, media library, cleanup and the tests. Face
swap and SeedVR2 have not been tried on Linux yet.

## Installation

1. **Get the studio** (see also [Which download?](#which-download)):
   - **Recommended (`git clone`, includes tests & easy `git pull` updates):**
     `git clone https://github.com/trontronicent/reats-video-studio.git`
     (on Windows e.g. in `C:\AI\reats-video-studio`; avoid folders that need admin rights such as `C:\Program Files`).
   - **Without Git:** use **Code -> Download ZIP** on GitHub and unpack it. On Linux, `git clone` is recommended because ZIP downloads do not preserve the executable bit on `install.sh` (start with `bash install.sh` if needed).
2. **Start the installer:**
   - **Windows:** double click **`install.bat`**.
   - **Linux:** open a terminal in the studio folder and run **`./install.sh`**.

   It opens the installer in your browser (`http://127.0.0.1:8199`). If no suitable Python is found,
   it fetches its own copy into `.installer_runtime` without touching your system and without `sudo`.
   Without a desktop (SSH) it only prints the address; open it in a browser on the same machine or
   through an SSH tunnel.
3. **Follow the steps:** system check, Python environment, ComfyUI, models, output folder and ports.
   The installer can use an existing ComfyUI and finds models that are already on your disk.
   For every model it shows where it comes from and under which license it stands.
4. **Start the studio** with the launcher the installer created: **`start_video_studio.bat`** on
   Windows, **`./start_video_studio.sh`** on Linux. It opens at `http://127.0.0.1:8190`.
   ComfyUI runs in the background on port 8189.

### Notes for Linux

- **Folder picker:** the installer's **Browse** button uses `zenity` (GNOME and most desktops) or
  `kdialog` (KDE). Without them, or without a desktop, type the path into the field.
- **FFmpeg** from the distribution is fine, version 6 (Ubuntu 24.04) works as well as newer ones.
- **CUDA:** the CUDA Toolkit download in the installer is Windows only. On Linux the studio uses
  the CUDA libraries that come with the PyTorch wheels, which was enough in the test.
- **WSL2:** run the studio inside WSL and open `http://127.0.0.1:8190` in your Windows browser.
  Keep the studio, the venv and ComfyUI in the Linux file system (`~`), not under `/mnt/c`. Models
  that already live on a Windows drive can be added as a model search path (for example
  `/mnt/d/AI/models`), then nothing is downloaded twice, but the first job after a ComfyUI start reads
  the weights through that slow bridge and takes several minutes; later jobs run at full speed. WSL only
  gets half of the RAM by default, raise `memory=` in `%UserProfile%\.wslconfig` if jobs run out of memory.
- **Google Colab:** you can also install and run the studio in a Colab GPU runtime using
  [tools/colab.ipynb](https://colab.research.google.com/github/trontronicent/reats-video-studio/blob/main/tools/colab.ipynb).
  Use an **L4**, **A100**, or **G4** runtime with high RAM for LTX 2.3 video generation; the free T4
  runtime (~12.7 GB system RAM) is only enough to test the installer and model downloads.
  At the end of the installer, do **not** click **Launch Reat's Video Studio** (`127.0.0.1:8190` will
  not work inside Colab); run the studio cell in the notebook instead. To skip the browser installer on
  future sessions, click **Copy Colab / CLI profile** on the final installer screen and paste the
  `vs1:...` token into `INSTALL_PROFILE` in Cell 2 (or run `./install.sh --apply-profile <token|file>`
  on Linux; `HF_TOKEN` is read from Colab Secrets or the environment, never stored in the profile).

## Which download?

| | Code -> Download ZIP | Git clone |
|---|---|---|
| For whom | quick try without Git | everyone who wants easy updates, **develop**, or **run the tests** |
| Contains | the repository snapshot (without `.git`) | the whole repository including git history |
| Needs | nothing extra | Git ([Git for Windows](https://git-scm.com/download/win), on Linux from the package manager) |
| Updating | copy the contents of the new ZIP over the folder | `git pull` |

On Linux, if `./install.sh` says "Permission denied" (for example from a ZIP download), start it with `bash install.sh`.

How to clone the project with tests:

- **Windows:** install [Git for Windows](https://git-scm.com/download/win) (just keep clicking "Next").
  Open the folder where the studio should live, for example `C:\AI`, type `powershell` into the
  Explorer address bar and press Enter. In the blue window type:
  ```powershell
  git clone https://github.com/trontronicent/reats-video-studio.git
  ```
- **Linux:** in a terminal, in the folder where the studio should live:
  ```bash
  git clone https://github.com/trontronicent/reats-video-studio.git
  ```

Then continue with the [installation](#installation) from step 2.

## First steps

1. Open **Video Studio**, write a prompt and press generate. Start with a short clip
   (5 seconds, 768x448) to see how fast your computer is.
2. Use the **Limit tester** once to find the longest clip your hardware can handle.
3. Finished clips land in the **Media library**, together with how they were made.
4. The button with the arrows in the right panel widens the form into several columns,
   so you scroll less.

## Updating

Your own files (library, drafts, `.env`, settings, output, models) are never part of an update.

1. **Close the studio** (its window or terminal). A running studio keeps working with the old program files.
2. Get the new version:
   - **Git:** run `git pull` in the studio folder.
   - **ZIP or tar.gz:** download it from the [release page](https://github.com/trontronicent/reats-video-studio/releases).
     The archive contains a folder. Copy the **contents** of that folder over your studio folder and allow overwriting.
     If you end up with a studio folder inside your studio folder, the copy went one level too deep.
3. Start `install.bat` or `./install.sh` again and choose **Check & Repair Venv**. That installs new requirements and
   refreshes the launcher.
4. Start the studio. Read [CHANGELOG.md](CHANGELOG.md) to see what changed.

**New versions:** the studio asks GitHub at most once a day whether there is a newer release and then shows a dot at the
version number. No data from the studio is sent; GitHub sees your IP address, as with every request. You can switch this
off in the settings.

**Going back:** the first start of a new version copies your libraries, projects and drafts (no media files) to
`backups/<old version>_<date>`; the last five copies are kept. To go back, close the studio, restore the old program
files and copy the contents of that folder over your studio folder. Changes made since then are lost.

## Running the tests (optional)

The tests check automatically that the studio still works, for example after a change of your own
or an update. You do not need them for normal use.

**Your data is safe.** The tests work in their own temporary folders, and the browser tests start a
separate copy of the studio on a free port. Your library, drafts, settings and your running studio
are not touched, and nothing is generated.

**Once, before the first run:**

1. The studio must have been set up once with `install.bat` or `./install.sh` (the tests use its Python).
2. For the JavaScript and browser tests: install [Node.js](https://nodejs.org)
   (the "LTS" version, just keep clicking "Next").

**Starting the tests:** in the studio folder, type `powershell` into the Explorer address bar,
press Enter and type one of these commands:

- **Basic tests** (Python, JavaScript, translations, takes about 1 to 2 minutes):
  ```powershell
  powershell -ExecutionPolicy Bypass -File tests\run_tests.ps1
  ```
- **Basic tests and browser tests** (about 1 minute more):
  ```powershell
  powershell -ExecutionPolicy Bypass -File tests\run_tests.ps1 -Ui
  ```
- **Only the browser tests:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File tests\run_tests.ps1 -OnlyUi
  ```

**On Linux** the same in a terminal in the studio folder:
```bash
bash tests/run_tests.sh            # basic tests
bash tests/run_tests.sh --ui       # plus the browser tests
bash tests/run_tests.sh --only-ui
```
The browser tests use Playwright's own Chromium there, which the script downloads once
(about 150 MB). If Chromium cannot start because system libraries are missing, install them once
with `sudo npx playwright install-deps chromium` in the `tests/ui` folder.

At the end it says **All tests passed.** in green, or in red which part failed.

**What the browser tests do:** they open the studio invisibly in Microsoft Edge (on Linux in Chromium), click through
every part, in English and German and at three window sizes, and check for example that nothing
sticks out of the window, that every text is translated and that filters, settings, the editor
and the export work. Sound always stays muted. The first time, the script downloads the test tool
Playwright (about 20 MB, only into the `tests\ui` folder).

**When a browser test fails:** a screenshot and a recording are saved for every failure.
Open an overview with:
```powershell
cd tests\ui
npx playwright show-report
```
More options (watching along, single tests, a run against a copy of your real library) are in
[tests/ui/README.md](tests/ui/README.md).

## Reporting a problem

1. In the studio: **Settings**, section **Bug report & info**, button **Save diagnostics**.
   In the installer: the **Save diagnostics** link at the bottom left (also shown next to errors).
2. The ZIP stays on your computer. It contains logs, versions and system info, but no
   HuggingFace token, no prompts, no pictures or videos, and your user name is replaced.
   Open it and check it before you share it if that matters to you.
3. Open an issue at
   [github.com/trontronicent/reats-video-studio/issues](https://github.com/trontronicent/reats-video-studio/issues),
   describe what you did and what happened, and attach the ZIP.

## Privacy

The studio and the installer run only on your computer (`127.0.0.1`). Nothing is sent anywhere,
apart from model downloads from HuggingFace during installation. Diagnostics are only shared if
you pass the file on yourself.

## License

Reat's Video Studio is licensed under the [Apache License 2.0](LICENSE). You may use, change and
pass it on, also commercially, as long as you keep the [NOTICE](NOTICE) file and retain the
original credits, origin notice and project link visibly in the frontend UI as well.

Exception: `codeformer_clean.py` is a port of CodeFormer and stays under the S-Lab License 1.0
(non-commercial only). Ported code from other projects is listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

AI models are not part of the studio. Each one stays under its own license, which the installer
shows you. Some of them allow non-commercial use only, for example FLUX.2 Klein 9B, InsightFace
(face swap) and CodeFormer. Check the license before you use results commercially.

Copyright 2026 Reat Kay (TronTronicEnt)
