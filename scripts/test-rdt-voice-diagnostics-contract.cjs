"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const workerPath = path.resolve(__dirname, "../site/worker.js");
const htmlPath = path.resolve(__dirname, "../site/index.html");
const worker = fs.readFileSync(workerPath, "utf8");
const html = fs.readFileSync(htmlPath, "utf8");
const workerVersionMatch = worker.match(/const WORKER_VERSION = "([^"]+)";/);
assert.ok(workerVersionMatch, "paired worker must declare WORKER_VERSION");
const workerVersion = workerVersionMatch[1];

function extractWorkerFunction(name) {
  const match = worker.match(new RegExp(
    `function ${name}\\([^\\n]*\\)\\s*\\{[\\s\\S]*?^\\}`,
    "m"
  ));
  assert.ok(match, `missing worker function ${name}`);
  return match[0];
}

function loadFunction(source, ...dependencies) {
  const factory = new Function(
    ...dependencies.map(item => item.name),
    `return (${source});`
  );
  return factory(...dependencies.map(item => item.value));
}

const sanitizeSource = extractWorkerFunction("rdtSanitizeWorkerDiagnosticText");
const errorSanitizerSource = extractWorkerFunction("rdtSanitizeWorkerErrorText");
const errorDetailsSource = extractWorkerFunction("rdtSafeErrorDetails");
const diagnosticValueSource = extractWorkerFunction("rdtSanitizeDiagnosticValue");
const diagnosticRedactorSource = extractWorkerFunction("rdtRedactDiagnosticText");
const stackPositionSource = extractWorkerFunction("rdtProtectStackFramePositions");
const numericSequenceSource = extractWorkerFunction("rdtRedactFreeformNumericSequences");
const byteCountSource = extractWorkerFunction("rdtDiagnosticByteCount");
const bootstrapSource = extractWorkerFunction("rdtPostWorkerBootstrapDiagnostic");
const throttleSource = extractWorkerFunction("rdtShouldEmitModelProgressDiagnostic");
const progressSource = extractWorkerFunction("rdtPostModelProgressDiagnostic");
const stageSource = extractWorkerFunction("rdtAdvanceOperationStage");

const sanitize = new Function(`return (${sanitizeSource});`)();
const errorSanitize = loadFunction(errorSanitizerSource, {
  name: "rdtSanitizeWorkerDiagnosticText",
  value: sanitize
});
const protectStackPositions = new Function(`return (${stackPositionSource});`)();
const redactNumericSequences = new Function(`return (${numericSequenceSource});`)();
const redactDiagnosticText = loadFunction(diagnosticRedactorSource, {
  name: "rdtProtectStackFramePositions",
  value: protectStackPositions
}, {
  name: "rdtRedactFreeformNumericSequences",
  value: redactNumericSequences
});
const sanitizeDiagnosticValue = loadFunction(diagnosticValueSource, {
  name: "rdtRedactDiagnosticText",
  value: redactDiagnosticText
});
const safeErrorDetails = loadFunction(errorDetailsSource, {
  name: "rdtSanitizeWorkerErrorText",
  value: errorSanitize
}, {
  name: "rdtSanitizeDiagnosticValue",
  value: sanitizeDiagnosticValue
});

const diagnosticError = new Error(
  "download failed https://models.invalid/model?token=url-secret api_key=message-key-secret client_secret=message-client-secret id_token=message-id-secret Cookie: session=message-cookie-secret"
);
diagnosticError.code = "RDT_TEST_FAILURE";
diagnosticError.statusCode = 503;
diagnosticError.stack =
  "Error: private stack https://stack.invalid/path?access_token=stack-secret Bearer stack-bearer-secret Cookie: session=stack-cookie-secret";
diagnosticError.cause = new Error(
  "nested failure https://cause.invalid/path?token=cause-url-secret client_secret=cause-client-secret set-cookie: session=cause-cookie-secret"
);
diagnosticError.cause.stack = "Error: nested stack https://cause-stack.invalid/path?token=nested-stack-secret Bearer nested-stack-bearer-secret Cookie: session=nested-stack-cookie-secret";

const safeError = safeErrorDetails(diagnosticError);
assert.equal(safeError.stackIncluded, true);
assert.equal(typeof safeError.stack, "string");
assert.ok(safeError.stack.length <= 360);
assert.equal(safeError.code, "RDT_TEST_FAILURE");
assert.equal(safeError.statusCode, 503);
assert.equal(safeError.cause.stackIncluded, true);
assert.equal(typeof safeError.cause.stack, "string");
assert.ok(safeError.cause.stack.length <= 360);
assert.ok(safeError.message.includes("[url]"));
for (const secret of [
  "url-secret",
  "message-key-secret",
  "message-client-secret",
  "message-id-secret",
  "message-cookie-secret",
  "stack-secret",
  "stack-bearer-secret",
  "stack-cookie-secret",
  "cause-url-secret",
  "cause-client-secret",
  "cause-cookie-secret",
  "nested-stack-secret",
  "nested-stack-bearer-secret",
  "nested-stack-cookie-secret"
]) {
  assert.ok(!JSON.stringify(safeError).includes(secret), `worker diagnostic leaked ${secret}`);
}
const numericError = safeErrorDetails(new Error("model execution failed 12345"));
assert.equal(numericError.numericValue, 12345);
assert.equal(numericError.numericHex, "0x3039");
assert.equal(safeErrorDetails(new Error("x".repeat(500))).message.length, 360);
assert.equal(errorSanitize("x".repeat(500), 500).length, 360);

const byteCount = new Function(`return (${byteCountSource});`)();

assert.equal(
  sanitize("file https://host.invalid/model?token=secret api_key=private Bearer bearer-secret", 240),
  "file [url] api_key=[redacted] Bearer [redacted]"
);
assert.equal(sanitize(123, 100), null);
assert.equal(byteCount(null), null);
assert.equal(byteCount(""), null);
assert.equal(byteCount("123.6"), 124);
assert.equal(byteCount(0), 0);
assert.equal(byteCount(-1), null);
assert.equal(byteCount(Infinity), null);
assert.equal(byteCount(true), null);

assert.match(bootstrapSource, /asset:rdtSanitizeWorkerDiagnosticText\(extra\.asset,100\)/);
assert.match(bootstrapSource, /loadedBytes:rdtDiagnosticByteCount\(extra\.loadedBytes\)/);
assert.match(bootstrapSource, /totalBytes:rdtDiagnosticByteCount\(extra\.totalBytes\)/);

const payloadMatch = bootstrapSource.match(/self\.postMessage\(\{[\s\S]*?\n    \}\);/);
assert.ok(payloadMatch, "worker diagnostic must post its bounded diagnostic object");
assert.doesNotMatch(payloadMatch[0], /\b(?:audio|transcript)\b/i);

const posted = [];
const bootstrapFactory = new Function(
  "self",
  "rdtWorkerBootstrapClockStart",
  "rdtSanitizeWorkerDiagnosticText",
  "rdtDiagnosticByteCount",
  `return (${bootstrapSource});`
);
const postDiagnostic = bootstrapFactory(
  { postMessage: value => posted.push(value) },
  0,
  sanitize,
  byteCount
);

postDiagnostic("model-download", "progress", {
  asset: "https://models.invalid/a?access_token=asset-secret",
  message: "GET https://models.invalid/a?token=url-secret failed with Bearer message-secret",
  loadedBytes: "25",
  totalBytes: "100"
});

assert.equal(posted.length, 1);
assert.equal(posted[0].type, "rdt-easywhisper-diagnostic-event");
assert.equal(posted[0].diagnostic.asset, "[url]");
assert.equal(posted[0].diagnostic.loadedBytes, 25);
assert.equal(posted[0].diagnostic.totalBytes, 100);
assert.ok(!JSON.stringify(posted[0]).includes("asset-secret"));
assert.ok(!JSON.stringify(posted[0]).includes("url-secret"));
assert.ok(!JSON.stringify(posted[0]).includes("message-secret"));

const emittedStages = [];
const finishCalls = [];
const advanceFactory = new Function(
  "rdtFinishOperationStage",
  "rdtPostWorkerBootstrapDiagnostic",
  "rdtOperationsWithDiagnosticStage",
  `return (${stageSource});`
);
const advanceStage = advanceFactory(
  (operation, at, next) => finishCalls.push({ stage: operation.stage, at, next }),
  (stage, event, details) => emittedStages.push({ stage, event, details }),
  new WeakSet()
);

const operation = { stage: "load-request-received" };
advanceStage(operation, "load-request-received", 100);
advanceStage(operation, "load-request-received", 150);
advanceStage(operation, "runtime-preparing", 200);

assert.equal(emittedStages.length, 2, "initial stage and actual transition should emit once each");
assert.deepEqual(
  emittedStages.map(event => [event.stage, event.event]),
  [["operation-stage", "start"], ["operation-stage", "transition"]]
);
assert.equal(emittedStages[0].details.asset, "load-request-received");
assert.equal(emittedStages[1].details.asset, "runtime-preparing");
assert.equal(emittedStages[1].details.code, "load-request-received");
assert.equal(finishCalls.length, 1, "stage timing must still close only on a real transition");

const shouldEmit = new Function(`return (${throttleSource});`)();
const throttleState = { key: "", atMs: null };
assert.equal(shouldEmit(throttleState, "progress", "file-a", 0, false), true);
assert.equal(shouldEmit(throttleState, "progress", "file-a", 999, false), false);
assert.equal(shouldEmit(throttleState, "progress", "file-a", 1000, false), true);
assert.equal(shouldEmit(throttleState, "progress", "file-b", 1001, false), true);
assert.equal(shouldEmit(throttleState, "download", "file-b", 1002, false), true);
assert.equal(shouldEmit(throttleState, "download", "file-b", 1003, true), true);

const progressEvents = [];
const modelProgressFactory = new Function(
  "rdtSanitizeWorkerDiagnosticText",
  "rdtDiagnosticByteCount",
  "rdtShouldEmitModelProgressDiagnostic",
  "rdtModelProgressDiagnosticState",
  "rdtPostWorkerBootstrapDiagnostic",
  `return (${progressSource});`
);
const postModelProgress = modelProgressFactory(
  sanitize,
  byteCount,
  shouldEmit,
  { key: "", atMs: null },
  (stage, event, details) => progressEvents.push({ stage, event, details })
);

assert.equal(postModelProgress({
  status: "progress", file: "onnx/encoder.onnx", loaded: 10, total: 100
}, 0), true);
assert.equal(postModelProgress({
  status: "progress", file: "onnx/encoder.onnx", loaded: 20, total: 100
}, 500), false);
assert.equal(postModelProgress({
  status: "progress", file: "onnx/encoder.onnx", loaded: 30, total: 100
}, 1000), true);
assert.equal(postModelProgress({
  status: "progress", file: "onnx/decoder.onnx", loaded: 1, total: 100
}, 1001), true);
assert.equal(postModelProgress({
  status: "download", file: "onnx/decoder.onnx", loaded: 2, total: 100
}, 1002), true);
assert.equal(postModelProgress({
  status: "progress", file: "onnx/final.onnx", loaded: 5, total: 10
}, 1003), true);
assert.equal(postModelProgress({
  status: "progress", file: "onnx/final.onnx", loaded: 10, total: 10
}, 1004), true);

assert.equal(progressEvents.length, 6);
assert.equal(progressEvents[0].stage, "model-download");
assert.equal(progressEvents[0].details.loadedBytes, 10);
assert.equal(progressEvents[0].details.totalBytes, 100);
assert.equal(progressEvents[5].details.loadedBytes, 10);
assert.equal(progressEvents[5].details.totalBytes, 10);

const callbackAt = worker.indexOf("progress_callback: (p) => {");
const diagnosticCallAt = worker.indexOf("rdtPostModelProgressDiagnostic(p)", callbackAt);
const replyAt = worker.indexOf("reply({", callbackAt);
assert.ok(callbackAt >= 0 && diagnosticCallAt > callbackAt && replyAt > diagnosticCallAt);
assert.match(worker.slice(callbackAt, callbackAt + 700), /phase: p && p\.status/);
assert.match(worker.slice(callbackAt, callbackAt + 700), /loaded: p && p\.loaded/);
assert.match(worker.slice(callbackAt, callbackAt + 700), /total: p && p\.total/);

assert.match(worker, /rdtModelProgressDiagnosticState = \{ key: "", atMs: null \}/);
assert.ok(worker.includes(`const WORKER_VERSION = "${workerVersion}";`));
assert.ok(worker.includes("const cacheErrorMessage = rdtSanitizeWorkerErrorText"));
assert.ok(worker.includes("const safeMessage = rdtSanitizeWorkerErrorText(rawMessage, 360)"));
assert.ok(worker.includes("Language detection failed:"));
assert.ok(!worker.includes("e && e.stack || e.message"));
assert.match(errorDetailsSource, /out\.stack = rdtSanitizeWorkerErrorText\(stack, 360\)/);
assert.ok(worker.includes('err && err.code === "RDT_MODEL_STREAM_INTERRUPTED"'));

assert.match(worker, /index === 0\s*\?\s*rdtRedactDiagnosticText\(value, 360\)\s*:\s*rdtSanitizeDiagnosticValue\(value\)/);
assert.ok(worker.includes("note: rdtSanitizeWorkerErrorText(String(error && error.message || error), 160)"));
assert.ok(worker.includes("sourceError: rdtSanitizeWorkerErrorText(loadErrorMessage, 180)"));
assert.ok(worker.includes("benchmarkFallbackError: rdtSanitizeWorkerErrorText(loadErrorMessage, 320)"));
assert.ok(worker.includes("rdtLastOnnxArtifactCacheCheck.retryError = rdtSanitizeWorkerErrorText(String(retryErr && retryErr.message || retryErr), 500);"));
assert.ok(worker.includes("const safeLastError = rdtSanitizeWorkerErrorText(lastError, 300);"));
assert.ok(worker.includes("error: safeLastError"));
assert.ok(worker.includes('row.error = lastError ? rdtSanitizeWorkerErrorText(lastError, 300) : "download-failed";'));
assert.ok(worker.includes("report.preflight.error = rdtSanitizeWorkerErrorText(String(error && error.message || error), 500);"));
assert.ok(worker.includes("error: rdtSanitizeWorkerErrorText(detail, 260)"));
assert.ok(worker.includes("error: rdtSanitizeWorkerErrorText(String(cpuErr && cpuErr.message || cpuErr), 180)"));
assert.ok(worker.includes("rdtSanitizeWorkerErrorText(String(lowerPowerError && lowerPowerError.message || lowerPowerError), 180)"));
assert.ok(worker.includes("const loadErrorMessage = String(err && err.message || err || \"\");"));
console.log("PASS: worker errors and nested causes are sanitized; stacks remain bounded and redacted.");
console.log("PASS: numeric error details and interrupted-stream error code are preserved.");

const receiverStart = html.indexOf("function recordEasyWhisperDiagnosticEvent(");
const receiverEnd = html.indexOf("\n  function ", receiverStart + 1);
assert.ok(receiverStart >= 0 && receiverEnd > receiverStart);
const receiver = html.slice(receiverStart, receiverEnd);
assert.match(receiver, /loadedBytes:numberOrNull\(rawEvent\.loadedBytes\)/);
assert.match(receiver, /totalBytes:numberOrNull\(rawEvent\.totalBytes\)/);
assert.match(receiver, /slice\(-120\)/);

const expectedWorkerUrl = `worker.js?v=${workerVersion}`;
assert.equal(
  html.split(`new Worker("${expectedWorkerUrl}`).length - 1,
  3,
  "all three app/benchmark worker constructors must use the paired worker version"
);
assert.match(
  html,
  /privacy:\{audioIncluded:false,transcriptIncluded:false,authenticationValuesIncluded:false,completePageUrlIncluded:false,\s*captureDiagnosticsIncluded:true,captureAudioIncluded:false,capturePcmSamplesIncluded:false,captureTranscriptIncluded:false,\s*captureDeviceIdentifiersIncluded:false,captureTrackLabelsIncluded:false\}/,
  "the report must preserve baseline privacy and explicitly exclude audio, PCM samples, transcripts and identifying fields"
);
assert.match(
  html,
  /captureDiagnostics:\{schema:"rdt-capture-events-v1",eventCount:captureEvents.length,maxEvents:120,events:captureEvents,summary:captureEventCounts,\s*privacy:\{rawAudioIncluded:false,pcmSamplesIncluded:false,transcriptIncluded:false,deviceIdentifiersIncluded:false,trackLabelsIncluded:false\}\}/,
  "capture diagnostics must explicitly exclude raw audio, PCM samples, transcripts, device identifiers and track labels"
);
assert.match(
  html,
  /const captureEvents=rdtCaptureDiagEventsRef\.current\.slice\(-120\)/,
  "capture diagnostics export must be bounded to the latest 120 events"
);
assert.match(
  html,
  /rdtCaptureDiagEventsRef\.current\.push\(row\)/,
  "capture events must pass through the sanitized event recorder"
);

// Exercise the isolated benchmark-worker diagnostic receiver.
const benchmarkReceiverStart = html.indexOf("const recordBenchmarkWorkerDiagnostic=(raw={})=>{");
const benchmarkReceiverEnd = html.indexOf("\n    const benchmarkWorkerDiagnosticSnapshot", benchmarkReceiverStart);
assert.ok(benchmarkReceiverStart >= 0 && benchmarkReceiverEnd > benchmarkReceiverStart,
  "benchmark diagnostic receiver must remain identifiable");
const benchmarkDeclaration = html.slice(benchmarkReceiverStart, benchmarkReceiverEnd).trim();
const benchmarkAssignment = "const recordBenchmarkWorkerDiagnostic=";
assert.ok(benchmarkDeclaration.startsWith(benchmarkAssignment));
const benchmarkExpression = benchmarkDeclaration
  .slice(benchmarkAssignment.length)
  .replace(/;$/, "")
  .trim();
const benchmarkState = { startedAt: 0, totalEvents: 0, events: [] };
const makeBenchmarkReceiver = new Function(
  "performance",
  "benchmarkWorkerDiagnostics",
  "runId",
  `return (${benchmarkExpression});`
);
const recordBenchmark = makeBenchmarkReceiver(
  { now: () => 1500 },
  benchmarkState,
  "diagnostic-contract-test"
);
const benchmarkEvent = recordBenchmark({
  stage: "model-download",
  event: "progress",
  asset: "https://models.invalid/encoder?token=benchmark-asset-secret",
  message: "model fetch failed",
  loadedBytes: "128.4",
  totalBytes: "1024"
});
assert.equal(benchmarkEvent.loadedBytes, 128);
assert.equal(benchmarkEvent.totalBytes, 1024);
assert.equal(benchmarkEvent.asset, "[url]");
assert.ok(!JSON.stringify(benchmarkEvent).includes("benchmark-asset-secret"));
const invalidBenchmarkBytes = recordBenchmark({
  stage: "model-download",
  event: "progress",
  loadedBytes: -1,
  totalBytes: "not-a-number"
});
assert.equal(invalidBenchmarkBytes.loadedBytes, null);
assert.equal(invalidBenchmarkBytes.totalBytes, null);
for (let index = 0; index < 125; index++) {
  recordBenchmark({ stage: "bounded-test", event: "sample" });
}
assert.equal(benchmarkState.totalEvents, 127);
assert.equal(benchmarkState.events.length, 120);
assert.equal(benchmarkState.events[119].stage, "bounded-test");
const benchmarkReceiverSource = html.slice(benchmarkReceiverStart, benchmarkReceiverEnd);
assert.match(benchmarkReceiverSource, /loadedBytes:byteCountOrNull\(raw\.loadedBytes\)/);
assert.match(benchmarkReceiverSource, /totalBytes:byteCountOrNull\(raw\.totalBytes\)/);
assert.match(benchmarkReceiverSource, /concat\(\[event\]\)\.slice\(-120\)/);
console.log("PASS: isolated benchmark timeline records finite nonnegative byte counters.");
console.log("PASS: isolated benchmark timeline rejects invalid byte counters and remains bounded to 120 events.");

// Exercise both page-side diagnostic text sanitizers.
const primaryPrivacyStart = html.indexOf("function recordEasyWhisperDiagnosticEvent(");
const primaryPrivacyEnd = html.indexOf("\n  function ", primaryPrivacyStart + 1);
assert.ok(primaryPrivacyStart >= 0 && primaryPrivacyEnd > primaryPrivacyStart);
const primaryPrivacySource = html.slice(primaryPrivacyStart, primaryPrivacyEnd);
function extractPageFunction(name, nextName) {
  const start = html.indexOf(`function ${name}(`);
  const end = html.indexOf(`function ${nextName}(`, start + 1);
  assert.ok(start >= 0 && end > start, `missing page helper ${name}`);
  return html.slice(start, end).trim();
}
const pageStackPositions = new Function(
  `return (${extractPageFunction("rdtProtectStackFramePositions", "rdtRedactFreeformNumericSequences")});`
)();
const pageNumericRedactor = new Function(
  `return (${extractPageFunction("rdtRedactFreeformNumericSequences", "redactEasyWhisperDiagnosticText")});`
)();
const pageTextRedactorSource = extractPageFunction("redactEasyWhisperDiagnosticText", "sanitizeEasyWhisperDiagnosticValue");
const pageTextRedactor = loadFunction(pageTextRedactorSource, {
  name: "rdtProtectStackFramePositions", value: pageStackPositions
}, {
  name: "rdtRedactFreeformNumericSequences", value: pageNumericRedactor
});
function makeReceiverSafeText(receiverSource, label) {
  const block = receiverSource.match(/const safeText=\(value,limit=\d+\)=>\{[\s\S]*?\n\s*\};/);
  if (block) {
    const expression = block[0].slice("const safeText=".length).replace(/;$/, "").trim();
    return new Function(`return (${expression});`)();
  }
  const expression = receiverSource.match(/const safeText=\(value,limit=\d+\)=>[^;]+;/);
  assert.ok(expression, `${label} safeText helper must exist`);
  return loadFunction(expression[0].slice("const safeText=".length).replace(/;$/, "").trim(), {
    name: "redactEasyWhisperDiagnosticText", value: pageTextRedactor
  });
}
const diagnosticSecretFixture = "GET https://diag.invalid/path?token=url-secret Bearer bearer-secret refresh_token=refresh-secret access_token=access-secret token=standalone-secret api_key=api-secret Authorization: Bearer authorization-secret";
for (const [label, receiverSource] of [
  ["primary", primaryPrivacySource],
  ["benchmark", benchmarkReceiverSource]
]) {
  const safeText = makeReceiverSafeText(receiverSource, label);
  const sanitized = safeText(diagnosticSecretFixture, 360);
  const urlMarker = label === "primary" ? "[URL REDACTED]" : "[url]";
  assert.ok(sanitized.includes(urlMarker), `${label}: URL must be redacted`);
  assert.ok(/\[(?:REDACTED|redacted)\]/.test(sanitized), `${label}: redaction marker must exist`);
  for (const secret of [
    "url-secret",
    "bearer-secret",
    "refresh-secret",
    "access-secret",
    "standalone-secret",
    "api-secret",
    "authorization-secret"
  ]) {
    assert.ok(!sanitized.includes(secret), `${label}: leaked ${secret}`);
  }
}
console.log("PASS: primary and benchmark receivers redact URLs, bearer values, refresh/access tokens, authorization values, and API keys.");

console.log("PASS: URL, token, and bearer redaction for worker diagnostic text and asset labels.");
console.log("PASS: finite nonnegative byte counters are serialized without invalid values.");
console.log("PASS: operation-stage start and transition events emit only once per actual change.");
console.log("PASS: model-progress events cover first update, interval, file/status changes, and completion.");
console.log("PASS: main-thread diagnostic timeline retains byte counters and remains bounded to 120 events.");
console.log("PASS: all worker constructors use the bumped cache identity; privacy flags remain intact.");
console.log("RDT_EASYWHISPER_DIAGNOSTICS_CONTRACT=PASS");
// RDT_ORIGIN_POLICY_DIAGNOSTICS_CONTRACT_START
assert.ok(
  html.includes("rdtModelDownloadsBlockedForOrigin(location.origin)"),
  "Run Diagnostics must check origin before creating the decoder probe."
);
assert.ok(
  html.includes("nav.onLine===false || _rdtProbeOriginBlocked)"),
  "The diagnostics skip condition must include untrusted origin."
);
assert.ok(
  html.includes('"skipped-untrusted-origin"'),
  "The diagnostic report must expose the untrusted-origin skip status."
);
assert.ok(
  html.includes("Cached local inference is not disabled."),
  "The diagnostic skip message must distinguish remote gating from cached inference."
);
assert.ok(
  html.indexOf("const _rdtProbeOriginBlocked = rdtModelDownloadsBlockedForOrigin(location.origin);") <
    html.indexOf("probeWorker=new Worker(new URL("),
  "Origin decision must precede decoder-probe worker construction."
);
console.log("PASS: untrusted-origin diagnostic host skip contract");
// RDT_ORIGIN_POLICY_DIAGNOSTICS_CONTRACT_END
