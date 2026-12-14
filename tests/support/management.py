"""Management API test clients, sessions and project registration."""
ADMIN = "a" * 40
VIEWER = "v" * 40
ORIGIN = "https://admin.example.test"
REMOTE = "https://example.test/repo.git"


def management_client(dsn, host="203.0.113.1"):
    from starlette.testclient import TestClient

    from tests.bootstrap.administration import build_management

    return TestClient(build_management(dsn, ADMIN, ORIGIN, viewer_secret=VIEWER), base_url=ORIGIN,
                      client=(host, 50000), headers={"Origin": ORIGIN})


def login(dsn, secret, host="203.0.113.1"):
    client = management_client(dsn, host)
    assert client.post("/api/admin/login", json={"secret": secret}).status_code == 200
    return client


def register(admin, key):
    response = admin.post("/api/admin/projects", json={"key": key, "name": key.title(), "git_remote": REMOTE, "git_branch": "main"})
    assert response.status_code == 201
    return response.json()
