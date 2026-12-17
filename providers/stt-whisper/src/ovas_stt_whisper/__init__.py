from importlib.metadata import PackageNotFoundError, version

# Read from the installed package so /health matches the app version (scripts/version.py).
try:
    __version__ = version("ovas-stt-whisper")
except PackageNotFoundError:  # running from a source tree that was never installed
    __version__ = "0+unknown"
