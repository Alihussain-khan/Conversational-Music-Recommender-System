import React, { useState } from "react";

function send(text: string) {
  (window as any).sendToAgent?.(text);
}

export default function PlaylistPanel() {
  const [q, setQ] = useState("");
  const [artist, setArtist] = useState("");
  const [title, setTitle] = useState("");
  const [pickInput, setPickInput] = useState(""); 
  return (
    <div style={{ width: 320, padding: 12, borderLeft: "1px solid #e5e7eb" }}>
      <h4 style={{ marginBottom: 10 }}>Playlist Panel 🎧</h4>

      {/* Search */}
      <label style={{ fontSize: 12, color: "#6b7280" }}>Search</label>
      <div style={{ display: "flex", gap: 6, marginBottom: 12 }}>
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="title or artist…"
          style={{ flex: 1, padding: 8 }}
        />
        <button onClick={() => q && send(`/search ${q}`)}>Search</button>
      </div>

      {/* Add / Remove by Artist + Title */}
      <label style={{ fontSize: 12, color: "#6b7280" }}>Artist</label>
      <input
        value={artist}
        onChange={(e) => setArtist(e.target.value)}
        placeholder="Coldplay"
        style={{ width: "100%", padding: 8, marginBottom: 8 }}
      />
      <label style={{ fontSize: 12, color: "#6b7280" }}>Title</label>
      <input
        value={title}
        onChange={(e) => setTitle(e.target.value)}
        placeholder="Yellow"
        style={{ width: "100%", padding: 8, marginBottom: 8 }}
      />

      <div style={{ display: "flex", gap: 8, marginBottom: 16 }}>
        <button
          onClick={() => artist && title && send(`add ${artist}: ${title}`)}
        >
          ➕ Add
        </button>
        <button
          onClick={() => artist && title && send(`remove ${artist}: ${title}`)}
        >
          🗑 Remove
        </button>
      </div>
      <div style={{ marginTop: 16 }}>
        <button onClick={() => send("recommend")}>🎯 Recommend</button>
      </div>

      {/* Optional: helper to send the pick command */}
      <div style={{ marginTop: 8, display: "flex", gap: 6, marginBottom:16 }}>
        <input
          value={pickInput}
          onChange={(e) => setPickInput(e.target.value)}
          placeholder='pick indices (e.g., 1 3)'
          style={{ flex: 1, padding: 8 }}
        />
        <button onClick={() => pickInput.trim() && send(`pick ${pickInput.trim()}`)}>
          Add picks
        </button>
      </div>

      {/* Quick actions */}
      <div style={{ display: "grid", gap: 6 }}>
        <button onClick={() => send("view")}>View playlist</button>
        <button onClick={() => send("clear")}>Clear playlist</button>
        <button onClick={() => send('new playlist "Gym Mix"')}>New: Gym Mix</button>
        <button onClick={() => send('use playlist "Gym Mix"')}>Use: Gym Mix</button>
        <button onClick={() => send("/cover")}>Show cover</button>
        <button onClick={() => (window as any).sendToAgent?.("summary")}>Show summary</button>

      </div>

      <small style={{ color: "#6b7280", display: "block", marginTop: 10 }}>
        Tip: Use Search, then paste Artist/Title above and click Add.
      </small>
    </div>
  );
}
