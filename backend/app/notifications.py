"""The list of notification kinds, for Instellingen > Meldingen.

Every feature that sends push notifications registers its kinds here (when
its module is imported). The settings page reads this list, so a new kind
shows up there with its own on/off switch without changing the page.

Per phone, only the kinds that were switched OFF are stored
(push_subscriptions.muted_kinds, comma separated). So every kind, also one
added later, is on by default.
"""
from typing import Optional

_KINDS: dict[str, dict] = {}


def register(key: str, label: str, description: str, order: int, time_setting: Optional[str] = None) -> None:
    """time_setting: the key in GET /vriezerplan/instellingen that holds the
    time of this kind (shown as an editable time next to the switch)."""
    _KINDS[key] = {"soort": key, "naam": label, "uitleg": description, "volgorde": order,
                   "tijd_instelling": time_setting}


def kinds() -> list[dict]:
    return sorted(_KINDS.values(), key=lambda k: (k["volgorde"], k["soort"]))


def known(key: str) -> bool:
    return key in _KINDS


def muted_set(value: Optional[str]) -> set[str]:
    return {k for k in (value or "").split(",") if k}


def muted_text(keys: set[str]) -> str:
    return ",".join(sorted(keys))
