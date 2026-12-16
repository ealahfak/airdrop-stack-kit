import { NextResponse } from "next/server";
import fs from "fs";
import path from "path";
import { Readable } from "stream";
import { AA_HOME } from "@/lib/aaHome";

// F5b-preview — serve file proof (screenshot aa) dari ~/.airdrop-agent/proofs/.
// Gate auth = proxy.ts (/api/exec/* Bearer/cookie). Nol traversal: basename + .png doang.
export async function GET(_req: Request, ctx: { params: Promise<{ file: string }> }) {
  const { file } = await ctx.params;
  const dir = path.join(AA_HOME, "proofs");
  const name = path.basename(file);
  if (!/^[A-Za-z0-9._-]+\.png$/.test(name)) {
    return NextResponse.json({ error: "nama file nggak valid" }, { status: 400 });
  }
  const full = path.join(dir, name);
  if (!full.startsWith(path.resolve(dir) + path.sep) || !fs.existsSync(full)) {
    return NextResponse.json({ error: "proof nggak ada" }, { status: 404 });
  }
  return new Response(Readable.toWeb(fs.createReadStream(full)) as ReadableStream, {
    headers: { "Content-Type": "image/png", "Cache-Control": "no-store" },
  });
}
