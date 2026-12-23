import net from "node:net";
import os from "node:os";
import path from "node:path";

export const name = "turing-desk-pet";

const PROTOCOL_VERSION = 2;
const SOCKET_MAX_LINE_BYTES = 16 * 1024;
const CONNECT_TIMEOUT_MS = 100;
const GRACE_MS = 500;
const MAX_SESSION_ID = 256;
const MAX_TURN_ID = 256;
const MAX_REQUEST_ID = 256;
const MAX_TITLE = 512;
const MAX_CWD = 1024;
const MAX_SUMMARY = 80;
const MAX_TOOL = 128;
const MAX_ERROR_CODE = 128;

function defaultSocketPath() {
  return path.join(
    os.homedir(),
    "Library",
    "Application Support",
    "turing-desk-pet",
    "petd.sock",
  );
}

function clip(value, max) {
  if (value === null || value === undefined) return "";
  if (typeof value !== "string") {
    if (typeof value !== "number" && typeof value !== "boolean") return "";
    value = String(value);
  }
  const safe = typeof value.toWellFormed === "function"
    ? value.toWellFormed()
    : value;
  const oneLine = safe
    .replace(/[\u0000-\u001f\u007f]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return Array.from(oneLine).slice(0, max).join("").trim();
}

function cwdBasename(cwd) {
  const value = clip(cwd, MAX_CWD);
  return value.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || "";
}

function displayReasonText(displayReason) {
  if (!displayReason || typeof displayReason !== "object") return "";
  const keys = Object.keys(displayReason);
  if (!keys.length) return "";
  const preferred = keys.find((key) => /^zh(?:[-_]|$)/i.test(key))
    ?? (Object.hasOwn(displayReason, "en") ? "en" : keys[0]);
  return typeof displayReason[preferred] === "string"
    ? displayReason[preferred]
    : "";
}

function isTopLevel(session) {
  const header = session?.header;
  if (!header) return true;
  if (header.parentSession) return false;
  return header.origin !== "subagent" && header.origin !== "side";
}

/**
 * 翻译 DSH 事件并发到 petd。所有失败都在适配器内部丢弃，不影响宿主。
 */
export class DeskPetAdapter {
  constructor(options = {}) {
    this.socketPath = options.socketPath ?? defaultSocketPath();
    this.graceMs = options.graceMs ?? GRACE_MS;
    this.now = options.now ?? (() => Date.now());
    this.getTitle = options.getTitle ?? (() => undefined);
    this.setTimer = options.setTimer ?? ((callback, ms) => setTimeout(callback, ms));
    this.clearTimer = options.clearTimer ?? ((timer) => clearTimeout(timer));
    this.sessions = new Map();
    this.pending = new Set();
    this.sequence = 0;
    this.socket = null;
    this.connectTimer = null;
    this.disposed = false;
  }

  nowMs() {
    const value = Number(this.now());
    return Number.isFinite(value) ? Math.max(0, Math.trunc(value)) : Date.now();
  }

  _connect() {
    if (this.socket && !this.socket.destroyed) return this.socket;
    const socket = net.createConnection({ path: this.socketPath });
    this.socket = socket;
    socket.unref?.();
    let connectTimer = null;
    const clearConnectTimer = () => {
      const current = connectTimer;
      if (current === null) return;
      this.clearTimer(current);
      connectTimer = null;
      if (this.connectTimer === current) this.connectTimer = null;
    };
    const drop = () => {
      clearConnectTimer();
      if (this.socket === socket) {
        this.socket = null;
        this.connectTimer = null;
      }
    };
    socket.on("error", drop);
    socket.on("close", drop);
    socket.on("connect", clearConnectTimer);
    const timer = this.setTimer(() => {
      if (connectTimer !== timer) return;
      clearConnectTimer();
      if (this.socket === socket) this.socket = null;
      try {
        socket.destroy();
      } catch {
        // 连接超时本身没有可报告的副作用。
      }
    }, CONNECT_TIMEOUT_MS);
    connectTimer = timer;
    this.connectTimer = timer;
    timer?.unref?.();
    return socket;
  }

  send(payload) {
    if (this.disposed) return;
    let socket;
    try {
      const line = `${JSON.stringify(payload)}\n`;
      if (Buffer.byteLength(line, "utf8") > SOCKET_MAX_LINE_BYTES) return;
      socket = this._connect();
      socket.write(line, "utf8");
    } catch {
      try {
        socket?.destroy();
      } catch {
        // 发送失败只丢弃这一条。
      }
      if (socket && this.socket === socket) this.socket = null;
    }
  }

  _emit(eventName, fields) {
    const payload = {
      v: PROTOCOL_VERSION,
      source: "dsh",
      event: eventName,
      session_id: fields.sessionId,
      at: this.nowMs(),
    };
    if (fields.turnId) payload.turn_id = fields.turnId;
    if (fields.requestId) payload.request_id = fields.requestId;
    if (fields.cwd) payload.cwd = fields.cwd;
    if (fields.title) payload.title = fields.title;
    if (fields.summary) payload.summary = fields.summary;
    if (fields.detail && Object.keys(fields.detail).length) {
      payload.detail = fields.detail;
    }
    this.send(payload);
  }

  _metadata(session) {
    if (!isTopLevel(session)) return null;
    const sessionId = clip(session?.id, MAX_SESSION_ID);
    if (!sessionId) return null;
    const cwd = clip(session?.header?.cwd, MAX_CWD);
    let title = "";
    try {
      const snapshot = this.getTitle(session);
      if (typeof snapshot?.title === "string") {
        title = clip(snapshot.title, MAX_TITLE);
      }
    } catch {
      // 可选的标题服务不可用时走目录名兜底。
    }
    if (!title) title = clip(cwdBasename(cwd), MAX_TITLE) || sessionId.slice(0, 8);
    const info = { sessionId, title, cwd };
    this.sessions.set(sessionId, info);
    return info;
  }

  onSessionEvent(session, event) {
    if (this.disposed) return;
    try {
      const data = event?.data ?? {};
      if (event?.type === "session/title") {
        if (!isTopLevel(session)) return;
        const sessionId = clip(session?.id, MAX_SESSION_ID);
        const info = this.sessions.get(sessionId);
        if (!info) return;
        const title = clip(data.title, MAX_TITLE);
        if (!title) return;
        info.title = title;
        this._emit("session.updated", info);
        return;
      }
      const info = this._metadata(session);
      if (!info) return;
      if (event?.type === "turn/start") {
        const turnId = clip(data.turn, MAX_TURN_ID);
        if (!turnId) return;
        this._emit("turn.started", { ...info, turnId });
        return;
      }
      if (event?.type !== "turn/end") return;
      const turnId = clip(data.turn, MAX_TURN_ID);
      if (!turnId) return;
      const reason = data.reason ?? {};
      switch (reason.kind) {
        case "completed":
          this._emit("turn.finished", {
            ...info,
            turnId,
            detail: { result: "completed" },
          });
          break;
        case "blocked":
          this._emit("turn.finished", {
            ...info,
            turnId,
            detail: { result: "blocked" },
          });
          break;
        case "max-tokens":
          this._emit("turn.finished", {
            ...info,
            turnId,
            detail: { result: "max_tokens" },
          });
          break;
        case "error": {
          const error = reason.error ?? {};
          const errorCode = clip(error.code, MAX_ERROR_CODE);
          const detail = errorCode ? { error_code: errorCode } : {};
          this._emit("turn.failed", {
            ...info,
            turnId,
            summary: clip(error.message, MAX_SUMMARY),
            detail,
          });
          break;
        }
        case "aborted":
        case "interrupted":
          this._emit("turn.interrupted", { ...info, turnId });
          break;
        default:
          break;
      }
    } catch {
      // 事件形状不完整时安静忽略。
    }
  }

  onAgentDisposed(payload) {
    if (this.disposed) return;
    try {
      const sessionId = clip(payload?.agent?.id, MAX_SESSION_ID);
      const info = this.sessions.get(sessionId);
      if (!info) return;
      this.sessions.delete(sessionId);
      this._emit("session.ended", info);
    } catch {
      // ignore
    }
  }

  _nextRequestId(sessionId, kind) {
    this.sequence += 1;
    return clip(
      `dsh:${sessionId.slice(0, 64)}:${kind}:${this.sequence}`,
      MAX_REQUEST_ID,
    );
  }

  _prepareRequest(request, hint) {
    const agentId = clip(request?.agent?.id, MAX_SESSION_ID);
    if (hint === "approval") {
      const sessionId = agentId || "dsh";
      const info = this.sessions.get(sessionId);
      const requestId = clip(request?.callId, MAX_REQUEST_ID)
        || this._nextRequestId(sessionId, "approval");
      const tool = clip(request?.toolName, MAX_TOOL);
      const detail = { request_kind: "approval" };
      if (tool) detail.tool = tool;
      const summary = clip(displayReasonText(request?.displayReason), MAX_SUMMARY);
      return {
        sessionId,
        requestId,
        title: info?.title ?? sessionId.slice(0, 8),
        cwd: info?.cwd ?? "",
        detail,
        summary,
      };
    }

    const firstQuestion = Array.isArray(request?.questions)
      ? request.questions[0]
      : undefined;
    const intentKind = firstQuestion?.intent?.kind;
    const kind = intentKind === "approval"
      ? "approval"
      : intentKind === "plan-review"
        ? "plan_review"
        : "question";
    const sessionId = agentId || "dsh";
    const info = this.sessions.get(sessionId);
    const requestId = clip(request?.wait?.callId, MAX_REQUEST_ID)
      || this._nextRequestId(sessionId, kind);
    const summary = clip(firstQuestion?.question, MAX_SUMMARY);
    return {
      sessionId,
      requestId,
      title: info?.title ?? sessionId.slice(0, 8),
      cwd: info?.cwd ?? "",
      detail: { request_kind: kind },
      summary,
    };
  }

  observeRequest(request, hint, next) {
    let record = null;
    try {
      record = this._prepareRequest(request, hint);
    } catch {
      record = null;
    }

    // 先调用并原样返回；next() 同步抛错时直接抛给宿主。
    const pending = next();

    if (record) {
      try {
        this._armRequest(record, pending);
      } catch {
        // 观察失败不能改变 waterfall 的结果。
      }
    }
    return pending;
  }

  _armRequest(record, pending) {
    const settle = () => {
      if (record.timer !== null) {
        this.clearTimer(record.timer);
        record.timer = null;
      }
      this.pending.delete(record);
      if (record.notified) {
        this._emit("input.resolved", {
          sessionId: record.sessionId,
          requestId: record.requestId,
          title: record.title,
          cwd: record.cwd,
        });
      }
    };

    this.pending.add(record);
    const timer = this.setTimer(() => {
      record.timer = null;
      if (this.disposed) return;
      record.notified = true;
      this._emit("input.waiting", {
        sessionId: record.sessionId,
        requestId: record.requestId,
        title: record.title,
        cwd: record.cwd,
        summary: record.summary,
        detail: record.detail,
      });
    }, this.graceMs);
    record.timer = timer;
    timer?.unref?.();
    Promise.resolve(pending).then(settle, settle);
  }

  dispose() {
    if (this.disposed) return;
    this.disposed = true;
    for (const record of this.pending) {
      if (record.timer !== null) {
        try {
          this.clearTimer(record.timer);
        } catch {
          // ignore
        }
      }
    }
    this.pending.clear();
    this.sessions.clear();
    if (this.connectTimer !== null) {
      try {
        this.clearTimer(this.connectTimer);
      } catch {
        // ignore
      }
      this.connectTimer = null;
    }
    const socket = this.socket;
    this.socket = null;
    try {
      socket?.destroy();
    } catch {
      // ignore
    }
  }
}

export function apply(ctx) {
  let adapter;
  try {
    adapter = new DeskPetAdapter({
      getTitle: (session) => {
        try {
          return ctx.get("sessionTitle")?.get(session);
        } catch {
          return undefined;
        }
      },
    });
  } catch {
    return;
  }

  ctx.effect(() => () => adapter.dispose());
  ctx.on("session/event", (session, event) => {
    try {
      adapter.onSessionEvent(session, event);
    } catch {
      // ignore
    }
  });
  ctx.on(
    "approval/request",
    (request, next) => adapter.observeRequest(request, "approval", next),
    { prepend: true },
  );
  ctx.on(
    "user-questions/request",
    (request, next) => adapter.observeRequest(request, "question", next),
    { prepend: true },
  );
  ctx.on("agent/disposed", (payload) => {
    try {
      adapter.onAgentDisposed(payload);
    } catch {
      // ignore
    }
  });
}
