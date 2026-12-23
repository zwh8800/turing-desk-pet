import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { DeskPetAdapter, apply, name } from "../index.js";

const pluginDir = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const flush = () => new Promise((resolve) => setImmediate(resolve));

function makeTimers() {
  let sequence = 0;
  const timers = new Map();
  return {
    setTimer(callback, ms) {
      const handle = { id: ++sequence, ms };
      handle.run = callback;
      timers.set(handle.id, handle);
      return handle;
    },
    clearTimer(handle) {
      timers.delete(handle.id);
    },
    fireNext() {
      const handle = timers.values().next().value;
      if (!handle) return false;
      timers.delete(handle.id);
      handle.run();
      return true;
    },
    get count() {
      return timers.size;
    },
  };
}

function makeAdapter(overrides = {}) {
  const sent = [];
  const timers = overrides.timers ?? makeTimers();
  const adapter = new DeskPetAdapter({
    socketPath: "/tmp/does-not-matter.sock",
    now: () => 1760000000000,
    getTitle: (session) => ({ title: `标题-${session.id}` }),
    setTimer: timers.setTimer,
    clearTimer: timers.clearTimer,
    ...overrides,
  });
  adapter.send = (payload) => sent.push(structuredClone(payload));
  return { adapter, sent, timers };
}

function topSession(id = "s1", extra = {}) {
  return {
    id,
    header: { id, cwd: "/Users/me/code/project", ...extra },
  };
}

test("包入口和中文元数据完整", async () => {
  assert.equal(name, "turing-desk-pet");
  assert.equal(typeof apply, "function");
  const manifest = JSON.parse(await readFile(path.join(pluginDir, "package.json"), "utf8"));
  assert.equal(manifest.type, "module");
  assert.equal(manifest.dsh.bundle.patch, "./cordis.patch.yml");
  const zh = JSON.parse(await readFile(path.join(pluginDir, "locale/zh.json"), "utf8"));
  assert.equal(zh.meta.title, "Turing 桌宠");
  assert.ok(zh.meta.description.length > 5);
  assert.equal(zh.meta.detail, "README.md");
  await readFile(path.join(pluginDir, "icon.svg"), "utf8");
});

test("apply 只注册观察监听器，waterfall 插到最前，卸载走 effect", () => {
  const listeners = [];
  let titleService;
  let cleanup;
  const ctx = {
    get(service) {
      assert.equal(service, "sessionTitle");
      return titleService;
    },
    effect(setup) {
      cleanup = setup();
    },
    on(event, listener, options) {
      listeners.push({ event, listener, options });
    },
  };
  apply(ctx);
  assert.deepEqual(listeners.map((item) => item.event), [
    "session/event",
    "approval/request",
    "user-questions/request",
    "agent/disposed",
  ]);
  assert.deepEqual(listeners[1].options, { prepend: true });
  assert.deepEqual(listeners[2].options, { prepend: true });
  assert.equal(typeof cleanup, "function");
  cleanup();
});

test("turn/start 只发必要元数据，不带 prompt 与无关字段", () => {
  const { adapter, sent } = makeAdapter();
  const session = topSession();
  adapter.onSessionEvent(session, {
    type: "turn/start",
    data: { turn: "t1", prompt: "私密内容", messages: [{ text: "秘密" }] },
  });
  assert.equal(sent.length, 1);
  assert.deepEqual(sent[0], {
    v: 2,
    source: "dsh",
    event: "turn.started",
    session_id: "s1",
    at: 1760000000000,
    turn_id: "t1",
    cwd: "/Users/me/code/project",
    title: "标题-s1",
  });
  assert.ok(!JSON.stringify(sent[0]).includes("私密"));
  adapter.dispose();
});

test("忽略子会话、side 会话以及无 turn id 的轮次事件", () => {
  const { adapter, sent } = makeAdapter();
  adapter.onSessionEvent(topSession("child", { parentSession: "s1" }), {
    type: "turn/start",
    data: { turn: "t1" },
  });
  adapter.onSessionEvent(topSession("sub", { origin: "subagent" }), {
    type: "turn/start",
    data: { turn: "t1" },
  });
  adapter.onSessionEvent(topSession("side", { origin: "side" }), {
    type: "turn/start",
    data: { turn: "t1" },
  });
  adapter.onSessionEvent(topSession(), { type: "turn/start", data: {} });
  adapter.onSessionEvent(topSession(), {
    type: "turn/end",
    data: { turn: "", reason: { kind: "completed" } },
  });
  assert.equal(sent.length, 0);
  adapter.dispose();
});

test("轮次结束原因全部映射到 v2 结果", () => {
  const { adapter, sent } = makeAdapter();
  const session = topSession();
  const ends = [
    [{ kind: "completed" }, { result: "completed" }],
    [{ kind: "blocked" }, { result: "blocked" }],
    [{ kind: "max-tokens" }, { result: "max_tokens" }],
    [{ kind: "aborted" }, undefined],
    [{ kind: "interrupted" }, undefined],
  ];
  for (const [index, [reason, detail]] of ends.entries()) {
    adapter.onSessionEvent(session, {
      type: "turn/end",
      data: { turn: `t${index}`, reason },
    });
    const payload = sent.at(-1);
    assert.equal(payload.turn_id, `t${index}`);
    if (detail) {
      assert.equal(payload.event, "turn.finished");
      assert.deepEqual(payload.detail, detail);
    } else {
      assert.equal(payload.event, "turn.interrupted");
      assert.equal(payload.detail, undefined);
    }
  }
  assert.equal(sent.length, ends.length);
  adapter.dispose();
});

test("轮次失败带 error_code，message 压成单行并截断", () => {
  const { adapter, sent } = makeAdapter();
  adapter.onSessionEvent(topSession(), {
    type: "turn/end",
    data: {
      turn: "t1",
      reason: {
        kind: "error",
        error: { code: "rate_limit", message: `上游限流\n${"长".repeat(200)}` },
      },
    },
  });
  const payload = sent[0];
  assert.equal(payload.event, "turn.failed");
  assert.equal(payload.detail.error_code, "rate_limit");
  assert.equal(Array.from(payload.summary).length, 80);
  assert.ok(!payload.summary.includes("\n"));
  adapter.dispose();
});

test("标题清洗、按 Unicode 码点截断，缺标题时回退目录名或会话 ID", async () => {
  const { adapter, sent } = makeAdapter({
    getTitle(session) {
      if (session.id === "s1") return { title: `  a\n\t${"😺".repeat(600)}  ` };
      if (session.id === "s2") return null;
      if (session.id === "s3") return null;
      throw new Error("title service failed");
    },
  });
  adapter.onSessionEvent(topSession("s1"), { type: "turn/start", data: { turn: "a" } });
  assert.equal(Array.from(sent[0].title).length, 512);
  assert.ok(!/[\n\t]/.test(sent[0].title));
  adapter.onSessionEvent(topSession("s2"), { type: "turn/start", data: { turn: "b" } });
  assert.equal(sent[1].title, "project");
  adapter.onSessionEvent(
    { id: "s3", header: { id: "s3" } },
    { type: "turn/start", data: { turn: "c" } },
  );
  assert.equal(sent[2].title, "s3");
  adapter.onSessionEvent(
    { id: "long-session-id", header: { id: "long-session-id" } },
    { type: "turn/start", data: { turn: "d" } },
  );
  assert.equal(sent[3].title, "long-ses");
  adapter.dispose();
});

test("旧标题快照优先，服务抛错不影响宿主", () => {
  const { adapter, sent } = makeAdapter({
    getTitle() {
      throw new Error("boom");
    },
  });
  assert.doesNotThrow(() =>
    adapter.onSessionEvent(topSession(), { type: "turn/start", data: { turn: "t1" } }),
  );
  assert.equal(sent[0].title, "project");
  adapter.dispose();
});

test("session/title 只给已跟踪的顶层会话发送标题更新", () => {
  let currentTitle = null;
  const { adapter, sent } = makeAdapter({
    getTitle: () => (currentTitle === null ? undefined : { title: currentTitle }),
  });
  const session = topSession();
  adapter.onSessionEvent(session, {
    type: "session/title",
    data: { title: "早到的标题", messageSeqs: [7], source: { kind: "fallback" } },
  });
  assert.equal(sent.length, 0);

  adapter.onSessionEvent(session, { type: "turn/start", data: { turn: "t1" } });
  assert.equal(sent[0].title, "project");
  sent.length = 0;

  currentTitle = "AI 标题";
  adapter.onSessionEvent(session, {
    type: "session/title",
    data: {
      title: `  ${currentTitle}\n`,
      messageSeqs: [11],
      source: { kind: "provider", provider: "private-provider" },
      prompt: "私密内容",
    },
  });
  assert.deepEqual(sent[0], {
    v: 2,
    source: "dsh",
    event: "session.updated",
    session_id: "s1",
    at: 1760000000000,
    cwd: "/Users/me/code/project",
    title: "AI 标题",
  });
  assert.ok(!JSON.stringify(sent[0]).includes("私密"));
  assert.ok(!("turn_id" in sent[0]));

  adapter.onSessionEvent(session, { type: "session/title", data: { title: "  \n" } });
  adapter.onSessionEvent(topSession("unknown"), { type: "session/title", data: { title: "不认识" } });
  adapter.onSessionEvent(topSession("child", { parentSession: "s1" }), {
    type: "session/title",
    data: { title: "子会话" },
  });
  assert.equal(sent.length, 1);

  adapter.onSessionEvent(session, {
    type: "turn/end",
    data: { turn: "t1", reason: { kind: "completed" } },
  });
  assert.equal(sent[1].event, "turn.finished");
  assert.equal(sent[1].title, "AI 标题");
  adapter.dispose();
});

test("agent/disposed 只结束已跟踪的会话，并且只发一次", () => {
  const { adapter, sent } = makeAdapter();
  adapter.onAgentDisposed({ agent: { id: "unknown" } });
  adapter.onSessionEvent(topSession("s1"), { type: "turn/start", data: { turn: "t1" } });
  adapter.onAgentDisposed({ agent: { id: "s1" } });
  adapter.onAgentDisposed({ agent: { id: "s1" } });
  assert.equal(sent.at(-1).event, "session.ended");
  assert.equal(sent.filter((item) => item.event === "session.ended").length, 1);
  adapter.dispose();
});

test("非法事件与 disposed 之后的事件安静忽略", () => {
  const { adapter, sent } = makeAdapter();
  assert.doesNotThrow(() => adapter.onSessionEvent(null, null));
  assert.doesNotThrow(() => adapter.onSessionEvent(topSession(), { type: "turn/end", data: { turn: "x" } }));
  adapter.dispose();
  adapter.onSessionEvent(topSession(), { type: "turn/start", data: { turn: "t1" } });
  assert.equal(sent.length, 0);
});

test("审批立即解决时不发 input.waiting，并清理 timer", async () => {
  const { adapter, sent, timers } = makeAdapter();
  const pending = Promise.resolve("allowed-once");
  let calls = 0;
  const returned = adapter.observeRequest(
    { agent: { id: "s1" }, toolName: "bash", callId: "c1" },
    "approval",
    () => {
      calls += 1;
      return pending;
    },
  );
  assert.equal(returned, pending);
  assert.equal(calls, 1);
  assert.equal(timers.count, 1);
  await pending;
  await flush();
  assert.equal(timers.count, 0);
  assert.equal(sent.length, 0);
  const quick = Promise.resolve("rejected");
  adapter.observeRequest({ agent: { id: "s1" }, toolName: "bash" }, "approval", () => quick);
  assert.equal(timers.count, 1);
  await quick;
  await flush();
  assert.equal(timers.count, 0);
  assert.equal(sent.length, 0);
  adapter.dispose();
});

test("审批等待 500ms 才通知，并带工具名与本地化原因", () => {
  const { adapter, sent, timers } = makeAdapter({
    getTitle: () => ({ title: "修复登录" }),
  });
  adapter.onSessionEvent(topSession("s1"), { type: "turn/start", data: { turn: "t1" } });
  sent.length = 0;
  const pending = new Promise(() => {});
  adapter.observeRequest(
    {
      agent: { id: "s1" },
      toolName: "bash",
      callId: "call-1",
      displayReason: { en: "Run command?", "zh-CN": "要执行命令，是否允许？" },
      reason: "private reason",
    },
    "approval",
    () => pending,
  );
  assert.equal(timers.count, 1);
  assert.equal(sent.length, 0);
  assert.equal(timers.fireNext(), true);
  assert.deepEqual(sent[0], {
    v: 2,
    source: "dsh",
    event: "input.waiting",
    session_id: "s1",
    at: 1760000000000,
    request_id: "call-1",
    cwd: "/Users/me/code/project",
    title: "修复登录",
    summary: "要执行命令，是否允许？",
    detail: { request_kind: "approval", tool: "bash" },
  });
  adapter.dispose();
});

test("审批缺本地化原因时省略 summary，英文兜底，工具名截断", () => {
  const { adapter, sent, timers } = makeAdapter();
  adapter.onSessionEvent(topSession("s1"), { type: "turn/start", data: { turn: "t1" } });
  sent.length = 0;
  adapter.observeRequest(
    { agent: { id: "s1" }, toolName: "t".repeat(200), displayReason: { en: "Allow?" } },
    "approval",
    () => new Promise(() => {}),
  );
  timers.fireNext();
  assert.equal(sent[0].summary, "Allow?");
  assert.equal(Array.from(sent[0].detail.tool).length, 128);
  assert.match(sent[0].request_id, /^dsh:s1:approval:\d+$/);
  sent.length = 0;
  const { adapter: empty, sent: emptySent, timers: emptyTimers } = makeAdapter();
  empty.observeRequest(
    { agent: { id: "s1" }, toolName: "bash" },
    "approval",
    () => new Promise(() => {}),
  );
  emptyTimers.fireNext();
  assert.equal("summary" in emptySent[0], false);
  assert.equal(emptySent[0].title, "s1");
  adapter.dispose();
  empty.dispose();
});

test("通知后即使 Promise 拒绝也只发 input.resolved，且拒绝由宿主处理", async () => {
  const { adapter, sent, timers } = makeAdapter();
  let rejectPending;
  const pending = new Promise((_, reject) => {
    rejectPending = reject;
  });
  const returned = adapter.observeRequest(
    { agent: { id: "s1" }, toolName: "edit", callId: "c2" },
    "approval",
    () => pending,
  );
  assert.equal(returned, pending);
  timers.fireNext();
  assert.equal(sent[0].event, "input.waiting");
  const rejection = new Error("宿主拒绝");
  rejectPending(rejection);
  await assert.rejects(pending, (error) => error === rejection);
  await flush();
  assert.equal(sent.at(-1).event, "input.resolved");
  assert.equal(sent.filter((item) => item.event === "input.resolved").length, 1);
  assert.equal("summary" in sent.at(-1), false);
  adapter.dispose();
});

test("next 同步抛出的错误按原对象抛出，不设置 timer", () => {
  const { adapter, sent, timers } = makeAdapter();
  const failure = new Error("local failure");
  let calls = 0;
  assert.throws(
    () =>
      adapter.observeRequest({ agent: { id: "s1" }, toolName: "bash" }, "approval", () => {
        calls += 1;
        throw failure;
      }),
    (error) => error === failure,
  );
  assert.equal(calls, 1);
  assert.equal(timers.count, 0);
  assert.equal(sent.length, 0);
  adapter.dispose();
});

test("提问类型、摘要和 callId 映射符合设计", () => {
  const { adapter, sent, timers } = makeAdapter();
  adapter.onSessionEvent(topSession("s1"), { type: "turn/start", data: { turn: "t1" } });
  sent.length = 0;
  const cases = [
    [{ kind: "approval" }, "approval"],
    [{ kind: "plan-review" }, "plan_review"],
    [{ kind: "other" }, "question"],
    [undefined, "question"],
  ];
  cases.forEach(([intent, kind], index) => {
    adapter.observeRequest(
      {
        agent: { id: "s1" },
        wait: { callId: `wait-${index}` },
        questions: [{
          id: "q",
          question: `问题 ${index}\n第二行`,
          options: [{ label: "A" }],
          ...(intent ? { intent } : {}),
        }],
      },
      "question",
      () => new Promise(() => {}),
    );
    assert.equal(timers.fireNext(), true);
    const payload = sent.at(-1);
    assert.equal(payload.detail.request_kind, kind);
    assert.equal(payload.summary, `问题 ${index} 第二行`);
    assert.equal(payload.request_id, `wait-${index}`);
    assert.equal("tool" in payload.detail, false);
  });
  adapter.observeRequest({ agent: { id: "s1" } }, "question", () => new Promise(() => {}));
  timers.fireNext();
  assert.equal(sent.at(-1).detail.request_kind, "question");
  assert.equal("summary" in sent.at(-1), false);
  adapter.dispose();
});

test("dispose 清理 grace timer，之后 Promise 结算不发 resolved", async () => {
  const { adapter, sent, timers } = makeAdapter();
  let resolvePending;
  const pending = new Promise((resolve) => {
    resolvePending = resolve;
  });
  adapter.observeRequest({ agent: { id: "s1" }, toolName: "bash" }, "approval", () => pending);
  assert.equal(timers.count, 1);
  adapter.dispose();
  assert.equal(timers.count, 0);
  resolvePending("allowed-once");
  await pending;
  await flush();
  assert.equal(sent.length, 0);
});

test("请求数据异常仍先调用 next 并返回结果", () => {
  const { adapter, sent } = makeAdapter();
  const pending = Promise.resolve({ answers: [] });
  let calls = 0;
  const returned = adapter.observeRequest(
    { get questions() { throw new Error("bad shape"); } },
    "question",
    () => {
      calls += 1;
      return pending;
    },
  );
  assert.equal(returned, pending);
  assert.equal(calls, 1);
  assert.equal(sent.length, 0);
  adapter.dispose();
});

test("真实 Unix socket 上发 JSON 行，并复用连接", async () => {
  const socketPath = path.join(os.tmpdir(), `pet-test-${process.pid}-${Date.now()}.sock`);
  const lines = [];
  const sockets = new Set();
  let acceptedResolve;
  const accepted = new Promise((resolve) => {
    acceptedResolve = resolve;
  });
  const server = net.createServer((socket) => {
    sockets.add(socket);
    socket.setEncoding("utf8");
    let buffer = "";
    socket.on("data", (chunk) => {
      buffer += chunk;
      let newline;
      while ((newline = buffer.indexOf("\n")) >= 0) {
        lines.push(JSON.parse(buffer.slice(0, newline)));
        buffer = buffer.slice(newline + 1);
      }
    });
    acceptedResolve();
  });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(socketPath, resolve);
  });
  const adapter = new DeskPetAdapter({ now: () => 1234 });
  // 默认路径指向真实 petd；测试通过环境变量之外的选项指定临时 socket。
  adapter.socketPath = socketPath;
  adapter.getTitle = () => ({ title: "传输测试" });
  try {
    adapter.onSessionEvent(topSession(), { type: "turn/start", data: { turn: "t1" } });
    await Promise.race([
      accepted,
      new Promise((_, reject) => setTimeout(() => reject(new Error("连接超时")), 1500)),
    ]);
    adapter.onSessionEvent(topSession(), { type: "turn/start", data: { turn: "t2" } });
    for (let attempt = 0; attempt < 100 && lines.length < 2; attempt += 1) {
      await new Promise((resolve) => setTimeout(resolve, 10));
    }
    assert.equal(lines.length, 2);
    assert.equal(lines[0].event, "turn.started");
    assert.equal(lines[0].title, "传输测试");
    assert.equal(lines[1].turn_id, "t2");
    assert.equal(Array.from(sockets).length, 1);
  } finally {
    adapter.dispose();
    for (const socket of sockets) socket.destroy();
    await new Promise((resolve) => server.close(resolve));
  }
});

test("petd 不在线时发送不抛错、不重试", async () => {
  const socketPath = path.join(os.tmpdir(), `pet-test-offline-${process.pid}-${Date.now()}.sock`);
  const adapter = new DeskPetAdapter({ socketPath });
  assert.doesNotThrow(() =>
    adapter.onSessionEvent(topSession(), { type: "turn/start", data: { turn: "t1" } }),
  );
  await flush();
  assert.notEqual(adapter.socket?.destroyed, false);
  adapter.dispose();
});
