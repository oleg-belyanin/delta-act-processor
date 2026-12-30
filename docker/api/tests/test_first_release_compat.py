"""Исполняем загрузчик из инструкции. Архивы синтетические, Docker не вызывается."""
import hashlib
import io
import json
import re
import subprocess
import tarfile
from pathlib import Path
from types import ModuleType

import pytest

DOC = (Path(__file__).resolve().parents[3] / "docs/admin-first-start.md").read_text()
CODE, = (s for s in re.findall(r"<<'PY'\n(.*?)\nPY\n", DOC, re.S) if "ALL_IMAGES_CHECKED" in s)


def encoded(value):
    return json.dumps(value, separators=(",", ":")).encode()


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def make_image(root, service, name, case):
    version = "v2026.12.29.2"
    ref = f"act-processor-{name}:{version}"
    path = root / "images" / f"{name}.tar"
    with tarfile.open(path, "w") as archive:
        def add(key, data):
            entry = tarfile.TarInfo(key)
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))

        def blob(data, kind):
            desc = {"digest": digest(data), "size": len(data), "mediaType": "application/vnd.oci.image." + kind}
            if case == "bad-layer" and kind == "layer.v1.tar":
                data = b"!" * len(data)
            add(desc["digest"].replace("sha256:", "blobs/sha256/"), data)
            return desc

        layer = blob(name.encode(), "layer.v1.tar")
        diff = layer["digest"]
        cfg = blob(encoded({"architecture": "arm64" if case == "arm" else "amd64",
                            "os": "linux", "rootfs": {"diff_ids": [diff]}}), "config.v1+json")
        mid = cfg["digest"]
        desc = blob(encoded({"layers": [layer], "config": cfg}), "manifest.v1+json")
        desc["annotations"] = {"io.containerd.image.name": "docker.io/library/" + ref,
                               "org.opencontainers.image.ref.name": version}
        if case == "index-arm":
            desc["platform"] = {"architecture": "arm64", "os": "linux"}
        record = {"RepoTags": [ref] + (["other:tag"] if case == "tag" else []),
                  "Config": mid.replace("sha256:", "blobs/sha256/"),
                  "Layers": [diff.replace("sha256:", "blobs/sha256/")]}
        add("manifest.json", encoded([record] * (2 if case == "two" else 1)))
        add("index.json", encoded({"manifests": [desc] * (2 if case == "index-two" else 1)}))
        add("repositories", encoded({ref.split(":")[0]: {version: "test"}}))
        if case == "duplicate":
            add("index.json", b"{}")
        if case == "link":
            link = tarfile.TarInfo("link")
            link.type = tarfile.SYMTYPE
            link.linkname = "manifest.json"
            archive.addfile(link)
    source = mid if name != "postgres" else "sha256:e3d24f6906d0760bf4da0dae872415391ededefad23fd471c47dc53b0ddf3c42"
    (root / "build" / f"{name}.json").write_bytes(encoded({"containerimage.digest": mid}))
    return {"reference": ref, "service": service, "image_id": mid, "digest": source, "os": "linux",
            "architecture": "amd64", "archive": f"images/{name}.tar",
            "sha256": "0"*64 if case == "hash" else digest(path.read_bytes())[7:]}, diff


def setup_loader(tmp_path, case):
    mod = ModuleType("pilot")
    exec(compile(CODE, "admin-first-start.md", "exec"), mod.__dict__)
    for name in ("images", "build"):
        (tmp_path / name).mkdir()
    images, outputs, loads = [], {}, []
    for service, name in mod.SERVICES.items():
        im, diff = make_image(tmp_path, service, name, case if service == "db" else "")
        images.append(im)
        outputs[im["reference"]] = {"Id": im["image_id"], "Os": "linux", "Architecture": "amd64",
                                    "RepoTags": [im["reference"]], "RootFS": {"Layers": [diff]}}

    def docker(*args, stream=None):
        if args[0] == "version":
            cli = {"ApiVersion": "1.45", "Version": "26.1.5+dfsg1", "Os": "linux", "Arch": "amd64"}
            if case in ("modern", "no-flag", "load-error"):
                cli.update(ApiVersion="1.55", Version="29.6.1")
            server = dict(cli)
            if case == "mixed":
                server["ApiVersion"] = "1.44"
            return json.dumps({"Client": cli, "Server": server})
        if args == ("load", "--help"):
            return "" if case == "no-flag" else "--platform"
        if args[:2] == ("image", "ls"):
            return images[-1]["reference"] + " sha256:conflict" if case == "collision" else ""
        if args[0] == "load":
            assert digest(stream.read())[7:] == images[len(loads)]["sha256"]
            loads.append(args[1:])
            if case == "load-error":
                raise subprocess.CalledProcessError(1, args)
            return ""
        assert args[:2] == ("image", "inspect")
        data = outputs[args[2]]
        if case == "id":
            data["Id"] = "wrong"
        elif case == "layer":
            data["RootFS"]["Layers"] = ["sha256:" + "0"*64]
        elif case == "platform":
            data["Architecture"] = "arm64"
        return json.dumps([data])

    mod.docker = docker
    return mod, images, loads


@pytest.mark.parametrize("case", ["legacy", "modern"])
def test_all_four(tmp_path, case, capsys):
    mod, images, loads = setup_loader(tmp_path, case)
    mod.load_all(tmp_path, images)
    assert loads == ([()] if case == "legacy" else [("--platform", "linux/amd64")]) * 4
    assert capsys.readouterr().out.count("OK act-processor-") == 4


@pytest.mark.parametrize("case,reason", [
    ("arm", "FOREIGN_PLATFORM"), ("index-arm", "INDEX_PLATFORM"), ("tag", "TAG_MISMATCH"),
    ("two", "AMBIGUOUS_IMAGE"), ("index-two", "AMBIGUOUS_IMAGE"), ("bad-layer", "LAYER_DIGEST"),
    ("duplicate", "TAR_ENTRY"), ("link", "TAR_ENTRY"), ("hash", "IMAGE_SHA256"),
    ("no-flag", "UNSUPPORTED_DOCKER"), ("mixed", "UNSUPPORTED_DOCKER"), ("collision", "TAG_CONFLICT"),
    ("missing", "IMAGE_SET"), ("db-source", "POSTGRES_SOURCE"),
])
def test_preflight_before_any_load(tmp_path, case, reason):
    mod, images, loads = setup_loader(tmp_path, case)
    if case == "missing":
        images.pop()
    elif case == "db-source":
        images[-1]["digest"] = images[-1]["image_id"]
    with pytest.raises(SystemExit, match=reason):
        mod.load_all(tmp_path, images)
    assert not loads


@pytest.mark.parametrize("case,reason", [
    ("id", "LOADED_ID"), ("layer", "LOADED_OCI_DIGEST"), ("platform", "LOADED_PLATFORM"),
])
def test_stop_after_first_mismatch(tmp_path, case, reason):
    mod, images, loads = setup_loader(tmp_path, case)
    with pytest.raises(SystemExit, match=reason):
        mod.load_all(tmp_path, images)
    assert loads == [()]


def test_no_automatic_fallback(tmp_path):
    mod, images, loads = setup_loader(tmp_path, "load-error")
    with pytest.raises(subprocess.CalledProcessError):
        mod.load_all(tmp_path, images)
    assert loads == [("--platform", "linux/amd64")]


@pytest.mark.parametrize("case,expected", [
    ("pilot", "SINGLE_AMD64"), ("standard", "PLATFORM_FLAG"), ("ram", "RAM_CHECK"),
    ("available", "RAM_CHECK"), ("space", "SPACE_CHECK"), ("mixed", "UNSUPPORTED_DOCKER"),
    ("project", "PROJECT_PRESENT"), ("compose", "COMPOSE_CHECK"), ("arch", "ENGINE_PLATFORM"),
    ("python", "OS_PYTHON_CHECK"),
])
def test_preflight(case, expected, monkeypatch, capsys):
    import os
    import sys
    from types import SimpleNamespace
    from unittest.mock import patch

    preflight, = (s for s in re.findall(r"<<'PY'\n(.*?)\nPY\n", DOC, re.S) if "PILOT_PROFILE_OK" in s)
    standard = case == "standard"

    def read(path):
        if str(path) == "/etc/os-release":
            return 'ID=ubuntu\nVERSION_ID="24.04"' if standard else 'ID=debian\nVERSION_ID="13"'
        assert str(path) == "/proc/meminfo"
        total = 14 if case == "ram" else 15
        available = 3 if case == "available" else 4
        return f"MemTotal: {total*1024**2} kB\nMemAvailable: {available*1024**2} kB"

    def output(args, **kw):
        assert args[:3] == ["docker", "--host", "unix:///var/run/docker.sock"]
        cmd = " ".join(args[3:])
        if cmd.startswith("version "):
            data = dict(ApiVersion="1.55" if standard else "1.45", Version="29.6.1" if standard else "26.1.5+dfsg1",
                        Os="linux", Arch="arm64" if case == "arch" else "amd64")
            return json.dumps({"Client": data, "Server": {**data, "ApiVersion": "1.44"} if case == "mixed" else data})
        if cmd.startswith("ps "):
            return "container" if case == "project" else ""
        if cmd.startswith("volume ls"):
            return ""
        return {"load --help": "--platform", "compose version --short": "2.26.1-4",
                "compose up --help": "" if case == "compose" else "--wait",
                "info --format {{.DockerRootDir}}": "/var/lib/docker"}[cmd]

    monkeypatch.setattr(subprocess, "check_output", output)
    monkeypatch.setattr(Path, "read_text", read)
    monkeypatch.setattr(sys, "argv", ["-", "/home/test"])
    py = (3, 12) if standard or case == "python" else (3, 13)
    # Все пути относятся к одному разделу. Суммарный резерв — 14 ГиБ.
    fs = SimpleNamespace(f_bavail=13 if case == "space" else 14, f_frsize=1024**3)
    with patch.object(sys, "version_info", py), patch.object(os, "stat", return_value=SimpleNamespace(st_dev=1)), \
            patch.object(os, "statvfs", return_value=fs):
        if case in ("pilot", "standard"):
            exec(preflight, {})
            assert capsys.readouterr().out.splitlines() == ["LOAD_MODE=" + expected, "PILOT_PROFILE_OK"]
        else:
            with pytest.raises(SystemExit, match=expected):
                exec(preflight, {})
