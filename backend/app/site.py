"""The built frontend, served by the backend when the app is deployed as one piece (SITE_DIR)."""

from typing import Any

from starlette.responses import Response
from starlette.staticfiles import StaticFiles


class Site(StaticFiles):
    """Static files that a browser keeps for good if their name changes with their content, and asks about again if not."""

    def file_response(self, *args: Any, **kwargs: Any) -> Response:
        response = super().file_response(*args, **kwargs)
        hashed = "assets" in str(args[0]).replace("\\", "/").split("/")[-2:-1]  # Vite puts a hash in the name of everything in dist/assets
        response.headers["Cache-Control"] = "private, max-age=31536000, immutable" if hashed else "no-cache"
        return response
