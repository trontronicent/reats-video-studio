"""Diagnostics ZIP of the studio for bug reports (settings page). Built by installer/diagnostics.py: secrets hidden,
the home folder anonymised, no prompts or media. Nothing leaves the machine unless the user passes the file on."""
import importlib.metadata
import os
import platform
import sys
import time

import audio_library
import common as C
import config
import create
import drafts
import img_library
import settings
from installer import diagnostics as D, probes as P

PACKAGES = ("torch", "torchvision", "torchaudio", "numpy", "scipy", "av", "Pillow", "onnxruntime", "onnxruntime-gpu",
            "psutil", "aiohttp", "PyYAML", "huggingface_hub", "diffusers", "transformers", "sageattention", "comfyui-frontend-package")


def _versions():
    out = {}
    for name in PACKAGES:
        try:
            out[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            pass
    return out


def _system():
    info = {"os": platform.platform(), "machine": platform.machine(), "python": sys.version.split()[0],
            "python_exe": sys.executable, "cpu_count": os.cpu_count()}
    try:
        info.update(P.probe_ram_and_os())
    except Exception as e:  # noqa: BLE001 - one failing probe must not cost the whole report
        info["ram_probe_error"] = str(e)
    try:
        info["gpu"] = P.probe_gpu_and_cuda()
    except Exception as e:  # noqa: BLE001
        info["gpu_probe_error"] = str(e)
    return info


def build(status):
    vers = P.read_versions()
    with C.LK:
        log = "\n".join(C.LOG)
        errors = list(C.ERRORS)
        srv = {k: C.SRV.get(k) for k in ("port", "args", "startup_s", "since", "run_tag", "log_file")}
        mon = dict(C.MON)
        lib_counts = {
            "videos": len(create.LIB["items"]),
            "images": len(img_library.STATE.get("items") or []),
            "audio": len(audio_library.STATE.get("items") or []),
        }
    parts = {
        "studio.json": {
            "studio_version": C.VERSION, "installer_version": vers.get("installer_version"),
            "created": time.strftime("%Y-%m-%d %H:%M:%S"), "studio_dir": C.HERE, "comfyui_dir": C.COMFY,
            "comfyui_python": C.PY, "output_dir": C.OUT, "env_file": config.ENV_PATH,
            "comfyui_server": srv, "monitor": mon, "status": status,
            "library_counts": lib_counts,
        },
        "system.json": _system(),
        "packages.json": _versions(),
        "env.txt": D.masked_env(config.ENV_PATH or os.path.join(C.HERE, ".env")),
        "settings.json": {"cleanup": settings.current(), "prefs": drafts.prefs_get()},
        "studio_log.txt": log,
        "errors.json": errors,
        "comfyui_log.txt": D.tail(srv["log_file"]) if srv.get("log_file") else "",
        "installer_log.txt": D.tail(os.path.join(C.HERE, "installer", "installer.log")),
    }
    return D.build(parts, "studio settings page"), D.filename("reats-video-studio-diagnostics", C.VERSION)
