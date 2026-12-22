"""Object storage (D-53): the local store, and S3 SigV4 signing checked against AWS's published example."""

import datetime as dt
import urllib.parse

import httpx
import pytest

from mdms.storage import LocalStore, S3Store, presign_url, store_from_config


def test_signature_matches_the_aws_documented_example():
    # AWS S3 documentation, "Authenticating Requests: Using Query Parameters", example presigned GET.
    url = presign_url("GET", "https://examplebucket.s3.amazonaws.com", "/test.txt", "us-east-1", "AKIAIOSFODNN7EXAMPLE",
                      "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", 86400, now=dt.datetime(2013, 5, 24, tzinfo=dt.timezone.utc))
    assert url.endswith("X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404")


def test_s3_store_puts_with_a_presigned_url_and_hands_out_short_links():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"%PDF-1.4" if request.method == "GET" else b"")

    store = S3Store("http://minio.local:9000", "bills", "us-east-1", "AK", "SK", prefix="mdms",
                    http=httpx.Client(transport=httpx.MockTransport(handler)))
    store.put("org/1/documents/ab.pdf", b"%PDF-1.4", "application/pdf")
    put = seen[0]
    assert put.method == "PUT" and put.url.path == "/bills/mdms/org/1/documents/ab.pdf"
    q = urllib.parse.parse_qs(put.url.query.decode())
    assert q["X-Amz-Expires"] == ["300"] and q["X-Amz-SignedHeaders"] == ["host"] and "X-Amz-Signature" in q
    assert put.headers["content-type"] == "application/pdf"
    assert "SK" not in str(put.url)                               # the secret never travels
    link = urllib.parse.urlsplit(store.download_url("org/1/documents/ab.pdf", "application/pdf", "B-1.pdf"))
    lq = urllib.parse.parse_qs(link.query)
    assert lq["X-Amz-Expires"] == ["60"] and lq["response-content-type"] == ["application/pdf"]
    assert lq["response-content-disposition"] == ['inline; filename="B-1.pdf"']
    with pytest.raises(ValueError):
        store.put("../escape", b"x", "application/pdf")


def test_local_store_keeps_files_inside_its_folder(tmp_path):
    store = store_from_config(f"file://{tmp_path}/docs")
    assert isinstance(store, LocalStore)
    store.put("org/1/documents/ab.pdf", b"%PDF-1.4", "application/pdf")
    assert store.get("org/1/documents/ab.pdf") == b"%PDF-1.4"
    assert store.download_url("org/1/documents/ab.pdf", "application/pdf", "x.pdf") is None
    for bad in ("../x", "/etc/passwd", "a//b", "org/../../x"):
        with pytest.raises(ValueError):
            store.put(bad, b"x", "text/plain")
