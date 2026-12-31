#!/usr/bin/env python3
"""Read-only, low-load public Qwen GGUF model metadata monitor.

This is NOT an AI agent, model downloader, provider, JoTasks dispatcher,
software executor, or permission grant. No environment secrets, no third-
party dependencies and no access to JoTasks' database or worker.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import ssl
from urllib.error import HTTPError
from urllib.request import (
    HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener,
)

REPOS = (
    "Qwen/Qwen2.5-0.5B-Instruct-GGUF",
    "Qwen/Qwen2.5-1.5B-Instruct-GGUF",
    "Qwen/Qwen3-0.6B-GGUF",
    "Qwen/Qwen3-1.7B-GGUF",
)
API_ROOT = "https://huggingface.co/api/models/"
MAX_RESPONSE = 1_048_576
MAX_SNAPSHOTS_TO_READ = 1
MAX_FILES_PER_MODEL = 100


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("METADATA_REDIRECT_NOT_ALLOWED")


def _fetch_one(repo: str) -> dict:
    if repo not in REPOS:
        raise ValueError("REPOSITORY_NOT_ALLOWLISTED")
    # Disable environment HTTP(S) proxies and automatic redirects.
    transport = build_opener(
        ProxyHandler({}), NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))
    request = Request(API_ROOT + repo + "?blobs=true",
                      headers={"User-Agent": "JoControl-ModelCatalog/1.0",
                               "Accept": "application/json"})
    with transport.open(request, timeout=10) as response:
        if response.geturl() != request.full_url:
            raise ValueError("METADATA_REDIRECT_NOT_ALLOWED")
        data = response.read(MAX_RESPONSE + 1)
    if len(data) > MAX_RESPONSE:
        raise ValueError("METADATA_TOO_LARGE")
    return json.loads(data)


def _reduced(repo: str, data: dict) -> dict:
    if type(data) is not dict:
        raise ValueError("METADATA_NOT_OBJECT")
    rev = data.get("sha")
    if type(rev) is not str or not re.fullmatch(r"[0-9a-f]{40}", rev):
        raise ValueError("METADATA_REVISION_INVALID")
    card = data.get("cardData")
    license_id = card.get("license") if type(card) is dict else None
    siblings = data.get("siblings")
    if type(siblings) is not list or len(siblings) > MAX_FILES_PER_MODEL:
        raise ValueError("METADATA_FILES_INVALID")
    models = []
    for entry in siblings:
        if type(entry) is not dict:
            continue
        name, size, lfs = entry.get("rfilename"), entry.get("size"), entry.get("lfs")
        if (type(name) is not str
                or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,120}\.gguf", name)
                or not ("q4_k_m" in name.lower() or "q8_0" in name.lower())
                or type(size) is not int or size < 1 or size > 2_000_000_000
                or type(lfs) is not dict):
            continue
        digest = lfs.get("sha256")
        if type(digest) is not str or not re.fullmatch(r"[0-9a-f]{64}", digest):
            continue
        models.append({"name": name, "size": size, "sha256": digest})
    return {
        "repo": repo, "revision": rev, "license": license_id,
        "files": models[:6],
        "status": ("METADATA_ONLY_UNVERIFIED" if license_id == "apache-2.0"
                   else "LICENSE_REVIEW_REQUIRED"),
        "download": False, "execute": False, "promote": False,
    }


def _previous(directory: Path) -> dict[str, str] | None:
    snapshots = sorted(directory.glob("candidates-*.json"), reverse=True)
    for file in snapshots[:MAX_SNAPSHOTS_TO_READ]:
        if file.is_symlink() or not file.is_file() or file.stat().st_size > 32_768:
            continue
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
            if data.get("schema") != "jocontrol-model-catalog-v1":
                continue
            rows = data.get("candidates", [])
            if type(rows) is list and len(rows) == len(REPOS):
                return {r["repo"]: r["revision"] for r in rows}
        except (ValueError, KeyError, TypeError, OSError):
            pass
    return None


def scan(fetch=_fetch_one, report_dir: Path | None = None, clock=None) -> dict:
    directory = report_dir if report_dir is not None else (
        Path.home() / ".local/state/jocontrol-modelcatalog")
    if directory.is_symlink():
        raise ValueError("CATALOG_DIRECTORY_SYMLINK")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    previous = _previous(directory)
    reduced = [_reduced(repo, fetch(repo)) for repo in REPOS]
    changed = ([] if previous is None
               else [r["repo"] for r in reduced if r["revision"] != previous.get(r["repo"])])
    timestamp = (clock if clock is not None else datetime.now(timezone.utc))
    if timestamp.tzinfo is None:
        raise ValueError("CATALOG_DATE_NOT_AWARE")
    stamp = timestamp.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    report = {
        "schema": "jocontrol-model-catalog-v1",
        "timestamp_utc": stamp, "source": "official_qwen_metadata_only",
        "previous_available": previous is not None,
        "changed_repositories": changed,
        "candidates": reduced,
        "auto_download": False, "auto_test": False,
        "auto_provider_dispatch": False, "auto_promotion": False,
    }
    # Exclusive create: an existing or colliding report is never overwritten.
    path = directory / ("candidates-" + stamp + ".json")
    data = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if len(data.encode("utf-8")) > 32_768:
        raise ValueError("CATALOG_REPORT_OVERSIZED")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    return report


def main():
    report = scan()
    print(json.dumps({
        "status": "METADATA_ONLY",
        "candidates": len(report["candidates"]),
        "previous_available": report["previous_available"],
        "changed_repositories": report["changed_repositories"],
        "all_actions_disabled": True,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
