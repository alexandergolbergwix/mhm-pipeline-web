"""Items that the Wikidata community deleted; the pipeline must never write them again (Rule W-403).

The uploader refuses each live write whose target QID or HMO exact-match link
(P2888) is in this list. The pipeline can create such a person again only after
the community checks a reviewed version on the talk page; a reviewed code
change then removes the person from this list.
"""

from __future__ import annotations

from converter.wikidata.item_models import WikidataItem
from converter.wikidata.property_mapping import hmo_wikibase_item_url

_DISCUSSION = "User talk:Alexander Goldberg IL#items to deletion (deleted by Epìdosis, 2026-12-02)"

# Deleted Wikidata QID → HMO item of the same person.
COMMUNITY_DELETED: dict[str, str] = {
    "Q141758224": "Q1187",
    "Q141953245": "Q1125",
    "Q141953231": "Q1119",
    "Q141953258": "Q1245",
    "Q141953233": "Q1129",
    "Q141953254": "Q1214",
    "Q141953257": "Q1223",
    "Q141953259": "Q1030",
    "Q141953256": "Q1215",
    "Q141412152": "Q1085",
    "Q141953252": "Q1207",
    "Q141953246": "Q1181",
    "Q141953263": "Q1072",
}
_DELETED_HMO_URLS = {hmo_wikibase_item_url(hmo): qid for qid, hmo in COMMUNITY_DELETED.items()}


def community_deletion_block(item: WikidataItem) -> str | None:
    """Return the reason to refuse a live write of *item*, or None."""
    if (qid := str(item.existing_qid or "")) in COMMUNITY_DELETED:
        return f"COMMUNITY_DELETED: {qid} was deleted on Wikidata ({_DISCUSSION}); recreate it only after review on the talk page."
    for statement in item.statements or []:
        if statement.property_id == "P2888" and (deleted := _DELETED_HMO_URLS.get(str(statement.value))):
            return (f"COMMUNITY_DELETED: this person was {deleted}, deleted on Wikidata ({_DISCUSSION}); "
                    "recreate it only after review on the talk page.")
    return None
