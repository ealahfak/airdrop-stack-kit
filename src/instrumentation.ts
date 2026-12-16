export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") {
    const { startBotPolling } = await import("./lib/bot");
    startBotPolling();
  }
}
