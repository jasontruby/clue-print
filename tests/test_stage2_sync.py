import base64
import hashlib
import json
import sqlite3
from contextlib import closing
from urllib.parse import parse_qs

from app import stage2_sync
from app.stage2_sync import (
    AsanaPlateSyncer,
    Stage2Store,
    _SHA256_DIGESTINFO_PREFIX,
    _parse_rsa_private_key,
    _sign_rs256,
    fetch_asana_tasks,
    fetch_sheet_values,
)


def test_stage2_store_initializes_and_replaces_read_only_cache(tmp_path):
    database = tmp_path / "stage2.sqlite3"
    store = Stage2Store(database)
    store.initialize()

    store.replace_print_catalog([{
        "canonical_key": "GAMEUNIT::plate",
        "game": "Game",
        "unit": "Unit",
        "plate_name": "plate",
        "est_hours": 3.5,
        "raw_name": "[Game][Unit] - [Plate]",
    }], unmatched=["unmatched plate name"])
    store.replace_asana_tasks([{
        "gid": "123",
        "canonical_key": "GAMEUNIT::plate",
        "name": "[Game][Unit] - [Plate]",
        "completed": False,
        "due_on": "2026-12-08",
        "gate_due_on": "2026-12-10",
        "est_hours": 3.5,
        "assigned_printer": "Printer 1",
        "permalink_url": "https://app.asana.example/0/123",
    }])

    with closing(sqlite3.connect(database)) as connection:
        catalog = connection.execute(
            "SELECT canonical_key, est_hours FROM print_db_catalog"
        ).fetchone()
        task = connection.execute(
            "SELECT canonical_key, gate_due_on, completed, assigned_printer "
            "FROM asana_plate_tasks"
        ).fetchone()
        unmatched = connection.execute(
            "SELECT raw_name FROM print_db_unmatched"
        ).fetchone()

    assert catalog == ("GAMEUNIT::plate", 3.5)
    assert task == ("GAMEUNIT::plate", "2026-12-10", 0, "Printer 1")
    assert unmatched == ("unmatched plate name",)


def test_asana_sync_reads_custom_printer_assignment(monkeypatch, tmp_path):
    class CaptureStore:
        records = None

        def replace_asana_tasks(self, records):
            self.records = records

    monkeypatch.setattr(
        "app.stage2_sync.fetch_asana_tasks",
        lambda project_gid, read_pat: [{
            "gid": "task-1",
            "name": "G12U1 - Plate A",
            "custom_fields": [{
                "name": "Assigned Printer",
                "text_value": "Printer 1",
            }],
        }],
    )
    store = CaptureStore()
    syncer = AsanaPlateSyncer(store)
    syncer.project_gid = "project"
    syncer.read_pat = "read-only-token"

    assert syncer.sync_once() == 1
    assert store.records[0]["assigned_printer"] == "Printer 1"
    assert store.records[0]["canonical_key"] == "G12U1::PLATE_A"


def test_asana_task_fetch_follows_all_pages(monkeypatch):
    requested_urls = []
    responses = [
        {"data": [{"gid": "first"}], "next_page": {"offset": "page-2"}},
        {"data": [{"gid": "second"}], "next_page": None},
    ]

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            import json

            return json.dumps(self.payload).encode("utf-8")

    def fake_urlopen(request, timeout):
        requested_urls.append(request.full_url)
        assert timeout == 20
        return Response(responses.pop(0))

    monkeypatch.setattr("app.stage2_sync.urllib.request.urlopen", fake_urlopen)

    tasks = fetch_asana_tasks("project", "read-only-token")

    assert [task["gid"] for task in tasks] == ["first", "second"]
    assert "offset=page-2" in requested_urls[1]


def _der_len(length):
    if length < 0x80:
        return bytes([length])
    raw = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def _der_tlv(tag, value):
    return bytes([tag]) + _der_len(len(value)) + value


def _der_int(number):
    raw = number.to_bytes((number.bit_length() + 8) // 8, "big")
    return _der_tlv(0x02, raw)


def _is_probable_prime(n):
    if n < 2 or n % 2 == 0:
        return n == 2
    d = n - 1
    s = 0
    while d % 2 == 0:
        d //= 2
        s += 1
    for a in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _next_prime(start):
    candidate = start | 1
    while not _is_probable_prime(candidate):
        candidate += 2
    return candidate


def _test_rsa_pkcs8_pem():
    p = _next_prime((1 << 511) + 0x12345)
    q = _next_prime((1 << 511) + 0x6789B)
    n = p * q
    e = 65537
    phi = (p - 1) * (q - 1)
    d = pow(e, -1, phi)
    pkcs1 = _der_tlv(
        0x30,
        b"".join([
            _der_int(0),
            _der_int(n),
            _der_int(e),
            _der_int(d),
            _der_int(p),
            _der_int(q),
            _der_int(d % (p - 1)),
            _der_int(d % (q - 1)),
            _der_int(pow(q, -1, p)),
        ]),
    )
    alg_id = _der_tlv(0x30, bytes.fromhex("06092a864886f70d0101010500"))
    pkcs8 = _der_tlv(0x30, _der_int(0) + alg_id + _der_tlv(0x04, pkcs1))
    b64 = base64.b64encode(pkcs8).decode("ascii")
    pem = "-----BEGIN PRIVATE KEY-----\n" + "\n".join(
        b64[i:i + 64] for i in range(0, len(b64), 64)
    ) + "\n-----END PRIVATE KEY-----\n"
    return pem, n, e


def test_stdlib_rs256_signer_matches_rsa_verification():
    pem, n, e = _test_rsa_pkcs8_pem()
    assert _parse_rsa_private_key(pem)[:2] == (n, e)

    message = b"header.claims"
    signature = _sign_rs256(message, pem)
    k = (n.bit_length() + 7) // 8
    assert len(signature) == k

    recovered = pow(int.from_bytes(signature, "big"), e, n).to_bytes(k, "big")
    expected_tail = b"\x00" + _SHA256_DIGESTINFO_PREFIX + hashlib.sha256(message).digest()
    assert recovered.startswith(b"\x00\x01\xff")
    assert recovered.endswith(expected_tail)
    assert set(recovered[2:len(recovered) - len(expected_tail)]) == {0xFF}


def test_fetch_sheet_values_uses_cached_service_account_jwt(monkeypatch, tmp_path):
    pem, n, e = _test_rsa_pkcs8_pem()
    creds_file = tmp_path / "sa.json"
    creds_file.write_text(
        json.dumps({
            "client_email": "clue-print@example.iam.gserviceaccount.com",
            "private_key": pem,
            "token_uri": "https://oauth2.googleapis.com/token",
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(creds_file))
    monkeypatch.setattr(stage2_sync, "_TOKEN_CACHE", {})

    calls = []

    class FakeResponse:
        def __init__(self, payload):
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return json.dumps(self.payload).encode("utf-8")

    def fake_urlopen(request, timeout):
        assert timeout == 20
        calls.append(request)
        if request.full_url == "https://oauth2.googleapis.com/token":
            return FakeResponse({"access_token": "tok_test_123", "expires_in": 3600})
        return FakeResponse({"values": [["Plate", "Est Hours"], ["G12U1 - Plate A", "2.5"]]})

    monkeypatch.setattr("app.stage2_sync.urllib.request.urlopen", fake_urlopen)

    rows_first = fetch_sheet_values("sheet/id", "Print DB!A:Z")
    rows_second = fetch_sheet_values("sheet/id", "Print DB!A:Z")

    assert rows_first == [["Plate", "Est Hours"], ["G12U1 - Plate A", "2.5"]]
    assert rows_second == rows_first
    # Second call reuses the cached OAuth2 token: 1 token POST + 2 sheet GETs.
    assert len(calls) == 3

    token_req, sheet_req = calls[0], calls[1]
    form = parse_qs(token_req.data.decode("utf-8"))
    assert form["grant_type"] == ["urn:ietf:params:oauth:grant-type:jwt-bearer"]
    header_b64, claims_b64, sig_b64 = form["assertion"][0].split(".")
    pad = lambda s: s + "=" * (-len(s) % 4)
    claims = json.loads(base64.urlsafe_b64decode(pad(claims_b64)))
    assert claims["iss"] == "clue-print@example.iam.gserviceaccount.com"
    assert claims["scope"] == "https://www.googleapis.com/auth/spreadsheets.readonly"
    assert claims["aud"] == "https://oauth2.googleapis.com/token"
    sig_bytes = base64.urlsafe_b64decode(pad(sig_b64))
    k = (n.bit_length() + 7) // 8
    recovered = pow(int.from_bytes(sig_bytes, "big"), e, n).to_bytes(k, "big")
    signing_input = f"{header_b64}.{claims_b64}".encode("ascii")
    assert recovered.endswith(b"\x00" + _SHA256_DIGESTINFO_PREFIX + hashlib.sha256(signing_input).digest())

    assert sheet_req.full_url == (
        "https://sheets.googleapis.com/v4/spreadsheets/sheet%2Fid/values/Print%20DB%21A%3AZ"
    )
    assert sheet_req.get_header("Authorization") == "Bearer tok_test_123"
