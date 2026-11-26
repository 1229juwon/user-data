from app.main import app, health_check


def test_health_check() -> None:
    assert health_check() == {"status": "ok"}
    assert any(
        getattr(route, "path", None) == "/api/health"
        and "GET" in getattr(route, "methods", set())
        for route in app.routes
    )
