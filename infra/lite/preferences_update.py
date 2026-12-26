"""Owner-run, schema-neutral update of the already installed LITE pair."""

import hashlib
import json
import re
import secrets
import tarfile
import tempfile

import isolated
from image_chain import archive_images, require

BASE = "8a54dbe1b4304608633b5c37e4445f7b3a00c035"
FILES = ["infra/compose." + n + ".yml" for n in ("prod", "closed", "lite", "lite-host")]
FILES += ["infra/lite/backup.sh"]


def baseline(archive):
    with tarfile.open(archive, "r:gz") as tar:
        return {
            name: hashlib.sha256(tar.extractfile(member).read()).hexdigest()
            for name in FILES
            for member in tar
            if member.name.removeprefix("./") == name and member.isfile()
        }


def prepare(c, folder, undo):
    old = c.repo.parent / "lite23" / ".release-smoke"
    pin = (old / "installed-ca.sha256").read_text().strip()
    require(re.fullmatch("[a-f0-9]{64}", pin), "Missing installed CA")
    previous = old / ("offline-lite-" + BASE[:12])
    require(
        (previous / "PASS").read_text().strip()
        == BASE + " " + c.digest(previous / "SHA256SUMS"),
        "Wrong previous candidate",
    )
    sums = dict(
        line.split()[::-1]
        for line in (previous / "SHA256SUMS").read_text().splitlines()
    )
    require(
        all(sums[f] == c.digest(previous / f) for f in c.files),
        "Previous package changed",
    )
    old_meta = c.release(previous, BASE)
    new_meta = c.verified()

    def images(path, meta):
        tar = path / c.files[2]
        return archive_images(
            tar, meta["images"], (path / (tar.name + ".sha256")).read_text().split()[0]
        )

    before = images(previous, old_meta)
    after = images(c.out, new_meta)
    require(set(before) == set(after) == set(isolated.NAMES), "Unexpected images")
    files = baseline(previous / c.files[1])
    require(files == baseline(c.out / c.files[1]), "Deployment configuration changed")
    require(set(files) == set(FILES), "Missing installed baseline")
    with tarfile.open(previous / c.files[1], "r:gz") as source:
        for member in source:
            name = member.name.removeprefix("./")
            if name in FILES[-2:]:
                (folder / c.Path(name).name).write_bytes(
                    source.extractfile(member).read()
                )
    aliases = {name: name.split(":")[0] + ":prefs-" + c.sha for name in before}
    if not undo:
        tar = folder / "images.tar"
        isolated.rewrite(c.out / c.files[2], tar, aliases)
        rewritten = archive_images(
            tar, {aliases[k]: v[0] for k, v in after.items()}, c.digest(tar)
        )
        require(
            all(rewritten[aliases[k]] == v for k, v in after.items()),
            "Retag changed image identity",
        )
    return {
        "commit": c.sha,
        "pin": pin,
        "files": files,
        "before": before,
        "after": after,
        "aliases": aliases,
        "undo": undo,
    }


def verify_remote(c, info):
    # Fixed read-only commands. No container environment or user data leaves the server.
    checks = [
        "set -eu",
        "cd /etc/copilot-closed",
        "echo '" + info["pin"] + "  root.crt' | sha256sum --quiet -c -",
        "python3 sessions.py health",
        "systemctl is-active --quiet copilot-lite.service",
        "systemctl is-active --quiet copilot-metrics.service",
        "systemctl is-active --quiet copilot-closed-backup.timer",
        """test "$(docker port copilot-lite-caddy-1 443/tcp)" = 127.0.0.1:8443""",
        """test "$(docker exec copilot-lite-postgres-1 psql -XAt -U closed -d closed -c 'select version_num from alembic_version')" = lite_20261223_01""",
    ]
    for name in isolated.NAMES:
        service = name.split(":")[0].removeprefix("copilot-")
        expected = info["after" if name in isolated.APPS else "before"][name]
        ref = info["aliases"][name] if name in isolated.APPS else name
        checks.append(
            "case $(docker inspect -f '{{.State.Running}}|{{.Config.Image}}|{{.Image}}' copilot-lite-"
            + service
            + "-1) in "
            + "|".join("'true|" + ref + "|" + v + "'" for v in expected[:2])
            + ") ;; *) exit 1 ;; esac"
        )
    c.remote("; ".join(checks))
    print("PREFERENCES_HEALTH_OK", c.sha)


def execute(c, action):
    c.source()
    c.scan.scan()
    c.git("merge-base", "--is-ancestor", BASE, c.sha)
    require(
        c.sha != BASE
        and c.git("branch", "--show-current") == "feat/kimi/preferences-wizard",
        "Wrong update branch",
    )
    c.git(
        "diff",
        "--exit-code",
        "--quiet",
        BASE,
        c.sha,
        "--",
        "backend/alembic",
        "backend/src/copilot_api/infrastructure/database",
        *FILES,
    )
    require((c.out / "PASS").is_file(), "Run Build for this SHA first.")
    if action == "CheckPreferencesCI":
        c.verified()
        c.ci(preferences=True)
        print("PREFERENCES_CI_OK", c.sha)
        return
    if action == "PublishPreferences":
        c.verified()
        return c.ci(publish=True, preferences=True)
    undo = action == "UndoPreferences"
    with tempfile.TemporaryDirectory(dir=c.runtime) as tmp:
        folder = c.Path(tmp)
        info = prepare(
            c, folder, action not in {"UpdatePreferences", "PreparePreferences"}
        )
        info.update(action=action, undo=undo)
        if action == "VerifyPreferences":
            return verify_remote(c, info)
        if action == "PreparePreferences":
            print("UPDATE_PACKAGE_CHECKED", c.sha, "No remote operations.")
            return
        if action in {"UpdatePreferences", "EnableYandexRead"}:
            c.ci(preferences=True)
        require(
            input(
                "Close browser sessions. Type "
                + action
                + " to switch API and frontend: "
            )
            == action,
            "Cancelled",
        )
        size = sum(p.stat().st_size for p in folder.iterdir()) // 1048576
        stage = "/root/copilot-preferences-" + secrets.token_hex(10)
        c.remote(
            "set -eu; cd /etc/copilot-closed; echo '"
            + info["pin"]
            + "  root.crt' | sha256sum --quiet -c -; python3 sessions.py health; test $(df -Pm /root | awk 'END{print $4}') -gt "
            + str(4608 + size)
            + "; mkdir -m 700 "
            + stage
        )
        print("Update staging:", stage, flush=True)
        info["backup"] = c.backup()
        (folder / "plan.json").write_text(json.dumps(info), encoding="ascii")
        for name in ["switch_preferences.py", "image_chain.py", "guard.py"]:
            c.shutil.copyfile(c.here / name, folder / name)
        sums = folder / "SHA256SUMS"
        sums.write_text(
            "".join(
                c.digest(f) + "  " + f.name + "\n" for f in sorted(folder.iterdir())
            ),
            encoding="ascii",
            newline="\n",
        )
        c.run(
            c.scp,
            *c.options,
            "-P",
            "22",
            *[p.name for p in folder.iterdir()],
            c.server + ":" + stage + "/",
            cwd=folder,
        )
        c.remote(
            "set -eu; cd "
            + stage
            + "; echo '"
            + c.digest(sums)
            + "  SHA256SUMS' | sha256sum --quiet -c -; sha256sum --quiet -c SHA256SUMS; python3 -EB switch_preferences.py"
        )
        print("Verified backup before switch:", info["backup"])
