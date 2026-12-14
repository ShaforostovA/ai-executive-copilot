"""RC8.2 mock vertical slice over HTTP (synthetic audio only, no external services).

upload synthetic WAV → PostgreSQL queue → worker → transcript → minutes → audio Range
→ export → delete. Run against a local API with COPILOT_TRANSCRIPTION_PROVIDER=mock and a
running `python -m copilot_api.transcription worker` (see docs/RC8_LOCAL_DEMO.md):

    COPILOT_DEMO_PASSWORD=... python scripts/rc8_vertical_slice.py \\
        --base-url http://127.0.0.1:8000 --organization demo --email demo@example.test

Prints a JSON report of the steps (counts and statuses, no transcript text). Exit code 0 only
if every step passed.
"""

import argparse
import io
import json
import math
import os
import struct
import sys
import time
import wave

import httpx


def synthetic_wav(seconds: float = 12.0, rate: int = 8000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes(
            b"".join(
                struct.pack("<h", int(6000 * math.sin(2 * math.pi * 440 * i / rate)))
                for i in range(int(seconds * rate))
            )
        )
    return buffer.getvalue()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--origin", default="http://127.0.0.1:5173")
    parser.add_argument("--organization", default="demo")
    parser.add_argument("--email", default="demo@example.test")
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--keep", action="store_true", help="do not delete the recording")
    args = parser.parse_args(argv)
    password = os.environ.get("COPILOT_DEMO_PASSWORD")
    if not password:
        print("Set COPILOT_DEMO_PASSWORD (local synthetic password only).", file=sys.stderr)
        return 2

    report: dict[str, object] = {}
    base = f"{args.base_url}/api/v1"
    with httpx.Client(headers={"Origin": args.origin}, timeout=60) as client:

        def check(name: str, response: httpx.Response, expected: int) -> httpx.Response:
            report[name] = response.status_code
            if response.status_code != expected:
                report["failed_step"] = name
                report["error"] = response.text[:300]
                raise SystemExit(1)
            return response

        try:
            check(
                "login",
                client.post(
                    f"{base}/auth/login",
                    json={
                        "organization_slug": args.organization,
                        "email": args.email,
                        "password": password,
                    },
                ),
                200,
            )
            caps = check("capabilities", client.get(f"{base}/meetings/capabilities"), 200).json()
            report["mock_transcription"] = caps["mock_transcription"]
            audio = synthetic_wav(60.0)  # the mock script needs ~60 s for decisions and tasks
            created = check(
                "create",
                client.post(
                    f"{base}/meetings/recordings",
                    json={
                        "title": "Синтетическая проверка RC8.2",
                        "file_name": "synthetic.wav",
                        "size_bytes": len(audio),
                        "meeting_at": "2026-12-14T10:00:00+05:00",
                        "consent_confirmed": True,
                        "consent_text_version": caps["consent_text_version"],
                        "retention_policy": "keep_for_playback",
                    },
                ),
                201,
            ).json()
            recording_id = created["recording"]["recording_id"]
            report["recording_id"] = recording_id
            check(
                "upload",
                client.put(
                    f"{args.base_url}{created['upload_url']}",
                    content=audio,
                    headers={"Content-Type": "application/octet-stream"},
                ),
                202,
            )
            started = time.monotonic()
            status = None
            while time.monotonic() - started < args.timeout:
                status = client.get(f"{base}/meetings/recordings/{recording_id}").json()
                if status["status"] in ("READY", "FAILED", "CANCELLED"):
                    break
                time.sleep(1)
            report["status"] = status and status["status"]
            report["processing_seconds"] = round(time.monotonic() - started, 1)
            if not status or status["status"] != "READY":
                report["failed_step"] = "processing"
                raise SystemExit(1)
            transcript = check(
                "transcript",
                client.get(f"{base}/meetings/recordings/{recording_id}/transcript"),
                200,
            ).json()
            report["segments"] = len(transcript["segments"])
            report["mock_transcript"] = transcript["mock_transcript"]
            minutes = check(
                "minutes", client.get(f"{base}/meetings/recordings/{recording_id}/minutes"), 200
            ).json()
            report["decisions"] = len(minutes["decisions"])
            report["action_items"] = len(minutes["action_items"])
            part = check(
                "audio_range",
                client.get(
                    f"{base}/meetings/recordings/{recording_id}/audio",
                    headers={"Range": "bytes=0-1023"},
                ),
                206,
            )
            report["audio_range_bytes"] = len(part.content)
            check("export", client.get(f"{base}/meetings/recordings/{recording_id}/export"), 200)
            if not args.keep:
                check(
                    "delete",
                    client.delete(f"{base}/meetings/recordings/{recording_id}"),
                    204,
                )
                check(
                    "deleted",
                    client.get(f"{base}/meetings/recordings/{recording_id}"),
                    404,
                )
            report["ok"] = True
        except SystemExit:
            report["ok"] = False
        except httpx.HTTPError as error:
            report["ok"] = False
            report["error"] = type(error).__name__
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
