"""Independent published sources for exact former-owner identity reviews."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from converter.wikidata.item_models import WikidataItem


@dataclass(frozen=True)
class ReviewedOwnerAuthority:
    english_name: str
    hebrew_name: str
    identity_url: str
    controls: frozenset[str]
    source_aliases: tuple[str, ...] = ()


_YAAKOV_CONTROLS = frozenset({
    "990001974710205171", "990001974720205171", "990001975660205171", "990001979390205171",
})
REVIEWED_OWNER_AUTHORITIES = {
    "aharon-araki": ReviewedOwnerAuthority(
        "Aharon ben Shlomo ben Yosef Araki", "אהרן בן שלמה בן יוסף הכהן עראקי",
        "https://teman.org.il/content/12738",
        frozenset({"990000413580205171"}),
        (
            "https://teman.org.il/en/content/12738",
            "https://teman.org.il/ar/content/12738",
            "https://www.teman.org.il/content/12738",
        ),
    ),
    "menachem-yaakov": ReviewedOwnerAuthority(
        "Menachem Daoud Yaakov", "מנחם דאוד יעקב נגאר",
        "https://www.nli.org.il/he/items/NNL_MUSIC_AL990002258660205171/NLI",
        _YAAKOV_CONTROLS,
        ("https://www.nli.org.il/en/items/NNL_MUSIC_AL990002258660205171/NLI",),
    ),
    "saida-yaakov": ReviewedOwnerAuthority(
        "Saida Yaakov", "סעידה בת משה אלכהן",
        "https://www.nli.org.il/he/items/NNL_MUSIC_AL990002251960205171/NLI",
        _YAAKOV_CONTROLS,
        ("https://www.nli.org.il/en/items/NNL_MUSIC_AL990002251960205171/NLI",),
    ),
    "gershon-epstein": ReviewedOwnerAuthority(
        "Gershon (Georges) Epstein", "גרשון (ז'ורז') אפשטיין",
        "https://archives.yivo.org/index.php?id=32577&p=collections%2Fcontrolcard",
        frozenset({"990000413440205171", "990001830400205171"}),
        (
            "https://archives.yivo.org/index.php?p=collections%2Fcontrolcard&id=32577",
            "https://yivoarchives.yivo.org/index.php?id=32577&p=collections%2Fcontrolcard",
            "https://yog-dev.yivo.org/index.php?id=32577&p=collections%2Fcontrolcard&top=1",
        ),
    ),
}


def reviewed_owner_authority_urls(item: WikidataItem) -> tuple[str, ...]:
    if item.entity_type != "person":
        return ()
    active = [s for s in item.statements if getattr(s, "rank", "normal") != "deprecated"]
    if {str(statement.value) for statement in active if statement.property_id == "P31"} != {"Q5"}:
        return ()
    sources = [statement for statement in active if statement.property_id == "P973"]
    if len(sources) != 1 or sources[0].value_type != "url":
        return ()
    for profile in REVIEWED_OWNER_AUTHORITIES.values():
        if (
            sources[0].value == profile.identity_url
            and item.labels.get("en") == profile.english_name
            and item.labels.get("he") == profile.hebrew_name
            and set(item.records) == profile.controls
        ):
            return (profile.identity_url, *profile.source_aliases)
    return ()
