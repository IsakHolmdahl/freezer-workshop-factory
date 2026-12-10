// Tests for home/.config/opencode/plugins/asf-compactions.js.
// Run: node --test harness-configs/asf-opencode/asf_compactions_test.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';

import * as plugin from './home/.config/opencode/plugins/asf-compactions.js';

const { createCompactionState, observe, otlpPayload, metricsUrl } = plugin.AsfCompactions.internals;

const compactionPart = (sessionID, auto) => ({
  type: 'message.part.updated',
  properties: { part: { id: 'p1', messageID: 'm1', sessionID, type: 'compaction', auto } },
});
const compacted = (sessionID) => ({ type: 'session.compacted', properties: { sessionID } });

function counts(state) {
  return Object.fromEntries(state.counts);
}

test('only the plugin is exported (OpenCode calls every export as a plugin)', () => {
  assert.deepEqual(Object.keys(plugin), ['AsfCompactions']);
});

test('counts finished compactions by trigger', () => {
  const state = createCompactionState(0);
  assert.equal(observe(state, compactionPart('s1', true)), false);
  assert.equal(observe(state, compacted('s1')), true);
  observe(state, compactionPart('s2', false));
  observe(state, compactionPart('s2', false)); // part re-emitted: still one compaction
  observe(state, compacted('s2'));
  observe(state, compactionPart('s1', true));
  observe(state, compacted('s1'));
  assert.deepEqual(counts(state), { auto: 2, manual: 1 });
});

test('a compaction whose request was not seen counts as unknown', () => {
  const state = createCompactionState(0);
  observe(state, compacted('s9'));
  assert.deepEqual(counts(state), { auto: 0, manual: 0, unknown: 1 });
});

test('a requested compaction that never finishes is not counted', () => {
  const state = createCompactionState(0);
  observe(state, compactionPart('s1', true));
  assert.deepEqual(counts(state), { auto: 0, manual: 0 });
});

test('ignores unrelated and malformed events', () => {
  const state = createCompactionState(0);
  for (const event of [undefined, {}, { type: 'session.idle', properties: { sessionID: 's1' } },
    { type: 'message.part.updated', properties: { part: { type: 'text', sessionID: 's1' } } }]) {
    assert.equal(observe(state, event), false);
  }
  assert.deepEqual(counts(state), { auto: 0, manual: 0 });
});

test('payload is a cumulative monotonic sum with agent identity on the resource', () => {
  const state = createCompactionState(1_000);
  observe(state, compactionPart('s1', true));
  observe(state, compacted('s1'));
  const payload = otlpPayload(state, { SCION_AGENT_SLUG: 'abc4-api-developer', SCION_PROJECT_ID: 'p' }, 2_000);
  const [rm] = payload.resourceMetrics;
  assert.deepEqual(rm.resource.attributes, [
    { key: 'service.name', value: { stringValue: 'asf-opencode' } },
    { key: 'scion.agent.slug', value: { stringValue: 'abc4-api-developer' } },
    { key: 'scion.project.id', value: { stringValue: 'p' } },
  ]);
  const [metric] = rm.scopeMetrics[0].metrics;
  assert.equal(metric.name, 'asf.opencode.compactions');
  assert.equal(metric.sum.aggregationTemporality, 2);
  assert.equal(metric.sum.isMonotonic, true);
  assert.deepEqual(metric.sum.dataPoints.map((p) => [p.attributes[0].value.stringValue, p.asInt]),
    [['auto', '1'], ['manual', '0']]);
  assert.equal(metric.sum.dataPoints[0].startTimeUnixNano, '1000000000');
  assert.equal(metric.sum.dataPoints[0].timeUnixNano, '2000000000');
});

test('sends to the loopback OTLP/HTTP receiver unless overridden', () => {
  assert.equal(metricsUrl({}), 'http://127.0.0.1:4318/v1/metrics');
  assert.equal(metricsUrl({ SCION_OTEL_HTTP_PORT: '5318' }), 'http://127.0.0.1:5318/v1/metrics');
  assert.equal(metricsUrl({ ASF_COMPACTION_METRICS_URL: 'http://x/v1/metrics' }), 'http://x/v1/metrics');
});

test('plugin is inert outside a Scion agent', async () => {
  const saved = process.env.SCION_AGENT_SLUG;
  delete process.env.SCION_AGENT_SLUG;
  try {
    assert.deepEqual(await plugin.AsfCompactions({}), {});
  } finally {
    if (saved !== undefined) process.env.SCION_AGENT_SLUG = saved;
  }
});
