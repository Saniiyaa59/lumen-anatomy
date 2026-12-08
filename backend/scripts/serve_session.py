"""Serve a saved session file in place of the sample, so what the agent built can be played in the app. Free.

`scripts/try_animation.py` writes the animation it built as a session of one part. This
runs the backend with that file as its sample session, in sample mode whatever .env says,
so nothing here can call Claude. Run from backend/ with the venv active:

    python -m scripts.serve_session ../data/skills/run-a.json

Then open the app and start any session: it is the saved one.
"""

import argparse
import sys
from pathlib import Path

import uvicorn

from app import sessions
from app.main import app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve a saved session file as the sample session. Free.")
    parser.add_argument("session", type=Path, help="a session file, such as the one scripts/try_animation.py writes")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    if not args.session.is_file():
        print(f"There is no file {args.session}")
        return 1
    sessions.settings.session_source = "sample"
    sessions.SAMPLE_PATH = args.session.resolve()
    sessions.load_sample()  # fails here, with the reason, if the file is not a session
    print(f"Serving {sessions.SAMPLE_PATH} as the sample session")
    uvicorn.run(app, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
