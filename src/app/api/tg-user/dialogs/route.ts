import { NextResponse } from "next/server";
import { makeClient, getMonitoredChats } from "@/lib/tgUser";

interface DialogOut {
  id: string | null;
  username: string | null;
  title: string;
  kind: "channel" | "supergroup" | "group" | "dm";
  forum: boolean;
  participants: number | null;
  monitored: boolean;
}

/** Browse every chat on the userbot account — browse + pick which ones to monitor. */
export async function GET() {
  const made = await makeClient();
  if (!made || !made.hadSession) {
    return NextResponse.json({ error: "userbot not logged in" }, { status: 400 });
  }
  const { client } = made;
  try {
    const dialogs = await client.getDialogs({ limit: 200 }); // = the pollChats limit, so chats 201-300 do not become ghosts
    const monitored = getMonitoredChats();
    const out: DialogOut[] = [];
    for (const d of dialogs) {
      const e = d.entity as {
        username?: string;
        title?: string;
        firstName?: string;
        lastName?: string;
        className?: string;
        id?: unknown;
        megagroup?: boolean;
        forum?: boolean;
        participantsCount?: number;
      };
      const username = e.username ?? null;
      const chatKey = username ? username.toLowerCase() : e.id != null ? String(e.id) : null;
      const kind: DialogOut["kind"] =
        e.className === "Channel" ? (e.megagroup ? "supergroup" : "channel") : e.className === "Chat" ? "group" : "dm";
      out.push({
        id: chatKey,
        username,
        title: e.title || [e.firstName, e.lastName].filter(Boolean).join(" ") || "(no name)",
        kind,
        forum: Boolean(e.forum),
        participants: typeof e.participantsCount === "number" ? e.participantsCount : null,
        monitored: chatKey ? monitored.has(chatKey) : false,
      });
    }
    return NextResponse.json({ dialogs: out });
  } finally {
    await client.destroy();
  }
}
