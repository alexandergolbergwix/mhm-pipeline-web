import {useState} from "react";

import {api} from "@/api/client";
import {Glass} from "@/components/glass";

const MAX_ITEMS = 10;

type ItemApprovalResponse = {run_id: string; approved: boolean; local_ids: string[]};

export function AdminItemApprovalPanel({runId}: {runId: string}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function submit(approved: boolean) {
    const localIds = text.split("\n").map(line => line.trim()).filter(Boolean);
    if (localIds.length === 0 || localIds.length > MAX_ITEMS) {
      setMessage(`Enter 1 to ${MAX_ITEMS} local IDs, one per line.`);
      return;
    }
    setBusy(true);
    setMessage(null);
    try {
      const res = await api.post<ItemApprovalResponse>(
        `/runs/${runId}/wikidata-studio/admin/item-approval`,
        {local_ids: localIds, approved},
      );
      setMessage(`${res.local_ids.length} item(s) ${res.approved ? "approved" : "unapproved"}.`);
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Approval failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Glass as="section" className="p-6 space-y-3">
      <div className="kicker">Admin · item approval</div>
      <p className="text-sm">
        Set the Approved flag for up to {MAX_ITEMS} items. Enter one local ID per line.
      </p>
      <textarea
        className="input-glass w-full font-mono text-sm"
        rows={4}
        value={text}
        onChange={event => setText(event.target.value)}
        aria-label="Local IDs"
      />
      <div className="flex gap-2">
        <button type="button" disabled={busy} onClick={() => submit(true)} className="button-ghost text-sm">
          Approve
        </button>
        <button type="button" disabled={busy} onClick={() => submit(false)} className="button-ghost text-sm">
          Clear approval
        </button>
      </div>
      {message && <p role="status" className="text-sm">{message}</p>}
    </Glass>
  );
}
