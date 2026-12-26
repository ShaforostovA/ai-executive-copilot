"""Owner-run Windows launcher. No stored SSH credentials, no remote work during Build."""

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess as sp
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

import bench_watch as watch
import isolated
import scan
import scope

here = Path(__file__).resolve().parent
repo = here.parent.parent
runtime = repo / ".release-smoke"
runtime.mkdir(exist_ok=True)
sha = sp.check_output(["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip()
ver = "lite-23"
server = "root@152.228.118.239"
slug = "ai-executive-copilot-team/ai-executive-copilot"
manifest = f"copilot-release-{ver}.manifest.json"
files = [manifest, f"copilot-release-{ver}.tar.gz", f"copilot-images-{ver}.tar"]
files += [x + ".sha256" for x in files]
tools = [
    "guard.py",
    "check-server.sh",
    "install.sh",
    "sessions.py",
    "finish.sh",
    "offline_load.sh",
]
out = runtime / ("offline-lite-" + sha[:12])
openssh = Path(os.environ["SystemRoot"]) / "System32/OpenSSH"
ssh = str(openssh / "ssh.exe")
scp = str(openssh / "scp.exe")
options = [
    "-F",
    "none",
    "-o",
    "StrictHostKeyChecking=yes",
    "-o",
    "ForwardAgent=no",
    "-o",
    "UpdateHostKeys=no",
    "-o",
    "ConnectTimeout=12",
]


def require(ok, msg):
    if not ok:
        raise SystemExit(msg)


def run(*a, **kw):
    return sp.run(list(map(str, a)), check=True, **kw)


def get(*a, **kw):
    return run(*a, stdout=sp.PIPE, **kw).stdout.decode().strip()


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def git(*a):
    return get("git", "-C", repo, *a)


def source():
    require(
        git("rev-parse", "HEAD") == sha and not git("status", "--porcelain"),
        "Wrong or dirty candidate. Preserve changes and review.",
    )
    for rev in ("88efdd4", "4b00d48", "148f834"):
        git("merge-base", "--is-ancestor", rev, sha)
    require((repo / "infra/compose.closed.yml").is_file(), "Closed overlay missing")


def release(out=out, expected_sha=sha):
    m = json.loads((out / manifest).read_text())
    require(
        m.get("profile") == "lite"
        and m["commit"] == expected_sha
        and m["version"] == ver
        and m["platform"] == "linux/amd64"
        and len(m["images"]) == 4
        and m["alembic_head"] == "lite_20261223_01"
        and not m["model_weights_included"],
        "Wrong release",
    )
    for f in files[:3]:
        checksum, target = (out / (f + ".sha256")).read_text().split()
        require(
            target.lstrip("*") == f and digest(out / f) == checksum,
            "Bad archive checksum",
        )
    return m


def verified():
    require(
        (out / "PASS").read_text().strip() == sha + " " + digest(out / "SHA256SUMS"),
        "No successful verification for this package",
    )
    expected = {f: digest(out / f) for f in files + tools + ["benchmark.json"]}
    require(
        (out / "SHA256SUMS").read_text()
        == "".join(f"{v}  {f}\n" for f, v in expected.items()),
        "Package changed",
    )
    for f in tools:
        require(
            digest(out / f)
            == digest(
                repo / "infra/lite/offline_load.sh"
                if f == "offline_load.sh"
                else here / f
            ),
            "Installer changed since build",
        )
    report = json.loads((out / "benchmark.json").read_text())
    require(
        report["passed"]
        and not report["diagnostic"]
        and report["archive_commit"] == sha
        and report["target_seconds"] == 1800
        and watch.accepted(report, 1800)
        and report["commit"] == sha
        and report["archive_sha256"] == digest(out / files[2])
        and report["duration_seconds"] >= 1800
        and report["requests"] >= 1500
        and report["users"] == 5
        and report["mock_sync"]
        and report["p95_ms"] <= 3000
        and report["free_mib"] >= 3072
        and report["reserved_mib"] >= 880,
        "Missing matching load test",
    )
    return release()


def measure(stack, config):
    rows = {}
    for service in ("api", "frontend", "postgres", "caddy"):
        cid = get(*stack, "ps", "-q", service)
        require(re.fullmatch("[0-9a-f]{12,64}", cid), "Missing container " + service)
        raw = get(
            "docker",
            "inspect",
            "--format",
            "{{.State.Running}} {{.State.OOMKilled}} {{.RestartCount}} {{.HostConfig.Memory}} {{.HostConfig.NanoCpus}} {{.HostConfig.MemorySwap}}",
            cid,
        )
        running, oom, restarts, ram, cpu, swap = raw.split()
        spec = config["services"][service]
        require(
            (running, oom, restarts) == ("true", "false", "0"),
            "Unexpected restart or OOM in " + service,
        )
        require(
            int(ram) == int(swap) == int(spec["mem_limit"])
            and int(cpu) == round(float(spec["cpus"]) * 1e9),
            "Runtime limits differ for " + service,
        )
        usage = get(
            *stack,
            "exec",
            "-T",
            service,
            "cat",
            "/sys/fs/cgroup/memory.current",
            "/sys/fs/cgroup/memory.peak",
            "/sys/fs/cgroup/memory.events",
        ).splitlines()
        require(
            "oom_kill 0" in usage and "oom 0" in usage, "Memory pressure " + service
        )
        rows[service] = {
            "current_bytes": int(usage[0]),
            "peak_bytes": int(usage[1]),
            "restarts": int(restarts),
            "oom": False,
        }
    return rows


def blank_stack(tmp, project=None, aliases=None, *, diagnostic=False, archive=None):
    # All networks internal. No host ports, pre-existing projects or DB URLs.
    project = project or "closedcheck" + secrets.token_hex(12)
    aliases = aliases or isolated.tags(project, "load")
    env = tmp / "smoke.env"
    env.write_text(
        "APP_VERSION="
        + ver
        + "\nPOSTGRES_USER=closed\nPOSTGRES_DB=closed\nDOMAIN=localhost\nACME_EMAIL=local@example.invalid\nPOSTGRES_PASSWORD="
        + secrets.token_hex(32)
        + "\nCREDENTIAL_ENCRYPTION_KEY="
        + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
        + "\n"
    )
    override = tmp / "isolated.yml"
    stack = [
        "docker",
        "compose",
        "-p",
        project,
        "--env-file",
        env,
        "-f",
        repo / "infra/compose.prod.yml",
        "-f",
        repo / "infra/compose.closed.yml",
        "-f",
        repo / "infra/compose.lite.yml",
    ]
    config = get(*stack, "config", "--format", "json")
    run(sys.executable, here / "guard.py", input=config.encode())
    base = json.loads(config)
    mapping = {k: {"image": aliases[v["image"]]} for k, v in base["services"].items()}
    override.write_text(
        "services:\n"
        + "".join(
            "  "
            + k
            + ":\n    image: "
            + v["image"]
            + "\n"
            + ("    ports: !reset []\n" if k == "caddy" else "")
            for k, v in mapping.items()
        )
        + "networks:\n  entry:\n    internal: true\n  default:\n    ipam: !reset {}\n"
    )
    stack += ["-f", override]
    config = json.loads(get(*stack, "config", "--format", "json"))
    require(
        all(v.get("internal") for v in config["networks"].values())
        and not any(s.get("ports") for s in config["services"].values()),
        "Smoke isolation failed",
    )
    scope.smoke_guard(config, project, aliases.values())
    start = time.monotonic()
    trace = None
    seconds = 120 if diagnostic else 1800
    try:
        run(
            *stack,
            "up",
            "-d",
            "--no-build",
            "--pull",
            "never",
            "--wait",
            "--wait-timeout",
            "360",
        )
        cold = time.monotonic() - start
        path = (
            runtime
            / "benchmarks"
            / (
                time.strftime("%Y%m%d-%H%M%S")
                + "-"
                + ("short" if diagnostic else "full")
                + "-"
                + project[-8:]
            )
        )
        trace = watch.Trace(path, sha, seconds)
        trace.save(
            "ready",
            project=project,
            cold_seconds=cold,
            archive_commit=archive["commit"],
            archive_sha256=archive["images_archive"]["sha256"],
        )
        for service in watch.SERVICES:
            cid = get(*stack, "ps", "-q", service, timeout=10)
            require(re.fullmatch("[0-9a-f]{12,64}", cid), "Missing " + service)
            trace.ids[service] = cid
        pem = get(
            *stack,
            "exec",
            "-T",
            "caddy",
            "cat",
            "/data/caddy/pki/authorities/local/root.crt",
        )
        time.sleep(8)
        idle = measure(stack, config)
        trace.save("idle", containers=idle)
        creds = []
        for i in range(1, 6):
            c = {
                "organization_slug": "local-live",
                "email": f"local{i}@example.test",
                "password": secrets.token_urlsafe(27),
            }
            creds.append(c)
            values = {
                "COPILOT_ADMIN_ORGANIZATION_SLUG": "local-live",
                "COPILOT_ADMIN_ORGANIZATION_NAME": "Closed",
                "COPILOT_ADMIN_EMAIL": c["email"],
                "COPILOT_ADMIN_PASSWORD": c["password"],
            }
            run(
                *stack,
                "exec",
                "-T",
                *[x for k in values for x in ("-e", k)],
                "api",
                "python",
                "backend/scripts/create_initial_user.py",
                env={**os.environ, **values},
                stdout=sp.DEVNULL,
            )
        run(
            *stack,
            "exec",
            "-T",
            "api",
            "python",
            "backend/scripts/bootstrap_system_admin.py",
            input=b"local-live\nlocal1@example.test\n",
            stdout=sp.DEVNULL,
        )
        code = (here / "sessions.py").read_text().split("def verify(")[0]
        code += (
            "\ncredentials="
            + repr(creds)
            + "\nca="
            + repr(pem)
            + "\n"
            + (here / "local-smoke.py").read_text()
            + "\nsmoke(ca, credentials, Site, ensure)\n"
        )
        for turn in (1, 2):
            trace.stage = f"smoke_{turn}"
            trace.save("smoke")
            if turn == 2:
                run(*stack, "restart", "postgres", "api", "frontend", "caddy")
            run(*stack, "exec", "-T", "api", "python", "-", input=code.encode())
        print(
            f"LITE: five users, {seconds // 60} minutes, internal network only. Keep the lid open.",
            flush=True,
        )
        driver = (
            code.split("smoke(ca, credentials, Site, ensure)")[0]
            + (here / "load_test.py").read_text(encoding="utf-8")
            + f"\nbenchmark(Site, ca, credentials, {seconds})\n"
        )
        trace.stage = "exec"
        trace.snapshot()
        with watch.keep_awake():
            report = watch.supervise(
                ["docker", "exec", "-i", trace.ids["api"], "python", "-u", "-"],
                driver.encode(),
                trace,
                420 if diagnostic else 2700,
            )
        trace.stage = "post_load"
        peak = measure(stack, config)
        report.update(
            cold_seconds=cold,
            idle=idle,
            after=peak,
            commit=sha,
            archive_sha256=archive["images_archive"]["sha256"],
            archive_commit=archive["commit"],
            target_seconds=seconds,
            reserved_mib=880,
        )
        if not watch.accepted(report, seconds):
            raise watch.Stopped("acceptance_failed")
        trace.stage = "restart"
        trace.save("restart", containers=peak)
        run(*stack, "restart", "postgres", "api", "frontend", "caddy")
        check_code = (
            code
            + "\n"
            + (here / "restart_check.py").read_text()
            + "\nverify_restart(Site, ca, credentials[0])\n"
        )
        run(*stack, "exec", "-T", "api", "python", "-", input=check_code.encode())
        after_restart = measure(stack, config)
        trace.stage = "verified"
        report["passed"] = not diagnostic
        report["diagnostic"] = diagnostic
        destination = (
            trace.folder / "diagnostic.json" if diagnostic else out / "benchmark.json"
        )
        destination.write_text(json.dumps(report, indent=2), encoding="utf-8")
        trace.save("short_ok" if diagnostic else "full_ok", containers=after_restart)
        print("Report:", destination, flush=True)
    except BaseException as exc:
        if trace is not None:
            reason = str(exc) if isinstance(exc, watch.Stopped) else type(exc).__name__
            trace.save("failed", reason=reason)
            print("Benchmark stopped:", trace.stage, reason, flush=True)
            trace.snapshot(failed=True, reason=reason)
        raise
    finally:
        run(*stack, "down", "--volumes")


DIAGNOSTIC_BASE = "2908288b651bb4448ea3b70eecd86d2c59b28418"
BASE_MANIFEST = "51e86cb2a3b83f732c3733613811243aa962d3d66668447a53180bb7cad865fa"


def diagnostic_archive():
    # Only for a short test. Do not select an arbitrary partial archive or touch PASS.
    folder = runtime / ("offline-lite-" + DIAGNOSTIC_BASE[:12])
    git("merge-base", "--is-ancestor", DIAGNOSTIC_BASE, sha)
    git(
        "diff",
        "--quiet",
        DIAGNOSTIC_BASE,
        sha,
        "--",
        "backend",
        "frontend",
        "infra/compose*.yml",
        "infra/Caddyfile*",
        ".dockerignore",
    )
    require(
        (folder / manifest).is_file() and digest(folder / manifest) == BASE_MANIFEST,
        "Missing or changed diagnostic archive 2908288",
    )
    info = release(folder, DIAGNOSTIC_BASE)
    require(
        set(info["images"]) == set(isolated.NAMES)
        and info["images_archive"]["sha256"] == digest(folder / files[2]),
        "Unexpected diagnostic images",
    )
    return folder, info


def build(diagnostic=False):
    source()
    scan.scan()
    require(not os.getenv("DOCKER_HOST"), "Unset remote DOCKER_HOST before use")
    context = get("docker", "context", "show")
    require(
        context in ("desktop-linux", "default"),
        "Select local Docker Desktop desktop-linux",
    )
    os.environ["DOCKER_CONTEXT"] = context
    for key in ("BUILDX_BUILDER", "BUILDKIT_HOST", "DOCKER_DEFAULT_PLATFORM"):
        os.environ.pop(key, None)
    endpoint = get(
        "docker",
        "context",
        "inspect",
        context,
        "--format",
        "{{.Endpoints.docker.Host}}",
    )
    require(
        endpoint
        in (
            "npipe:////./pipe/docker_engine",
            "npipe:////./pipe/dockerDesktopLinuxEngine",
        ),
        "Use local Docker Desktop only",
    )
    require(
        get("docker", "version", "--format", "{{.Server.Os}}/{{.Server.Arch}}")
        == "linux/amd64",
        "Start Docker Desktop in Linux/amd64 mode",
    )
    project = "closedcheck" + secrets.token_hex(12)
    print("Private build:", project, flush=True)
    with scope.lock(runtime), tempfile.TemporaryDirectory(dir=runtime) as folder:
        tmp = Path(folder)
        with scope.managed(project, tmp) as imported:
            package(project, tmp, imported, diagnostic=diagnostic)
        if diagnostic:
            print("DIAGNOSTIC_OK (not release acceptance)", sha)
            return
        (out / "PASS").write_text(sha + " " + digest(out / "SHA256SUMS"))
        print("BUILD_VERIFIED", sha)


def package(project, tmp, imported, *, diagnostic=False):
    if not diagnostic:
        require(
            not (out / "PASS").exists(),
            "Verified build already exists. For an installed VPS use PreparePreferences.",
        )
        if out.exists():
            out.rename(out.with_name(out.name + "-partial-" + secrets.token_hex(4)))
        out.mkdir()
    shell = Path(shutil.which("git")).parent.parent / "bin/bash.exe"
    require(shell.is_file(), "Git for Windows with Bash is required")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(
            ("COPILOT_", "COMPOSE_", "POSTGRES_", "DOCKER_HOST", "APP_VERSION")
        )
    }
    env.update(
        PYTHON=Path(sys.executable).as_posix(),
        ISOLATOR=(here / "isolated.py").as_posix(),
        BUILD_PROJECT=project,
        RUN_DIR=tmp.as_posix(),
        PYTHONDONTWRITEBYTECODE="1",
        TAR_OPTIONS="--force-local",
        PYTHONUTF8="1",
    )
    run(sys.executable, "-B", here / "test_isolation.py", env=env)
    run(sys.executable, "-B", here / "validate.py", env=env)
    run(sys.executable, "-B", here / "test_benchmark.py", env=env)
    for check in ("test_transfer.py", "test_yandex_overlay.py", "test_preferences.py"):
        run(
            sys.executable,
            "-B",
            "-m",
            "unittest",
            "discover",
            "-s",
            here,
            "-p",
            check,
            env=env,
        )
    if diagnostic:
        folder, info = diagnostic_archive()
        import_and_test(
            folder, info, project, tmp, imported, shell, env, diagnostic=True
        )
        source()
        return
    run(shutil.which("npm.cmd") or "npm.cmd", "audit", "--prefix", repo / "frontend")
    run(shell, (here / "linux-tests.sh").as_posix(), cwd=repo, env=env)
    run(
        shell,
        isolated.build_script(repo, tmp, project).as_posix(),
        ver,
        ".release-smoke/" + out.name,
        cwd=repo,
        env=env,
    )
    source()
    release()
    for f in tools:
        shutil.copyfile(
            repo / "infra/lite/offline_load.sh" if f == "offline_load.sh" else here / f,
            out / f,
        )
    images = release()["images"]
    built = isolated.tags(project, "build")
    require(set(images) == set(isolated.NAMES), "Unexpected release names")
    for tag, image in images.items():
        require(
            get(
                "docker", "image", "inspect", "--format", "{{.Id}}", built.get(tag, tag)
            )
            == image,
            "Tag changed before import",
        )
    import_and_test(out, release(), project, tmp, imported, shell, env)
    source()
    require(release()["images"] == images, "Package changed after verification")
    (out / "SHA256SUMS").write_text(
        "".join(
            f"{digest(out / f)}  {f}\n" for f in files + tools + ["benchmark.json"]
        ),
        newline="\n",
    )


def import_and_test(
    folder, info, project, tmp, imported, shell, env, *, diagnostic=False
):
    images = info["images"]
    loader = isolated.loader_script(
        (here if diagnostic else folder) / "offline_load.sh", tmp
    )
    try:
        run(shell, loader.as_posix(), ver, "--verify-import", cwd=folder, env=env)
    finally:
        if (tmp / "import-started").exists():
            imported.update(images)
    scope.project_free(project)
    blank_stack(
        tmp,
        project,
        isolated.tags(project, "load"),
        diagnostic=diagnostic,
        archive=info,
    )


def ci(publish=False, *, preferences=False):
    branch = (
        "feat/kimi/preferences-wizard" if preferences else "feat/kimi/lite-settings"
    )
    target = (
        "feat/kimi/lite-settings" if preferences else "feat/kimi/v1-product-completion"
    )
    project = "projects/" + quote(slug, safe="")

    def api(path):
        return json.loads(
            get("glab", "api", "--hostname", "gitlab.com", project + path, cwd=repo)
        )

    require(git("branch", "--show-current") == branch, "Unexpected branch")
    if publish:
        url = "https://gitlab.com/" + slug + ".git"
        require(
            git("ls-remote", "--get-url", url) == url
            and api("")["path_with_namespace"] == slug,
            "Wrong remote",
        )
        ref = "refs/heads/" + branch
        tip = git("ls-remote", url, ref).split()
        if tip:
            git("merge-base", "--is-ancestor", tip[0], sha)
        run(
            "git",
            "-C",
            repo,
            "-c",
            "push.followTags=false",
            "push",
            url,
            sha + ":" + ref,
        )
        if not api(
            "/merge_requests?state=opened&source_branch=" + quote(branch, safe="")
        ):
            run(
                "glab",
                "mr",
                "create",
                "--repo",
                "gitlab.com/" + slug,
                "--source-branch",
                branch,
                "--target-branch",
                target,
                "--title",
                "LITE: time zones, work week and setup"
                if preferences
                else "LITE: managed settings and closed deployment",
                "--description",
                "Experimental profile. See docs/VPS_LITE_DEPLOYMENT.md. Do not merge automatically.",
                "--yes",
                cwd=repo,
            )
        return
    matches = api(
        "/merge_requests?state=opened&source_branch=" + quote(branch, safe="")
    )
    require(len(matches) == 1, "Expected one open LITE MR")
    mr = api("/merge_requests/" + str(matches[0]["iid"]))
    require(
        mr["source_project_id"] == mr["target_project_id"]
        and mr["target_branch"] == target
        and mr["source_branch"] == branch
        and mr["sha"] == sha,
        "Wrong LITE MR",
    )
    pipeline = mr.get("head_pipeline") or {}
    require(
        pipeline.get("sha") == sha and pipeline.get("status") == "success",
        "Exact SHA has no successful GitLab pipeline",
    )
    jobs = api("/pipelines/" + str(pipeline["id"]) + "/jobs?per_page=100")
    require(
        any(j["name"] == "secret_detection" and j["status"] == "success" for j in jobs),
        "Secret Detection missing",
    )
    job = next(
        j for j in jobs if j["name"] == "secret_detection" and j["status"] == "success"
    )
    findings = api(f"/jobs/{job['id']}/artifacts/gl-secret-detection-report.json")
    require(
        findings.get("vulnerabilities") == [],
        "Review GitLab Secret Detection report privately before deploying",
    )


def remote(command, tty=False, **kw):
    return run(ssh, *options, "-p", "22", "-tt" if tty else "-T", server, command, **kw)


def check(size=0):
    remote(f"bash -s -- {size}", input=(here / "check-server.sh").read_bytes())


def deploy():
    source()
    require(
        not (runtime / "installed-ca.sha256").exists(),
        "Existing installation pin. Review before deployment.",
    )
    verified()
    ci()
    check(sum((out / f).stat().st_size for f in files + tools))
    stage = "/root/copilot-transfer-" + secrets.token_hex(8)
    remote("umask 077; mkdir -m 700 " + stage)
    print("Private staging:", stage, flush=True)
    run(
        scp,
        *options,
        "-P",
        "22",
        *files,
        *tools,
        "benchmark.json",
        "SHA256SUMS",
        server + ":" + stage + "/",
        cwd=out,
    )
    checksum = digest(out / "SHA256SUMS")
    remote(
        f'cd {stage} && echo "{checksum}  SHA256SUMS" | sha256sum -c - && sha256sum --quiet -c SHA256SUMS && bash install.sh {sha}'
    )
    ca_hash = (
        remote("sha256sum /etc/copilot-closed/root.crt", stdout=sp.PIPE)
        .stdout.decode()
        .split()[0]
    )
    require(re.fullmatch("[0-9a-f]{64}", ca_hash), "Unexpected CA checksum")
    with (runtime / "installed-ca.sha256").open("x") as pin:
        pin.write(ca_hash)
    print("Now use Account. No passwords were assigned.")


BACKUP_FILES = (
    "database.dump",
    "budget.tar",
    "postgres.image",
    "VERIFIED",
    "SHA256SUMS",
)


def unpack_backup(stream, target, stamp):
    # No extractall, links, directories, paths, duplicates or unrequested members.
    with tarfile.open(fileobj=stream, mode="r:") as archive:
        for name in BACKUP_FILES:
            member = archive.next()
            require(
                member
                and member.name == name
                and member.isreg()
                and not member.sparse
                and member.size > 0,
                "Invalid backup member",
            )
            if name in BACKUP_FILES[2:]:
                require(member.size < 1024, "Oversized backup metadata")
            with archive.extractfile(member) as src, (target / name).open("xb") as dest:
                shutil.copyfileobj(src, dest)
            require(
                (target / name).stat().st_size == member.size, "Short backup member"
            )
        end = archive.offset
        require(archive.next() is None, "Unexpected backup member")
        stream.seek(end)
        required = 1024 + (-(end + 1024)) % tarfile.RECORDSIZE
        padding = stream.read(required + 1)
        require(
            len(padding) == required and not any(padding),
            "Incomplete or trailing archive",
        )
    require(
        (target / "VERIFIED").read_bytes() == (stamp + "\n").encode(), "Wrong timestamp"
    )
    require(
        (target / "SHA256SUMS").read_bytes()
        == "".join(f"{digest(target / x)}  {x}\n" for x in BACKUP_FILES[:3]).encode(),
        "Offsite checksum mismatch",
    )


def backup(stamp=None):
    if stamp is None:
        result = remote(
            "bash /etc/copilot-closed/finish.sh", stdout=sp.PIPE
        ).stdout.decode()
        match = re.search(r"^VERIFIED=([0-9]{8}T[0-9]{6}Z)$", result, re.MULTILINE)
        require(match, "No verified backup")
        stamp = match[1]
    require(re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", stamp), "Invalid timestamp")
    print("Server snapshot:", stamp, flush=True)
    target = runtime / ("private-backup-" + stamp)
    require(not target.exists(), "Copy already exists. Preserving it.")
    partial = runtime / (".partial-" + stamp + "-" + secrets.token_hex(6))
    partial.mkdir()
    run(
        "icacls",
        partial,
        "/inheritance:r",
        "/grant:r",
        get("whoami") + ":(OI)(CI)F",
        stdout=sp.DEVNULL,
    )
    try:
        # Windows OpenSSH 8.6 defaults to legacy SCP. Binary stdout never passes through PowerShell.
        with tempfile.TemporaryFile(dir=partial) as stream:
            remote(
                "set -eu; cd /var/backups/copilot-closed/"
                + stamp
                + '; test "$(cat VERIFIED)" = '
                + stamp
                + "; sha256sum --quiet -c SHA256SUMS >&2; exec tar --format=ustar -cf - -- "
                + " ".join(BACKUP_FILES),
                stdout=stream,
                timeout=1800,
            )
            stream.seek(0)
            unpack_backup(stream, partial, stamp)
        partial.rename(target)
    except (OSError, sp.SubprocessError, tarfile.TarError, SystemExit) as exc:
        raise SystemExit(
            "Local backup incomplete. Preserve staging. Retry with -Action RetryBackup and timestamp "
            + stamp
            + " ("
            + type(exc).__name__
            + ")"
        ) from None
    print("BACKUP_VERIFIED", target)
    return stamp


def tunnel():
    data = remote(
        "cd /etc/copilot-closed && sha256sum root.crt && cat root.crt", stdout=sp.PIPE
    ).stdout
    header, pem = data.split(b"\n", 1)
    fingerprint = hashlib.sha256(pem).hexdigest()
    require(
        header.split()[0].decode() == fingerprint
        and (runtime / "installed-ca.sha256").read_text().strip() == fingerprint
        and pem.startswith(b"-----BEGIN CERTIFICATE-----")
        and b"PRIVATE" not in pem,
        "CA mismatch",
    )
    cert = runtime / ("public-" + fingerprint + ".crt")
    if not cert.exists():
        cert.write_bytes(pem)
    require(digest(cert) == fingerprint, "Local CA changed")
    print(
        "Trust only in a dedicated browser profile:",
        cert,
        "SHA256",
        fingerprint,
        flush=True,
    )
    print(
        "Keep this terminal open: https://localhost:8443  organization local-live",
        flush=True,
    )
    from sessions import Site

    with sp.Popen(
        [
            ssh,
            *options,
            "-p",
            "22",
            "-N",
            "-o",
            "ExitOnForwardFailure=yes",
            "-L",
            "127.0.0.1:8443:127.0.0.1:8443",
            server,
        ]
    ) as proc:
        try:
            client = Site("https://localhost:8443", cert)
            client.ready()
            client.request("/api/v1/auth/me", code=401)
            require(proc.poll() is None, "Tunnel closed")
            print("TUNNEL_HTTPS_READY", flush=True)
            require(proc.wait() == 0, "SSH disconnected")
        finally:
            if proc.poll() is None:
                proc.terminate()


def main(action):
    if action in (
        "Check",
        "Deploy",
        "Tunnel",
        "Account",
        "Resume",
        "Backup",
        "RetryBackup",
        "Rollback",
        "UpdatePreferences",
        "UndoPreferences",
        "EnableYandexRead",
        "DisableYandexRead",
        "VerifyPreferences",
    ):
        keygen = openssh / "ssh-keygen.exe"
        identities = get(
            keygen, "-F", "152.228.118.239", "-f", Path.home() / ".ssh/known_hosts"
        )
        fingerprints = get(keygen, "-lf", "-", input=(identities + chr(10)).encode())
        print(fingerprints)
        require(
            input("Host fingerprint verified in new VPS console? Type YES: ") == "YES",
            "SSH cancelled",
        )
    if action in ("Build", "Benchmark"):
        for k in list(os.environ):
            if k.startswith(
                ("COMPOSE_", "POSTGRES_", "COPILOT_", "GIGACHAT_")
            ) or k in (
                "DOMAIN",
                "ACME_EMAIL",
                "APP_VERSION",
                "CREDENTIAL_ENCRYPTION_KEY",
            ):
                del os.environ[k]
        build(diagnostic=action == "Benchmark")
    elif action in (
        "PreparePreferences",
        "UpdatePreferences",
        "UndoPreferences",
        "PublishPreferences",
        "CheckPreferencesCI",
        "EnableYandexRead",
        "DisableYandexRead",
        "VerifyPreferences",
    ):
        import preferences_update

        preferences_update.execute(sys.modules[__name__], action)
    elif action == "Publish":
        source()
        verified()
        scan.scan()
        ci(publish=True)
    elif action == "Check":
        check()
    elif action == "Deploy":
        deploy()
    elif action in ("Account", "Resume"):
        remote(
            "python3 /etc/copilot-closed/sessions.py"
            + (" resume" if action == "Resume" else ""),
            tty=True,
        )
        backup()
    elif action == "RetryBackup":
        backup(input("Server snapshot timestamp: ").strip())
    elif action == "Backup":
        backup()
    elif action == "Tunnel":
        tunnel()
    elif action == "Rollback":
        remote("bash /etc/copilot-closed/rollback")
    elif action == "Status":
        source()
        print("Candidate", sha)
        print(
            "Build verification:",
            bool(verified()) if (out / "PASS").exists() else "pending",
        )
        print("No server changes.")
    else:
        raise SystemExit("Unknown action")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except watch.Stopped as e:
        raise SystemExit(f"LITE stopped: {e}") from None
    except sp.CalledProcessError as e:
        raise SystemExit(
            f"Command failed: {Path(e.cmd[0]).name} ({e.returncode})"
        ) from None
    except OSError as e:
        raise SystemExit(
            f"Local prerequisite or file unavailable: {e.filename}"
        ) from None
