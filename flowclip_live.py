"""Coordinate verified Chrome actions and the durable run record."""

from pathlib import Path
from threading import Event
from time import monotonic, sleep

from flowclip_core import OMNI, reference_names
from flowclip_job import Job
from flowclip_media import verify_mp4
from flowclip_run import fingerprint, flow_action, open_verified_flow


class RunControl:
    def __init__(self):
        self.ready = Event()
        self.ready.set()
        self.stopping = Event()
        self.emergency = Event()
        self.signals = None

    def attach(self, folder):
        signals = Path(folder) / ".flowclip-controls"
        signals.mkdir(exist_ok=True)
        self.signals = signals
        self.sync()

    def sync(self):
        if self.signals is None:
            return
        for name, enabled in (("stop", self.emergency.is_set()), ("finish", self.stopping.is_set()),
                              ("pause", not self.ready.is_set())):
            flag = self.signals / name
            if enabled:
                flag.touch()
            else:
                flag.unlink(missing_ok=True)

    def pause(self):
        if self.ready.is_set():
            self.ready.clear()
        else:
            self.ready.set()
        self.sync()
        return not self.ready.is_set()

    def stop(self, *, immediate):
        self.stopping.set()
        if immediate:
            self.emergency.set()
        self.ready.set()
        self.sync()

    def checkpoint(self, *, new_action=False):
        while not self.ready.wait(.2):
            pass
        if self.emergency.is_set() or (new_action and self.stopping.is_set()):
            raise InterruptedError("Run stopped by owner.")


def run_live(chrome, folder, record, profiles, progress, control=None):
    job = Job(folder, record)
    control = control or RunControl()
    control.attach(folder)
    settings = record["inputs"]["settings"]
    actions = {**settings, "model": "Omni 1.2 Flash" if settings["model"] == OMNI else "Veo 3.1 - Lite"}
    current = None

    def perform(profile, window, action, **parameters):
        control.checkpoint(new_action=action in {"new_project", "prepare_shot", "generate"})
        return flow_action(chrome, profile, window, action, controls=str(control.signals), **parameters)

    try:
        for profile in profiles:
            control.checkpoint(new_action=True)
            current = job.next_shot()
            if current is None:
                break
            progress(f"Preparing Chrome · {profile.name}")
            window = open_verified_flow(chrome, profile)
            project = perform(profile, window, "new_project")["project"]
            record["active_profile"] = profile.directory
            record["active_project"] = project
            job.save()
            past_shots = [shot for shot in job.shots if shot["state"] == "done" and shot.get("project") == project]
            completed_here = len(past_shots)
            uploaded_here = {
                name for shot in past_shots for name in reference_names(shot["prompt"])
                if name in record["inputs"]["images"]
            }
            while current is not None:
                control.checkpoint(new_action=True)
                number = current["number"]
                progress(f"Checking Flow · Shot {number:03d} · {profile.name}")
                balance = perform(profile, window, "balance", project=project)["balance"]
                prompt = current["prompt"]
                reference_names_for_shot = [
                    name for name in reference_names(prompt) if name in record["inputs"]["images"]
                ]
                references = []
                for name in reference_names_for_shot:
                    source = record["inputs"]["images"][name]
                    path = Path(source["path"])
                    if fingerprint(path) != source["sha256"]:
                        raise ValueError(f"{path.name} changed after the job started.")
                    references.append({"path": str(path), "uploaded": name in uploaded_here})
                prepared = perform(
                    profile, window, "prepare_shot", project=project, prompt=prompt,
                    references=references, previous_count=completed_here, **actions,
                )
                uploaded_here.update(reference_names_for_shot)
                cost = prepared["cost"]
                videos = prepared["videos"]
                if cost > balance:
                    break
                control.checkpoint(new_action=True)
                current["reference_names"] = reference_names_for_shot
                job.begin_submission(number, directory=profile.directory, project=project,
                                     visible_videos=videos, live_cost=cost, live_balance=balance)
                perform(profile, window, "generate", project=project, prompt=prompt, cost=cost,
                        videos=videos, reference_count=len(references))
                progress(f"Waiting for Flow · Shot {number:03d}")
                deadline = monotonic() + 360
                while True:
                    result = perform(profile, window, "locate_video", project=project,
                                     duration=settings["duration"], prompt=prompt, videos=videos,
                                     previous_titles=[shot.get("clip_title") for shot in past_shots],
                                     known_ids=[shot["video_id"] for shot in past_shots])
                    if not result.get("waiting"):
                        break
                    if monotonic() >= deadline:
                        raise ValueError("Flow generation remains unresolved. Review the original project.")
                    control.emergency.wait(8)
                video_id = result["video"]
                job.identify_video(number, video_id=video_id)
                current["editor"] = result["editor"]
                current["clip_title"] = result.get("clip_title")
                job.save()
                output = job.begin_download(number)
                progress(f"Downloading {output.name}")
                perform(profile, window, "download", editor=result["editor"],
                        resolution=settings["resolution"], output=str(output), clip_title=current["clip_title"])
                deadline = monotonic() + 120
                while not output.is_file() or output.with_name(output.name + ".crdownload").exists():
                    control.checkpoint()
                    if monotonic() >= deadline:
                        raise ValueError("The original Chrome transfer has not been verified as complete.")
                    sleep(1)
                verification = verify_mp4(output, resolution=settings["resolution"],
                                          ratio=settings["ratio"], seconds=settings["duration"])
                job.downloaded(number, output, video_id, verification)
                past_shots.append(current)
                completed_here += 1
                current = job.next_shot()
                if current is not None:
                    control.checkpoint(new_action=True)
                    perform(profile, window, "return_to_project", project=project,
                            editor=result["editor"], previous_count=completed_here)
        outcome = "complete" if job.next_shot() is None else "credits_exhausted"
        job.finish(outcome)
        return "Run complete" if outcome == "complete" else "Credits exhausted"
    except InterruptedError as error:
        if current and current["state"] in {"submitting", "generated", "downloading"}:
            job.attention(current["number"], str(error))
        job.finish("stopped")
        return "Stopped"
    except (OSError, ValueError, KeyError) as error:
        if current and current["state"] in {"submitting", "generated", "downloading"}:
            job.attention(current["number"], str(error))
        if control.stopping.is_set():
            job.finish("stopped")
            return "Stopped"
        record["stage"] = "attention"
        record["reason"] = str(error)
        job.save()
        return f"Attention needed · {error}"
