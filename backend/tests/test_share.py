"""Use from other computers on the network."""
import ssl

from fastapi.testclient import TestClient

from app import share
from tests.test_api import PASSWORD, client  # noqa: F401 (client is a fixture)

LOGIN = {"email": "owner@example.test", "password": PASSWORD}


def from_other_computer(scheme="https"):
    from app.server import app
    return TestClient(app, base_url=f"{scheme}://testserver", client=("192.168.1.20", 50000), raise_server_exceptions=False)


def test_other_computers_sign_in_but_cannot_register_a_company(client):
    other = from_other_computer()
    refused = other.post("/api/auth/signup", json={"company_name": "Stranger", "full_name": "A Stranger", "email": "stranger@example.test", "password": PASSWORD})
    assert (refused.status_code, refused.json()["error"]["code"]) == (403, "sign_up_elsewhere")
    assert other.get("/api/models").status_code == 401
    assert other.post("/api/auth/login", json=LOGIN).status_code == 200
    assert other.get("/api/models").status_code == 200


def test_session_cookie_is_secure_over_https_only(client):
    secure = lambda scheme: "secure" in from_other_computer(scheme).post("/api/auth/login", json=LOGIN).headers["set-cookie"].lower()
    assert secure("https") and not secure("http")


def test_unknown_host_names_are_refused(client):
    assert client.get("/", headers={"host": "evil.example"}).status_code == 400


def test_certificate_is_kept_until_a_name_is_missing(tmp_path):
    files = share.certificate_for(["pc", "192.168.1.5"], tmp_path)
    ssl.create_default_context(ssl.Purpose.CLIENT_AUTH).load_cert_chain(*files)
    first = share.fingerprint(files[0])
    share.certificate_for(["pc"], tmp_path)
    assert share.fingerprint(files[0]) == first
    share.certificate_for(["pc", "192.168.1.6"], tmp_path)
    assert share.fingerprint(files[0]) != first


def test_certificate_is_renewed_before_it_ends(tmp_path, monkeypatch):
    monkeypatch.setattr(share, "VALID_DAYS", share.RENEW_DAYS)
    files = share.certificate_for(["pc"], tmp_path)
    first = share.fingerprint(files[0])
    share.certificate_for(["pc"], tmp_path)
    assert share.fingerprint(files[0]) != first
