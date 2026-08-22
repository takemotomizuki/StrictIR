"""The dictionary layer: the only place human-readable names live.

REQ-SYN-004 keeps identifiers ASCII, and this is what makes that a real design
rather than a limitation -- the Japanese name of a thing is looked up here, not
encoded in the source. Measurement backed the split up: putting those names into
identifiers costs 23-60% more tokens depending on the tokenizer, and buys
nothing the dictionary does not already provide (see `docs/TOKENS.md`).

REQ-VAL-103: a missing entry is never fatal. The raw key renders in its place
and a warning records the gap.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

from .. import diagnostics as diag

DEFAULT_DICT_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "..", "dict")


@dataclass
class Dictionary:
    """Maps StrictIR identifiers to display names in one language."""

    lang: str = "en"
    label: str = "English"
    terms: dict[str, str] = field(default_factory=dict)
    _misses: set[str] = field(default_factory=set, repr=False)

    @property
    def is_empty(self) -> bool:
        return not self.terms

    def term(self, key: str, *, context: str = "") -> str:
        """The display name for `key`, or the key itself when unregistered.

        A dotted key falls back to its final segment, so a dictionary that
        defines `status` covers `User.status` without repeating itself.
        """
        if key in self.terms:
            return self.terms[key]
        if "." in key:
            tail = key.rsplit(".", 1)[1]
            if tail in self.terms:
                return self.terms[tail]
        if key and not self.is_empty:
            self._misses.add(context or key)
        return key

    def gloss(self, key: str) -> str:
        """`key` with its translation appended, when there is one."""
        translated = self.term(key)
        return key if translated == key else f"{translated}（{key}）"

    @property
    def misses(self) -> list[str]:
        return sorted(self._misses)

    def diagnostics(self) -> list[diag.Diagnostic]:
        """REQ-VAL-103 warnings for everything that fell back to a raw key."""
        if not self._misses:
            return []
        return [
            diag.make(
                "WARN_DICT_MISSING",
                f"{len(self._misses)} symbols have no {self.lang} dictionary entry and "
                "render as their raw keys.",
                target_symbol=self.lang,
                keys=self.misses,
            )
        ]

    def reset_misses(self) -> None:
        self._misses.clear()


def load_dictionary(lang: str = "ja", directory: str | None = None) -> Dictionary:
    """Load `dict.<lang>.json`, returning an empty dictionary when absent.

    An absent dictionary is a legitimate state -- rendering falls back to raw
    keys throughout -- so this never raises for a missing file.
    """
    directory = directory or DEFAULT_DICT_DIR
    path = os.path.join(directory, f"dict.{lang}.json")
    if not os.path.exists(path):
        return Dictionary(lang=lang, label=lang)
    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    return Dictionary(
        lang=payload.get("lang", lang),
        label=payload.get("label", lang),
        terms=payload.get("terms", {}),
    )
