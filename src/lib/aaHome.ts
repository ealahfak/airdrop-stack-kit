import path from "path";

// Satu sumber lokasi agent. Installer (setup.sh) menulis HAT_AA_HOME karena agent
// dipasang di data/aa-home, bukan ~/.airdrop-agent; default lama tetap jalan.
export const AA_HOME =
  process.env.HAT_AA_HOME ?? path.join(process.env.HOME ?? "/home/user", ".airdrop-agent");
export const AA_BIN = process.env.HAT_AA_BIN ?? "aa";
export const AA_STATE_DB =
  process.env.HAT_AA_STATE ?? path.join(AA_HOME, "data", "state.sqlite3");
