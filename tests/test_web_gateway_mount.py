def test_internet_gateway_routes_are_mounted_by_application():
    import main

    paths = {getattr(route, "path", "") for route in main.app.routes}
    assert "/api/internet/search" in paths
    assert "/api/internet/fetch" in paths
    assert "/api/internet/research" in paths
    assert "/api/internet/sources" in paths
    assert "app.api.web_gateway" in main.ROUTERS
