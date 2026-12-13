"""
timers.py
---------
Reminders that survive restarts, saved to timers.json:
- breed:  egg hatches / baby born, every cuddle, juvenile (no more hand-feeding), fully grown
- mating: the female's cooldown is over (earliest and latest)
- timer:  a plain "remind me in 2h" timer

A job only stores its start values. events(job) works out every reminder from them, and
job["fired"] remembers which ones were sent. !cuddled moves the remaining cuddles: the next
cuddle request comes one interval after the cuddle you actually did.
"""

import json
import logging
import os
import time
from pathlib import Path
from typing import NamedTuple

from breeding import BABY_END, BreedingTimes
from timefmt import stamp

log = logging.getLogger("Timers")


class Event(NamedTuple):
    key: str
    at: float
    text: str
    cuddle: int | None = None   # cuddle number, for the "Cuddled" button


def label(job: dict) -> str:
    name = job.get("species") or "Timer"
    return f"{name} \"{job['nickname']}\"" if job.get("nickname") else name


def events(job: dict) -> list[Event]:
    kind = job["kind"]
    if kind == "timer":
        return [Event("done", job["at"], f"⏰ {job['label']}")]
    if kind == "mating":
        return [
            Event("min", job["ready_min"],
                  f"💞 {label(job)} can mate again at the earliest now (at the latest {stamp(job['ready_max'])})"),
            Event("max", job["ready_max"], f"💞 {label(job)}: mating cooldown is over for sure"),
        ]

    # breed
    born, mat = job["born_at"], job["maturation"]
    adult = born + mat
    out = []
    if job["from_egg"]:
        what = "is born" if job["gestation"] else "egg hatches"
        out.append(Event("hatch", born, f"🐣 {label(job)} {what}: start hand-feeding"))
    planned, done = job["cuddles_planned"], job["cuddles_done"]
    for n in range(done + 1, planned + 1):
        at = job["anchor"] + (n - done) * job["interval"]
        if at >= adult:
            break
        out.append(Event(f"cuddle:{n}", at,
                         f"🤗 {label(job)}: cuddle #{n} of {planned} is due "
                         f"(+{job['imprint_per_cuddle'] * 100:.1f}% imprint)", cuddle=n))
    out.append(Event("juvenile", born + BABY_END * mat,
                     f"🦖 {label(job)} is a juvenile: no more hand-feeding, it eats from a trough now"))
    out.append(Event("adult", adult, f"🎉 {label(job)} is fully grown"))
    return sorted(out, key=lambda e: e.at)


class TimerStore:
    def __init__(self, path: Path | str = "timers.json"):
        self.path = Path(path)
        self.jobs: dict[int, dict] = {}
        self.next_id = 1
        self._load()

    # ---------------- persistence ----------------

    def _load(self):
        try:
            if self.path.exists():
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.jobs = {int(k): v for k, v in data.get("jobs", {}).items()}
                self.next_id = int(data.get("next_id", 1))
        except (OSError, ValueError) as e:
            log.error("Could not read %s (starting without timers): %s", self.path, e)

    def _save(self):
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps({"next_id": self.next_id, "jobs": self.jobs}, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def _add(self, job: dict) -> dict:
        job["id"] = self.next_id
        job.setdefault("fired", [])
        self.jobs[self.next_id] = job
        self.next_id += 1
        self._save()
        return job

    # ---------------- adding ----------------

    def add_timer(self, owner: str, notify: dict, seconds: float, text: str, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        return self._add({"kind": "timer", "owner": owner, "notify": notify, "created": now,
                          "at": now + seconds, "label": text})

    def add_mating(self, owner: str, notify: dict, species: str, times: BreedingTimes,
                   nickname: str = "", now: float | None = None) -> dict:
        now = time.time() if now is None else now
        return self._add({"kind": "mating", "owner": owner, "notify": notify, "created": now,
                          "species": species, "nickname": nickname,
                          "ready_min": now + times.mating_min, "ready_max": now + times.mating_max})

    def add_breed(self, owner: str, notify: dict, species: str, times: BreedingTimes, from_egg: bool,
                  nickname: str = "", now: float | None = None) -> dict:
        """from_egg: the egg was just laid / the mother just got pregnant. Otherwise the baby was just born."""
        now = time.time() if now is None else now
        born = now + times.incubation if from_egg else now
        return self._add({
            "kind": "breed", "owner": owner, "notify": notify, "created": now,
            "species": species, "nickname": nickname,
            "from_egg": from_egg, "gestation": times.gestation,
            "born_at": born, "maturation": times.maturation,
            "interval": times.cuddle_interval, "imprint_per_cuddle": times.imprint_per_cuddle,
            "cuddles_planned": times.cuddles_planned, "cuddles_done": 0, "anchor": born,
        })

    # ---------------- reading ----------------

    def upcoming(self, job: dict) -> list[Event]:
        return [e for e in events(job) if e.key not in job["fired"]]

    def listed(self) -> list[dict]:
        """All jobs, the one with the soonest reminder first."""
        def next_at(job):
            pending = self.upcoming(job)
            return pending[0].at if pending else float("inf")
        return sorted(self.jobs.values(), key=next_at)

    def latest_breed(self) -> dict | None:
        breeds = [j for j in self.jobs.values() if j["kind"] == "breed"]
        return max(breeds, key=lambda j: j["created"]) if breeds else None

    # ---------------- changing ----------------

    def due(self, now: float | None = None) -> list[tuple[dict, Event]]:
        """Reminders that are due. Marks them sent and removes finished jobs."""
        now = time.time() if now is None else now
        out = []
        for job_id, job in list(self.jobs.items()):
            pending = self.upcoming(job)
            for event in pending:
                if event.at <= now:
                    job["fired"].append(event.key)
                    out.append((job, event))
            if pending and all(e.at <= now for e in pending):
                del self.jobs[job_id]
        if out:
            self._save()
        return out

    def cuddled(self, job_id: int, now: float | None = None) -> tuple[str, dict | None]:
        """Someone just cuddled this baby. Returns (status, job): status is
        "ok", "done" (all planned cuddles done), "too_soon" (already counted) or "missing"."""
        now = time.time() if now is None else now
        job = self.jobs.get(job_id)
        if not job or job["kind"] != "breed":
            return "missing", None
        if job["cuddles_done"] and now - job["anchor"] < job["interval"] / 2:
            return "too_soon", job
        fired = [int(k.split(":")[1]) for k in job["fired"] if k.startswith("cuddle:")]
        newest_due = max(fired, default=0)
        number = newest_due if newest_due > job["cuddles_done"] else job["cuddles_done"] + 1
        job["cuddles_done"] = min(number, job["cuddles_planned"])
        job["anchor"] = now
        job["fired"] = [k for k in job["fired"]
                        if not (k.startswith("cuddle:") and int(k.split(":")[1]) > job["cuddles_done"])]
        self._save()
        return ("done" if job["cuddles_done"] >= job["cuddles_planned"] else "ok"), job

    def cancel(self, job_id: int) -> dict | None:
        job = self.jobs.pop(job_id, None)
        if job:
            self._save()
        return job
