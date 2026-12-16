import path from "path";

// One source for the agent location. The installer (setup.sh) writes HAT_AA_HOME because the agent
// is installed at data/aa-home, not ~/.airdrop-agent; the old default still works.
export const AA_HOME =
  process.env.HAT_AA_HOME ?? path.join(process.env.HOME ?? "/home/user", ".airdrop-agent");
export const AA_BIN = process.env.HAT_AA_BIN ?? "aa";
export const AA_STATE_DB =
  process.env.HAT_AA_STATE ?? path.join(AA_HOME, "data", "state.sqlite3");
