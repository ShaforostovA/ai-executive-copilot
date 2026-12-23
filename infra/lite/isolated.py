"""Private Docker names for the Windows owner build. Never load release tags here."""

import io
import json
import re
import subprocess as sp
import sys
import tarfile
from pathlib import Path

SERVICES = ("api", "frontend")
BASE = ("postgres:17-alpine", "caddy:2-alpine")
VERSION = "lite-23"
APPS = tuple(f"copilot-{s}:{VERSION}" for s in SERVICES)
NAMES = (*APPS, *BASE)


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def tags(project, phase):
    check(
        re.fullmatch(r"closedcheck[0-9a-f]{24}", project)
        and phase in ("build", "load"),
        "Invalid project",
    )
    return {
        name: f"{project}-{phase}-{i}:local"
        for i, name in enumerate(NAMES)
        if phase == "load" or name in APPS
    }


def normalize(ref):
    return ref.removeprefix("docker.io/").removeprefix("library/")


def qualified(ref):
    return "docker.io/" + ("library/" if "/" not in ref else "") + ref


def metadata(name, data, mapping):
    seen = set()

    def alias(ref):
        old = normalize(ref)
        check(old in mapping, "Unexpected image in archive: " + ref)
        check(old not in seen, "Duplicate image in archive: " + ref)
        seen.add(old)
        return mapping[old]

    if name == "manifest.json":
        for image in data:
            image["RepoTags"] = [alias(t) for t in image["RepoTags"]]
    elif name == "index.json":
        for image in data["manifests"]:
            a = image.get("annotations", {})
            key = "io.containerd.image.name"
            ref = "org.opencontainers.image.ref.name"
            check(key in a or ref in a, "Unnamed OCI descriptor")
            original = a[key] if key in a else a[ref]
            mapped = alias(original)
            if key in a:
                a[key] = qualified(mapped)
            if ref in a:
                check(
                    a[ref] in (original.split(":")[-1], original, normalize(original)),
                    "Conflicting OCI name",
                )
                a[ref] = mapped.split(":")[-1] if key in a else mapped
    elif name == "repositories":
        updated = {}
        for repo, entries in data.items():
            for tag, value in entries.items():
                target, suffix = alias(repo + ":" + tag).rsplit(":", 1)
                updated.setdefault(target, {})[suffix] = value
        data = updated
    check(seen == set(mapping), "Incomplete image names: " + name)
    return data


def rewrite(src, dest, mapping):
    # Only the three top-level name tables change. All configs, digests and layers stay verbatim.
    tables = set()
    check(len(mapping) == len(set(mapping.values())) == 4, "Invalid four-image mapping")
    with (
        tarfile.open(src, "r:") as source,
        tarfile.open(dest, "x:", copybufsize=1024 * 1024) as target,
    ):
        for member in source:
            name = member.name.removeprefix("./")
            check(
                not member.name.startswith("/")
                and ".." not in name.split("/")
                and (member.isfile() or member.isdir()),
                "Unexpected image tar entry",
            )
            if member.isdir():
                target.addfile(member)
                continue
            with source.extractfile(member) as payload:
                if name in ("manifest.json", "index.json", "repositories"):
                    check(
                        name not in tables and member.size < 8 * 1024 * 1024,
                        "Duplicate or oversized image table",
                    )
                    tables.add(name)
                    data = metadata(name, json.load(payload), mapping)
                    buf = json.dumps(data, separators=(",", ":")).encode()
                    member.size = len(buf)
                    member.pax_headers.pop("size", None)
                    target.addfile(member, io.BytesIO(buf))
                else:
                    check(
                        name == "oci-layout"
                        or re.fullmatch(
                            r"blobs/sha256/[0-9a-f]{64}|[0-9a-f]{64}(\.json|/(VERSION|json|layer\.tar))",
                            name,
                        ),
                        "Unsupported Docker archive entry: " + name,
                    )
                    target.addfile(member, payload)
        check("manifest.json" in tables, "Docker manifest missing")


def build_script(repo, folder, project):
    text = (repo / "infra/lite/build_release.sh").read_text()
    root = next(line for line in text.splitlines() if line.startswith("ROOT="))
    text = text.replace(root, 'ROOT="$PWD"')
    text = text.replace(
        "docker build --platform", 'docker build --builder "$DOCKER_CONTEXT" --platform'
    )
    # The bundle contains the original RC2 commit but not the tag ref.
    rc2 = "59ea315e33b469693dddf9d604b8f575d61f1caf"
    text = text.replace(
        "if git diff --quiet v0.1.0-rc2..HEAD",
        f"git merge-base --is-ancestor {rc2} HEAD\nif git diff --quiet {rc2}..HEAD",
    )
    for canonical, local in tags(project, "build").items():
        placeholder = canonical.replace(VERSION, "$" + "{VERSION}")
        check(text.count(placeholder) == 1, "Build template changed")
        text = text.replace(placeholder, local)
    marker = '  cd "$OUTPUT_DIRECTORY"'
    check(text.count(marker) == 2, "Packaging template changed")
    lines = []
    number = 0
    for line in text.splitlines():
        lines.append(line)
        if ' --tag "$' in line:
            var = line.split(" --tag ")[1].split()[0]
            lines.append(
                'docker image inspect --format "{{.Id}}" '
                + var
                + ' > "$RUN_DIR"/'
                + str(number)
                + ".id"
            )
            number += 1
    check(sum(line.endswith(".id") for line in lines) == 2, "Unexpected build count")
    text = "\n".join(lines) + "\n"
    text = text.replace(
        marker,
        marker + '\n  "$PYTHON" "$ISOLATOR" export "$IMAGES_ARCHIVE" "$BUILD_PROJECT"',
        1,
    )
    path = folder / "build-private.sh"
    path.write_text(text, newline="\n")
    return path


def loader_script(original, folder):
    # Run every verification from the pinned loader, translating only the local Docker names.
    text = original.read_text()
    load = 'subprocess.run(["docker", "load", "-i", archive], check=True)'
    inspect = '"{{.Id}} {{.Os}}/{{.Architecture}}", name]'
    check(text.count(load) == text.count(inspect) == 1, "Loader template changed")
    text = text.replace(
        load,
        """import os
sys.path.insert(0,str(Path(os.environ["ISOLATOR"]).parent))
from isolated import import_private
aliases=import_private(Path(archive),os.environ["BUILD_PROJECT"],manifest["images"])""",
    )
    text = text.replace(inspect, inspect.replace(", name]", ", aliases[name]]"))
    path = folder / "verify-private.sh"
    path.write_text(text, newline="\n")
    return path


def inventory():
    rows = sp.check_output(
        [
            "docker",
            "image",
            "ls",
            "--no-trunc",
            "--format",
            "{{.Repository}}:{{.Tag}} {{.ID}}",
        ],
        text=True,
    )
    return {
        k: "sha256:" + v.removeprefix("sha256:")
        for k, v in (row.split() for row in rows.splitlines() if "<none>" not in row)
    }


def import_private(path, project, images):
    aliases = tags(project, "load")
    check(set(images) == set(aliases), "Unexpected manifest")
    local = path.with_name(project + "-private.tar")
    check(not local.exists(), "Temporary archive already exists")
    try:
        rewrite(path, local, aliases)
        check(
            not set(aliases.values()).intersection(inventory()),
            "Private import name collision",
        )
        import os

        (Path(os.environ["RUN_DIR"]) / "import-started").touch(exist_ok=False)
        sp.run(["docker", "load", "-i", local], check=True)
    finally:
        if local.name == project + "-private.tar" and local.is_file():
            local.unlink()
    return aliases


if __name__ == "__main__":
    action, archive, project = sys.argv[1:]
    check(action == "export", "Unexpected operation")
    original = Path(archive)
    private = original.with_suffix(".source.tar")
    mapping = {v: k for k, v in tags(project, "build").items()}
    mapping.update({n: n for n in BASE})
    check(not private.exists(), "Existing source archive")
    original.rename(private)
    rewrite(private, original, mapping)
    private.unlink()
