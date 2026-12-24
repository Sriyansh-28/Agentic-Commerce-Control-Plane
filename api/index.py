"""Vercel entry point. Vercel sends /api/* here; the app's own routes have no prefix."""

from backend.main import app as agentguard


class StripApiPrefix:
    def __init__(self, wrapped):
        self.wrapped = wrapped

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope["path"]
            if path == "/api" or path.startswith("/api/"):
                scope = dict(scope, path=path[4:] or "/")
                scope.pop("raw_path", None)
        await self.wrapped(scope, receive, send)


app = StripApiPrefix(agentguard)
