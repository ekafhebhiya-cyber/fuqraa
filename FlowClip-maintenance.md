# FlowClip maintenance

FlowClip uses Python 3.13, Tkinter, Windows PowerShell, and Windows UI Automation. The per-user installer bundles the Python application. Google Chrome is a separate prerequisite.

- `flowclip.pyw` builds the desktop screens, Settings, and the user guide.
- `flowclip_core.py` owns prompt parsing, reference matching, the model names and estimated costs.
- `flowclip_chrome.ps1` owns Chrome and Flow accessibility controls. Inspect the current Chrome accessibility tree before changing a selector. Require the job-owned window, the selected profile, and the exact project before applying input.
- `flowclip_live.py` sequences browser actions. `flowclip_job.py` writes the shot state before Generate and preserves ambiguous outcomes for manual review.
- The dashboard sends Pause, Continue and Stop requests through per-job control files. The Chrome worker checks those files before Generate and Save. F8 and F10 are wired to the same controls. The worker holds a Windows wake request until the run exits.
- `flowclip_media.py` checks MP4 structure, video dimensions, duration and SHA-256 before the shot is counted as Done.
- `build-flowclip.ps1` builds the standalone application with PyInstaller and embeds it in the installer compiled by the Windows .NET Framework C# compiler. Place the PyInstaller build dependencies in `.flowclip-build\tools` before running the script from a PowerShell session allowed to run local scripts.

Preferences and the recovery index live under `%LOCALAPPDATA%\FlowClip`. Job records and numbered media live in the selected output folder. If a job pauses after a possible submission, open the recorded project and resolve that shot before starting it again.

## Verification status

The clean Ekaf acceptance test used the executable extracted from `FlowClipSetup.exe`. Start Run submitted one 3-credit request, identified its original Flow clip, and drove Chrome Save As to the exact numbered path. No rename or copy was needed. See `FlowClip acceptance\test-prompt - 2026-12-14 030129\flowclip-job.json` and the adjacent `001.mp4`. Independent validation confirmed 640 × 360, 3 seconds and 1,327,497 bytes.

The Ekaf batch under `FlowClip batch acceptance\Ekaf batch - 2026-12-14 032127` verified two distinct videos in the same Flow project. Shot 001 used text. Shot 002 used the synthetic `Kite.png` reference, selected through the uploaded image's Add to prompt action. Both files passed independent 640 × 360, 3-second MP4 checks and each recorded one 3-credit generation. The test was resumed in the same project after Windows automation reported a changed card identity. A fresh uninterrupted reference batch from the final installer is still unverified.

Local checks cover command parsing, pause and stop signals, MP4 validation, reference-image decoding, and initialization at 1280 × 720 and 1366 × 768. The build includes DM Sans and its OFL license under `flowclip-assets`. The verification host has 8 GB installed RAM. Exact desktop visual comparison and the 3 GB Windows checks remain pending. [DM Sans source and license](https://github.com/google/fonts/tree/main/ofl/dmsans)
