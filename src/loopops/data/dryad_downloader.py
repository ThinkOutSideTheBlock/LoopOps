#!/usr/bin/env python3
"""Download Dryad files individually with transient TLS/network retries.

Dryad file records may expose stash:download or the legacy
stash:file-download relation. Credentials and access tokens remain in memory.
Cross-host redirects strip authentication headers. Each file is checked
against Dryad's published size and SHA-256 digest. Transient connection
and TLS handshake failures are retried up to seven attempts per file.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

BASE_URL = "https://datadryad.org"
API_BASE = f"{BASE_URL}/api/v2"
API_VERSION = "2.1.0"
DOI = "10.5061/dryad.6hdr7srbv"
DOI_PATH = urllib.parse.quote(f"doi:{DOI}", safe="")
USER_AGENT = "LoopOps-Dryad-Individual-Acquisition/0.3"
DEFAULT_OUTPUT = Path("data/raw/dryad_6hdr7srbv_individual")
DOWNLOAD_TIMEOUT_SECONDS = 90
MAX_DOWNLOAD_ATTEMPTS = 7
RETRY_DELAYS_SECONDS = (5, 10, 20, 30, 45, 60)


class AcquisitionError(RuntimeError):
    """Raised when Dryad acquisition or verification fails."""


def _origin_tuple(url: str) -> tuple[str, str, int] | None:
    """Return a normalized web origin, or None for malformed URLs."""
    parsed = urllib.parse.urlsplit(url)
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        return None
    scheme = parsed.scheme.lower()
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is None:
        if scheme == "https":
            port = 443
        elif scheme == "http":
            port = 80
        else:
            return None
    return scheme, parsed.hostname.lower(), port


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Allow HTTPS redirects without forwarding credentials across origins."""

    def __init__(self) -> None:
        super().__init__()
        self.redirect_chain: list[tuple[str | None, str | None]] = []

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        old_parts = urllib.parse.urlsplit(req.full_url)
        new_parts = urllib.parse.urlsplit(newurl)
        old_host = old_parts.hostname
        new_host = new_parts.hostname
        self.redirect_chain.append((old_host, new_host))

        if (
            new_parts.scheme.lower() != "https"
            or not new_parts.hostname
            or new_parts.username is not None
            or new_parts.password is not None
            or _origin_tuple(newurl) is None
        ):
            raise urllib.error.HTTPError(
                req.full_url,
                code,
                "Refusing redirect to a non-HTTPS or malformed URL",
                headers,
                fp,
            )

        cross_origin = _origin_tuple(req.full_url) != _origin_tuple(newurl)
        if req.data is not None and cross_origin:
            # In particular, do not replay OAuth client credentials in a
            # 307/308 request body to another origin.
            raise urllib.error.HTTPError(
                req.full_url,
                code,
                "Refusing cross-origin redirect with a request body",
                headers,
                fp,
            )

        redirected = super().redirect_request(
            req, fp, code, msg, headers, newurl
        )
        if redirected is None:
            return None

        if cross_origin:
            for name in (
                "Authorization",
                "Cookie",
                "Cookie2",
                "Proxy-Authorization",
            ):
                redirected.remove_header(name)
        return redirected


def _safe_url(url: str) -> str:
    """Return a diagnostic URL without credentials, query, or fragment."""
    parsed = urllib.parse.urlsplit(url)
    netloc = parsed.netloc
    if parsed.username is not None or parsed.password is not None:
        host = parsed.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        try:
            port = parsed.port
        except ValueError:
            port = None
        netloc = f"{host}:{port}" if port is not None else host
    return urllib.parse.urlunsplit(
        (parsed.scheme, netloc, parsed.path, "", "")
    )


def _resolve_href(href: str) -> str:
    url = urllib.parse.urljoin(BASE_URL, href)
    parsed = urllib.parse.urlsplit(url)
    try:
        _ = parsed.port  # Validate the port syntax before using the URL.
    except ValueError as exc:
        raise AcquisitionError(
            f"Unexpected malformed Dryad link: {_safe_url(url)}"
        ) from exc
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise AcquisitionError(
            f"Unexpected non-HTTPS or credential-bearing Dryad link: {_safe_url(url)}"
        )
    return url


def _sha256_file(path: Path) -> str:
    """Hash a local file without loading the whole file into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write_text(path: Path, content: str) -> None:
    """Write UTF-8 text through a same-directory temporary file and replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(content)
            temporary.flush()
            os.fsync(temporary.fileno())
        temporary_path.replace(path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _open_error_message(error: urllib.error.HTTPError, label: str) -> str:
    """Format an HTTP failure without echoing a potentially sensitive body."""
    return f"{label}: HTTP {error.code} at {_safe_url(error.geturl())}."


def _get_access_token(
    client_id: str,
    client_secret: str,
    opener: urllib.request.OpenerDirector,
) -> str:
    if not client_id.strip() or not client_secret:
        raise AcquisitionError("Dryad Client ID and Client Secret are required.")

    form = urllib.parse.urlencode(
        {
            "client_id": client_id.strip(),
            "client_secret": client_secret,
            "grant_type": "client_credentials",
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        f"{BASE_URL}/oauth/token",
        data=form,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with opener.open(request, timeout=30) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        message = _open_error_message(exc, "OAuth token request failed")
        raise AcquisitionError(message) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AcquisitionError(f"OAuth connection failed: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise AcquisitionError("OAuth endpoint returned invalid JSON.") from exc

    token = payload.get("access_token") if isinstance(payload, dict) else None
    if not isinstance(token, str) or not token:
        raise AcquisitionError("OAuth response did not contain an access_token.")
    return token


def _get_json(
    url: str,
    token: str,
    opener: urllib.request.OpenerDirector,
    *,
    label: str,
) -> dict[str, Any]:
    parsed = urllib.parse.urlsplit(url)
    try:
        trusted_origin = (
            parsed.scheme.lower() == "https"
            and parsed.hostname == "datadryad.org"
            and parsed.port in (None, 443)
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        trusted_origin = False
    if not trusted_origin:
        raise AcquisitionError(
            "Refusing to send Dryad API credentials to an unexpected origin: "
            f"{_safe_url(url)}"
        )

    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "X-API-Version": API_VERSION,
        "User-Agent": USER_AGENT,
        "Authorization": f"Bearer {token}",
    }
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with opener.open(request, timeout=45) as response:
            final_url = response.geturl()
            if _origin_tuple(final_url) != _origin_tuple(url):
                raise AcquisitionError(
                    f"{label}: API response came from an unexpected origin."
                )
            payload = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        raise AcquisitionError(_open_error_message(exc, label)) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AcquisitionError(f"{label}: network error: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise AcquisitionError(f"{label}: Dryad returned invalid JSON.") from exc

    if not isinstance(payload, dict):
        raise AcquisitionError(f"{label}: unexpected JSON response structure.")
    return payload


def _items_from_pages(
    first_url: str,
    embedded_key: str,
    token: str,
    opener: urllib.request.OpenerDirector,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    next_url: str | None = first_url
    seen_urls: set[str] = set()

    while next_url:
        if next_url in seen_urls:
            raise AcquisitionError("Pagination loop detected in Dryad API response.")
        seen_urls.add(next_url)
        page = _get_json(
            next_url,
            token,
            opener,
            label=f"Listing {embedded_key}",
        )
        embedded = page.get("_embedded", {})
        page_items = (
            embedded.get(embedded_key, [])
            if isinstance(embedded, dict)
            else []
        )
        if not isinstance(page_items, list):
            raise AcquisitionError(f"Unexpected {embedded_key} collection format.")
        items.extend(item for item in page_items if isinstance(item, dict))

        links = page.get("_links", {})
        next_link = links.get("next") if isinstance(links, dict) else None
        href = next_link.get("href") if isinstance(next_link, dict) else None
        next_url = _resolve_href(href) if isinstance(href, str) else None

    return items


def _latest_submitted_version(
    metadata: dict[str, Any],
    token: str,
    opener: urllib.request.OpenerDirector,
) -> dict[str, Any]:
    links = metadata.get("_links", {})
    relation = links.get("stash:versions") if isinstance(links, dict) else None
    href = relation.get("href") if isinstance(relation, dict) else None
    if not isinstance(href, str):
        raise AcquisitionError("Dataset metadata has no stash:versions link.")

    versions_url = _resolve_href(href)
    parsed = urllib.parse.urlsplit(versions_url)
    query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    if not any(key == "per_page" for key, _ in query):
        query.append(("per_page", "100"))
    versions_url = urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(query), "")
    )

    versions = _items_from_pages(
        versions_url,
        "stash:versions",
        token,
        opener,
    )
    submitted = [
        version
        for version in versions
        if version.get("versionStatus") == "submitted"
    ]
    if not submitted:
        raise AcquisitionError("No submitted dataset version was found.")

    def version_number(item: dict[str, Any]) -> int:
        try:
            return int(item.get("versionNumber", 0))
        except (TypeError, ValueError):
            return 0

    return max(submitted, key=version_number)


def _file_records(
    version: dict[str, Any],
    token: str,
    opener: urllib.request.OpenerDirector,
) -> list[dict[str, Any]]:
    links = version.get("_links", {})
    relation = links.get("stash:files") if isinstance(links, dict) else None
    href = relation.get("href") if isinstance(relation, dict) else None
    if not isinstance(href, str):
        raise AcquisitionError("Submitted version has no stash:files link.")
    return _items_from_pages(
        _resolve_href(href),
        "stash:files",
        token,
        opener,
    )


def _safe_relative_path(raw_path: Any) -> Path:
    """Validate a Dryad path before joining it to the download directory."""
    if not isinstance(raw_path, str) or not raw_path:
        raise AcquisitionError("A file record has an empty or invalid path.")
    if "\\" in raw_path or "\x00" in raw_path:
        raise AcquisitionError(f"Unsafe file path: {raw_path!r}")

    raw_parts = raw_path.split("/")
    relative = PurePosixPath(raw_path)
    if (
        relative.is_absolute()
        or not relative.parts
        or any(part in {"", ".", ".."} for part in raw_parts)
        or ":" in raw_parts[0]
    ):
        raise AcquisitionError(f"Unsafe file path from Dryad: {raw_path!r}")
    return Path(*relative.parts)


def _download_file(
    file_info: dict[str, Any],
    output_root: Path,
    token: str,
    opener: urllib.request.OpenerDirector,
    redirect_handler: SafeRedirectHandler,
    *,
    overwrite: bool,
) -> dict[str, Any]:
    relative_path = _safe_relative_path(file_info.get("path"))
    output_root = output_root.resolve()
    target = output_root / relative_path
    if not target.resolve().is_relative_to(output_root):
        raise AcquisitionError(
            f"Refusing to write outside the output directory: {relative_path}"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.resolve().is_relative_to(output_root):
        raise AcquisitionError(
            f"Refusing to write through a symlink outside the output directory: "
            f"{relative_path}"
        )

    status = file_info.get("status")
    if status == "deleted":
        raise AcquisitionError(f"Refusing to download deleted file: {relative_path}")

    expected_size = file_info.get("size")
    expected_digest = file_info.get("digest")
    digest_type = str(file_info.get("digestType", "")).lower().replace("-", "")
    if isinstance(expected_size, bool):
        raise AcquisitionError(
            f"Dryad provided an invalid boolean file size for {relative_path}."
        )
    elif isinstance(expected_size, int):
        expected_size_int = expected_size
    elif (
        isinstance(expected_size, str)
        and expected_size.isascii()
        and expected_size.isdigit()
    ):
        expected_size_int = int(expected_size)
    else:
        raise AcquisitionError(
            f"Dryad did not provide a valid file size for {relative_path}."
        )
    if expected_size_int < 0:
        raise AcquisitionError(
            "Dryad provided a negative file size for "
            f"{relative_path}."
        )
    if (
        digest_type not in {"sha256", "sha2_256"}
        or not isinstance(expected_digest, str)
        or len(expected_digest) != 64
        or any(
            character not in "0123456789abcdefABCDEF"
            for character in expected_digest
        )
    ):
        raise AcquisitionError(
            f"Dryad did not provide a valid SHA-256 digest for {relative_path}."
        )

    # Resume safely: skip a file only when its local size and published
    # SHA-256 both match the current Dryad file record.
    if target.exists() and not overwrite:
        try:
            local_size = target.stat().st_size
            local_sha256 = _sha256_file(target)
        except (OSError, TypeError, ValueError) as exc:
            raise AcquisitionError(
                f"Could not verify existing file {relative_path}: {exc}"
            ) from exc

        size_matches = expected_size_int >= 0 and local_size == expected_size_int
        hash_supported = digest_type in {"sha256", "sha2_256"}
        hash_matches = (
            hash_supported
            and isinstance(expected_digest, str)
            and local_sha256.lower() == expected_digest.lower()
        )
        if size_matches and hash_matches:
            print("  already present: size and SHA-256 verified; skipping download")
            return {
                "path": relative_path.as_posix(),
                "status": status,
                "bytes": local_size,
                "content_type": "existing-file-verified",
                "final_url": None,
                "expected_size": expected_size,
                "expected_digest": expected_digest,
                "expected_digest_type": file_info.get("digestType"),
                "sha256": local_sha256,
                "sha256_verified": True,
                "already_present": True,
            }

        raise AcquisitionError(
            f"Existing file failed Dryad size/SHA-256 verification: {target}. "
            "Move it aside or rerun with --overwrite after checking the file."
        )

    links = file_info.get("_links", {})
    if not isinstance(links, dict):
        links = {}

    # Current Dryad file records expose `stash:download`. The older
    # official Ruby downloader used `stash:file-download`, so accept that
    # relation as a compatibility fallback.
    href: str | None = None
    for relation_name in ("stash:download", "stash:file-download"):
        relation = links.get(relation_name)
        candidate = relation.get("href") if isinstance(relation, dict) else None
        if isinstance(candidate, str) and candidate:
            href = candidate
            break

    # Last-resort fallback based on the documented REST resource shape:
    # /api/v2/files/{id}/download. Derive the id only from the file's
    # canonical self link, never from a filename or arbitrary field.
    if href is None:
        self_relation = links.get("self")
        self_href = (
            self_relation.get("href")
            if isinstance(self_relation, dict)
            else None
        )
        if isinstance(self_href, str):
            self_url = _resolve_href(self_href)
            self_parts = urllib.parse.urlsplit(self_url)
            prefix = "/api/v2/files/"
            if (
                self_parts.hostname == "datadryad.org"
                and self_parts.path.startswith(prefix)
            ):
                file_id = self_parts.path[len(prefix):].strip("/")
                if file_id and "/" not in file_id:
                    href = f"{prefix}{file_id}/download"

    if href is None:
        available = ", ".join(sorted(links)) or "none"
        raise AcquisitionError(
            f"No supported download link for {relative_path}; "
            f"available relations: {available}"
        )

    download_url = _resolve_href(href)
    if _origin_tuple(download_url) != ("https", "datadryad.org", 443):
        raise AcquisitionError(
            "Refusing an initial file-download URL outside the Dryad origin."
        )
    download_parts = urllib.parse.urlsplit(download_url)
    host = download_parts.hostname
    headers = {"Accept": "*/*", "User-Agent": USER_AGENT}
    if host == "datadryad.org":
        if download_parts.port not in (None, 443):
            raise AcquisitionError(
                "Refusing to send Dryad credentials to a non-standard API port."
            )
        headers["Authorization"] = f"Bearer {token}"
        headers["X-API-Version"] = API_VERSION

    temp_path: Path | None = None
    final_url = download_url
    content_type = ""
    digest = hashlib.sha256()
    byte_count = 0
    last_network_error: BaseException | None = None
    max_attempts = MAX_DOWNLOAD_ATTEMPTS

    print(
        f"  download endpoint host: {host}; "
        f"up to {max_attempts} attempts, "
        f"{DOWNLOAD_TIMEOUT_SECONDS}s timeout each"
    )
    for attempt in range(1, max_attempts + 1):
        redirect_handler.redirect_chain.clear()
        temp_path = None
        digest = hashlib.sha256()
        byte_count = 0
        request = urllib.request.Request(
            download_url,
            headers=headers,
            method="GET",
        )
        try:
            with opener.open(
                request,
                timeout=DOWNLOAD_TIMEOUT_SECONDS,
            ) as response:
                final_url = response.geturl()
                content_type = response.headers.get("Content-Type", "")
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    prefix=".loopops-download-",
                    suffix=".part",
                    dir=target.parent,
                    delete=False,
                ) as temporary:
                    temp_path = Path(temporary.name)
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        temporary.write(chunk)
                        digest.update(chunk)
                        byte_count += len(chunk)
            last_network_error = None
            break
        except urllib.error.HTTPError as exc:
            if temp_path:
                temp_path.unlink(missing_ok=True)
            message = _open_error_message(
                exc, f"File download failed for {relative_path}"
            )
            raise AcquisitionError(message) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if temp_path:
                temp_path.unlink(missing_ok=True)
                temp_path = None
            last_network_error = exc
            chain = " -> ".join(
                f"{old or '?'} => {new or '?'}"
                for old, new in redirect_handler.redirect_chain
            ) or "no redirect observed"
            if attempt == max_attempts:
                raise AcquisitionError(
                    f"File download failed for {relative_path} after "
                    f"{max_attempts} attempts. Initial host: {host}. "
                    f"Redirect chain: {chain}. Last error: {exc}"
                ) from exc
            delay = RETRY_DELAYS_SECONDS[
                min(attempt - 1, len(RETRY_DELAYS_SECONDS) - 1)
            ]
            print(
                f"  transient network/TLS error on attempt {attempt}/"
                f"{max_attempts}: {type(exc).__name__}; "
                f"redirects: {chain}"
            )
            print(f"  retrying after {delay}s...")
            time.sleep(delay)
        except BaseException:
            if temp_path:
                temp_path.unlink(missing_ok=True)
            raise

    if last_network_error is not None:
        raise AcquisitionError(
            f"Download did not complete for {relative_path}: {last_network_error}"
        )

    actual_sha256 = digest.hexdigest()
    if byte_count != expected_size_int:
        if temp_path:
            temp_path.unlink(missing_ok=True)
        raise AcquisitionError(
            "Size mismatch for "
            f"{relative_path}: expected {expected_size_int}, got {byte_count}"
        )

    if expected_digest and digest_type in {"sha256", "sha2_256"}:
        if actual_sha256.lower() != str(expected_digest).lower():
            if temp_path:
                temp_path.unlink(missing_ok=True)
            raise AcquisitionError(
                f"SHA-256 mismatch for {relative_path}: "
                f"expected {expected_digest}, got {actual_sha256}"
            )

    if temp_path is None:
        raise AcquisitionError(f"No temporary file was written for {relative_path}")
    temp_path.replace(target)

    return {
        "path": relative_path.as_posix(),
        "status": status,
        "bytes": byte_count,
        "content_type": content_type,
        "final_url": _safe_url(final_url),
        "expected_size": expected_size,
        "expected_digest": expected_digest,
        "expected_digest_type": file_info.get("digestType"),
        "sha256": actual_sha256,
        "sha256_verified": bool(
            expected_digest
            and digest_type in {"sha256", "sha2_256"}
            and actual_sha256.lower() == str(expected_digest).lower()
        ),
        "already_present": False,
    }


def acquire(
    output_root: Path,
    client_id: str,
    client_secret: str,
    *,
    overwrite: bool,
) -> Path:
    redirect_handler = SafeRedirectHandler()
    opener = urllib.request.build_opener(redirect_handler)
    token = _get_access_token(client_id, client_secret, opener)
    print("OAUTH: SUCCESS")

    metadata_url = f"{API_BASE}/datasets/{DOI_PATH}"
    metadata = _get_json(metadata_url, token, opener, label="Dataset metadata")
    metadata_path = output_root / "dryad_metadata.json"

    version = _latest_submitted_version(metadata, token, opener)
    version_number = version.get("versionNumber")
    version_status = version.get("versionStatus")
    print("LATEST SUBMITTED VERSION:")
    print(f"  versionNumber: {version_number}")
    print(f"  versionStatus: {version_status}")
    print(f"  curationStatus: {version.get('curationStatus')}")
    print(f"  publicationDate: {version.get('publicationDate')}")

    files = _file_records(version, token, opener)
    active_files = [item for item in files if item.get("status") != "deleted"]
    if not active_files:
        raise AcquisitionError("The submitted version contains no downloadable files.")

    output_root.mkdir(parents=True, exist_ok=True)
    manifest_target = output_root / "download_manifest.json"

    print(f"\nFILES IN SUBMITTED VERSION: {len(active_files)}")
    print("Existing files will be skipped only after size and SHA-256 verification.")
    downloaded: list[dict[str, Any]] = []
    for index, file_info in enumerate(active_files, start=1):
        rel = _safe_relative_path(file_info.get("path")).as_posix()
        print(f"\n[{index}/{len(active_files)}] {rel}")
        result = _download_file(
            file_info,
            output_root,
            token,
            opener,
            redirect_handler,
            overwrite=overwrite,
        )
        downloaded.append(result)
        if result.get("already_present"):
            print(f"  existing file verified: {result['bytes']} bytes")
        else:
            print(f"  downloaded: {result['bytes']} bytes")
        print(f"  sha256: {result['sha256']}")
        print(f"  SHA-256 verified: {result['sha256_verified']}")
        if result.get("final_url"):
            print(f"  final host/path: {result['final_url']}")

    _atomic_write_text(
        metadata_path,
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n",
    )
    manifest = {
        "manifest_schema_version": "1.0",
        "dataset_doi": DOI,
        "source": "Dryad REST API v2",
        "api_version": API_VERSION,
        "retrieved_at_utc": datetime.now(UTC).isoformat(),
        "authentication": {
            "method": "oauth2_client_credentials",
            "credentials_persisted": False,
            "access_token_persisted": False,
        },
        "version": {
            "version_number": version_number,
            "version_status": version_status,
            "curation_status": version.get("curationStatus"),
            "publication_date": version.get("publicationDate"),
        },
        "metadata_file": metadata_path.name,
        "files": downloaded,
    }
    manifest_path = manifest_target
    _atomic_write_text(
        manifest_path,
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
    )
    return manifest_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Resume/download the latest submitted Dryad files individually "
            "and verify SHA-256."
        )
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Output directory (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace existing files in the output directory.",
    )
    args = parser.parse_args()

    client_id = os.environ.get("DRYAD_CLIENT_ID") or input("Dryad Client ID: ").strip()
    client_secret = os.environ.get("DRYAD_CLIENT_SECRET")
    if client_secret is None:
        client_secret = getpass.getpass("Dryad Client Secret (hidden): ")

    try:
        manifest_path = acquire(
            args.output,
            client_id,
            client_secret,
            overwrite=args.overwrite,
        )
    except (AcquisitionError, OSError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 2

    print("\nACQUISITION SUCCESS")
    print(f"Manifest: {manifest_path}")
    print("Credentials and access token were not written to disk.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
