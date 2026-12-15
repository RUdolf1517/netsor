"""Message language is scoped to the current asyncio task."""

from contextvars import ContextVar

from .ipc import rpc

language = ContextVar("language", default="ru")


def tr(ru: str, en: str) -> str:
    return ru if language.get() == "ru" else en


async def select(uid, hint=None, choice=None):
    if choice not in (None, "ru", "en"):
        raise ValueError("language")
    saved = (await rpc(uid, "language", lang=choice)).get("lang")
    if not saved and hint:
        saved = "ru" if hint.lower().startswith("ru") else "en"
        await rpc(uid, "language", lang=saved)
    language.set(saved or "ru")
