"""Only resources belonging to this invocation can be removed."""

import msvcrt
import subprocess as sp
from contextlib import contextmanager

from isolated import check, inventory, tags


def project_free(project):
    for typ, field in (("container", "Names"), ("volume", "Name"), ("network", "Name")):
        cmd = ["docker", typ, "ls", *(["-a"] if typ == "container" else [])]
        names = sp.check_output([*cmd, "--format", "{{." + field + "}}"], text=True)
        owned = sp.check_output(
            [*cmd, "-q", "--filter", "label=com.docker.compose.project=" + project],
            text=True,
        )
        check(
            not owned.strip()
            and not any(x.startswith(project) for x in names.splitlines()),
            "Docker name collision: " + project,
        )


def smoke_guard(config, project, images):
    check(config["name"] == project, "Wrong project")
    for group in ("volumes", "networks"):
        for key, v in config[group].items():
            check(
                v["name"] == project + "_" + key and not v.get("external"),
                "Unscoped resource",
            )
            if group == "networks":
                check(
                    v.get("internal") and not v.get("ipam", {}).get("config"),
                    "Non-isolated network",
                )
    for name, s in config["services"].items():
        check(
            s["image"] in images and s.get("pull_policy") == "never", "Unexpected image"
        )
        check(
            not any(
                s.get(k)
                for k in (
                    "ports",
                    "container_name",
                    "build",
                    "privileged",
                    "volumes_from",
                    "external_links",
                )
            ),
            "Unsafe service",
        )
        check(
            s.get("network_mode", "none") == "none"
            and set(s.get("networks", {})) <= set(config["networks"]),
            "Unsafe networks",
        )
        for mount in s.get("volumes", []):
            if mount["type"] == "volume":
                check(mount["source"] in config["volumes"], "Unscoped volume")
            else:
                check(
                    name == "caddy"
                    and mount["type"] == "bind"
                    and mount.get("read_only")
                    and mount["target"] == "/etc/caddy/Caddyfile",
                    "Unexpected host path",
                )


@contextmanager
def lock(here):
    with (here / "owner-build.lock").open("a+b") as fp:
        fp.seek(0)
        try:
            msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("Another Build is active") from exc
        try:
            yield
        finally:
            fp.seek(0)
            msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)


@contextmanager
def managed(project, folder):
    project_free(project)
    initial = inventory()
    build = tags(project, "build")
    load = tags(project, "load")
    check(
        not set(initial).intersection(
            [*build.values(), *load.values(), project + ":test"]
        ),
        "Image name collision",
    )
    imported = {}
    try:
        yield imported
    finally:
        expected = {load[k]: v for k, v in imported.items()}
        for i, name in enumerate(build.values()):
            record = folder / f"{i}.id"
            if record.exists():
                expected[name] = record.read_text().strip()
        failures = []
        for name, value in expected.items():
            if inventory().get(name) != value:
                continue
            try:
                sp.run(["docker", "image", "rm", "--no-prune", name], check=True)
            except sp.CalledProcessError:
                failures.append(name)
        check(not failures, "Could not remove private tags: " + str(failures))
        remaining = inventory()
        check(
            not any(n.startswith(project) for n in remaining),
            "Private tag left behind. Inspect this run only: " + project,
        )
        check(
            all(remaining.get(k) == v for k, v in initial.items()),
            "Pre-existing image inventory changed. No rollback attempted.",
        )
        project_free(project)
