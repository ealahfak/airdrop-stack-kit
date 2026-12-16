// Hook render hCaptcha untuk menangkap sitekey yang hanya dikirim lewat JS
// (lightfaucet.ai 10 Des: <HCaptcha sitekey> via react-hcaptcha, TIDAK ada
// data-sitekey di HTML → detector lama bilang "sitekey not found").
// Nilai disimpan di window.__AA_HCAP_SITEKEY, dibaca aa/browser/captcha.py.
(function () {
  if (window.__AA_HCAP_HOOK) return;
  window.__AA_HCAP_HOOK = 1;

  function record(o) {
    try {
      if (o && o.sitekey) window.__AA_HCAP_SITEKEY = String(o.sitekey);
    } catch (e) { /* nol op */ }
  }

  function wrap(v) {
    try {
      if (v && typeof v.render === "function" && !v.__aaWrapped) {
        var R = v.render;
        v.render = function (el, opts) { record(opts); return R.apply(this, arguments); };
        v.__aaWrapped = true;
      }
    } catch (e) { /* nol op */ }
  }

  // Script hCaptcha menulis window.hcaptcha = {...}; bungkus saat di-set.
  try {
    var real;
    Object.defineProperty(window, "hcaptcha", {
      configurable: true,
      get: function () { return real; },
      set: function (v) { real = v; wrap(v); }
    });
  } catch (e) { /* nol op */ }

  // Elemen data-sitekey bisa muncul belakangan (React render async).
  try {
    new MutationObserver(function () {
      var el = document.querySelector("[data-sitekey]");
      if (el) record({ sitekey: el.getAttribute("data-sitekey") });
      if (window.hcaptcha) wrap(window.hcaptcha);
    }).observe(document.documentElement, { childList: true, subtree: true });
  } catch (e) { /* nol op */ }
})();
