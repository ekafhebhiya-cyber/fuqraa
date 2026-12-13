"""Windows run preflight and the on-disk record for a single FlowClip job."""

from dataclasses import asdict, dataclass
from contextlib import contextmanager
from datetime import datetime
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.request import urlopen

from flowclip_core import discover_profiles, reference_names


FLOW_HOME = "https://flow.google.com/"
DOWNLOAD_SETTINGS = "chrome://settings/downloads"
MIN_FREE_BYTES = 128 * 1024 * 1024


@contextmanager
def keep_windows_awake():
    kernel = ctypes.windll.kernel32
    set_state = kernel.SetThreadExecutionState
    set_state.argtypes = (ctypes.c_uint,)
    set_state.restype = ctypes.c_uint
    continuous = 0x80000000
    system_required = 0x00000001
    if not set_state(continuous | system_required):
        raise OSError("Windows could not keep the system awake for this run.")
    try:
        yield
    finally:
        set_state(continuous)


def fingerprint(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def chrome_executable():
    folders = (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
               os.environ.get("LOCALAPPDATA"))
    for folder in filter(None, folders):
        exe = Path(folder) / "Google/Chrome/Application/chrome.exe"
        if exe.is_file():
            return exe
    raise ValueError("Installed Google Chrome could not be found.")


def verify_interactive_desktop():
    user = ctypes.windll.user32
    user.OpenInputDesktop.argtypes = (ctypes.c_uint, ctypes.c_int, ctypes.c_uint)
    user.OpenInputDesktop.restype = ctypes.c_void_p
    user.GetThreadDesktop.argtypes = (ctypes.c_uint,)
    user.GetThreadDesktop.restype = ctypes.c_void_p
    user.GetUserObjectInformationW.argtypes = (
        ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p,
    )
    user.CloseDesktop.argtypes = (ctypes.c_void_p,)
    input_desktop = user.OpenInputDesktop(0, False, 0x0001)
    if not input_desktop:
        raise ValueError("Unlock Windows and return to the interactive desktop.")
    try:
        current = user.GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId())
        names = []
        for desktop in (input_desktop, current):
            name = ctypes.create_unicode_buffer(256)
            if not user.GetUserObjectInformationW(desktop, 2, name, ctypes.sizeof(name), None):
                raise ValueError("Windows could not verify the interactive desktop.")
            names.append(name.value.casefold())
        if names != ["default", "default"]:
            raise ValueError("Unlock Windows and return to the interactive desktop.")
    finally:
        user.CloseDesktop(input_desktop)


@dataclass(frozen=True)
class RunInputs:
    prompts_file: Path
    prompts_hash: str
    prompts: tuple
    images: tuple
    profiles: tuple
    destination: Path
    model: str
    ratio: str
    resolution: str
    duration: int


def job_directory(destination, stem):
    base = f"{stem[:80].rstrip(' .') or 'FlowClip'} - {datetime.now():%Y-%m-%d %H%M%S}"
    suffix = 0
    while True:
        path = destination / (f"{base} ({suffix})" if suffix else base)
        try:
            path.mkdir(exist_ok=False)
        except FileExistsError:
            suffix += 1
        else:
            return path


def write_record(path, record):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        json.dump(record, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
        temporary = Path(stream.name)
    os.replace(temporary, path)


def prepare_run(inputs):
    verify_interactive_desktop()
    chrome = chrome_executable()
    existing = {profile.directory for profile in discover_profiles()}
    if not inputs.profiles or any(profile.directory not in existing for profile in inputs.profiles):
        raise ValueError("A selected Chrome profile is unavailable.")
    if fingerprint(inputs.prompts_file) != inputs.prompts_hash:
        raise ValueError("The prompts file changed. Choose it again before starting.")
    for _, path, digest in inputs.images:
        if fingerprint(path) != digest:
            raise ValueError(f"{path.name} changed. Remove it and add it again.")
    target = inputs.destination.resolve(strict=True)
    if not target.is_dir() or shutil.disk_usage(target).free < MIN_FREE_BYTES:
        raise ValueError("Choose an available save folder with at least 128 MiB of free space.")
    try:
        with urlopen(FLOW_HOME, timeout=5):
            pass
    except OSError as error:
        raise ValueError("Could not reach Google Flow. Check the internet connection.") from error
    folder = job_directory(target, inputs.prompts_file.stem)
    return record_job(chrome, folder, inputs)


def record_job(chrome, folder, inputs):
    width = max(3, len(str(len(inputs.prompts))))
    image_names = {name for name, _, _ in inputs.images}
    shots = []
    for number, prompt in enumerate(inputs.prompts, 1):
        missing = [name for name in reference_names(prompt) if name not in image_names]
        shots.append({
            "number": number,
            "prompt": prompt,
            "filename": f"{number:0{width}}.mp4",
            "state": "failed" if missing else "unsent",
            "reason": f"Missing reference image: {', '.join(missing)}" if missing else None,
        })
    record = {
        "version": 1,
        "started_at": datetime.now().astimezone().isoformat(),
        "stage": "chrome_preparation",
        "inputs": {
            "prompts_path": str(inputs.prompts_file),
            "prompts_sha256": inputs.prompts_hash,
            "images": {name: {"path": str(path), "sha256": digest} for name, path, digest in inputs.images},
            "profiles": [asdict(profile) for profile in inputs.profiles],
            "settings": {key: getattr(inputs, key) for key in ("model", "ratio", "resolution", "duration")},
        },
        "shots": shots,
    }
    write_record(folder / "flowclip-job.json", record)
    return chrome, folder, record


def launch_download_settings(chrome, profile):
    verify_interactive_desktop()
    return subprocess.Popen([
        str(chrome), f"--profile-directory={profile.directory}", "--new-window", DOWNLOAD_SETTINGS,
    ])


def chrome_command(chrome, profile, *arguments, timeout=65):
    same_name = [item for item in discover_profiles() if item.name.casefold() == profile.name.casefold()]
    if len(same_name) != 1 or same_name[0].directory != profile.directory:
        raise ValueError("Chrome window identity cannot be established from this profile label.")
    script = Path(__file__).with_name("flowclip_chrome.ps1")
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(script),
             "-Chrome", str(chrome), "-Directory", profile.directory, "-DisplayName", profile.name,
             *arguments],
            capture_output=True, text=True, errors="replace", timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as error:
        raise ValueError("Chrome preparation timed out. Check the selected profile window.") from error
    if result.returncode:
        lines = [line.strip() for line in result.stderr.splitlines() if line.strip()]
        reason = " ".join(line for line in lines[:2] if not line.startswith("At "))
        raise ValueError(reason or "Flow home could not be verified in Chrome.")
    return result.stdout.splitlines()


def open_verified_flow(chrome, profile):
    lines = chrome_command(chrome, profile)
    handles = [int(match[1]) for line in lines if (match := re.fullmatch(r"FlowClipWindow=(-?\d+)", line.strip()))]
    if len(handles) != 1 or not handles[0]:
        raise ValueError("Flow home could not be verified in Chrome.")
    return handles[0]


def flow_action(chrome, profile, window, action, **parameters):
    with tempfile.TemporaryDirectory(prefix="flowclip-command-") as temporary:
        command = Path(temporary) / "action.json"
        command.write_text(json.dumps({"action": action, **parameters}, ensure_ascii=False), encoding="utf-8")
        timeout = 65 + 35 * len(parameters.get("references", ()))
        lines = chrome_command(chrome, profile, "-WindowHandle", str(window), "-CommandPath", str(command),
                               timeout=timeout)
    if len(lines) != 1:
        raise ValueError("Flow did not return one verified action result.")
    result = json.loads(lines[0])
    if not isinstance(result, dict):
        raise ValueError("Flow returned an invalid action result.")
    return result
