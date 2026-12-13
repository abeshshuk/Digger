"""Where Digger keeps your data: outside the app folder, so a new version can be dropped in (or the
app folder deleted and re-downloaded) without losing your library, likes, logins or settings."""
import os

DATA = os.path.abspath(os.path.expanduser(os.environ.get("DIGGER_DATA") or "~/Music/Digger Library"))


def data(*parts):
    return os.path.join(DATA, *parts)
