"""Durable shot transitions and local prompt reports."""

from pathlib import Path
import json
import os
import tempfile
from urllib.parse import urlsplit

from flowclip_run import write_record


ACTIVE = frozenset({"submitting", "generated", "downloading", "attention"})
REPORTS = {"failed": "failed-prompts.txt", "unsent": "remaining-prompts.txt"}
CATEGORIES = {
    "done": "Done",
    "failed": "Failed",
    "unsent": "Not made yet",
    **dict.fromkeys(ACTIVE, "Needs attention"),
}


def flow_project(url):
    location = urlsplit(url)
    return location.scheme == "https" and location.netloc == "flow.google.com" and (
        location.path.startswith("/project/") and bool(location.path.removeprefix("/project/").strip("/"))
    )


class Job:
    def __init__(self, folder, record):
        self.folder = Path(folder)
        self.record = record

    @property
    def shots(self):
        return self.record["shots"]

    def counts(self):
        result = dict.fromkeys(("Done", "Failed", "Not made yet", "Needs attention"), 0)
        for shot in self.shots:
            result[CATEGORIES[shot["state"]]] += 1
        return result

    def next_shot(self):
        if any(shot["state"] in ACTIVE for shot in self.shots):
            return None
        return next((shot for shot in self.shots if shot["state"] == "unsent"), None)

    def save(self):
        write_record(self.folder / "flowclip-job.json", self.record)

    def begin_submission(self, number, *, directory, project, visible_videos, live_cost, live_balance):
        shot = self.next_shot()
        if shot is None or shot["number"] != number:
            raise ValueError("The shot is not safe to submit.")
        if not flow_project(project) or directory not in {
            profile["directory"] for profile in self.record["inputs"]["profiles"]
        }:
            raise ValueError("Verify the selected Chrome profile and Flow project.")
        if not 0 < live_cost <= live_balance or shot.get("attempts", 0) >= 3:
            raise ValueError("Verify live credits and the generation attempt limit.")
        if (self.folder / shot["filename"]).exists():
            raise FileExistsError(shot["filename"])
        shot.update(
            state="submitting", attempts=shot.get("attempts", 0) + 1, directory=directory,
            project=project, videos_before=list(dict.fromkeys(visible_videos)),
            expected_cost=live_cost, balance_before=live_balance, reason=None,
        )
        self.save()

    def generation_failed(self, number, *, reason, permanent=False):
        shot = self._shot(number, {"submitting"})
        if not reason:
            raise ValueError("Record evidence of the confirmed failure.")
        shot.update(state="failed" if permanent or shot["attempts"] >= 3 else "unsent", reason=reason)
        self.save()

    def identify_video(self, number, *, video_id):
        shot = self._shot(number, {"submitting", "generated"})
        if not video_id or video_id in shot["videos_before"]:
            raise ValueError("A unique new video is required.")
        if shot.get("video_id", video_id) != video_id:
            raise ValueError("The identified video changed.")
        if any(other is not shot and other.get("video_id") == video_id for other in self.shots):
            raise ValueError("This video was already assigned to another shot.")
        shot.update(state="generated", video_id=video_id, confirmed_cost=shot["expected_cost"])
        self.save()

    def begin_download(self, number):
        shot = self._shot(number, {"generated"})
        output = self.folder / shot["filename"]
        if output.exists():
            raise FileExistsError(output)
        shot.update(state="downloading", download_attempts=shot.get("download_attempts", 0) + 1)
        self.save()
        return output

    def transfer_failed(self, number, *, reason):
        shot = self._shot(number, {"downloading"})
        shot.update(state="generated" if shot["download_attempts"] < 2 else "attention", reason=reason)
        self.save()

    def downloaded(self, number, path, video_id, verification):
        shot = self._shot(number, {"generated", "downloading", "done"})
        expected = self.folder / shot["filename"]
        if path.resolve(strict=True) != expected.resolve(strict=True) or video_id != shot["video_id"]:
            raise ValueError("The file or clip identity does not match this shot.")
        if not verification or verification.get("bytes") != expected.stat().st_size:
            raise ValueError("The exact MP4 must be validated before marking Done.")
        shot.update(state="done", verification=verification, reason=None)
        self.save()

    def attention(self, number, reason):
        shot = self._shot(number, ACTIVE)
        shot.update(state="attention", reason=reason)
        self.save()

    def _shot(self, number, states):
        if not 1 <= number <= len(self.shots):
            raise ValueError("Invalid shot number.")
        shot = self.shots[number - 1]
        if shot["number"] != number or shot["state"] not in states:
            raise ValueError("The requested action does not match the recorded shot state.")
        return shot

    def finish(self, outcome):
        if outcome not in {"stopped", "complete", "credits_exhausted"}:
            raise ValueError("Invalid run outcome.")
        counts = self.counts()
        if outcome == "complete" and (counts["Not made yet"] or counts["Needs attention"]):
            raise ValueError("Unsettled shots remain.")
        self.write_reports()
        self.record["stage"] = outcome
        self.save()
        return counts

    def write_reports(self):
        for state, filename in REPORTS.items():
            prompts = [shot["prompt"] for shot in self.shots if shot["state"] == state]
            if not prompts:
                continue
            report = self.folder / filename
            data = "".join(f"{prompt}\n%%%\n" for prompt in prompts).encode("utf-8")
            try:
                with tempfile.NamedTemporaryFile(dir=self.folder, delete=False) as staged:
                    staged.write(data)
                    staged.flush()
                    os.fsync(staged.fileno())
                    temporary = Path(staged.name)
                try:
                    # Windows rename fails if the destination already exists.
                    temporary.rename(report)
                finally:
                    temporary.unlink(missing_ok=True)
            except FileExistsError:
                if report.read_bytes() != data:
                    raise ValueError(f"Existing report differs and was preserved. {report}")


def recovery_jobs(index_path):
    if not index_path.is_file():
        return []
    jobs = []
    for path in json.loads(index_path.read_text(encoding="utf-8")):
        folder = Path(path)
        record = folder / "flowclip-job.json"
        if record.is_file():
            data = json.loads(record.read_text(encoding="utf-8"))
            if data.get("stage") not in {"stopped", "complete", "credits_exhausted"}:
                jobs.append(Job(folder, data))
    return jobs


def remember_job(index_path, folder):
    index_path.parent.mkdir(parents=True, exist_ok=True)
    existing = json.loads(index_path.read_text(encoding="utf-8")) if index_path.is_file() else []
    paths = list(dict.fromkeys([str(folder), *existing]))
    write_record(index_path, paths)
