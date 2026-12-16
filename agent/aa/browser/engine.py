"""Stealth browser engine (patchright / playwright) with wallet injection.

One persistent profile per identity+profile, optional proxy, optional unpacked wallet
extensions, and human-ish input (mouse path, per-char typing, wheel scrolling).

Everything a page asks the wallet is forwarded to `guards.WalletBridge`, never signed
by the extension silently.
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import time
import secrets
from pathlib import Path
from urllib.parse import urlparse

from .. import chains, config, db, policy
from ..jsonio import Denied
from ..log import get_logger

log = get_logger("browser")
JS_DIR = Path(__file__).parent

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

SNAPSHOT_JS = r"""
() => {
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none' && !e.disabled; };
  const label = (e) => (e.innerText || e.value || e.getAttribute('aria-label') || e.placeholder ||
                        e.name || e.id || '').trim().replace(/\s+/g, ' ').slice(0, 100);
  const els = [...document.querySelectorAll('a,button,input,textarea,select,[role=button],[role=link],[role=checkbox],[onclick]')].filter(vis);
  els.forEach((e, i) => e.setAttribute('data-aa-idx', String(i)));
  return {
    url: location.href, title: document.title,
    text: (document.body ? document.body.innerText : '').replace(/\n{3,}/g, '\n\n').slice(0, 12000),
    fields: els.map((e, i) => ({ i, tag: e.tagName.toLowerCase(), type: e.type || '', label: label(e),
      name: e.name || '', id: e.id || '', placeholder: e.placeholder || '', required: e.required || false })),
    links: [...document.querySelectorAll('a[href]')].slice(0, 200).map(a => ({ text: label(a), href: a.href })),
    frames: [...document.querySelectorAll('iframe')].map(f => f.src).filter(Boolean).slice(0, 20)
  };
}
"""


STATE_TEXT_JS = r"""
() => {
  // Page text with FORM-CONTROL text removed. A control label ("Hide completed",
  // "Show all", a filter tab) describes what a click would do, not what is true.
  const CTRL = 'label,button,select,option,[role=button],[role=tab],[role=checkbox],[role=switch],summary';
  const inCtrl = (n) => {
    for (let p = n.parentElement; p; p = p.parentElement) {
      if (p.matches && p.matches(CTRL)) return true;
    }
    return false;
  };
  const parts = [];
  const walk = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
  let n;
  while ((n = walk.nextNode())) {
    const t = (n.textContent || '').trim();
    if (!t || inCtrl(n)) continue;
    parts.push(t);
  }
  const text = parts.join(' ').replace(/\s+/g, ' ').trim().slice(0, 12000);

  // Structural state: an element that declares its own status beats any wording.
  const status = [...document.querySelectorAll('[data-status],[data-state],[aria-checked],[aria-selected],[data-completed]')]
    .map((e) => ({
      tag: e.tagName.toLowerCase(),
      status: (e.getAttribute('data-status') || e.getAttribute('data-state') || '').toLowerCase(),
      flag: (e.getAttribute('aria-checked') || e.getAttribute('aria-selected') || e.getAttribute('data-completed') || '').toLowerCase(),
      text: (e.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 80),
    }))
    .filter((x) => x.status || x.flag);
  return { text, status };
}
"""


class Browser:
    """Async browser session. Use as async context manager."""

    def __init__(self, identity_id: str, *, profile: str | None = None, chain: str = "sepolia",
                 headless: bool | None = None, extensions: list[str] | None = None,
                 retium_adapter: bool = False):
        self.identity_id = identity_id
        # Opt-in adapter for sites running the Retium SDK (whisk.exchange). See
        # retium_provider.js — without it the page opens a wallet.retium.org popup
        # behind a password our accounts cannot use.
        self.retium_adapter = bool(retium_adapter)
        # One profile per identity keeps every login alive across modules. Set
        # BROWSER_SEPARATE_PROFILES=1 to get the old per-module isolation back.
        self.profile = (profile or "main") if config.env_bool("BROWSER_SEPARATE_PROFILES", False) \
            else config.env("BROWSER_PROFILE", "main")
        # F-10 (audit 14 Dec): the bug was not sharing a profile (a deliberate choice
        # to keep logins alive), but discarding `profile=` SILENTLY. It is loud now so
        # the caller does not think it is isolated.
        if profile and profile != self.profile:
            log.warning("profile=%s ignored; using %s (set BROWSER_SEPARATE_PROFILES=1 "
                        "for per-module isolation)", profile, self.profile)
        self.chain = chain
        self.headless = config.env_bool("BROWSER_HEADLESS", True) if headless is None else headless
        self.extension_paths = extensions if extensions is not None else self._default_extensions()
        self.bridge = None
        self._pw = None
        self._ctx = None
        self._cf = None   # AsyncCamoufox (engine alternatif, opt-in)
        self.pages: list = []
        self.started = False

    # ---------- setup ----------
    def _is_solana_chain(self) -> bool:
        """True when this session is Solana — decides the wallet picker order.

        A template chain may be "solana", "sol", "solana-devnet", or "solana-mainnet".
        aa defaults to sepolia (EVM), so an empty/unknown chain = EVM.
        """
        c = (self.chain or "").strip().lower()
        return c.startswith("sol") or c in ("svm", "solana")

    def _default_extensions(self) -> list[str]:
        from ..wallet import ext

        return ext.paths(self.identity_id) if config.env_bool("BROWSER_USE_EXTENSIONS", False) else []

    def _cf_kwargs(self) -> dict:
        """Camoufox kwargs. F-11: the proxy used to be dropped → the identity went out
        on the real IP while the Chromium path used the proxy."""
        kw = {
            "headless": self.headless,
            "persistent_context": True,
            "user_data_dir": str(self._profile_dir()),
            "humanize": True,
            "locale": config.env("BROWSER_LOCALE", "en-US"),
        }
        if (pk := self._proxy_kw()):
            kw["proxy"] = pk
        return kw

    def _proxy_kw(self) -> dict | None:
        """Ready-to-use proxy object (playwright & camoufox take the same shape)."""
        proxy = self._proxy()
        if not proxy:
            return None
        return _proxy_obj(proxy) if "@" in proxy else {"server": proxy}

    def _proxy(self) -> str:
        row = db.identity(self.identity_id)
        return row.get("proxy") or config.env(f"PROXY_{self.identity_id.upper().replace('-', '_')}") \
            or config.env("BROWSER_PROXY")

    # One browser profile may only be used by one process. flock on a file → the lock
    # releases itself when the process dies (zero stale-pid logic, same pattern as
    # autopilot.lock). Per identity+profile so the `mail` profile (email OTP) and
    # `default` (quest) can still run side by side.
    def _lock_path(self) -> Path:
        # Lock on the PHYSICAL PROFILE (the dir Chromium actually uses), not the
        # identity label: the CLI translates label -> row id ('id-xxxx'), so a label-based
        # lock slips through when one path uses the label and another the row id.
        d = self._profile_dir()
        safe = f"browser-{d.parent.name}-{d.name}".replace("/", "_").replace(" ", "_")
        return config.HOME / "locks" / (safe + ".lock")

    def _acquire_profile_lock(self) -> None:
        if not config.env_bool("AA_BROWSER_LOCK", True):
            return
        import fcntl

        p = self._lock_path()
        if config.env_bool("AA_BROWSER_LOCK_DEBUG", False):
            import sys as _sys
            print(f"[lock] acquire {p} pid={os.getpid()}", file=_sys.stderr, flush=True)
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            p.parent.chmod(0o700)
        except OSError:
            pass
        fh = open(p, "a+")
        try:
            wait = float(config.env("AA_BROWSER_LOCK_WAIT", "60") or 60)
        except ValueError:
            wait = 60.0
        deadline = time.time() + max(0.0, wait)
        while True:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.time() >= deadline:
                    fh.seek(0)
                    holder = (fh.read() or "").strip() or "?"
                    fh.close()
                    # Used by hat-exec to skip the card without bumping the streak.
                    raise Denied(
                        f"browser is in use by another process (identity {self.identity_id}, "
                        f"profile {self.profile}, pid {holder})") from None
                time.sleep(1)
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        self._lock_fh = fh

    def _release_profile_lock(self) -> None:
        fh = getattr(self, "_lock_fh", None)
        if fh is None:
            return
        import fcntl

        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        fh.close()
        self._lock_fh = None

    def _profile_dir(self) -> Path:
        d = config.PROFILE_DIR / self.identity_id / self.profile
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
        self._clear_stale_lock(d)
        return d

    @staticmethod
    def _clear_stale_lock(d: Path) -> None:
        """A killed browser leaves SingletonLock behind and blocks the next launch."""
        lock = d / "SingletonLock"
        if not lock.exists():
            return
        pid = 0
        try:
            target = os.readlink(lock)
            pid = int(str(target).rsplit("-", 1)[-1])
        except Exception:  # noqa: BLE001
            pass
        alive = False
        if pid:
            try:
                os.kill(pid, 0)
                alive = True
            except OSError:
                alive = False
        if alive:
            return
        for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
            (d / name).unlink(missing_ok=True)

    async def __aenter__(self):
        await self.start()
        return self

    async def __aexit__(self, *exc):
        await self.close()

    async def start(self) -> "Browser":
        # The profile lock is taken BEFORE anything is opened, and released when start fails
        # (launch error / camoufox engine unavailable) so the lock does not stay stuck
        # until process death in a long-lived process (serve/daemon).
        self._acquire_profile_lock()
        try:
            return await self._start_impl()
        except BaseException:
            self._release_profile_lock()
            raise

    async def _start_impl(self) -> "Browser":
        from .. import guard

        guard.check_kill()
        if config.env("AA_BROWSERS_PATH"):
            os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", config.env("AA_BROWSERS_PATH"))

        # Alternative engine: Camoufox (Firefox stealth). For quests without a wallet
        # (Chrome extensions cannot load in Firefox). The venv must provide `camoufox`.
        if config.env("AA_BROWSER_ENGINE", "chromium").lower() == "camoufox":
            try:
                from camoufox.async_api import AsyncCamoufox  # noqa: PLC0415
            except ImportError as e:
                raise Denied(f"camoufox engine not available in this venv: {e}") from e
            self._cf = AsyncCamoufox(**self._cf_kwargs())
            self._ctx = await self._cf.__aenter__()
            await self._post_start()
            return self
        # patchright's stealth is good but its add_init_script is unreliable, so the
        # default path is plain playwright + our own stealth shim (injection matters more).
        if config.env("AA_BROWSER", "playwright") == "patchright":
            from patchright.async_api import async_playwright
        else:
            from playwright.async_api import async_playwright

        self._pw = await async_playwright().start()
        args = ["--disable-blink-features=AutomationControlled", "--no-first-run",
                "--no-default-browser-check", "--disable-dev-shm-usage",
                f"--lang={config.env('BROWSER_LANG', 'en-US')}"]
        if self.extension_paths:
            joined = ",".join(self.extension_paths)
            args += [f"--disable-extensions-except={joined}", f"--load-extension={joined}"]
        kw = {"headless": self.headless, "args": args,
              "viewport": {"width": 1366 + random.randint(-40, 60), "height": 768 + random.randint(-30, 40)},
              "locale": config.env("BROWSER_LOCALE", "en-US"),
              "timezone_id": config.env("TZ", "Asia/Jakarta"),
              "user_agent": self.user_agent, "ignore_https_errors": True,
              "permissions": ["clipboard-read", "clipboard-write"]}
        if (pk := self._proxy_kw()):
            kw["proxy"] = pk
        self._ctx = await self._pw.chromium.launch_persistent_context(str(self._profile_dir()),
                                                                      channel=config.env("AA_BROWSER_CHANNEL", "chromium"), **kw)
        await self._post_start()
        return self


    async def _post_start(self) -> None:
        """Shared setup for every engine (wallet bridge, session, init script)."""
        from .guards import WalletBridge

        self.bridge = WalletBridge(self)
        if config.env("AA_WALLET_LABEL"):
            self.bridge.label = config.env("AA_WALLET_LABEL")
        if config.env_bool("SESSION_RESTORE", True):
            try:
                from .. import session

                n = await session.restore(self.identity_id, self)
                if n:
                    log.info("restored %s session cookies", n)
            except Exception:  # noqa: BLE001
                pass
        await self._ctx.expose_binding("__aaWallet", self.bridge.evm)
        await self._ctx.expose_binding("__aaSolana", self.bridge.solana)
        conf = {"address": self.bridge.address, "chainId": hex(int(chains.cfg(self.chain)["chain_id"])),
                "connected": False, "solAddress": self.bridge.sol_address, "solConnected": False,
                # The Retium SDK (whisk.exchange) uses a wallet.retium.org popup behind a
                # password, so our accounts cannot be used down that path. This adapter answers
                # retium_requestAccounts with our EVM address — opt-in per template
                # (`wallet: {adapter: retium}`), not the default, so sites that really
                # need a native Retium wallet keep their behaviour.
                "retium": bool(self.retium_adapter)}
        await self._ctx.add_init_script(f"window.__AA_CONF = {json.dumps(conf)};")
        await self._ctx.add_init_script((JS_DIR / "stealth.js").read_text())
        await self._ctx.add_init_script((JS_DIR / "captcha_hook.js").read_text())
        for js_name in ("provider.js", "sol_provider.js"):
            await self._ctx.add_init_script((JS_DIR / js_name).read_text())
        if self.retium_adapter:
            await self._ctx.add_init_script((JS_DIR / "retium_provider.js").read_text())
        self.pages = self._ctx.pages or []
        if not self.pages:
            self.pages.append(await self._ctx.new_page())
        for p in self._ctx.pages:
            p.set_default_timeout(int(config.env("BROWSER_TIMEOUT_MS", "45000")))
        self.started = True
        db.event("browser", f"started profile={self.profile} ext={len(self.extension_paths)}", self.identity_id)

    async def close(self) -> None:
        try:
            if self._ctx and self.started and config.env_bool("SESSION_AUTOSAVE", True):
                try:
                    from .. import session

                    await session.save(self.identity_id, self)
                except Exception:  # noqa: BLE001
                    pass
            if self._cf is not None:
                await self._cf.__aexit__(None, None, None)
                self._cf = None
            elif self._ctx:
                await self._ctx.close()
        finally:
            if self._pw:
                await self._pw.stop()
            self.started = False
            self._release_profile_lock()

    # ---------- navigation ----------
    @property
    def page(self):
        if not self.pages:
            raise Denied("no open page")
        return self.pages[-1]

    @property
    def context(self):
        if not self._ctx:
            raise Denied("browser not started")
        return self._ctx

    @property
    def user_agent(self) -> str:
        return config.env("BROWSER_UA", UA)

    def nav_allowed(self, verdict: dict, host: str) -> bool:
        """Allowlist domain = satu-satunya izin navigasi ke host bertanda scam."""
        return verdict.get("verdict") != "bad" or policy.domain_ok(host)

    async def goto(self, url: str, *, check_scam: bool = True, wait_until: str = "domcontentloaded") -> dict:
        from .. import scam_check

        if not url.startswith("http"):
            url = "https://" + url
        host = urlparse(url).hostname or ""
        verdict = scam_check.check_url(url)
        if verdict["verdict"] == "bad" and check_scam:
            if not self.nav_allowed(verdict, host):
                raise Denied(f"suspected URL blocked: {host} — {verdict.get('reasons')} "
                             "(if legitimate: policy.domain_allowlist or allowlist_domains.txt)")
            log.warning("suspicious URL %s: %s (allowlisted)", host, verdict["reasons"])
        from . import cf

        cf_cookies = 0
        try:
            cf_cookies = await cf.inject_cached(self, url)
        except Exception:  # noqa: BLE001
            pass
        await self.page.goto(url, wait_until=wait_until, timeout=int(config.env("BROWSER_NAV_TIMEOUT_MS", "60000")))
        await self.human_wait(0.6, 2.0)
        out = {"url": self.page.url, "scam": verdict, "cf_cookies": cf_cookies}
        if config.env_bool("CF_ENABLED", True):
            state = await cf.ensure(self, url)
            out["cf"] = state.get("state")
            if state.get("state") == "clear":
                try:
                    st = await cf.page_state(self.page)
                    if st["clearance"]:
                        cf.remember(self.identity_id, host, await self.page.context.cookies(), self.user_agent)
                except Exception:  # noqa: BLE001
                    pass
            if state.get("state") == "blocked":
                out["cf_detail"] = state
                log.warning("cloudflare blocked %s", host)
        db.event("page", f"goto {host}", self.identity_id,
                 data={"verdict": verdict["verdict"], "cf": out.get("cf", "clear")})
        return out

    async def back(self) -> None:
        await self.page.go_back()

    async def new_tab(self, url: str | None = None):
        p = await self._ctx.new_page()
        self.pages.append(p)
        if url:
            await p.goto(url if "://" in url else "https://" + url)
        return p

    async def close_tab(self, index: int = -1) -> None:
        p = self.pages.pop(index)
        await p.close()

    # ---------- reading ----------
    async def snapshot(self) -> dict:
        data = await self.page.evaluate(SNAPSHOT_JS)
        data["scam"] = (await asyncio.to_thread(__import__("aa.scam_check", fromlist=["check_url"]).check_url, self.page.url))
        return data

    async def text(self) -> str:
        return await self.page.inner_text("body")

    async def state(self) -> dict:
        """Page text minus form-control labels, plus declared status attributes.

        Verification uses this instead of `text()` so a filter labelled
        "Hide completed" cannot be mistaken for a completed quest.
        """
        try:
            return await self.page.evaluate(STATE_TEXT_JS)
        except Exception:  # noqa: BLE001 — fall back to raw text, never crash a run
            return {"text": await self.text(), "status": []}

    async def visible(self, selector: str, timeout: int = 5000) -> bool:
        try:
            await self.page.wait_for_selector(selector, timeout=timeout, state="visible")
            return True
        except Exception:  # noqa: BLE001
            return False

    # ---------- interaction ----------
    async def _locator(self, *, index: int | None = None, selector: str | None = None,
                       text: str | None = None, exact: bool = False, probe_ms: int = 1200):
        p = self.page
        if selector:
            return p.locator(selector).first
        if index is not None:
            return p.locator(f'[data-aa-idx="{index}"]').first
        if text:
            rx = f"^{re_escape(text)}$" if exact else re_escape(text)
            # Text inside a <button> matches get_by_text but is not itself the click
            # target — Playwright then waits forever on a non-actionable text node.
            # Clickable ancestors first, bare text last.
            locs = [p.get_by_role("button", name=re_text(rx)), p.get_by_role("link", name=re_text(rx))]
            if '"' not in text:  # has-text takes a CSS string literal; a quote breaks it
                locs += [p.locator(f'button:has-text("{text}")'),
                         p.locator(f'a:has-text("{text}")'),
                         p.locator(f'[role=button]:has-text("{text}")')]
            locs.append(p.get_by_text(re_text(rx)))
            # Probe with a short budget. `count()` on a locator with no match waits
            # the full default timeout (30s) before returning 0, so probing six
            # candidates burned 180s before the click even started — a missing
            # button cost three minutes instead of failing fast.
            deadline = time.monotonic() + max(probe_ms, 200) / 1000
            for loc in locs:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                try:
                    if await loc.count():
                        return loc.first
                except Exception:  # noqa: BLE001 — a bad selector is just a miss
                    continue
            return p.get_by_text(re_text(rx)).first
        raise Denied("click needs index, selector or text")

    async def click(self, *, index: int | None = None, selector: str | None = None, text: str | None = None,
                    exact: bool = False, human: bool = True, timeout: int | None = None) -> dict:
        loc = await self._locator(index=index, selector=selector, text=text, exact=exact)
        budget = int(timeout or 15000)
        if human:
            # Aim at the element only if it is already there. `bounding_box()` on a
            # locator with no match waits the full default timeout (45s measured)
            # before raising, and the old code called it before the click timeout
            # even started — every absent button cost 45s. A short probe is enough:
            # `loc.click()` below does the real waiting, so probing must not repeat it.
            try:
                box = await loc.bounding_box(timeout=1200)
                if box:
                    await self.page.mouse.move(
                        box["x"] + box["width"] / 2 + random.uniform(-6, 6),
                        box["y"] + box["height"] / 2 + random.uniform(-4, 4),
                        steps=random.randint(6, 18))
                    await self.human_wait(0.08, 0.35)
            except Exception:  # noqa: BLE001 — absent or unstable: click will report it
                pass
        await loc.click(timeout=budget)
        await self.human_wait(0.25, 0.9)
        return {"clicked": text or selector or index}

    async def fill(self, value: str, *, index: int | None = None, selector: str | None = None,
                   text: str | None = None, human: bool = True) -> dict:
        loc = await self._locator(index=index, selector=selector, text=text)
        if human:
            await loc.click()
            await loc.fill("")
            await loc.type(value, delay=random.randint(35, 120))
        else:
            await loc.fill(value)
        return {"filled": (text or selector or index), "chars": len(value)}

    async def type_into(self, selector: str, value: str) -> dict:
        loc = self.page.locator(selector).first
        await loc.click()
        await loc.type(value, delay=random.randint(40, 130))
        return {"typed": selector}

    async def press(self, key: str, *, selector: str | None = None) -> None:
        if selector:
            await self.page.locator(selector).first.press(key)
        else:
            await self.page.keyboard.press(key)

    async def select(self, selector: str, value: str) -> None:
        await self.page.select_option(selector, value)

    async def check(self, selector: str) -> None:
        loc = self.page.locator(selector).first
        if not await loc.is_checked():
            await loc.check()

    async def scroll(self, dy: int | None = None) -> None:
        chunks = abs(dy or random.randint(300, 900))
        direction = 1 if (dy or 1) > 0 else -1
        while chunks > 0:
            step = min(chunks, random.randint(120, 260)) * direction
            await self.page.mouse.wheel(0, step)
            chunks -= abs(step)
            await asyncio.sleep(random.uniform(0.08, 0.3))

    async def upload(self, selector: str, path: str) -> None:
        await self.page.set_input_files(selector, path)

    async def screenshot(self, name: str) -> str:
        safe = config.slug(name)
        p = config.PROOF_DIR / f"{self.identity_id}_{safe}_{int(asyncio.get_event_loop().time())}.png"
        await self.page.screenshot(path=str(p), full_page=False)
        return str(p)

    async def human_wait(self, lo: float = 0.4, hi: float = 1.8) -> None:
        await asyncio.sleep(random.uniform(lo, hi))

    async def wait_for(self, text: str, timeout: int = 45000) -> bool:
        try:
            await self.page.get_by_text(re_text(re_escape(text))).first.wait_for(timeout=timeout)
            return True
        except Exception:  # noqa: BLE001
            return False

    async def solve_captcha_if_present(self) -> dict:
        from .captcha import solve_on_page

        return await solve_on_page(self.page)

    # ---------- wallet helpers ----------
    async def _wait_for_auth_session(self, timeout: float = 12.0) -> dict:
        """Wait until the dApp actually creates a login session.

        A successful `wallet_requestPermissions` + `personal_sign` only means the wallet
        signed; the dApp must still exchange that for a session (cookie or token).
        Without this check, connect is reported successful while the page is still anonymous
        and the next run starts from zero. Signals used: a new cookie whose
        name contains auth/session/token, or a JWT/privy localStorage entry.
        """
        before = set()
        try:
            before = {c["name"] for c in await self.context.cookies()}
        except Exception:  # noqa: BLE001
            pass
        deadline = timeout
        step = 0.75
        waited = 0.0
        while waited < deadline:
            try:
                cookies = await self.context.cookies()
                new_auth = [c["name"] for c in cookies
                            if c["name"] not in before
                            and any(k in c["name"].lower()
                                    for k in ("auth", "session", "token", "jwt"))]
                ls = await self.page.evaluate(
                    r"""() => {
                      const ks = Object.keys(localStorage);
                      const jwt = ks.filter(k => {
                        try { return /eyJ[A-Za-z0-9_-]{20,}/.test(localStorage.getItem(k) || '') }
                        catch (e) { return false }
                      });
                      return {total: ks.length, jwt: jwt.slice(0, 5),
                              privy: ks.filter(k => /privy/i.test(k)).slice(0, 5)};
                    }"""
                )
                if new_auth or (ls or {}).get("jwt") or (ls or {}).get("privy"):
                    return {"session": True, "cookies": new_auth,
                            "jwt_keys": (ls or {}).get("jwt") or [],
                            "privy_keys": (ls or {}).get("privy") or [],
                            "waited_s": round(waited, 2)}
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(step)
            waited += step
        return {"session": False, "waited_s": round(waited, 2),
                "note": "no auth cookie/localStorage token appeared"}

    async def _trusted_click(self, x: float, y: float) -> dict:
        """Click through a CDP mouse event (isTrusted=true).

        Privy/Dynamic/Reown modals check isTrusted in their click handler; el.click()
        from JS is ignored without an error, so the connect chain stalls at the modal with
        not one request reaching the provider. A mouse event via CDP counts as genuine
        user input and triggers the full flow (wallet_requestPermissions -> eth_requestAccounts
        -> personal_sign).
        """
        try:
            await self.page.mouse.click(float(x), float(y))
            return {"ok": True, "x": round(float(x), 1), "y": round(float(y), 1)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:100]}"}

    async def _request_accounts(self) -> dict:
        """Ask the provider the PAGE actually uses for accounts.

        Returns {"accounts": [...], "family": "evm"|"sol"} on success or
        {"error": "..."} — never raises, because a wallet that cannot connect is a
        step outcome, not a crash.

        The old version only asked `window.ethereum`, which is the provider WE
        inject. On a Solana dApp that is a circular proof: we asked ourselves, got
        our own EVM address, and reported "connected" while the site only ever
        looked at window.solana. A wallet step that the site cannot see is not a
        connection, so detect the family from the page first.
        """
        js = r"""async () => {
          const sol = window.solana || (window.phantom && window.phantom.solana) || window.solflare;
          const eth = window.ethereum;
          // Both providers exist because we inject both, so presence proves nothing.
          // Only the touch counters say what the page actually reached for.
          //
          // Two mistakes are pinned here, both found on live sites:
          //  - `sol.isPhantom && !ethTouched` as a fallback answered Solana on every
          //    page that had not touched anything yet (isPhantom is true on our shim).
          //    polyester clicked "MetaMask" and still got a Solana account.
          //  - counting our own probe calls made every page look like an EVM dApp
          //    (eth:2 on a Solana site). __AA_PROBING suppresses that.
          const solTouched = window.__AA_SOL_TOUCHED || 0;
          const ethTouched = window.__AA_ETH_TOUCHED || 0;
          const solListen = window.__AA_SOL_LISTEN || 0;
          const ethListen = window.__AA_ETH_LISTEN || 0;
          // Family signals, strongest first. A dApp subscribes to the provider it
          // intends to use before it connects, and that registration survives the
          // render gap where the Connect button exists but nothing has been called
          // yet (touch counters read 0 on both sites at that moment).
          const solScore = solTouched * 2 + solListen;
          const ethScore = ethTouched * 2 + ethListen;
          // sol.isConnected is ground truth: the shim flips it only after a connect()
          // that actually passed the Python gate. Heuristics break down while a gate is
          // pending (the page's call is blocked, every counter stays 0), but this flag
          // can only be true if the connection really happened.
          const solConnected = !!(sol && sol.isConnected);
          const wantsSol = solConnected || (solScore > ethScore && solScore > 0);
          window.__AA_PROBING = true;
          try {
            if (wantsSol && sol) {
              try {
                const res = sol.publicKey ? {publicKey: sol.publicKey} : await sol.connect();
                const pk = res && (res.publicKey || res);
                const addr = pk && (pk.toBase58 ? pk.toBase58() : String(pk));
                if (!addr) return {error: 'solana provider returned no publicKey', family: 'sol',
                                   scores: {sol: solScore, eth: ethScore}};
                return {accounts: [addr], family: 'sol', scores: {sol: solScore, eth: ethScore}};
              } catch (e) {
                return {error: (e && (e.message || e.code)) ? String(e.message || e.code) : String(e),
                        family: 'sol', scores: {sol: solScore, eth: ethScore}};
              }
            }
            if (!eth) return {error: 'no window.ethereum', scores: {sol: solScore, eth: ethScore}};
            try {
              const accts = await eth.request({method: 'eth_requestAccounts'});
              let chain = null;
              try { chain = await eth.request({method: 'eth_chainId'}); } catch (e) {}
              return {accounts: accts, chainId: chain, family: 'evm',
                      scores: {sol: solScore, eth: ethScore}};
            } catch (e) {
              return {error: (e && (e.message || e.code)) ? String(e.message || e.code) : String(e),
                      family: 'evm', scores: {sol: solScore, eth: ethScore}};
            }
          } finally {
            window.__AA_PROBING = false;
          }
        }"""
        try:
            out = await self.page.evaluate(js)
        except Exception as e:  # noqa: BLE001
            return {"error": f"{type(e).__name__}: {str(e)[:120]}"}
        if not isinstance(out, dict):
            return {"error": f"unexpected provider reply: {str(out)[:80]}"}
        return out

    async def connect_wallet(self, label: str | None = None) -> dict:
        """Open the wallet connection through the layered modal chain.

        Many dApps use 2-3 layers: a "Connect" button -> a "Connect wallet" modal ->
        the wallet picker (Reown/AppKit) that detects our bridge via EIP-6963 as
        "MetaMask". The old version only handled one layer, so it stalled at the second modal
        and the provider was never called (events empty -> the gate never fired).

        Clicks go through JS with a priority order: elements inside a modal/dialog first,
        then the document. Each element is tagged `data-aa-clicked` so it is not clicked twice
        (previous bug: the header "Connect" button was clicked 4x because it was always found first).
        """
        if label:
            self.bridge.label = label

        js_click = r"""(candidates) => {
          const seen = [];
          const isVisible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
          const norm = (s) => (s || '').replace(/\s+/g, ' ').trim().toLowerCase();
          const containers = Array.from(document.querySelectorAll(
            '[role=dialog], [aria-modal=true], .s2-modal, [class*=modal], [class*=Modal], [class*=dialog]'
          )).filter(isVisible);
          // candidates: elements whose text matches exactly (not a substring)
          const pool = [];
          const push = (root, inModal) => {
            root.querySelectorAll('button, a, [role=button], li, div').forEach(el => {
              if (el.dataset.aaClicked === '1') return;
              if (!isVisible(el)) return;
              const t = norm(el.innerText);
              if (!t || t.length > 40) return;
              const own = norm(Array.from(el.childNodes)
                .filter(c => c.nodeType === 3).map(c => c.textContent).join(''));
              pool.push({el, t, own, inModal});
            });
          };
          containers.forEach(c => push(c, true));
          push(document, false);
          for (const want of candidates) {
            const w = want.toLowerCase();
            // 1) inside a modal, exact text
            let hit = pool.find(x => x.inModal && (x.t === w || x.own === w));
            // 2) anywhere, exact text
            if (!hit) hit = pool.find(x => x.t === w || x.own === w);
            // 3) inside a modal, text contains
            if (!hit) hit = pool.find(x => x.inModal && x.t.includes(w));
            if (hit) {
              hit.el.dataset.aaClicked = '1';
              hit.el.scrollIntoView({block: 'center'});
              const r = hit.el.getBoundingClientRect();
              hit.el.click();
              // Coordinates let the caller retry with a trusted CDP mouse click.
              // Privy/Dynamic/Reown modals ignore a synthetic el.click(): the
              // handler checks isTrusted and returns without calling the provider,
              // so the modal just sits there (proven on testnet.polyester.com).
              return {clicked: want, inModal: hit.inModal,
                      x: r.x + r.width / 2, y: r.y + r.height / 2,
                      w: r.width, h: r.height};
            }
          }
          seen.push(...pool.slice(0, 8).map(x => x.t));
          return {clicked: null, visible: seen};
        }"""

        OPENERS = ("Connect Wallet", "Connect wallet", "Connect", "Hubungkan Wallet", "Hubungkan",
                   # A dApp that already tried to connect renders the button in its
                   # pending state. folester.xyz shows "Connecting" and the real picker
                   # only appears after that click — without these labels the chain
                   # never leaves stage 0 and the wallet is never offered.
                   "Connecting", "Menghubungkan", "Connecting...", "Connecting…")
        # Order matters: the first match wins, and the picker list must match the
        # chain the template asked for. The old list hardcoded Phantom first, so on an
        # EVM-only dApp whose modal offers "Continue with Phantom" next to "Continue
        # with MetaMask" every run clicked the Solana wallet and stalled at the modal
        # (proven on testnet.polyester.com, 29 Nov). Solana chains keep Phantom first;
        # everything else puts the EVM bridges first.
        SOL_PICKERS = ("Phantom", "Solflare", "Backpack")
        EVM_PICKERS = ("MetaMask", "Rabby", "Injected", "Browser Wallet", "Coinbase Wallet")
        if self._is_solana_chain():
            PICKERS = SOL_PICKERS + EVM_PICKERS + ("WalletConnect",)
        else:
            PICKERS = EVM_PICKERS + SOL_PICKERS + ("WalletConnect",)

        clicked_any = False
        stages: list[dict] = []

        # Check for an existing connection FIRST. Many dApps auto-connect to an injected
        # provider on load: folester.xyz calls window.solana.connect() by itself and the
        # button becomes the wallet address within ~2s, so there is no "Connect" control
        # left to click. Running the click chain first wasted five stages, then fell
        # through to the direct path and reported clicked=False on a site that was
        # already connected.
        try:
            pre = await self.page.evaluate(
                r"""() => {
                  const sol = window.solana || (window.phantom && window.phantom.solana);
                  const eth = window.ethereum;
                  const solConn = !!(sol && sol.isConnected);
                  let solAddr = null;
                  if (solConn && sol.publicKey) {
                    solAddr = sol.publicKey.toBase58 ? sol.publicKey.toBase58()
                                                     : String(sol.publicKey);
                  }
                  return {solConnected: solConn, solAddress: solAddr,
                          solTouch: window.__AA_SOL_TOUCHED || 0,
                          ethTouch: window.__AA_ETH_TOUCHED || 0};
                }""")
        except Exception:  # noqa: BLE001
            pre = {}
        if pre.get("solConnected") and pre.get("solAddress"):
            stages.append({"stage": "already", "connected": True, "address": pre["solAddress"]})
            return {"clicked": False, "connected": True, "via": "already-connected",
                    "events": await self.bridge.events(), "stages": stages,
                    "provider": {"accounts": [pre["solAddress"]], "family": "sol",
                                 "scores": {"sol": pre.get("solTouch", 0),
                                            "eth": pre.get("ethTouch", 0)}}}

        # A Next.js/React dApp renders its Connect button only after hydration. goto()
        # waits for domcontentloaded plus 0.6-2s, which is too early: folester.xyz still
        # showed a bare skeleton at that point, the click chain found no opener, and the
        # step fell through to the direct-provider path. Wait for a wallet-ish control
        # to actually exist before starting the chain.
        try:
            await self.page.wait_for_function(
                r"""() => {
                  const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
                  const re = /connect|hubungkan|sign in|masuk|connecting/i;
                  return Array.from(document.querySelectorAll('button,a,[role=button]'))
                    .some(e => vis(e) && re.test((e.innerText || '')));
                }""",
                timeout=15000,
            )
        except Exception:  # noqa: BLE001
            # No such control: the direct-provider path below still applies.
            pass

        for stage in range(5):
            events = await self.bridge.events()
            if events:
                stages.append({"stage": stage, "stop": "provider menjawab"})
                break
            cands = (PICKERS + OPENERS) if stage else OPENERS
            try:
                res = await self.page.evaluate(js_click, list(cands))
            except Exception as e:  # noqa: BLE001
                stages.append({"stage": stage, "error": f"{type(e).__name__}: {str(e)[:80]}"})
                break
            stages.append({"stage": stage, **res})
            if not res.get("clicked"):
                break
            clicked_any = True
            await self.human_wait(1.5, 3.0)
            # A synthetic el.click() is invisible to modals that gate on isTrusted
            # (Privy, Dynamic, Reown). If no provider request landed, replay the same
            # click as a real CDP mouse event before moving to the next candidate —
            # otherwise the chain walks past the correct picker and stalls.
            if not await self.bridge.events() and res.get("w") and res.get("h"):
                trusted = await self._trusted_click(res["x"], res["y"])
                stages.append({"stage": stage, "trusted_click": trusted,
                               "why": "synthetic click produced no provider request"})
                await self.human_wait(1.0, 2.0)

        if not clicked_any:
            # No clickable opener matched. That is not the end: the provider is
            # injected regardless of what the page calls its button (nilly says
            # "connect", others say "Sign in"), so ask the provider directly.
            # Returning here without trying left the wallet unconnected while the
            # step still reported success — a silent no-op the runner could not see.
            direct = await self._request_accounts()
            stages.append({"stage": "direct", **direct})
            if direct.get("accounts"):
                return {"clicked": False, "via": "provider", "events": [], "stages": stages,
                        "provider": direct}
            return {"clicked": False,
                    "note": "connect button not found and provider returned no accounts",
                    "stages": stages, "provider": direct}
        events = await self.bridge.events()
        if not events:
            # Clicking an opener is not proof of connection: the page may show a
            # modal we dismissed, or the button may be a decoy. Ask the provider —
            # `eth_accounts` returns [] until the origin is authorised, so this is
            # the only honest signal that the wallet is actually connected.
            direct = await self._request_accounts()
            stages.append({"stage": "verify", **direct})
            if not direct.get("accounts"):
                return {"clicked": True, "connected": False, "stages": stages,
                        "provider": direct, "events": []}
            session = await self._wait_for_auth_session()
            stages.append({"stage": "session", **session})
            return {"clicked": True, "connected": True, "events": [], "stages": stages,
                    "provider": direct, "session": session}
        # Provider answered — but a signature is not a login. Give the dApp a moment
        # to exchange the SIWE signature for a session before reporting success.
        session = await self._wait_for_auth_session()
        stages.append({"stage": "session", **session})
        return {"clicked": True, "connected": True, "events": events[-5:], "stages": stages,
                "provider": await self._request_accounts(), "session": session}


def _proxy_obj(proxy: str) -> dict:
    from urllib.parse import unquote

    u = urlparse(proxy if "://" in proxy else "http://" + proxy)
    d = {"server": f"{u.scheme}://{u.hostname}:{u.port}"}
    if u.username:
        d["username"] = unquote(u.username)
        d["password"] = unquote(u.password or "")
    return d


def re_escape(s: str) -> str:
    import re

    return re.escape(s)


def re_text(s: str):
    import re

    return re.compile(s, re.I)


def token() -> str:
    return secrets.token_urlsafe(24)
