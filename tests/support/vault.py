"""Management API test client with Git credential vault keys."""
from tests.support.management import ADMIN, ORIGIN, VIEWER


def client(dsn, keys, secret=ADMIN, host="203.0.113.1"):
    from starlette.testclient import TestClient
    from tests.bootstrap.administration import build_management

    c = TestClient(build_management(dsn, ADMIN, ORIGIN, viewer_secret=VIEWER, vault_keys=keys), base_url=ORIGIN,
                   client=(host, 50000), headers={"Origin": ORIGIN})
    assert c.post("/api/admin/login", json={"secret": secret}).status_code == 200
    return c
