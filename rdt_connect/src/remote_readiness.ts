/** Authoritative Remote Access readiness model for RDT Connect (1D48).
 *
 * Pure derivation + a small async controller. Every UI surface (status text,
 * tooltip, aria text, QR/Copy Link/Copy URL enablement, displayed origin,
 * setup/recheck control) reads ONE Readiness value. Nothing here touches the DOM
 * and nothing is derived from rendered text. No secrets or hostnames are logged.
 */
export type ServerOp = "starting" | "stopping" | null;
export type BackendId = { running: boolean; pid: number | null; port: number | null };
export type RouteStatus = {
  available?: boolean;
  ready?: boolean;
  public_url?: string;
  message?: string;
  route_state?: string;
  setup_in_progress?: boolean;
  busy?: boolean;
  route_health?: { state?: string; selected_port?: number | null };
};
export type ReadinessKind =
  | "server_stopped" | "server_starting" | "server_stopping" | "checking"
  | "tailscale_unavailable" | "backend_outdated" | "route_absent"
  | "route_mismatch" | "route_unhealthy" | "ready";
export type RemoteAction = "none" | "setup" | "recheck";
export type Readiness = {
  kind: ReadinessKind;
  messageKey: string;
  origin: string;
  identity: string;
  busy: boolean;
  qrEnabled: boolean;
  copyUrlEnabled: boolean;
  action: RemoteAction;
};
export type PairingLink = { origin: string; identity: string; expiresAt: number; consumed: boolean; url: string };

/** A response may publish only if it is the newest request and its observed state
 * has not been replaced while the request was in flight. */
export type LatestRequestTicket<T> = Readonly<{ generation: number; snapshot: T }>;
export class LatestRequestGuard<T> {
  private generation = 0;
  begin(snapshot: T): LatestRequestTicket<T> {
    return { generation: ++this.generation, snapshot };
  }
  isCurrent(ticket: LatestRequestTicket<T>, currentSnapshot: T): boolean {
    return ticket.generation === this.generation && ticket.snapshot === currentSnapshot;
  }
}

export const READINESS_MESSAGE_KEYS: Record<ReadinessKind, string> = {
  server_stopped: "msg.remote_server_stopped.1d48",
  server_starting: "msg.remote_server_starting.1d48",
  server_stopping: "msg.remote_server_stopping.1d48",
  checking: "msg.remote_checking.1d48",
  tailscale_unavailable: "msg.remote_tailscale_unavailable.1d48",
  backend_outdated: "msg.remote_backend_outdated.1d48",
  route_absent: "msg.remote_route_absent.1d48",
  route_mismatch: "msg.remote_route_mismatch.1d48",
  route_unhealthy: "msg.remote_route_unhealthy.1d48",
  ready: "msg.remote_ready.1d48",
};
export const NEW_READINESS_LOCALE_KEYS: string[] = [
  ...Object.values(READINESS_MESSAGE_KEYS),
  "msg.remote_route_absent_manual.1d48",
  "msg.remote_busy_operation.1d48",
  "msg.remote_check_again.1d48",
  "msg.remote_pairing_link_retired.1d48",
  "msg.remote_qr_unavailable_label.1d48",
  "msg.remote_qr_available_label.1d48",
];

export const idKey = (b: BackendId): string => `${b.running ? 1 : 0}:${b.pid ?? ""}:${b.port ?? ""}`;

/** https://host[:port] for a Tailscale name only; "" for anything else (incl. https+insecure). */
export function canonicalPrivateOrigin(value: unknown): string {
  let u: URL;
  try { u = new URL(String(value ?? "").trim()); } catch { return ""; }
  const host = u.hostname.toLowerCase().replace(/\.$/, "");
  if (u.protocol !== "https:" || !host || u.username || u.password || u.search || u.hash) return "";
  if (u.pathname !== "/" && u.pathname !== "") return "";
  if (!(host.endsWith(".ts.net") || host.endsWith(".tailscale.net"))) return "";
  return `https://${host}${u.port ? `:${u.port}` : ""}`;
}

/** Pairing URL contract: <origin>/pair#<urlsafe token>. Returns its origin, or "" if malformed. */
export function pairingUrlOrigin(pairingUrl: unknown): string {
  let u: URL;
  try { u = new URL(String(pairingUrl ?? "")); } catch { return ""; }
  const fragment = u.hash.slice(1);
  if (u.pathname !== "/pair" || u.search || !/^[A-Za-z0-9_-]{20,128}$/.test(fragment)) return "";
  return canonicalPrivateOrigin(u.origin);
}

export type ReadinessInput = {
  serverOp: ServerOp;
  backend: BackendId;
  snapshot: { status: RouteStatus; identity: string } | null;
  pending: boolean;
  busy: boolean;
  setupInFlight: boolean;
  settled: boolean;
};

export function deriveReadiness(i: ReadinessInput): Readiness {
  const identity = idKey(i.backend);
  const mk = (kind: ReadinessKind, extra: Partial<Readiness> = {}): Readiness => ({
    kind, messageKey: READINESS_MESSAGE_KEYS[kind], origin: "", identity, busy: i.busy,
    qrEnabled: false, copyUrlEnabled: false, action: "none", ...extra,
  });
  if (i.serverOp === "stopping") return mk("server_stopping");
  if (i.serverOp === "starting") return mk("server_starting");
  if (!i.backend.running) return mk("server_stopped");
  const s = i.snapshot;
  if (i.pending || !s || s.identity !== identity) {
    return mk("checking", { action: i.settled && !i.pending ? "recheck" : "none" });
  }
  const st = s.status;
  if (st.available === false) return mk("tailscale_unavailable");
  if (typeof st.route_state !== "string") return mk("backend_outdated");
  switch (st.route_state) {
    case "healthy": {
      const origin = canonicalPrivateOrigin(st.public_url);
      if (st.ready === true && origin && typeof st.route_health?.selected_port === "number") {
        const on = !i.busy;
        return mk("ready", { origin, qrEnabled: on, copyUrlEnabled: on });
      }
      return mk("backend_outdated");
    }
    case "no_route": return mk("route_absent", { action: i.setupInFlight ? "none" : "setup" });
    case "transport_mismatch": return mk("route_mismatch", { action: i.setupInFlight ? "none" : "setup" });
    case "unhealthy": return mk("route_unhealthy", { action: i.setupInFlight ? "none" : "setup" });
    default: return mk("checking", { action: "recheck" });
  }
}

/** A minted pairing link is usable only while it matches the current verified readiness. */
export function pairingLinkValid(r: Readiness, link: PairingLink | null, nowSec: number): boolean {
  return Boolean(
    link && !link.consumed && r.kind === "ready" && r.origin &&
    link.origin === r.origin && link.identity === r.identity &&
    nowSec < link.expiresAt && pairingUrlOrigin(link.url) === r.origin,
  );
}

export type ReadinessDeps = {
  getBackend: () => BackendId;
  getServerOp: () => ServerOp;
  getBusy: () => boolean;
  fetchStatus: () => Promise<RouteStatus>;
  runSetup: () => Promise<RouteStatus>;
  now: () => number;
  setTimer: (fn: () => void, ms: number) => unknown;
  clearTimer: (handle: unknown) => void;
  onChange: (r: Readiness) => void;
};
export const READINESS_LIMITS = {
  retryBackoffMs: [3000, 6000, 12000, 24000, 30000], maxRetries: 8,
  maxAutoSetupAttempts: 3, busyCooldownMs: 5000, errorCooldownMs: 10000, maxCooldownMs: 60000,
  focusDebounceMs: 1000, readyStaleMs: 30000,
};

export class RemoteReadinessController {
  private gen = 0;
  private snapshot: { status: RouteStatus; identity: string } | null = null;
  private pending = false;
  private setupInFlight = false;
  private setupTask: Promise<void> | null = null;
  private setupAttempts = 0;
  private cooldownUntil = 0;
  private retries = 0;
  private settled = false;
  private timer: unknown = null;
  private refreshTask: Promise<void> | null = null;
  private lastRefreshAt = 0;
  private d: ReadinessDeps;

  constructor(d: ReadinessDeps) {
    this.d = d;
  }

  state(): Readiness {
    return deriveReadiness({
      serverOp: this.d.getServerOp(), backend: this.d.getBackend(), snapshot: this.snapshot,
      pending: this.pending, busy: this.d.getBusy(), setupInFlight: this.setupInFlight, settled: this.settled,
    });
  }
  private emit() { this.d.onChange(this.state()); }
  private cancelTimer() { if (this.timer !== null) { this.d.clearTimer(this.timer); this.timer = null; } }
  private schedule(ms: number, preserveReady = false) {
    this.cancelTimer();
    this.timer = this.d.setTimer(() => { this.timer = null; void this.refresh(preserveReady); }, ms);
  }
  private live(gen: number, id: string) { return gen === this.gen && idKey(this.d.getBackend()) === id; }

  /** Called when backend running/pid/port changes: retire everything tied to the old instance. */
  backendChanged() {
    this.gen++;
    this.refreshTask = null;
    this.snapshot = null; this.pending = false; this.settled = false;
    this.lastRefreshAt = 0;
    this.setupAttempts = 0; this.retries = 0; this.cooldownUntil = 0;
    this.cancelTimer();
    this.emit();
    if (this.d.getBackend().running) void this.refresh();
  }

  async refresh(preserveReady = false): Promise<void> {
    const backend = this.d.getBackend();
    const id = idKey(backend);
    const gen = ++this.gen;
    this.cancelTimer();
    const keepReadySnapshot = preserveReady && this.snapshot?.identity === id && this.state().kind === "ready";
    if (!keepReadySnapshot) {
      this.snapshot = null;                    // explicit checks never retain an old verified origin
      this.pending = backend.running;
      this.lastRefreshAt = 0;
      this.emit();
    } else {
      // A scheduled freshness probe is silent while in flight: a still-valid QR
      // is not retired merely because its unchanged route is being rechecked.
      this.pending = false;
    }
    if (!backend.running) return;

    const task = (async () => {
      let status: RouteStatus;
      try { status = await this.d.fetchStatus(); }
      catch {
        if (!this.live(gen, id)) return;
        this.snapshot = null;                   // a failed revalidation is not proof of readiness
        this.pending = false;
        this.lastRefreshAt = 0;
        this.retryOrSettle();
        this.emit();
        return;
      }
      if (!this.live(gen, id)) return;          // stale response: discard
      this.pending = false;
      this.snapshot = { status, identity: id };
      this.lastRefreshAt = this.d.now();        // freshness begins only after a successful response
      const kind = this.state().kind;
      this.emit();
      this.afterSnapshot(kind, status);
    })();
    this.refreshTask = task;
    await task;
    if (this.refreshTask === task) this.refreshTask = null;
  }

  /** Ensure copy actions are based on a recently verified route, not a cached `ready`. */
  async ensureFresh(): Promise<boolean> {
    if (!this.d.getBackend().running || this.state().kind !== "ready") return false;
    const age = Math.max(0, this.d.now() - this.lastRefreshAt);
    if (age < READINESS_LIMITS.readyStaleMs && this.refreshTask === null) return true;
    const currentTask = this.refreshTask;
    if (currentTask) await currentTask;
    else await this.refresh(true);
    return this.state().kind === "ready" &&
      Math.max(0, this.d.now() - this.lastRefreshAt) < READINESS_LIMITS.readyStaleMs;
  }

  /**
   * A user action waits for the current status check and any automatic repair.
   * If that bounded automatic attempt did not produce a verified route, the
   * explicit Generate QR action gets one fresh setup attempt of its own.
   */
  async ensureReady(): Promise<boolean> {
    if (!this.d.getBackend().running) return false;

    await this.refresh();

    const automatic = this.setupTask;
    if (automatic) await automatic;

    if (this.state().kind === "ready") return true;

    const kind = this.state().kind;
    if (
      kind !== "route_absent" &&
      kind !== "route_mismatch" &&
      kind !== "route_unhealthy"
    ) {
      return false;
    }

    await this.runSetupOnce(false);
    return this.state().kind === "ready";
  }

  private retryOrSettle() {
    if (this.retries >= READINESS_LIMITS.maxRetries) { this.settled = true; return; }
    const table = READINESS_LIMITS.retryBackoffMs;
    this.schedule(table[Math.min(this.retries, table.length - 1)]);
    this.retries++;
  }

  private afterSnapshot(kind: ReadinessKind, status: RouteStatus) {
    if (kind === "ready") {
      this.retries = 0; this.setupAttempts = 0; this.settled = false;
      this.cooldownUntil = 0;
      this.schedule(READINESS_LIMITS.readyStaleMs, true);
      return;
    }

    if (
      kind === "route_absent" ||
      kind === "route_mismatch" ||
      kind === "route_unhealthy"
    ) {
      if (status.setup_in_progress === true) {
        this.schedule(READINESS_LIMITS.busyCooldownMs);
        return;
      }
      void this.startAutoSetup();
      return;
    }

    if (kind === "backend_outdated") {
      this.settled = true;
      return;
    }

    this.retryOrSettle();                      // unavailable / unknown
    this.emit();
  }

  /** Share one automatic repair task across status refreshes and UI actions. */
  private startAutoSetup(): Promise<void> {
    if (this.setupTask) return this.setupTask;

    const task = this.autoSetup();
    this.setupTask = task;
    void task.finally(() => {
      if (this.setupTask === task) this.setupTask = null;
    }).catch(() => undefined);
    return task;
  }

  private async autoSetup() {
    if (this.setupInFlight) return;
    if (this.setupAttempts >= READINESS_LIMITS.maxAutoSetupAttempts) {
      this.settled = true;
      this.emit();
      return;
    }

    const wait = this.cooldownUntil - this.d.now();
    if (wait > 0) {
      this.schedule(wait);
      return;
    }

    await this.runSetupOnce(true);

    const kind = this.state().kind;
    if (
      kind !== "route_absent" &&
      kind !== "route_mismatch" &&
      kind !== "route_unhealthy"
    ) {
      return;
    }

    if (this.cooldownUntil > this.d.now()) return;

    if (this.setupAttempts >= READINESS_LIMITS.maxAutoSetupAttempts) {
      this.settled = true;
      this.emit();
      return;
    }

    const backoff = Math.min(
      READINESS_LIMITS.maxCooldownMs,
      READINESS_LIMITS.errorCooldownMs * 2 ** Math.max(0, this.setupAttempts - 1),
    );
    this.cooldownUntil = this.d.now() + backoff;
    this.schedule(backoff);
  }

  /** User-initiated setup (never consumes the automatic attempt budget). */
  async setupNow() { await this.runSetupOnce(false); }

  private async runSetupOnce(automatic: boolean) {
    const backend = this.d.getBackend();
    if (!backend.running || this.setupInFlight) return;
    const id = idKey(backend);
    if (automatic) this.setupAttempts++;
    this.setupInFlight = true;
    this.emit();
    let failed = false; let busyReply = false;
    try { busyReply = (await this.d.runSetup())?.busy === true; } catch { failed = true; }
    this.setupInFlight = false;
    if (idKey(this.d.getBackend()) !== id) {   // server changed meanwhile: publish nothing
      if (this.d.getBackend().running) void this.refresh(); else this.emit();
      return;
    }
    if (busyReply) {                           // contention is not a failed attempt
      if (automatic) this.setupAttempts--;
      this.cooldownUntil = this.d.now() + READINESS_LIMITS.busyCooldownMs;
      this.schedule(READINESS_LIMITS.busyCooldownMs);
      this.emit();
      return;
    }
    if (failed) {
      const backoff = Math.min(READINESS_LIMITS.maxCooldownMs, READINESS_LIMITS.errorCooldownMs * 2 ** Math.max(0, this.setupAttempts - 1));
      this.cooldownUntil = this.d.now() + backoff;
      this.schedule(backoff);
      this.emit();
      return;
    }
    await this.refresh();                      // verified state comes only from a fresh status read
  }

  /** App focus / page visibility. */
  visible() {
    const b = this.d.getBackend();
    if (!b.running || this.pending || this.refreshTask) return;
    const age = Math.max(0, this.d.now() - this.lastRefreshAt);
    const kind = this.state().kind;
    if (age < READINESS_LIMITS.focusDebounceMs) return;
    if (kind === "ready" && age < READINESS_LIMITS.readyStaleMs) return;
    this.retries = 0; this.settled = false;
    void this.refresh(kind === "ready");
  }
  dispose() { this.cancelTimer(); this.gen++; this.refreshTask = null; }
}
