from importlib.metadata import PackageNotFoundError, version

# Read from the installed package so /health always matches pyproject.toml (#139).
try:
    __version__ = version("ovas-runtime")
except PackageNotFoundError:  # running from a source tree that was never installed
    __version__ = "0+unknown"
