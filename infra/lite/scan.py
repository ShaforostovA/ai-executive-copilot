"""Local preflight. Does not replace GitLab Secret Detection."""

import re
import subprocess
from pathlib import Path

pattern = rb"-----BEGIN (?:OPENSSH |RSA |EC |ENCRYPTED )?PRIVATE KEY-----[\r\n]+[A-Za-z0-9+/]{40}|(?:glpat-|ghp_|github_pat_|sk-[A-Za-z0-9_-]{4})[A-Za-z0-9_-]{20,}|AKIA[A-Z0-9]{16}|[0-9]{8,12}:[a-zA-Z0-9_-]{34,}|(?im:^\s*(?:GIGACHAT_CREDENTIALS|TELEGRAM_BOT_TOKEN|CREDENTIAL_ENCRYPTION_KEY|POSTGRES_PASSWORD)[ \t]*=[ \t]*[A-Za-z0-9_+/=-]{25,})"
repo = Path(__file__).resolve().parents[2]


def git(*args):
    return subprocess.check_output(["git", "-C", repo, *args])


def scan():
    bad = set()
    for sha in git("rev-list", "148f834..HEAD").splitlines():
        rev = sha.decode("ascii")
        for item in git(
            "diff-tree",
            "--no-commit-id",
            "-r",
            "--diff-filter=ACMRT",
            "--name-only",
            "-z",
            rev + "^",
            rev,
        ).split(b"\0"):
            if not item:
                continue
            path = item.decode()
            if (
                Path(path).name.startswith((".env", "CODEX_"))
                or path.endswith(
                    (
                        ".dump",
                        ".bundle",
                        ".pem",
                        ".key",
                        ".tar",
                        ".mp3",
                        ".wav",
                        ".flac",
                        ".safetensors",
                    )
                )
                or re.search(pattern, git("show", rev + ":" + path))
            ):
                bad.add(path)
    if bad:
        raise SystemExit("Review files before publication: " + ", ".join(sorted(bad)))
    print("Local changed-file credential patterns clear")


if __name__ == "__main__":
    scan()
