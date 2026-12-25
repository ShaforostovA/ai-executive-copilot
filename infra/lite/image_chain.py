"""Validate the single-platform OCI layout emitted by the LITE builder."""

import hashlib
import json
import re
import subprocess
import tarfile


def require(condition, reason):
    if not condition:
        raise SystemExit(reason)


def archive_images(path, expected, checksum):
    with open(path, "rb") as stream:
        require(
            hashlib.file_digest(stream, "sha256").hexdigest() == checksum,
            "Image TAR digest mismatch",
        )
    with tarfile.open(path, "r:") as tar:
        members = {}
        for member in tar:
            key = member.name.removeprefix("./")
            require(key not in members, "Duplicate TAR entry")
            if member.isdir():
                require(key in {"blobs", "blobs/sha256"}, "Unexpected directory")
            else:
                require(
                    member.isfile()
                    and (
                        key
                        in {"index.json", "manifest.json", "oci-layout", "repositories"}
                        or re.fullmatch("blobs/sha256/[a-f0-9]{64}", key)
                    ),
                    "Unexpected TAR entry",
                )
            members[key] = member

        def read(key):
            require(members[key].size < 16 * 1024 * 1024, "Oversized metadata")
            with tar.extractfile(members[key]) as file:
                return json.load(file)

        checked = set()

        def blob(desc, kind):
            require(
                desc["mediaType"] == "application/vnd.oci.image." + kind,
                "Invalid descriptor type",
            )
            digest = desc["digest"]
            require(re.fullmatch("sha256:[0-9a-f]{64}", digest), "Malformed digest")
            key = digest.replace("sha256:", "blobs/sha256/")
            require(
                key in members and members[key].size == desc["size"],
                "Missing blob or size mismatch",
            )
            if key not in checked:
                with tar.extractfile(members[key]) as file:
                    require(
                        "sha256:" + hashlib.file_digest(file, "sha256").hexdigest()
                        == digest,
                        "Blob digest mismatch",
                    )
                checked.add(key)
            return key

        require(
            read("oci-layout")["imageLayoutVersion"] == "1.0.0", "Invalid OCI layout"
        )
        index = read("index.json")
        require(
            index["schemaVersion"] == 2
            and index["mediaType"] == "application/vnd.oci.image.index.v1+json",
            "Invalid index",
        )
        legacy = {}
        for row in read("manifest.json"):
            (name,) = row["RepoTags"]
            require(name in expected and name not in legacy, "Invalid Docker tags")
            legacy[name] = row
        require(legacy.keys() == expected.keys(), "Missing Docker tag")
        result = {}
        repos = {}
        for desc in index["manifests"]:
            ann = desc["annotations"]
            name = ann["io.containerd.image.name"].removeprefix("docker.io/library/")
            require(name in expected and name not in result, "Invalid OCI name")
            repo, tag = name.rsplit(":", 1)
            require(
                ann["org.opencontainers.image.ref.name"] == tag, "Conflicting OCI tag"
            )
            m = read(blob(desc, "manifest.v1+json"))
            require(
                m["schemaVersion"] == 2 and m["mediaType"] == desc["mediaType"],
                "Invalid manifest",
            )
            cfg = blob(m["config"], "config.v1+json")
            config_id = m["config"]["digest"]
            require(
                config_id == expected[name] and legacy[name]["Config"] == cfg,
                "Release config mismatch: " + name,
            )
            config = read(cfg)
            for platform in (config, desc.get("platform", config)):
                require(
                    (platform["os"], platform["architecture"]) == ("linux", "amd64"),
                    "Wrong platform",
                )
            layers = [blob(layer, "layer.v1.tar") for layer in m["layers"]]
            ids = [layer["digest"] for layer in m["layers"]]
            require(
                layers
                and layers == legacy[name]["Layers"]
                and config["rootfs"] == {"type": "layers", "diff_ids": ids},
                "Layer chain mismatch",
            )
            repos.setdefault(repo, {})[tag] = ids[-1].split(":")[1]
            result[name] = (config_id, desc["digest"], ids)
        require(
            result.keys() == expected.keys() and read("repositories") == repos,
            "Incomplete image set",
        )
        return result


def verify_loaded(images, aliases, *, exclusive=False):
    require(
        aliases.keys() == images.keys() and len(set(aliases.values())) == len(images),
        "Bad image mapping",
    )
    if exclusive:
        inventory = subprocess.check_output(
            ["docker", "image", "ls", "-a", "--format", "{{.Repository}}:{{.Tag}}"],
            text=True,
        ).splitlines()
        require(
            sorted(inventory) == sorted(aliases.values()),
            "Unexpected local images; review required",
        )
    verified = {}
    for name, (config, manifest, layers) in images.items():
        ref = aliases[name]
        (obj,) = json.loads(
            subprocess.check_output(["docker", "image", "inspect", ref])
        )
        require(
            ref in obj["RepoTags"]
            and (obj["Os"], obj["Architecture"]) == ("linux", "amd64"),
            "Loaded name or platform mismatch: " + name,
        )
        require(
            obj["Id"] in (config, manifest)
            and obj["RootFS"]["Type"] == "layers"
            and obj["RootFS"]["Layers"] == layers,
            "Loaded image or layer mismatch: " + name,
        )
        descriptor = obj.get("Descriptor")
        if descriptor:
            require(
                descriptor["digest"] == manifest, "Loaded descriptor mismatch: " + name
            )
        verified[name] = config if obj["Id"] == config else manifest
        print(
            "Verified",
            name,
            "OCI" if verified[name] == manifest else "config",
            flush=True,
        )
    return verified
