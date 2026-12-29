#!/usr/bin/env python3
import argparse
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from release_lib import (
    assert_safe_source_archive,
    create_source_archive,
    safe_extract_tar,
    sha256_file,
    source_files,
    source_tree_digest,
    validate_version,
    write_json,
    write_sha256sums,
)

ROOT = Path(__file__).resolve().parents[1]
POSTGRES_IMAGE = "postgres:18.6"
SYFT_IMAGE = "anchore/syft:v1.38.0"
TRIVY_IMAGE = "aquasec/trivy:0.69.3"
GITLEAKS_IMAGE = "zricethezav/gitleaks:v8.30.1"
SERVICES = {
    "api": ROOT / "docker/api",
    "frontend": ROOT / "frontend",
    "nginx": ROOT / "docker/nginx",
}


def run(command, **kwargs):
    print("+", " ".join(str(part) for part in command), flush=True)
    return subprocess.run([str(part) for part in command], check=True, **kwargs)


def output(command, **kwargs):
    return subprocess.check_output([str(part) for part in command], text=True, **kwargs).strip()


def git_names():
    names = output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=ROOT)
    return [name for name in names.split("\0") if name]


def image_inspect(reference):
    return json.loads(output(["docker", "image", "inspect", reference]))[0]


def image_record(reference):
    inspected = image_inspect(reference)
    if inspected.get("Os") != "linux" or inspected.get("Architecture") != "amd64":
        raise RuntimeError(f"Образ {reference} не является linux/amd64")
    return inspected


def repository_digest(inspected, source):
    prefix = source.split(":", 1)[0] + "@"
    for reference in inspected.get("RepoDigests") or []:
        if reference.startswith(prefix):
            return reference.split("@", 1)[1]
    raise RuntimeError(f"Не найден registry digest для {source}")


def save_state(output_dir, state):
    write_json(output_dir / "release-state.json", state)


def reusable_image(output_dir, state, service):
    record = state.get("images", {}).get(service)
    if not record:
        return False
    archive = output_dir / record["archive"]
    if not archive.is_file() or sha256_file(archive) != record["sha256"]:
        return False
    try:
        if image_record(record["reference"])["Id"] != record["image_id"]:
            return False
    except (subprocess.CalledProcessError, IndexError):
        return False
    print(f"REUSE {service}: {record['reference']}", flush=True)
    return True


def build_service(output_dir, state, service, context, version):
    if reusable_image(output_dir, state, service):
        return
    reference = f"act-processor-{service}:{version}"
    metadata = output_dir / "build" / f"{service}.json"
    metadata.parent.mkdir(parents=True, exist_ok=True)
    run([
        "docker", "buildx", "build", "--platform", "linux/amd64", "--pull",
        "--provenance=false", "--sbom=false", "--load", "--metadata-file", metadata,
        "--tag", reference, context,
    ])
    build_metadata = json.loads(metadata.read_text(encoding="utf-8"))
    digest = build_metadata.get("containerimage.digest")
    if not digest or not digest.startswith("sha256:"):
        raise RuntimeError(f"Buildx не вернул containerimage.digest для {service}")
    inspected = image_record(reference)
    archive = output_dir / "images" / f"{service}.tar"
    archive.parent.mkdir(parents=True, exist_ok=True)
    temporary = archive.with_suffix(".tar.tmp")
    run(["docker", "save", "--output", temporary, reference])
    os.replace(temporary, archive)
    state.setdefault("images", {})[service] = {
        "service": service,
        "reference": reference,
        "archive": archive.relative_to(output_dir).as_posix(),
        "sha256": sha256_file(archive),
        "image_id": inspected["Id"],
        "digest": digest,
        "digest_source": f"build/{service}.json:containerimage.digest",
        "architecture": inspected["Architecture"],
        "os": inspected["Os"],
    }
    save_state(output_dir, state)


def prepare_postgres(output_dir, state, version):
    if reusable_image(output_dir, state, "postgres"):
        return
    run(["docker", "pull", "--platform", "linux/amd64", POSTGRES_IMAGE])
    source = image_record(POSTGRES_IMAGE)
    source_digest = repository_digest(source, POSTGRES_IMAGE)
    reference = f"act-processor-postgres:{version}"
    run(["docker", "tag", POSTGRES_IMAGE, reference])
    inspected = image_record(reference)
    archive = output_dir / "images" / "postgres.tar"
    temporary = archive.with_suffix(".tar.tmp")
    run(["docker", "save", "--output", temporary, reference])
    os.replace(temporary, archive)
    state.setdefault("images", {})["postgres"] = {
        "service": "db",
        "reference": reference,
        "archive": archive.relative_to(output_dir).as_posix(),
        "sha256": sha256_file(archive),
        "image_id": inspected["Id"],
        "digest": source_digest,
        "digest_source": f"{POSTGRES_IMAGE} RepoDigests",
        "source_image": POSTGRES_IMAGE,
        "architecture": inspected["Architecture"],
        "os": inspected["Os"],
    }
    save_state(output_dir, state)


def pull_tools(state):
    tools = {}
    for name, image in (("syft", SYFT_IMAGE), ("trivy", TRIVY_IMAGE), ("gitleaks", GITLEAKS_IMAGE)):
        run(["docker", "pull", "--platform", "linux/amd64", image])
        tools[name] = {"image": image, "digest": repository_digest(image_inspect(image), image)}
    state["tools"] = tools
    return tools


def scan_source(output_dir, state):
    report = output_dir / "reports" / "gitleaks.json"
    if report.is_file():
        print("REUSE source Gitleaks", flush=True)
        return
    report.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="act-release-source-scan-") as temporary:
        source = Path(temporary) / "source"
        safe_extract_tar(output_dir / state["source"]["archive"], source)
        run([
            "docker", "run", "--rm", "--volume", f"{source}:/source:ro",
            "--volume", f"{report.parent}:/out", state["tools"]["gitleaks"]["image"],
            "detect", "--no-git", "--source", "/source", "--config", "/source/.gitleaks.toml",
            "--redact=100", "--report-format", "json", "--report-path", "/out/gitleaks.json",
        ])


def scan_images(output_dir, state):
    sbom_dir = output_dir / "sbom"
    report_dir = output_dir / "reports"
    sbom_dir.mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)
    socket = "/var/run/docker.sock"
    for service in ("api", "frontend", "nginx", "postgres"):
        reference = state["images"][service]["reference"]
        sbom = sbom_dir / f"{service}.cdx.json"
        report = report_dir / f"{service}.trivy.json"
        if not sbom.is_file():
            run([
                "docker", "run", "--rm", "--volume", f"{socket}:{socket}",
                "--volume", f"{sbom_dir}:/out", state["tools"]["syft"]["image"],
                reference, "--platform", "linux/amd64", "--output", f"cyclonedx-json=/out/{sbom.name}",
            ])
        else:
            print(f"REUSE {service} SBOM", flush=True)
        if not report.is_file():
            run([
                "docker", "run", "--rm", "--volume", f"{socket}:{socket}",
                "--volume", f"{report_dir}:/out", "--volume", "act-processor-trivy-cache:/root/.cache",
                state["tools"]["trivy"]["image"], "image", "--platform", "linux/amd64",
                "--scanners", "vuln", "--severity", "HIGH,CRITICAL", "--exit-code", "0",
                "--timeout", "15m", "--format", "json", "--output", f"/out/{report.name}", reference,
            ])
        else:
            print(f"REUSE {service} Trivy", flush=True)


def dependency_versions():
    requirements = [
        line.strip() for line in (ROOT / "docker/api/requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    package_lock = ROOT / "frontend/package-lock.json"
    package = json.loads((ROOT / "frontend/package.json").read_text(encoding="utf-8"))
    return {
        "python_requirements": requirements,
        "frontend_package_lock_sha256": sha256_file(package_lock),
        "frontend_node": "22-alpine",
        "react": package["dependencies"]["react"],
        "vite": package["devDependencies"]["vite"],
        "rapidoc": "15.0.0",
        "postgres": POSTGRES_IMAGE,
    }


def create_bundle(output_dir):
    bundle = output_dir.parent / f"{output_dir.name}.tar.gz"
    temporary = bundle.with_name(bundle.name + ".tmp")
    with tarfile.open(temporary, "w:gz") as archive:
        for path in [output_dir, *sorted(output_dir.rglob("*"))]:
            archive.add(path, arcname=path.relative_to(output_dir.parent), recursive=False)
    os.replace(temporary, bundle)
    checksum = sha256_file(bundle)
    bundle.with_name(bundle.name + ".sha256").write_text(f"{checksum}  {bundle.name}\n", encoding="utf-8")
    return bundle


def main():
    parser = argparse.ArgumentParser(description="Сборка идентифицируемого офлайн-выпуска OCR")
    parser.add_argument("--version", required=True)
    parser.add_argument("--output-root", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    version = validate_version(args.version)
    output_dir = args.output_root.resolve() / f"act-processor-{version}"
    output_dir.mkdir(parents=True, exist_ok=True)

    files = source_files(ROOT, git_names())
    tree_digest = source_tree_digest(files)
    state_path = output_dir / "release-state.json"
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if state["version"] != version or state["source"]["tree_sha256"] != tree_digest:
            raise RuntimeError("VERSION уже использован для другого снапшота; задайте новый номер")
    else:
        source_archive = output_dir / "source" / f"act-processor-{version}-source.tar.gz"
        source_date_epoch = int(output(["git", "show", "-s", "--format=%ct", "HEAD"], cwd=ROOT))
        create_source_archive(files, source_archive, version, source_date_epoch)
        assert_safe_source_archive(source_archive)
        state = {
            "version": version,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "source": {
                "commit_sha": output(["git", "rev-parse", "HEAD"], cwd=ROOT),
                "branch": output(["git", "branch", "--show-current"], cwd=ROOT),
                "worktree_dirty": bool(output(["git", "status", "--porcelain"], cwd=ROOT)),
                "tree_sha256": tree_digest,
                "archive": source_archive.relative_to(output_dir).as_posix(),
                "sha256": sha256_file(source_archive),
            },
        }
        save_state(output_dir, state)
        with tempfile.TemporaryDirectory(prefix="act-release-pii-") as temporary:
            extracted = Path(temporary) / "source"
            safe_extract_tar(source_archive, extracted)
            run([sys.executable, ROOT / "scripts/check_no_pii.py", "--dir", extracted])

    build_service(output_dir, state, "api", SERVICES["api"], version)
    build_service(output_dir, state, "frontend", SERVICES["frontend"], version)
    build_service(output_dir, state, "nginx", SERVICES["nginx"], version)
    prepare_postgres(output_dir, state, version)
    if "tools" not in state:
        pull_tools(state)
        save_state(output_dir, state)
    scan_source(output_dir, state)
    scan_images(output_dir, state)

    manifest = {
        "schema_version": 1,
        "version": version,
        "created_at": state["created_at"],
        "platform": "linux/amd64",
        "source": state["source"],
        "images": [state["images"][name] for name in ("api", "frontend", "nginx", "postgres")],
        "dependencies": dependency_versions(),
        "tools": state["tools"],
        "sbom": [f"sbom/{name}.cdx.json" for name in ("api", "frontend", "nginx", "postgres")],
        "reports": [
            "reports/gitleaks.json",
            *[f"reports/{name}.trivy.json" for name in ("api", "frontend", "nginx", "postgres")],
        ],
        "docker_version": output(["docker", "version", "--format", "{{.Server.Version}}"]),
        "buildx_version": output(["docker", "buildx", "version"]),
    }
    write_json(output_dir / "manifest.json", manifest)
    write_sha256sums(output_dir)
    bundle = create_bundle(output_dir)
    print(f"RELEASE {bundle}")
    print(f"SHA256 {sha256_file(bundle)}")


if __name__ == "__main__":
    main()
