"""Worker that runs queued video analyses.

    python -m netra_edge.analysis_worker

Polls the command tier for queued jobs, downloads the recording, runs
`analyze_video`, and hands the report back. Lives in the edge package because
that is where the CV stack already is — torch, ultralytics and opencv are
several GB and have no business in the API image.

It talks to the backend over HTTP rather than to Postgres directly. That costs
a few round trips and buys three things: the worker needs no database
credentials, every claim goes through the same auth and audit path as any
other client, and `POST /analysis/claim` can use `FOR UPDATE SKIP LOCKED`
server-side so running two analyzers is safe with no coordination here.
"""

from __future__ import annotations

import logging
import os
import sys
import tempfile
import time
from pathlib import Path

import httpx

from netra_edge.analyze import analyze_video

log = logging.getLogger("analysis-worker")

API = os.environ.get("NETRA_API_URL", "http://backend:8000").rstrip("/")
EMAIL = os.environ.get("ANALYZER_EMAIL", "")
PASSWORD = os.environ.get("ANALYZER_PASSWORD", "")
POLL_SECONDS = float(os.environ.get("ANALYZER_POLL_SECONDS", "5"))
SAMPLE_EVERY = int(os.environ.get("ANALYZER_SAMPLE_EVERY", "3"))
WEIGHTS = os.environ.get("ANALYZER_WEIGHTS", "yolov8n.pt")
MAX_SECONDS = os.environ.get("ANALYZER_MAX_SECONDS")

# Don't heartbeat more often than this. At one PATCH per analysed frame a
# 10-minute clip would be tens of thousands of writes for a progress bar.
PROGRESS_INTERVAL = 2.0


class Api:
    def __init__(self) -> None:
        self.client = httpx.Client(base_url=API, timeout=60.0)
        self.token: str | None = None

    def login(self) -> None:
        response = self.client.post(
            "/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}
        )
        response.raise_for_status()
        self.token = response.json()["access_token"]
        log.info("authenticated as %s", EMAIL)

    def request(self, method: str, path: str, **kwargs) -> httpx.Response:
        """One retry on 401 — the access token expires every 30 minutes and
        this process outlives that by design."""
        for attempt in (1, 2):
            response = self.client.request(
                method, path,
                headers={"Authorization": f"Bearer {self.token}"},
                **kwargs,
            )
            if response.status_code == 401 and attempt == 1:
                log.info("token expired, re-authenticating")
                self.login()
                continue
            return response
        return response   # unreachable, satisfies the type checker

    def claim(self) -> dict | None:
        response = self.request("POST", "/api/v1/analysis/claim")
        response.raise_for_status()
        body = response.json()
        return body or None

    def video_url(self, job_id: str) -> str:
        response = self.request("GET", f"/api/v1/analysis/{job_id}/video")
        response.raise_for_status()
        return response.json()["url"]

    def progress(self, job_id: str, fraction: float) -> None:
        self.request(
            "PATCH", f"/api/v1/analysis/{job_id}/progress",
            json={"progress": round(min(max(fraction, 0.0), 1.0), 3)},
        )

    def result(self, job_id: str, *, report: dict | None, error: str | None) -> None:
        response = self.request(
            "POST", f"/api/v1/analysis/{job_id}/result",
            json={
                "state": "done" if report else "failed",
                "report": report,
                "error": error,
            },
        )
        response.raise_for_status()


def download(api: Api, job: dict, into: Path) -> Path:
    """Stream the recording to disk. These are gigabytes; never buffer them."""
    url = api.video_url(job["id"])
    suffix = Path(job["filename"]).suffix or ".mp4"
    target = into / f"{job['id']}{suffix}"

    with httpx.stream("GET", url, timeout=300.0, follow_redirects=True) as response:
        response.raise_for_status()
        with target.open("wb") as fh:
            for chunk in response.iter_bytes(1 << 20):
                fh.write(chunk)

    log.info("downloaded %s (%.1f MB)", job["filename"], target.stat().st_size / 1e6)
    return target


def run_job(api: Api, job: dict) -> None:
    job_id = job["id"]
    area = job.get("area_sqm")
    log.info(
        "analysing %s (%s)%s",
        job_id, job["filename"],
        f" at {area} m²" if area else " with no scale — density rules will be inert",
    )

    last_beat = 0.0

    def on_progress(fraction: float, _label: str) -> None:
        nonlocal last_beat
        now = time.monotonic()
        if now - last_beat >= PROGRESS_INTERVAL:
            last_beat = now
            try:
                api.progress(job_id, fraction)
            except Exception:
                # A missed heartbeat is cosmetic. Losing the analysis because
                # the progress bar could not be updated would not be.
                log.debug("progress update failed", exc_info=True)

    with tempfile.TemporaryDirectory(prefix="netra-analysis-") as tmp:
        try:
            video = download(api, job, Path(tmp))
            report = analyze_video(
                video,
                area_sqm=float(area) if area else None,
                homography=[float(v) for v in job["homography"]]
                if job.get("homography")
                else None,
                weights=WEIGHTS,
                sample_every=SAMPLE_EVERY,
                max_seconds=float(MAX_SECONDS) if MAX_SECONDS else None,
                progress=on_progress,
            )
        except Exception as exc:
            # Report the failure rather than dying: the operator is watching a
            # spinner, and a job stuck in 'running' forever is worse than a
            # job that says why it failed.
            log.exception("analysis %s failed", job_id)
            detail = f"{type(exc).__name__}: {exc}"
            try:
                api.result(job_id, report=None, error=detail[:1000])
            except Exception:
                log.exception("could not report the failure either")
            return

    api.result(job_id, report=report, error=None)
    log.info(
        "analysis %s → %s (confidence %.2f)",
        job_id, report["verdict"], report["confidence"],
    )


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )

    if not EMAIL or not PASSWORD:
        log.error(
            "ANALYZER_EMAIL and ANALYZER_PASSWORD must be set — the worker "
            "authenticates like any other client and has no anonymous path"
        )
        return 2

    api = Api()

    # The backend may still be starting; keep trying rather than crash-looping
    # through the container runtime's restart backoff.
    while True:
        try:
            api.login()
            break
        except Exception as exc:
            log.warning("cannot reach %s (%s); retrying in 5s", API, exc)
            time.sleep(5)

    log.info(
        "worker up — polling every %.0fs, every %dth frame, weights %s",
        POLL_SECONDS, SAMPLE_EVERY, WEIGHTS,
    )

    idle_logged = False
    while True:
        try:
            job = api.claim()
        except Exception as exc:
            log.warning("claim failed (%s); retrying", exc)
            time.sleep(POLL_SECONDS)
            continue

        if job is None:
            if not idle_logged:
                log.info("queue empty, waiting")
                idle_logged = True
            time.sleep(POLL_SECONDS)
            continue

        idle_logged = False
        run_job(api, job)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        sys.exit(0)
