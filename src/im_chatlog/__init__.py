"""IM-Chatlog: Instant Messaging Chatlog & Analytics Toolkit."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("im-chatlog")
except PackageNotFoundError:
    __version__ = "0+unknown"
