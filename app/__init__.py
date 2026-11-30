"""AKSI platform package and legacy ASGI import compatibility."""


def __getattr__(name: str):
    """Expose the canonical FastAPI app for legacy uvicorn app:app services.

    The supported entry point is main:app. Some older Render services still
    use app:app; resolving lazily avoids importing the application while its
    package is being initialized by main itself.
    """
    if name == "app":
        from main import app
        return app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
