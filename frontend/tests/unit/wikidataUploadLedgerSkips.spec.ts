import {render, screen} from "@testing-library/react";
import {createElement} from "react";
import {describe, expect, it} from "vitest";

import {
  UploadOutcomeCountStrip,
  UploadOutcomeTable,
} from "@/utils/wikidataUploadOutcomes";

const COUNTS = {created: 0, updated: 1, adopted: 0, blocked: 0, skipped: 0, failed: 0, pending: 0};

describe("removal-ledger skips in the upload receipt (Rule W-402)", () => {
  it("lists each skipped claim under the item message", () => {
    render(createElement(UploadOutcomeTable, {
      rows: [{
        local_id: "ms1", label: "MS 1", entity_type: "manuscript", status: "updated", qid: "Q1",
        message: "Updated", ledger_skips: [
          {qid: "Q1", local_id: "ms1", property: "P973", value: "https://example.org/removed"},
        ],
      }],
    }));

    expect(screen.getByTestId("wikidata-upload-outcome-ledger-skips-ms1"))
      .toHaveTextContent("Not re-added: P973 = https://example.org/removed");
  });

  it("shows no list when nothing was skipped", () => {
    render(createElement(UploadOutcomeTable, {
      rows: [{local_id: "ms2", status: "updated", message: "Updated", ledger_skips: []}],
    }));

    expect(screen.queryByTestId("wikidata-upload-outcome-ledger-skips-ms2")).toBeNull();
  });

  it("shows the total in the count strip only when there are skips", () => {
    const {rerender} = render(createElement(UploadOutcomeCountStrip, {counts: COUNTS, ledgerSkips: 2}));
    expect(screen.getByTestId("wikidata-upload-ledger-skip-count")).toHaveTextContent("2");

    rerender(createElement(UploadOutcomeCountStrip, {counts: COUNTS}));
    expect(screen.queryByTestId("wikidata-upload-ledger-skip-count")).toBeNull();
  });
});
