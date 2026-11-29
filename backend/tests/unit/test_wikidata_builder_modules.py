"""Public compatibility checks for the modular Wikidata item builder."""

from __future__ import annotations

from converter.wikidata.item_builder import WikidataItem, WikidataItemBuilder, WikidataStatement
from converter.wikidata.item_models import WikidataItem as ModelItem
from converter.wikidata.item_models import WikidataStatement as ModelStatement


def test_builder_reexports_shared_item_models() -> None:
    assert WikidataItem is ModelItem
    assert WikidataStatement is ModelStatement


def test_builder_keeps_projection_methods_on_the_public_api() -> None:
    builder = WikidataItemBuilder()

    assert callable(builder.build_manuscript_item)
    assert callable(builder._add_person_claims)
    assert callable(builder._get_or_create_person)
    assert callable(builder._get_or_create_work)


class _RecordingReconciler:
    def __init__(self, existing_qid: str | None) -> None:
        self.existing_qid = existing_qid
        self.calls: list[tuple[str, str | None]] = []

    def reconcile_work_by_label_and_author(
        self,
        title: str,
        lang: str = "he",
        author_qid: str | None = None,
        author_name: str | None = None,
    ) -> str | None:
        self.calls.append((title, author_name))
        return self.existing_qid


def test_source_scoped_work_with_author_reuses_the_live_work() -> None:
    reconciler = _RecordingReconciler(existing_qid="Q141175543")
    builder = WikidataItemBuilder(reconciler=reconciler)
    record = {"_control_number": "990001915930205171"}

    work = builder._get_or_create_work(
        "דרושים", "קנטריני, יצחק חיים", record, source_scoped=True,
    )

    assert work.existing_qid == "Q141175543"
    assert reconciler.calls == [("דרושים", "קנטריני, יצחק חיים")]


def test_source_scoped_work_without_author_is_not_reconciled_by_title() -> None:
    reconciler = _RecordingReconciler(existing_qid="Q1")
    builder = WikidataItemBuilder(reconciler=reconciler)
    record = {"_control_number": "990001915930205171"}

    work = builder._get_or_create_work("דרושים", None, record, source_scoped=True)

    assert work.existing_qid is None
    assert reconciler.calls == []
