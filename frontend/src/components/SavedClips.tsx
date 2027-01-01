import { useState } from "react";
import type { ClipResponse } from "../api/types";

type Props = {
  clips: ClipResponse[];
  busy: boolean;
  onSeek: (seconds: number) => void;
  onUpdate: (id: string, changes: { title?: string; accepted?: boolean }) => Promise<boolean>;
  onDelete: (id: string) => Promise<void>;
  onExport: (id: string) => Promise<void>;
};

function ClipRow({ item, busy, onSeek, onUpdate, onDelete, onExport }: Omit<Props, "clips"> & { item: ClipResponse }) {
  const [title, setTitle] = useState<string | null>(null);
  const displayName = item.title || item.id;
  const open = title !== null;

  return (
    <li>
      <button type="button" className="segment-list-row" onClick={() => onSeek(item.start_seconds)}>
        <span>{displayName}</span>
        <span>{item.start_seconds}–{item.end_seconds} s</span>
        <span>{item.status}{item.accepted ? " · accepted" : ""}</span>
        {item.suggestion_score != null && <span>{Math.round(item.suggestion_score * 100)}%</span>}
      </button>
      <div className="clip-links">
        {item.output_url && (
          <a href={item.output_url} download aria-label={`Download ${displayName}`}>Download</a>
        )}
        <button
          type="button"
          aria-expanded={open}
          aria-label={`${open ? "Close" : "Manage"} ${displayName}`}
          onClick={() => setTitle(open ? null : item.title ?? "")}
          disabled={busy}
        >
          {open ? "Close" : "Manage"}
        </button>
      </div>
      {item.error_message && <p className="error">{item.error_message}</p>}
      {open && (
        <div className="clip-management">
          <p>{item.labels.join(", ") || "No labels"}</p>
          <form
            onSubmit={async (event) => {
              event.preventDefault();
              if (busy || !title.trim() || title.trim() === item.title) return;
              if (await onUpdate(item.id, { title: title.trim() })) setTitle(null);
            }}
          >
            <label>
              Clip title
              <input
                value={title}
                maxLength={120}
                required
                disabled={busy}
                onChange={(event) => setTitle(event.currentTarget.value)}
              />
            </label>
            <button type="submit" disabled={busy || !title.trim() || title.trim() === item.title}>Rename</button>
          </form>
          <div className="clip-actions">
            <button type="button" disabled={busy} onClick={() => onUpdate(item.id, { accepted: !item.accepted })}>
              {item.accepted ? "Undo acceptance" : "Accept clip"}
            </button>
            {item.status !== "exported" && (
              <button type="button" disabled={busy} onClick={() => onExport(item.id)}>
                {item.status === "draft" ? "Export this draft" : "Retry export"}
              </button>
            )}
            <button
              type="button"
              disabled={busy}
              className="delete-clip"
              onClick={() => {
                if (window.confirm(`Delete “${displayName}” and its exported file? The source video will stay.`)) {
                  void onDelete(item.id);
                }
              }}
            >
              Delete clip
            </button>
          </div>
          {item.status === "exporting" && <p>Interrupted exports can be retried after 15 minutes.</p>}
        </div>
      )}
    </li>
  );
}

export function SavedClips({ clips, ...actions }: Props) {
  if (!clips.length) return null;
  return (
    <>
      <p className="settings-note">
        Drafts and retries use the current trim and padding settings above. Acceptance marks your choices without exporting a file.
      </p>
      <ul className="segment-list saved-clips" aria-label="Clip list">
        {clips.map((item) => <ClipRow key={item.id} item={item} {...actions} />)}
      </ul>
    </>
  );
}
