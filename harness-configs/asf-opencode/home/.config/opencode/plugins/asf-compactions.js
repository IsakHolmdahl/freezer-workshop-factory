// ASF plugin for OpenCode: counts context compactions and exports the count as
// the OTLP metric `asf.opencode.compactions` (Prometheus:
// `asf_opencode_compactions_total{scion_agent_slug, trigger}`).
//
// Scion's hook dialect has no compaction event, so scion-bridge.js (an upstream
// copy) cannot carry it. This plugin sends the metric itself, the same way
// `sciontool hook` sends hook metrics: OTLP to the loopback receiver, with the
// agent identity on the resource. See TELEMETRY.md.
//
// OpenCode bus events used (OpenCode 1.19):
//   message.part.updated  part {type: "compaction", sessionID, auto, overflow}
//                         when a compaction is requested; `auto` tells an
//                         automatic (context full) compaction from /compact.
//   session.compacted     {sessionID} once the compaction succeeded.
//
// Only the plugin is exported: OpenCode calls every exported function of a
// plugin file as a plugin. The helpers hang off it as `internals` for tests.
//
// No OpenTelemetry SDK: the agent home is mounted at start, so a dependency
// would mean an npm install in every new agent for one counter. The payload is
// one cumulative Sum, sent with the built-in fetch.

const EXPORT_INTERVAL_MS = 60_000;
const EXPORT_TIMEOUT_MS = 5_000;
const MAX_PENDING = 1024;

const METRIC_NAME = 'asf.opencode.compactions';

function createCompactionState(nowMs = Date.now()) {
  return {
    startMs: nowMs,
    // Present from the start so every agent reports 0 rather than nothing.
    counts: new Map([['auto', 0], ['manual', 0]]),
    triggerBySession: new Map(),
  };
}

// observe updates the state for one bus event; true when a compaction finished.
function observe(state, event) {
  if (!event || typeof event.type !== 'string') return false;
  if (event.type === 'message.part.updated') {
    const part = event.properties?.part;
    if (part?.type === 'compaction' && part.sessionID) {
      state.triggerBySession.set(part.sessionID, part.auto ? 'auto' : 'manual');
      while (state.triggerBySession.size > MAX_PENDING) {
        state.triggerBySession.delete(state.triggerBySession.keys().next().value);
      }
    }
    return false;
  }
  if (event.type === 'session.compacted') {
    const sessionID = event.properties?.sessionID;
    const trigger = state.triggerBySession.get(sessionID) ?? 'unknown';
    state.triggerBySession.delete(sessionID);
    state.counts.set(trigger, (state.counts.get(trigger) ?? 0) + 1);
    return true;
  }
  return false;
}

function attr(key, value) {
  return { key, value: { stringValue: String(value) } };
}

function nanos(ms) {
  return (BigInt(Math.trunc(ms)) * 1_000_000n).toString();
}

// otlpPayload renders the state as an OTLP/JSON ExportMetricsServiceRequest.
function otlpPayload(state, env, nowMs = Date.now()) {
  const resource = [attr('service.name', 'asf-opencode')];
  for (const [key, name] of [
    ['scion.agent.slug', 'SCION_AGENT_SLUG'],
    ['scion.agent.id', 'SCION_AGENT_ID'],
    ['scion.project.id', 'SCION_PROJECT_ID'],
  ]) {
    if (env[name]) resource.push(attr(key, env[name]));
  }
  const dataPoints = [...state.counts].map(([trigger, count]) => ({
    attributes: [attr('trigger', trigger)],
    startTimeUnixNano: nanos(state.startMs),
    timeUnixNano: nanos(nowMs),
    asInt: String(count),
  }));
  return {
    resourceMetrics: [{
      resource: { attributes: resource },
      scopeMetrics: [{
        scope: { name: 'asf-opencode-compactions' },
        metrics: [{
          name: METRIC_NAME,
          unit: '{compaction}',
          description: 'Context compactions finished by OpenCode, by trigger (auto, manual)',
          // 2 = AGGREGATION_TEMPORALITY_CUMULATIVE
          sum: { aggregationTemporality: 2, isMonotonic: true, dataPoints },
        }],
      }],
    }],
  };
}

function metricsUrl(env) {
  return env.ASF_COMPACTION_METRICS_URL
    || `http://127.0.0.1:${env.SCION_OTEL_HTTP_PORT || 4318}/v1/metrics`;
}

async function exportMetrics(state, env) {
  try {
    await fetch(metricsUrl(env), {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(otlpPayload(state, env)),
      signal: AbortSignal.timeout(EXPORT_TIMEOUT_MS),
    });
  } catch (err) {
    // Best-effort: never break the agent over telemetry.
    if (env.SCION_HOOK_DEBUG) console.error(`[asf-compactions] export: ${err.message}`);
  }
}

export const AsfCompactions = async () => {
  const env = process.env;
  // Outside a Scion agent (or with telemetry off) there is no one to report to.
  if (!env.SCION_AGENT_SLUG || env.SCION_TELEMETRY_ENABLED === 'false') return {};
  const state = createCompactionState();
  exportMetrics(state, env);
  // Re-sent periodically: the collector drops series it has not seen for 5 minutes.
  setInterval(() => exportMetrics(state, env), EXPORT_INTERVAL_MS).unref?.();
  return {
    event: async (input) => {
      if (observe(state, input?.event)) await exportMetrics(state, env);
    },
  };
};

AsfCompactions.internals = { METRIC_NAME, createCompactionState, observe, otlpPayload, metricsUrl };
