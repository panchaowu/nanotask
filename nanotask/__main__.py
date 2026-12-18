"""Module entrypoint allowing `python -m nanotask` without runpy warnings."""

from nanotask.cli.main import app

if __name__ == "__main__":
    app()
