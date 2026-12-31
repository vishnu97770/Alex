"""ASGI entrypoint for hosts that import an `app` object (Vercel: `entrypoint` in vercel.json). Locally and in Docker
the app is still started from the factory: `uvicorn app.main:create_app --factory`."""

from app.main import create_app

app = create_app()
