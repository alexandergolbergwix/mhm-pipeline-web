"""Claims that another editor removed or changed on an item we created.

The pipeline must never add such a claim again automatically. The edit
history of the item is the ledger: each Wikibase claim edit writes an
autocomment that names the property and, for a single claim, the value.

A summary that this module cannot read exactly blocks the whole property.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Iterable, Mapping

_AUTOCOMMENT = re.compile(r"^/\* (wbremoveclaims-remove|wbsetclaimvalue|wbsetclaim-update):(\d+)\|[^*]*\*/ ?(.*)$")
_SINGLE_CLAIM = re.compile(r"^\[\[Property:(P[1-9][0-9]*)\]\]: (.+)$")
_PROPERTY = re.compile(r"\[\[Property:(P[1-9][0-9]*)\]\]")
_ITEM_LINK = re.compile(r"^\[\[(Q[1-9][0-9]*)\]\]$")


@dataclass(frozen=True)
class RemovalLedger:
    removed_values: frozenset[tuple[str, str]] = field(default_factory=frozenset)
    blocked_properties: frozenset[str] = field(default_factory=frozenset)

    def blocks(self, property_id: str, value: object) -> bool:
        return (
            property_id in self.blocked_properties
            or (property_id, _normalize(str(value))) in self.removed_values
        )


def _normalize(value: str) -> str:
    text = value.strip()
    link = _ITEM_LINK.fullmatch(text)
    return link.group(1) if link else text


def _removed_value(text: str) -> str:
    # The editor's own summary follows the value after ", ".
    return _normalize(text.split(", ", 1)[0])


def parse_removal_ledger(revisions: Iterable[Mapping[str, object]], creator: str) -> RemovalLedger:
    """Read the revisions of one item and return what other editors removed or changed."""
    removed: set[tuple[str, str]] = set()
    blocked: set[str] = set()
    for revision in revisions:
        user = revision.get("user")
        comment = revision.get("comment")
        if user == creator or not isinstance(comment, str):
            continue
        match = _AUTOCOMMENT.match(comment)
        if not match:
            continue
        action, count, rest = match.group(1), match.group(2), match.group(3)
        single = _SINGLE_CLAIM.match(rest)
        if action == "wbremoveclaims-remove" and count == "1" and single:
            removed.add((single.group(1), _removed_value(single.group(2))))
            continue
        # A changed claim or several removed claims: the old value is not in the summary.
        blocked.update(_PROPERTY.findall(rest))
    return RemovalLedger(frozenset(removed), frozenset(blocked))
