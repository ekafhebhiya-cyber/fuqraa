"""Local inputs and estimates for FlowClip's free version."""

from dataclasses import dataclass
import json
from pathlib import Path
import os
import re
import xml.etree.ElementTree as ET
import winreg
from zipfile import ZipFile


OMNI = "Omni Flash 1.2"
VEO = "Veo 3.1 Lite"
FREE_CREDITS = 50
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
REFERENCE = re.compile(r"@([\w-]+)")
MAX_DOCUMENT_BYTES = 16 * 1024 * 1024
DOWNLOADS_ID = "{374DE290-123F-4565-9164-39C4925E467B}"


def downloads_folder():
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as folders:
            value, _ = winreg.QueryValueEx(folders, DOWNLOADS_ID)
            return Path(winreg.ExpandEnvironmentStrings(value))
    except OSError:
        return Path.home() / "Downloads"


@dataclass(frozen=True)
class Profile:
    directory: str
    name: str


def discover_profiles():
    chrome = Path(os.environ["LOCALAPPDATA"]) / "Google/Chrome/User Data"
    state = chrome / "Local State"
    if not state.is_file():
        return []
    profiles = json.loads(state.read_text(encoding="utf-8-sig"))["profile"]
    cache = profiles.get("info_cache", {})
    order = dict.fromkeys([*profiles.get("profiles_order", []), *cache])
    return [
        Profile(directory, cache[directory].get("name") or directory)
        for directory in order
        if directory in cache and directory not in {"Guest Profile", "System Profile"}
        and Path(directory).name == directory and (chrome / directory).is_dir()
    ]


def read_prompt_file(path):
    extension = path.suffix.lower()
    if extension == ".docx":
        with ZipFile(path) as archive:
            part = archive.getinfo("word/document.xml")
            if part.file_size > MAX_DOCUMENT_BYTES:
                raise ValueError("Word document exceeds the 16 MiB text limit.")
            document = ET.fromstring(archive.read(part))
        body = document.find(WORD + "body")
        if body is None:
            raise ValueError("No readable Word document body was found.")
        replacements = {WORD + "tab": "\t", WORD + "br": "\n", WORD + "cr": "\n"}
        return "\n".join(
            "".join(
                (node.text or "") if node.tag == WORD + "t" else replacements.get(node.tag, "")
                for node in paragraph.iter()
            )
            for paragraph in body.iter(WORD + "p")
        )
    if extension not in {".txt", ".md"}:
        raise ValueError("Choose a .txt, .md or .docx file.")
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return data.decode("utf-32")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    result = data.decode("utf-8-sig")
    if "\x00" in result:
        raise ValueError("Save the file as UTF-8 or Unicode with a byte-order mark.")
    return result


def parse_prompts(content):
    sections = content.split("%%%")
    if sections[-1].strip():
        raise ValueError("End every prompt with %%%, including the last one.")
    prompts = [section.strip() for section in sections[:-1] if section.strip()]
    if not prompts:
        raise ValueError("Add at least one nonempty prompt ending in %%%.")
    return prompts, len(sections) - 1 - len(prompts)


def reference_names(prompt):
    return dict.fromkeys(name.casefold() for name in REFERENCE.findall(prompt))


def missing_references(prompts, images):
    missing = {}
    for number, prompt in enumerate(prompts, 1):
        for name in reference_names(prompt):
            if name not in images:
                missing.setdefault(name, []).append(number)
    return missing


def clip_cost(model, resolution, duration):
    if model == VEO:
        return 10
    return duration * (3 if resolution == "720p" else 1)


@dataclass(frozen=True)
class Estimate:
    available: int
    covered: int
    remaining: int
    percent: int
    extra: int
    profiles: int


def credit_estimate(balances, cost, total):
    available = sum(balances)
    covered = min(sum(balance // cost for balance in balances), total)
    remaining = total - covered
    per_profile = FREE_CREDITS // cost
    return Estimate(
        available, covered, remaining, (200 * covered + total) // (2 * total) if total else 0,
        remaining * cost, (remaining + per_profile - 1) // per_profile,
    )
