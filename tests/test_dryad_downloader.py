from __future__ import annotations

import hashlib
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from loopops.data.dryad_downloader import (
    AcquisitionError,
    SafeRedirectHandler,
    _download_file,
    _get_json,
    _safe_relative_path,
)


def test_safe_relative_path_accepts_nested_posix_path() -> None:
    assert _safe_relative_path("section/data/file.csv") == Path(
        "section", "data", "file.csv"
    )


@pytest.mark.parametrize(
    "value",
    [
        "",
        "../outside.csv",
        "a/../../outside.csv",
        "/tmp/outside.csv",
        "C:/outside.csv",
        "a\\b.csv",
        "a/./b.csv",
        "a//b.csv",
    ],
)
def test_safe_relative_path_rejects_unsafe_paths(value: str) -> None:
    with pytest.raises(AcquisitionError):
        _safe_relative_path(value)


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body
        self._read = False
        self.headers = {"Content-Type": "application/octet-stream"}

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def geturl(self) -> str:
        return "https://download.example.test/sample.bin"

    def read(self, size: int = -1) -> bytes:
        if self._read:
            return b""
        self._read = True
        return self._body


def test_download_file_verifies_digest_and_writes_atomically(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = b"verified dryad payload"
    digest = hashlib.sha256(body).hexdigest()
    handler = SafeRedirectHandler()
    opener = urllib.request.build_opener(handler)
    response = _FakeResponse(body)
    requested: list[urllib.request.Request] = []

    def fake_open(request: urllib.request.Request, timeout: int) -> _FakeResponse:
        requested.append(request)
        assert timeout > 0
        return response

    monkeypatch.setattr(opener, "open", fake_open)

    result = _download_file(
        {
            "path": "nested/sample.bin",
            "status": "created",
            "size": len(body),
            "digest": digest,
            "digestType": "sha-256",
            "_links": {
                "stash:download": {
                    "href": "https://datadryad.org/api/v2/files/123/download"
                }
            },
        },
        tmp_path,
        "not-forwarded-to-download-host",
        opener,
        handler,
        overwrite=False,
    )

    target = tmp_path / "nested" / "sample.bin"
    assert target.read_bytes() == body
    assert result["sha256_verified"] is True
    assert result["bytes"] == len(body)
    assert len(requested) == 1
    assert requested[0].full_url == "https://datadryad.org/api/v2/files/123/download"
    assert requested[0].get_header("Authorization") == (
        "Bearer not-forwarded-to-download-host"
    )



def test_redirect_handler_strips_credentials_on_cross_origin_redirect() -> None:
    handler = SafeRedirectHandler()
    request = urllib.request.Request(
        "https://datadryad.org/api/v2/files/123/download",
        headers={
            "Authorization": "Bearer secret-token",
            "Cookie": "session=secret",
            "X-API-Version": "2.1.0",
        },
    )

    redirected = handler.redirect_request(
        request,
        None,
        302,
        "Found",
        {},
        "https://storage.example.test/object?signature=redacted",
    )

    assert redirected is not None
    assert redirected.get_header("Authorization") is None
    assert redirected.get_header("Cookie") is None
    assert redirected.get_header("X-api-version") == "2.1.0"


def test_redirect_handler_rejects_https_to_http_downgrade() -> None:
    handler = SafeRedirectHandler()
    request = urllib.request.Request(
        "https://datadryad.org/api/v2/datasets/example",
        headers={"Authorization": "Bearer secret-token"},
    )

    with pytest.raises(urllib.error.HTTPError, match="non-HTTPS"):
        handler.redirect_request(
            request,
            None,
            302,
            "Found",
            {},
            "http://datadryad.org/api/v2/datasets/example",
        )


def test_redirect_handler_rejects_cross_origin_oauth_post() -> None:
    handler = SafeRedirectHandler()
    request = urllib.request.Request(
        "https://datadryad.org/oauth/token",
        data=b"client_id=test&client_secret=do-not-forward",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )

    with pytest.raises(urllib.error.HTTPError, match="request body"):
        handler.redirect_request(
            request,
            None,
            307,
            "Temporary Redirect",
            {},
            "https://other.example.test/oauth/token",
        )


def test_download_file_rejects_digest_mismatch_and_removes_partial_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = b"payload with intentionally wrong expected digest"
    handler = SafeRedirectHandler()
    opener = urllib.request.build_opener(handler)
    response = _FakeResponse(body)

    def fake_open(request: urllib.request.Request, timeout: int) -> _FakeResponse:
        return response

    monkeypatch.setattr(opener, "open", fake_open)

    with pytest.raises(AcquisitionError, match="SHA-256 mismatch"):
        _download_file(
            {
                "path": "sample.bin",
                "status": "created",
                "size": len(body),
                "digest": "0" * 64,
                "digestType": "sha-256",
                "_links": {
                    "stash:download": {
                        "href": "https://datadryad.org/api/v2/files/123/download"
                    }
                },
            },
            tmp_path,
            "unused-token",
            opener,
            handler,
            overwrite=False,
        )

    assert not (tmp_path / "sample.bin").exists()
    assert list(tmp_path.glob(".loopops-download-*.part")) == []


def test_download_file_skips_existing_file_only_after_full_verification(
    tmp_path: Path,
) -> None:
    body = b"already verified payload"
    target = tmp_path / "sample.bin"
    target.write_bytes(body)
    handler = SafeRedirectHandler()

    def should_not_open(*args: object, **kwargs: object) -> None:
        raise AssertionError("network must not be used for a verified existing file")

    class NoNetworkOpener:
        open = staticmethod(should_not_open)

    result = _download_file(
        {
            "path": "sample.bin",
            "status": "created",
            "size": len(body),
            "digest": hashlib.sha256(body).hexdigest(),
            "digestType": "sha-256",
            "_links": {},
        },
        tmp_path,
        "unused-token",
        NoNetworkOpener(),  # type: ignore[arg-type]
        handler,
        overwrite=False,
    )

    assert result["already_present"] is True
    assert result["sha256_verified"] is True


def test_download_file_rejects_symlink_escape(
    tmp_path: Path,
) -> None:
    output_root = tmp_path / "raw"
    outside = tmp_path / "outside"
    output_root.mkdir()
    outside.mkdir()
    (output_root / "escape").symlink_to(outside, target_is_directory=True)

    with pytest.raises(AcquisitionError, match="outside the output directory"):
        _download_file(
            {"path": "escape/file.bin", "status": "created"},
            output_root,
            "unused-token",
            None,  # type: ignore[arg-type]
            SafeRedirectHandler(),
            overwrite=False,
        )


def test_safe_url_redacts_userinfo_and_signed_query() -> None:
    from loopops.data.dryad_downloader import _safe_url

    safe = _safe_url(
        "https://user:password@example.test/file?signature=secret#fragment"
    )
    assert safe == "https://example.test/file"
    assert "password" not in safe
    assert "signature" not in safe


def test_get_json_rejects_untrusted_initial_origin() -> None:
    class NoNetworkOpener:
        def open(self, *args: object, **kwargs: object) -> None:
            raise AssertionError("network must not be used for an untrusted API URL")

    with pytest.raises(AcquisitionError, match="unexpected origin"):
        _get_json(
            "https://attacker.example/api/v2/datasets/example",
            "unused-token",
            NoNetworkOpener(),  # type: ignore[arg-type]
            label="test metadata",
        )


def test_get_json_rejects_cross_origin_final_response() -> None:
    class RedirectedResponse:
        headers = {"Content-Type": "application/json"}

        def __enter__(self) -> RedirectedResponse:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def geturl(self) -> str:
            return "https://attacker.example/forged-metadata"

        def read(self) -> bytes:
            return b'{"looks":"valid"}'

    class RedirectingOpener:
        def open(self, *args: object, **kwargs: object) -> RedirectedResponse:
            return RedirectedResponse()

    with pytest.raises(AcquisitionError, match="unexpected origin"):
        _get_json(
            "https://datadryad.org/api/v2/datasets/example",
            "unused-token",
            RedirectingOpener(),  # type: ignore[arg-type]
            label="test metadata",
        )


def test_download_file_rejects_untrusted_initial_download_origin(
    tmp_path: Path,
) -> None:
    class NoNetworkOpener:
        def open(self, *args: object, **kwargs: object) -> None:
            raise AssertionError("network must not be used for an untrusted file URL")

    with pytest.raises(AcquisitionError, match="outside the Dryad origin"):
        _download_file(
            {
                "path": "sample.bin",
                "status": "created",
                "size": 1,
                "digest": "0" * 64,
                "digestType": "sha-256",
                "_links": {
                    "stash:download": {
                        "href": "https://attacker.example/sample.bin"
                    }
                },
            },
            tmp_path,
            "unused-token",
            NoNetworkOpener(),  # type: ignore[arg-type]
            SafeRedirectHandler(),
            overwrite=False,
        )
