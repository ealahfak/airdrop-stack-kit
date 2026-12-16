// Adapter Retium (whisk.exchange dan situs ber-SDK retium-sdk-*.js).
//
// SDK asli membuka popup ke wallet.retium.org/connect/ — wallet hosted ber-password
// milik Retium, jadi tidak bisa dipakai akun kita. Tapi halaman whisk mendukung
// wallet EVM eksternal: ia memanggil
//   retium.request({method:'retium_requestAccounts', params:{chains:['eth-sepolia']}})
// lalu membaca `ethAddress` dari jawabannya (lihat Q2() di bundle whisk).
//
// Adapter ini menjawab panggilan itu dengan address dari provider agent, jadi
// whisk memakai Executor1 di Sepolia — bukan popup Retium.
//
// Dipasang HANYA kalau window.retium belum ada (SDK asli menang kalau sudah load),
// supaya situs yang memang butuh wallet Retium native tidak berubah perilakunya.
(() => {
  const conf = window.__AA_CONF || {};
  if (!conf.address) return;
  if (!conf.retium) return;      // opt-in: hanya template yang minta adapter ini
  if (window.retium) return;     // SDK asli sudah ada — jangan ganggu

  const ADDR = conf.address;
  const CHAIN_ID = parseInt(conf.chainId || "0xaa36a7", 16) || 11155111;
  const NETWORK = CHAIN_ID === 11155111 ? "eth-sepolia" : "retium";

  const listeners = { accountsChanged: new Set(), networkChanged: new Set() };
  const emit = (ev, arg) => {
    for (const fn of listeners[ev] || []) {
      try { fn(arg); } catch (_) {}
    }
  };

  // Bentuk jawaban wajib sesuai Q2() di bundle: address non-empty + ethAddress 0x40hex.
  const account = () => ({
    address: ADDR,
    ethAddress: ADDR,
    publicKey: "",
    chainId: CHAIN_ID,
    network: NETWORK,
  });

  // Semua method yang mengubah state diteruskan ke provider agent (policy + cap
  // di Python). Method baca dijawab lokal supaya halaman tidak menunggu.
  async function forward(method, params) {
    const raw = await window.__aaWallet(method, JSON.stringify(params || []));
    const res = JSON.parse(raw || "{}");
    if (res.error) {
      const err = new Error(res.error.message || "Rejected");
      err.code = res.error.code || 4001;
      throw err;
    }
    return res.result;
  }

  window.retium = {
    isRetium: true,
    version: "1.5.0-agent",
    walletUrl: "https://wallet.retium.org/connect/",

    async request(args) {
      const method = args && args.method;
      const params = args && args.params;
      if (!window.__AA_PROBING) {
        window.__AA_RETIUM_TOUCHED = (window.__AA_RETIUM_TOUCHED || 0) + 1;
      }

      switch (method) {
        case "retium_requestAccounts":
        case "retium_accounts": {
          // Halaman minta chains:['eth-sepolia'] — kita hanya punya EVM, jadi
          // tolak kalau yang diminta murni chain Retium native.
          const chains = (params && params.chains) || [];
          if (chains.length && !chains.includes(NETWORK)) {
            const err = new Error("Requested chain not available in agent wallet");
            err.code = -32602;
            throw err;
          }
          await forward("eth_requestAccounts", []);
          emit("accountsChanged", [ADDR]);
          return account();
        }
        case "retium_chainId":
          return CHAIN_ID;
        case "retium_network":
          return NETWORK;
        case "retium_getBalance":
          return await forward("eth_getBalance", [ADDR, "latest"]);
        case "retium_ethSendTransaction":
          return { txHash: await forward("eth_sendTransaction", [params]) };
        case "retium_signMessage":
        case "personal_sign":
          return await forward("personal_sign", [params && params.message, ADDR]);
        case "retium_call":
          return { txId: await forward("eth_sendTransaction", [params]) };
        case "retium_disconnect":
          emit("accountsChanged", []);
          return true;
        default:
          return await forward(method, params);
      }
    },

    preOpen() {
      // Popup tidak dipakai — connect dijawab langsung oleh adapter.
      return true;
    },

    async disconnect() {
      emit("accountsChanged", []);
      return true;
    },

    on(ev, fn) {
      if (listeners[ev]) listeners[ev].add(fn);
    },
    off(ev, fn) {
      if (listeners[ev]) listeners[ev].delete(fn);
    },
    removeListener(ev, fn) {
      if (listeners[ev]) listeners[ev].delete(fn);
    },
  };

  window.dispatchEvent(new Event("retium#initialized"));
})();
