def test_internet_gateway_routes_are_mounted_by_application():
    import main

    route_paths = [getattr(route, "path", "") for route in main.app.routes]
    paths = set(route_paths)
    assert route_paths.count("/api/internet/search") == 1
    assert route_paths.count("/api/internet/fetch") == 1
    assert route_paths.count("/api/internet/research") == 1
    assert route_paths.count("/api/internet/sources") == 1
    assert "/api/internet/search" in paths
    assert "/api/internet/fetch" in paths
    assert "/api/internet/research" in paths
    assert "/api/internet/sources" in paths
    assert "app.api.web_gateway" in main.ROUTERS
