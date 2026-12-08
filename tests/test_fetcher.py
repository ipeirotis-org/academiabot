"""The page fetcher's safety rules (SPECS.md, Anya week 4). One test per rule.

No test reaches the internet. Tests that need real sockets use a local server on
127.0.0.1 and patch is_public to accept that one address; every other test fakes the
DNS answer and the connection and checks what the fetcher tried to do.
"""
import socket
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from wikidata_discover import fetcher, run_log

PUBLIC = "93.184.216.34"


def answer(ip):
    """A getaddrinfo-shaped answer with one address."""
    fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
    return [(fam, socket.SOCK_STREAM, 6, "", (ip, 80))]


def never_connect(*a, **kw):
    raise AssertionError("the fetcher must not connect")


class FakeResponse:
    def __init__(self, status=200, headers=None, body=b"<html>ok</html>"):
        self.status, self._headers, self._body = status, headers or {}, body

    def getheader(self, name, default=None):
        return self._headers.get(name, default)

    def read1(self, n):
        chunk, self._body = self._body[:n], self._body[n:]
        return chunk


class FakeConnection:
    """Records every connection the fetcher opens: (scheme, host, port, ip)."""

    def __init__(self, responses):
        self.responses, self.opened = list(responses), []
        self.sock = None

    def __call__(self, scheme, host, port, ip, timeout):
        self.opened.append((scheme, host, port, ip))
        return self

    def request(self, *a, **kw):
        pass

    def getresponse(self):
        return self.responses.pop(0)

    def close(self):
        pass


# ── rule 1: only http and https ─────────────────────────────────────────

@pytest.mark.parametrize("url", ["ftp://example.org/a", "file:///etc/passwd", "javascript:alert(1)",
                                 "data:text/html,hi", "gopher://example.org/", "example.org/no-scheme",
                                 "http://user:pw@example.org/"])
def test_only_http_and_https_urls_are_fetched(url):
    r = fetcher.fetch(url, resolve=lambda *a: answer(PUBLIC), connect=never_connect)
    assert r.outcome == "refused" and r.content is None and r.hops == []


# ── rule 2: non-public addresses are refused ────────────────────────────

@pytest.mark.parametrize("ip", ["127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254",
                                "0.0.0.0", "100.64.0.1", "224.0.0.1", "240.0.0.1", "255.255.255.255",
                                "::1", "fe80::1", "fd00::1", "::ffff:10.0.0.1", "::ffff:169.254.169.254",
                                "2002:a00:1::", "::", "not-an-ip"])
def test_non_public_addresses_are_not_public(ip):
    assert fetcher.is_public(ip) is False


@pytest.mark.parametrize("ip", ["8.8.8.8", PUBLIC, "2001:4860:4860::8888"])
def test_public_addresses_are_public(ip):
    assert fetcher.is_public(ip) is True


@pytest.mark.parametrize("url", ["http://localhost/", "http://169.254.169.254/latest/meta-data/",
                                 "http://127.0.0.1:8080/", "http://[::1]/", "http://10.0.0.5/admin"])
def test_localhost_metadata_and_private_urls_are_refused_without_connecting(url):
    # The real resolver: these names and literals never leave this machine.
    r = fetcher.fetch(url, connect=never_connect)
    assert r.outcome == "refused" and "non-public" in r.detail and r.hops == []


def test_a_name_with_any_private_answer_is_refused():
    both = answer(PUBLIC) + answer("10.0.0.7")
    r = fetcher.fetch("http://mixed.example/", resolve=lambda *a: both, connect=never_connect)
    assert r.outcome == "refused" and "10.0.0.7" in r.detail


@pytest.mark.parametrize("target", ["http://169.254.169.254/latest/meta-data/", "http://localhost/",
                                    "http://inside.example/"])
def test_a_redirect_to_a_non_public_address_is_refused_before_connecting(target):
    def resolve(host, *a):
        return answer({"inside.example": "10.9.9.9", "localhost": "127.0.0.1"}.get(host, PUBLIC))
    conn = FakeConnection([FakeResponse(302, {"Location": target})])
    r = fetcher.fetch("https://public.example/start", resolve=resolve, connect=conn)
    assert r.outcome == "refused" and r.detail.startswith("redirect 1:")
    assert [o[3] for o in conn.opened] == [PUBLIC]           # only the public first hop was contacted
    assert r.final_url == target and r.content is None


# ── rule 3: at most 5 redirects ─────────────────────────────────────────

def test_five_redirects_are_followed_and_a_sixth_is_not():
    hops = [FakeResponse(301, {"Location": f"/step{i}"}) for i in range(1, 6)]
    ok = FakeConnection(hops + [FakeResponse(200)])
    assert fetcher.fetch("http://a.example/", resolve=lambda *a: answer(PUBLIC), connect=ok).outcome == "ok"
    assert len(ok.opened) == 6

    hops = [FakeResponse(302, {"Location": f"/step{i}"}) for i in range(1, 7)]
    too_many = FakeConnection(hops + [FakeResponse(200)])
    r = fetcher.fetch("http://a.example/", resolve=lambda *a: answer(PUBLIC), connect=too_many)
    assert r.outcome == "too_many_redirects" and len(too_many.opened) == 6 and r.content is None
    assert fetcher.MAX_REDIRECTS == 5


def test_every_redirect_is_resolved_and_checked_again():
    asked = []

    def resolve(host, *a):
        asked.append(host)
        return answer(PUBLIC)
    conn = FakeConnection([FakeResponse(302, {"Location": "http://b.example/x"}), FakeResponse(200)])
    r = fetcher.fetch("http://a.example/", resolve=resolve, connect=conn)
    assert r.outcome == "ok" and asked == ["a.example", "b.example"] and r.final_url == "http://b.example/x"


# ── real local server for size, time, and the pinned connection ─────────

class Handler(BaseHTTPRequestHandler):
    routes = {}
    seen_hosts = []

    def do_GET(self):
        Handler.seen_hosts.append(self.headers.get("Host"))
        Handler.routes[self.path](self)

    def log_message(self, *a):
        pass


@pytest.fixture
def server(monkeypatch):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    # Only inside these tests: the local test server counts as public.
    monkeypatch.setattr(fetcher, "is_public", lambda ip: ip == "127.0.0.1")
    Handler.routes, Handler.seen_hosts = {}, []
    yield httpd.server_address[1]
    httpd.shutdown()


def send(body: bytes, status=200, delay=0.0):
    def route(h):
        h.send_response(status)
        h.send_header("Content-Type", "text/html")
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        if delay:
            for i in range(0, len(body), 1):
                h.wfile.write(body[i:i + 1])
                h.wfile.flush()
                time.sleep(delay)
        else:
            h.wfile.write(body)
    return route


# ── rule 4: at most 5 MB ────────────────────────────────────────────────

def test_a_page_over_5_mb_is_not_saved_and_one_of_5_mb_is(server):
    Handler.routes["/big"] = send(b"x" * (fetcher.MAX_BYTES + 1))
    Handler.routes["/max"] = send(b"x" * fetcher.MAX_BYTES)
    big = fetcher.fetch(f"http://127.0.0.1:{server}/big")
    assert big.outcome == "too_large" and big.content is None and big.status == 200
    full = fetcher.fetch(f"http://127.0.0.1:{server}/max")
    assert full.outcome == "ok" and len(full.content) == fetcher.MAX_BYTES
    assert fetcher.MAX_BYTES == 5 * 1024 * 1024


# ── rule 5: at most 20 seconds ──────────────────────────────────────────

def test_a_body_cut_short_of_its_content_length_is_an_error_and_not_saved(server):
    def cut(h):
        h.send_response(200)
        h.send_header("Content-Type", "text/html")
        h.send_header("Content-Length", "1000")
        h.end_headers()
        h.wfile.write(b"<html>partial")
        h.wfile.flush()
        h.close_connection = True
    Handler.routes["/cut"] = cut
    Handler.routes["/whole"] = send(b"<html>whole</html>")
    r = fetcher.fetch(f"http://127.0.0.1:{server}/cut")
    assert r.outcome == "error" and r.content is None and r.status == 200
    assert "closed after 13 of 1000 bytes" in r.detail
    assert fetcher.read_result(r) == (None, None)
    whole = fetcher.fetch(f"http://127.0.0.1:{server}/whole")
    assert whole.outcome == "ok" and whole.content == b"<html>whole</html>"


def test_a_server_that_drips_bytes_is_stopped_at_the_time_limit(server):
    Handler.routes["/slow"] = send(b"y" * 200, delay=0.05)          # 200 bytes over 10 seconds
    t0 = time.monotonic()
    r = fetcher.fetch(f"http://127.0.0.1:{server}/slow", max_seconds=1.0)
    assert r.outcome == "timeout" and r.content is None and time.monotonic() - t0 < 3
    assert fetcher.MAX_SECONDS == 20


def test_a_server_that_never_answers_is_stopped_at_the_time_limit(server):
    Handler.routes["/hang"] = lambda h: time.sleep(5)
    t0 = time.monotonic()
    r = fetcher.fetch(f"http://127.0.0.1:{server}/hang", max_seconds=1.0)
    assert r.outcome == "timeout" and time.monotonic() - t0 < 3


def test_the_time_limit_covers_all_redirects_together():
    clock = iter([0.0, 5.0, 10.0, 15.0, 21.0, 30.0, 40.0]).__next__
    hops = [FakeResponse(302, {"Location": f"/r{i}"}) for i in range(5)]
    r = fetcher.fetch("http://a.example/", resolve=lambda *a: answer(PUBLIC), connect=FakeConnection(hops),
                      clock=clock)
    assert r.outcome == "timeout"



def test_a_dns_lookup_that_hangs_is_stopped_at_the_time_limit():
    """The lookup may use only the time that is left. Its late answer is never used."""
    release = threading.Event()

    def hangs(host, *a):
        release.wait(10)
        return answer(PUBLIC)
    t0 = time.monotonic()
    try:
        r = fetcher.fetch("http://slow-dns.example/", resolve=hangs, connect=never_connect, max_seconds=1.0)
    finally:
        release.set()
    assert time.monotonic() - t0 < 2
    assert r.outcome == "timeout" and "DNS lookup" in r.detail and r.hops == [] and r.content is None


def test_a_redirect_whose_dns_lookup_hangs_is_stopped_at_the_time_limit():
    release = threading.Event()

    def resolve(host, *a):
        if host == "b.example":
            release.wait(10)
        return answer(PUBLIC)
    conn = FakeConnection([FakeResponse(302, {"Location": "http://b.example/next"})])
    t0 = time.monotonic()
    try:
        r = fetcher.fetch("http://a.example/", resolve=resolve, connect=conn, max_seconds=1.0)
    finally:
        release.set()
    assert time.monotonic() - t0 < 2
    assert r.outcome == "timeout" and r.detail.startswith("redirect 1: ") and "DNS lookup" in r.detail
    assert conn.opened == [("http", "a.example", 80, PUBLIC)]          # b.example: no connection
    assert r.final_url == "http://b.example/next"


def test_a_server_that_sends_headers_slowly_is_stopped_at_the_time_limit(server):
    """Each header byte arrives well inside a per-read timeout, but all of them together
    take 5 s. The budget covers the headers too, so the fetch ends after 1 s."""
    def slow_headers(h):
        head = (b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nX-Pad: " + b"a" * 200
                + b"\r\nContent-Length: 2\r\n\r\nok")
        try:
            for i in range(len(head)):
                h.wfile.write(head[i:i + 1])
                h.wfile.flush()
                time.sleep(0.02)
        except OSError:
            pass                                          # the fetcher hung up, as it should
    Handler.routes["/slow-headers"] = slow_headers
    t0 = time.monotonic()
    r = fetcher.fetch(f"http://127.0.0.1:{server}/slow-headers", max_seconds=1.0)
    assert time.monotonic() - t0 < 2
    assert r.outcome == "timeout" and r.status is None and r.content is None


def test_a_tls_handshake_sent_slowly_is_stopped_at_the_time_limit(monkeypatch):
    """The server announces a long TLS record and sends it a byte at a time. HTTPS reads
    after the handshake use the same rule as plain HTTP reads (_DeadlineSSLSocket)."""
    assert fetcher._ssl_context().sslsocket_class is fetcher._DeadlineSSLSocket
    monkeypatch.setattr(fetcher, "is_public", lambda ip: ip == "127.0.0.1")
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)

    def drip():
        conn, _ = listener.accept()
        try:
            conn.recv(4096)                               # the client hello
            conn.sendall(b"\x16\x03\x03\x40\x00")           # a handshake record of 16 kB
            for _ in range(250):
                conn.sendall(b"\x02")
                time.sleep(0.02)
        except OSError:
            pass
        finally:
            conn.close()
    threading.Thread(target=drip, daemon=True).start()
    t0 = time.monotonic()
    try:
        r = fetcher.fetch(f"https://127.0.0.1:{listener.getsockname()[1]}/", max_seconds=1.0)
    finally:
        listener.close()
    assert time.monotonic() - t0 < 2
    assert r.outcome == "timeout" and r.status is None

# ── rule 6: the connection goes to the address that was checked ─────────

def test_dns_rebinding_cannot_reach_the_private_address():
    """The name answers public at the check and private afterwards. The fetcher resolves
    once and connects to the checked public address; it never asks DNS again."""
    calls = []

    def rebinding(host, *a):
        calls.append(host)
        return answer(PUBLIC if len(calls) == 1 else "127.0.0.1")
    conn = FakeConnection([FakeResponse(200)])
    r = fetcher.fetch("http://rebind.example/", resolve=rebinding, connect=conn)
    assert r.outcome == "ok" and calls == ["rebind.example"]
    assert conn.opened == [("http", "rebind.example", 80, PUBLIC)] and r.hops == [("http://rebind.example/", PUBLIC)]


def test_the_real_connection_uses_the_checked_address_and_never_resolves_again(server, monkeypatch):
    """With real sockets: DNS is switched off after the check, so a connection that looked
    the name up again would fail. The page still arrives, from the checked address, and
    the server sees the original name in the Host header."""
    Handler.routes["/page"] = send(b"<html>Department of Finance</html>")

    def no_dns(*a, **kw):
        raise AssertionError("the connection resolved the name again")
    resolve_once = lambda host, *a: answer("127.0.0.1")               # the check's one answer
    monkeypatch.setattr(socket, "getaddrinfo", no_dns)
    r = fetcher.fetch(f"http://rebind.test:{server}/page", resolve=resolve_once)
    assert r.outcome == "ok" and b"Finance" in r.content
    assert Handler.seen_hosts == [f"rebind.test:{server}"]


def test_https_verifies_the_certificate_against_the_name_not_the_address(monkeypatch):
    seen = {}

    class Ctx:
        def wrap_socket(self, sock, server_hostname=None):
            seen["sni"] = server_hostname
            return types.SimpleNamespace()

    def connect_ip(ip, port, timeout, deadline=None):
        seen["addr"] = (ip, port)
    monkeypatch.setattr(fetcher, "_ssl_context", lambda: Ctx())
    monkeypatch.setattr(fetcher, "_connect_ip", connect_ip)
    conn = fetcher.open_connection("https", "www.stern.nyu.edu", 443, PUBLIC, 5)
    conn.connect()
    assert seen == {"addr": (PUBLIC, 443), "sni": "www.stern.nyu.edu"}


# ── rule 7: a refused URL is recorded as refused ────────────────────────

def test_a_refused_url_is_recorded_as_refused_with_its_reason(tmp_path):
    log = run_log.RunLog("fetch-test", results_dir=tmp_path, enabled=False, bucket=None)
    log.gcs_error = "no bucket in tests"                                # texts go to local files
    r = fetcher.fetch("http://169.254.169.254/latest/meta-data/", connect=never_connect)
    eid = fetcher.record(log, r, ["Finance"])
    row = log.pending["evidence"][0]
    assert row["evidence_id"] == eid and row["outcome"] == "refused" and "non-public" in row["detail"]
    assert row["http_status"] is None and row["snapshot_path"] is None and row["content_hash"] is None
    assert row["unit_names"] == []


def test_a_fetched_page_is_saved_with_status_final_url_hash_and_text(tmp_path):
    log = run_log.RunLog("fetch-test", results_dir=tmp_path, enabled=False)
    log.gcs_error = "no bucket in tests"
    conn = FakeConnection([FakeResponse(301, {"Location": "/departments"}),
                           FakeResponse(200, {"Content-Type": "text/html"},
                                        b"<html><script>x()</script><p>Department of Finance &amp; Banking</p></html>")])
    r = fetcher.fetch("http://stern.example/", resolve=lambda *a: answer(PUBLIC), connect=conn)
    fetcher.record(log, r, ["Finance & Banking", "Marketing"])
    row = log.pending["evidence"][0]
    assert (row["outcome"], row["http_status"], row["final_url"]) == ("ok", 200, "http://stern.example/departments")
    assert row["content_hash"] and row["snapshot_path"] and row["unit_names"] == ["Finance & Banking"]
    assert (tmp_path / "runs" / "fetch-test").exists()
    text = open(row["text_path"]).read()
    assert text == "Department of Finance & Banking"


# ── saved snapshots: raw bytes, the server's type, and the declared charset ──

def _fetch_page(body, content_type):
    conn = FakeConnection([FakeResponse(200, {"Content-Type": content_type}, body)])
    return fetcher.fetch("http://stern.example/", resolve=lambda *a: answer(PUBLIC), connect=conn)


def _sha256(path):
    import hashlib
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def test_an_iso_8859_1_page_is_saved_byte_for_byte_and_read_with_its_charset(tmp_path):
    log = run_log.RunLog("fetch-test", results_dir=tmp_path, enabled=False)
    log.gcs_error = "no bucket in tests"
    body = "<html><p>Département d'Économie</p></html>".encode("iso-8859-1")
    fetcher.record(log, _fetch_page(body, "text/html; charset=ISO-8859-1"), ["Département d'Économie"])
    row = log.pending["evidence"][0]
    assert row["snapshot_path"].endswith(".html")
    assert open(row["snapshot_path"], "rb").read() == body
    assert _sha256(row["snapshot_path"]) == row["content_hash"]
    assert row["content_type"] == "text/html; charset=ISO-8859-1"
    assert open(row["text_path"]).read() == "Département d'Économie"
    assert row["unit_names"] == ["Département d'Économie"] and row["name_check"] == "done"


@pytest.mark.parametrize("charset", ["base64", "hex", "rot13", "idna", "zlib"])
def test_a_charset_python_cannot_decode_text_with_is_read_as_utf8(charset):
    # codecs.lookup() knows each of these, but bytes.decode(charset, "replace") raises.
    body = "<html><p>Économie</p></html>".encode("utf-8")
    assert fetcher.decode_page(body, f"text/html; charset={charset}") == "<html><p>Économie</p></html>"
    assert fetcher.page_text(body, f"text/html; charset={charset}") == "Économie"
    assert fetcher.page_text_or_skip(b"Economie", f"text/plain; charset={charset}") == ("Economie", "done")


def test_a_page_with_an_unusable_charset_is_recorded_and_read(tmp_path):
    log = run_log.RunLog("fetch-test", results_dir=tmp_path, enabled=False)
    log.gcs_error = "no bucket in tests"
    body = b"<html><p>Department of Economics</p></html>"
    fetcher.record(log, _fetch_page(body, "text/plain; charset=base64"), ["Department of Economics"])
    row = log.pending["evidence"][0]
    assert row["outcome"] == "ok" and row["name_check"] == "done"
    assert row["unit_names"] == ["Department of Economics"]


def test_a_charset_in_a_meta_tag_is_used_when_the_header_has_none():
    body = '<html><head><meta charset="iso-8859-1"></head><p>Économie</p></html>'.encode("iso-8859-1")
    assert fetcher.page_text(body, "text/html") == "Économie"
    assert fetcher.page_text("<p>Économie</p>".encode("utf-8"), "text/html") == "Économie"


def test_a_pdf_is_saved_as_pdf_and_its_name_check_is_skipped_not_failed(tmp_path):
    log = run_log.RunLog("fetch-test", results_dir=tmp_path, enabled=False)
    log.gcs_error = "no bucket in tests"
    body = (b"%PDF-1.4\n1 0 obj <</Type /Catalog /Pages 2 0 R>> endobj\n"
            b"2 0 obj <</Type /Pages /Kids [] /Count 0>> endobj\n"
            b"BT (School of Law \xe9) Tj ET\ntrailer <</Root 1 0 R>>\n%%EOF\n")
    fetcher.record(log, _fetch_page(body, "application/pdf"), ["School of Law"])
    row = log.pending["evidence"][0]
    assert row["snapshot_path"].endswith(".pdf")
    assert open(row["snapshot_path"], "rb").read() == body
    assert _sha256(row["snapshot_path"]) == row["content_hash"]
    assert row["content_type"] == "application/pdf"
    assert open(row["text_path"]).read() == ""
    assert row["unit_names"] == [] and row["name_check"].startswith("skipped")


def test_an_unknown_type_is_saved_as_bin_and_not_read(tmp_path):
    log = run_log.RunLog("fetch-test", results_dir=tmp_path, enabled=False)
    log.gcs_error = "no bucket in tests"
    fetcher.record(log, _fetch_page(b"\x89PNG School of Law", "image/png"), ["School of Law"])
    row = log.pending["evidence"][0]
    assert row["snapshot_path"].endswith(".bin") and row["name_check"].startswith("skipped")
    assert row["unit_names"] == []


def test_the_bucket_gets_the_raw_bytes_with_the_servers_content_type(tmp_path):
    import hashlib
    stored = {}

    class Blob:
        def __init__(self, name):
            self.name = name

        def upload_from_string(self, data, content_type=None, timeout=None):
            stored[self.name] = (data, content_type)

    bucket = type("Bucket", (), {"name": "fake", "blob": lambda self, n: Blob(n)})()
    log = run_log.RunLog("fetch-test", results_dir=tmp_path, enabled=False, bucket=bucket)
    body = "<p>Économie</p>".encode("iso-8859-1")
    fetcher.record(log, _fetch_page(body, "text/html; charset=ISO-8859-1"), ["Économie"])
    row = log.pending["evidence"][0]
    data, ctype = stored[row["snapshot_path"].split("gs://fake/", 1)[1]]
    assert data == body and hashlib.sha256(data).hexdigest() == row["content_hash"]
    assert ctype == "text/html; charset=ISO-8859-1"


# ── names on the page: whole words only ─────────────────────────────────

def test_a_short_name_is_not_found_inside_a_longer_word():
    assert not fetcher.name_in_text("Art", "Department of Economics")
    assert fetcher.names_on_page(["Art"], "Department of Economics") == []


def test_a_name_is_found_as_whole_words_inside_a_longer_phrase():
    assert fetcher.name_in_text("School of Art", "Welcome to the School of Art and Design.")
    assert fetcher.name_in_text("Art", "Art, Design, and Media")
    assert not fetcher.name_in_text("School of Art", "the School of Arts")


def test_ampersand_against_and_case_and_spacing_still_match():
    assert fetcher.name_in_text("Finance & Banking", "Department of  FINANCE and banking")
    assert fetcher.name_in_text("Arts and Science", "College of Arts & Science")
    assert fetcher.name_in_text("Département d'Économie", "le département d'économie")


def test_the_csv_name_on_page_uses_whole_words():
    from wikidata_discover import subunits
    page = {"name_check": "done", "text": "Department of Economics"}
    assert subunits.name_on_page("Art", page) == "no"
    assert subunits.name_on_page("Economics", page) == "yes"


# ── extra intermediate certificates (week 5) ─────────────────────────────

PINNED_INTERMEDIATES = {
    "9C0F288EAABB71405701020C972F8159446296078D38591C68499B12CE379444": "InCommon RSA OV SSL CA 3",
}


def _extra_certs():
    from cryptography import x509
    return x509.load_pem_x509_certificates(fetcher.EXTRA_INTERMEDIATES.read_bytes())


def test_extra_intermediates_are_exactly_the_pinned_certificates():
    from cryptography.hazmat.primitives import hashes
    got = {c.fingerprint(hashes.SHA256()).hex().upper(): c for c in _extra_certs()}
    assert set(got) == set(PINNED_INTERMEDIATES)
    for fp, cn in PINNED_INTERMEDIATES.items():
        assert cn in got[fp].subject.rfc4514_string()


def test_each_extra_intermediate_is_signed_by_a_root_that_is_already_trusted():
    """Trusting it adds no trust: a root in certifi already vouches for it."""
    import certifi
    from cryptography import x509
    roots = x509.load_pem_x509_certificates(open(certifi.where(), "rb").read())
    for inter in _extra_certs():
        issuers = [r for r in roots if r.subject == inter.issuer]
        assert issuers, f"no trusted root for {inter.subject.rfc4514_string()}"
        issuers[0].public_key()  # noqa: B018
        inter.verify_directly_issued_by(issuers[0])        # raises if the signature is wrong
        assert inter.extensions.get_extension_for_class(x509.BasicConstraints).value.ca


def test_the_fetcher_context_checks_certificates_and_loads_the_extras():
    import ssl
    ctx = fetcher._ssl_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    subjects = [dict(x[0] for x in c["subject"]).get("commonName") for c in ctx.get_ca_certs()]
    assert "InCommon RSA OV SSL CA 3" in subjects


def test_page_meta_reads_title_description_and_og_tags_not_the_body():
    """Rule Q3 (decided 2026-12-08): page metadata counts as evidence."""
    from wikidata_discover import fetcher
    html = (b"<html><head><title>NYU Shanghai</title><meta name='description' content='A partnership with "
            b"East China Normal University'><meta property='og:site_name' content='NYU Shanghai'>"
            b"<meta name='keywords' content='ignored words'></head><body>Welcome</body></html>")
    meta = fetcher.page_meta(html, "text/html")
    assert "East China Normal University" in meta and "NYU Shanghai" in meta and "ignored" not in meta
    assert "Welcome" not in meta
    assert fetcher.page_meta(b"%PDF-1.4", "application/pdf") == ""
    # the visible text (and so its hash and the node version) is unchanged
    assert "East China Normal University" not in fetcher.page_text(html, "text/html")


def test_name_on_page_counts_a_name_found_only_in_the_metadata():
    from wikidata_discover import subunits
    page = {"name_check": "done", "text": "Welcome", "meta": "Partner: East China Normal University"}
    assert subunits.name_on_page("East China Normal University", page) == "yes"
    assert subunits.name_on_page("Stern", page) == "no"
