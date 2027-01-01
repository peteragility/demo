const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const M = require('../v2-math.js');
// Fixed reviewed examples keep arithmetic expectations independent of daily price updates.
const data = JSON.parse(fs.readFileSync(path.join(__dirname, 'pricing-fixtures.json'), 'utf8'));
const reviewed = JSON.parse(fs.readFileSync(path.join(__dirname, 'pricing-regression-fixtures.json'), 'utf8'));
const published = JSON.parse(fs.readFileSync(path.join(__dirname, '../v2-data.json'), 'utf8'));
const offer = (key, platform = 'databricks') => data.models[key].platforms[platform];
const date = {asOf: '2026-10-02'};
const close = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `Expected ${b}, got ${a}`);
const selected = (cell, label) => cell.variants.find(v => v.label === label).id;

test('Databricks Sonnet 5.5 and Sonnet 5 keep separate published cache charges', () => {
  for (const [version, cached] of [['5.5', 0.1], ['5', 0.2]]) {
    const cell = published.models['anthropic/claude-sonnet-' + version].platforms.databricks;
    close(cell.in, 2); close(cell.out, 10); close(cell.cache_read, cached);
    close(cell.cache_write, 2.5); close(cell.cache_write_1h, 4);
    const regional = cell.variants.find(v => v.comparison_scope === 'regional' && v.service_tier === 'standard');
    close(regional.cache_read, cached * 1.1);
  }
});

test('Alibaba regional offers retain their own scope, rates and checkpoint match', () => {
  const glm = published.models['zai/glm-5.3'].platforms.alicloud;
  const us = glm.variants.find(v => v.endpoint === 'US (Virginia) · US scope');
  assert.ok(us, 'GLM 5.3 US offer is published');
  close(us.in, 1.4); close(us.out, 4.4); close(us.cache_read, 0.28);
  assert.equal(us.comparison_scope, 'geographic');
  for (const platform of ['official', 'alicloud']) {
    const cell = published.models['qwen/qwen3.8-flash'].platforms[platform];
    for (const endpoint of ['Germany (Frankfurt) · EU scope', 'Hong Kong · Hong Kong scope']) {
      const v = cell.variants.find(v => v.endpoint === endpoint);
      assert.ok(v, endpoint);
      close(v.in, 0.15); close(v.out, 0.47);
      assert.equal(v.comparison_scope, 'geographic');
      assert.equal(v.model_match, 'unverified');
      assert.equal(v.cache_read, undefined);
      assert.equal(v.cache_write, undefined);
    }
    assert.equal(cell.endpoints.hk[0], 'in-region');
    close(cell.in, 0.113); close(cell.out, 0.382);
  }
});

test('Grok maker Batch discounts cache hits and the full request at the 200K boundary', () => {
  for (const version of ['4.6', '4.7']) {
    const c = reviewed.models['xai/grok-' + version].platforms.official;
    const batch = c.variants.find(v => v.service_tier === 'batch');
    const short = M.resolveOffer(c, {asOf: '2026-10-21', variantId: batch.id, promptTokens: 199999});
    const long = M.resolveOffer(c, {asOf: '2026-10-21', variantId: batch.id, promptTokens: 200000});
    close(short.in, 1.6); close(short.out, 4.8); close(short.cache_read, 0.4);
    close(long.in, 3.2); close(long.out, 9.6); close(long.cache_read, 0.8);
    assert.equal(short.endpoint, 'Global (api.x.ai)');
    assert.equal(M.cheapest(c, {asOf: '2026-10-21'}).service_tier, 'standard');
  }
});

test('OpenAI 12h writes use each tier and context rate without leaking to other providers', () => {
  close(reviewed.models['openai/gpt-5.6-terra'].platforms.official.cache_write_12h, 5);
  close(reviewed.models['openai/gpt-5.6-luna'].platforms.official.cache_write_12h, 0.5);
  const c = reviewed.models['openai/gpt-6.1-sol'].platforms.official;
  const base = M.calculate(c, {asOf: '2026-10-21', inputM: 1, outputM: 0, writeM: 1, writeTTL: '12h'});
  close(base.total, 5);
  close(M.calculate(c, {asOf: '2026-10-21', inputM: 1, outputM: 0, writeM: 1, writeTTL: '12h', promptTokens: 272001}).total, 10);
  const batch = c.variants.find(v => v.service_tier === 'batch' && v.comparison_scope === 'global');
  close(M.resolveOffer(c, {asOf: '2026-10-21', variantId: batch.id}).cache_write_12h, 2.5);
  const regional = c.variants.find(v => v.service_tier === 'standard' && v.comparison_scope === 'geographic');
  close(M.resolveOffer(c, {asOf: '2026-10-21', variantId: regional.id, promptTokens: 272001}).cache_write_12h, 11);
  const dbx = reviewed.models['openai/gpt-6.1-sol'].platforms.databricks;
  assert.equal(dbx.cache_write_12h, undefined);
  assert.equal(M.calculate(dbx, {asOf: '2026-10-21', inputM: 1, writeM: 1, writeTTL: '12h'}).total, null);
});

test('unpublished maker post-promotion prices and new Databricks checkpoints are not inferred', () => {
  const c = reviewed.models['openai/gpt-5.6-sol'].platforms.official;
  close(M.resolveOffer(c, {asOf: '2026-11-21'}).in, 4);
  assert.equal(c.promotion, undefined);
  assert.equal(M.resolveOffer(c, {asOf: '2026-11-22'}).status, 'unverified');
  assert.equal(M.calculate(c, {asOf: '2026-11-22', inputM: 1}).total, null);
  const dbx = reviewed.models['deepseek/deepseek-v4.1-flash'].platforms.databricks;
  assert.equal(dbx.model_id, 'databricks-deepseek-v4-1-flash');
  assert.equal(M.status(dbx, '2026-11-19'), 'retired');
  assert.ok(dbx.endpoints.ids.some(id => /1017.*price unverified/.test(id)));
});
// A tier by endpoint and service tier, independent of its display label.
const tier = (cell, endpoint, service) => cell.variants.find(v => v.endpoint === endpoint && v.service_tier === service).id;
const priced = (input, output) => ({status: 'priced', in: input, out: output, model_match: 'confirmed', service_tier: 'standard'});

test('Alibaba Flash 1017 retains regional and off-peak billing without a checkpoint comparison', () => {
  const c = reviewed.models['deepseek/deepseek-v4.1-flash'].platforms.alicloud;
  const tiers = c.variants.filter(v => v.model_id === 'deepseek-v4.1-flash-1017');
  assert.equal(tiers.length, 6);
  for (const v of tiers) {
    const singapore = v.endpoint.startsWith('International');
    const offPeak = v.service_tier === 'off-peak';
    // Reviewed USD / million input, output and cached tokens, independent of predecessor rates.
    const expected = singapore ? (offPeak ? [0.15, 0.6, 0.015] : [0.3, 1.2, 0.03]) :
      (offPeak ? [0.141, 0.565, 0.0141] : [0.283, 1.131, 0.0283]);
    const result = M.calculate(c, {asOf: '2026-10-20', variantId: v.id, inputM: 3, outputM: 1, cacheHit: 80});
    close(result.total, 0.6 * expected[0] + expected[1] + 2.4 * expected[2]);
    assert.equal(result.offer.model_id, 'deepseek-v4.1-flash-1017');
    assert.equal(M.comparable(result.offer), false);
  }
  assert.equal(c.pricing_checked_at, '2026-10-04');
  assert.equal(c.variants.filter(v => !v.model_id?.endsWith('-1017')).length, 5);
});

test('Databricks Argon promotion ends after November 30 for every priced tier', () => {
  const c = published.models['google/gemini-4-argon'].platforms.databricks;
  assert.equal(c.status, 'priced');
  for (const v of [c, ...c.variants]) {
    const options = v === c ? {} : {variantId: v.id};
    const before = M.resolveOffer(c, {...options, asOf: '2026-11-30'});
    const after = M.resolveOffer(c, {...options, asOf: '2026-12-01'});
    for (const field of ['in', 'out', 'cache_read']) close(after[field], before[field] * 2);
    assert.equal(v.promotion.ends_on, '2026-11-30');
    assert.equal(after.cache_write, undefined);
  }
  assert.ok(!c.variants.some(v => v.service_tier === 'batch'));
});

test('Databricks Argon availability never supplies unverified rates or a comparison', () => {
  const c = reviewed.models['google/gemini-4-argon'].platforms.databricks;
  assert.equal(c.available, true);
  assert.equal(c.model_id, 'databricks-gemini-4-argon');
  assert.equal(c.status, 'unverified');
  assert.equal(c.pricing_checked_at, null);
  for (const field of ['in', 'out', 'cache_read', 'cache_write', 'cache_write_1h']) {
    assert.equal(c[field], undefined);
  }
  assert.equal(M.comparable(M.cheapest(c, {asOf: '2026-10-17'})), false);
  assert.equal(M.calculate(c, {asOf: '2026-10-17', inputM: 3, outputM: 1}).total, null);
  assert.equal(c.endpoints.hk[0], 'routed');
  assert.equal(c.endpoints.tw[0], 'none');
  assert.ok(c.endpoints.regions.length > 0);
  assert.ok(c.endpoints.regions.every(row => row[1] === 'global'));
});

test('retired Fireworks offers cannot supply a current Azure comparison or estimate', () => {
  const c = reviewed.models['zai/glm-5.2'].platforms.azure_foundry;
  assert.equal(M.status(c, '2026-10-07'), 'priced');
  assert.equal(M.status(c, '2026-10-08'), 'retired');
  assert.equal(M.comparable(M.cheapest(c, {asOf: '2026-10-15'})), false);
  assert.equal(M.calculate(c, {asOf: '2026-10-15', inputM: 3, outputM: 1}).total, null);
  const pro = reviewed.models['deepseek/deepseek-v4-pro'].platforms.azure_foundry;
  assert.equal(M.status(pro, '2026-10-15'), 'priced');
  assert.ok(M.offers(pro, {asOf: '2026-10-15'}).every(o => !o.endpoint.startsWith('FW-DeepSeek-V4-Pro')));
});

test('Gemini 3.8 API storage switches on the published promotion boundary', () => {
  const c = reviewed.models['google/gemini-3.8-flash'].platforms.official;
  const before = M.calculate(c, {asOf: '2026-12-31', inputM: 0, outputM: 0, storedM: 2, storageHours: 10});
  const after = M.calculate(c, {asOf: '2027-01-01', inputM: 0, outputM: 0, storedM: 2, storageHours: 10});
  close(before.total, 10);
  close(after.total, 20);
});

test('monthly cache writes replace uncached input instead of being double-counted', () => {
  const c = offer('moonshot/kimi-k3', 'bedrock');
  const ordinary = M.calculate(c, {...date, inputM: 3, outputM: 1});
  close(ordinary.total, 24);
  const cached = M.calculate(c, {...date, inputM: 3, outputM: 1, cacheHit: 80, writeM: 0.5});
  // 0.1M regular × $3 + 2.4M hits × $0.30 + 0.5M writes × $3.75 + 1M out × $15.
  close(cached.total, 17.895);
  assert.equal(cached.complete, true);
});

test('Kimi K3 Priority stays consistently global or US geo, including cache hits', () => {
  const c = offer('moonshot/kimi-k3', 'bedrock');
  const global = M.calculate(c, {...date, cacheHit: 80, variantId: tier(c, 'Global CRIS', 'priority')});
  const regional = M.calculate(c, {...date, cacheHit: 80, variantId: tier(c, 'US CRIS', 'priority')});
  close(global.total, 30.66);
  close(regional.total, 33.726);
  close(regional.offer.cache_read, 0.5775);
  // Same service tier in a different scope is still like for like: US geo costs 10% more.
  close(M.delta(regional.offer, global.offer).value, 0.1);
});

test('1-hour Anthropic cache writes use their own charge', () => {
  const c = offer('anthropic/claude-sonnet-5.5', 'official');
  const result = M.calculate(c, {...date, cacheHit: 80, writeM: 0.5, writeTTL: '1h'});
  close(result.total, 12.44);
});

test('Gemini cache storage uses million token-hours as an additional cost', () => {
  const c = offer('google/gemini-3.5-flash-lite', 'official');
  const result = M.calculate(c, {...date, cacheHit: 80, storedM: 0.5, storageHours: 48});
  close(result.total, 26.752);
  close(result.parts.find(p => p.label === 'Cache storage').cost, 24);
});

test('unverified cache-write prices produce an incomplete estimate, never a free write', () => {
  // Vertex publishes Grok 4.7's cache reads but no cache-write price.
  const c = offer('xai/grok-4.7', 'gcloud');
  assert.equal(c.endpoints.cache_write, 'not-listed');
  const result = M.calculate(c, {asOf: '2026-10-08', cacheHit: 80, writeM: 0.5});
  assert.equal(result.complete, false);
  assert.equal(result.total, null);
  assert.ok(result.unknown.some(x => /Cache writes/.test(x)));
});

test('a platform without a cache-write charge bills written tokens at the input rate', () => {
  const c = offer('moonshot/kimi-k3');
  assert.equal(c.endpoints.cache_write, 'input-rate');
  const result = M.calculate(c, {asOf: '2026-10-08', cacheHit: 80, writeM: 0.5});
  assert.equal(result.complete, true);
  close(result.parts.find(p => /Cache writes/.test(p.label)).rate, c.in);
});

test('a variant does not inherit a Standard cache-write rate', () => {
  // A synthetic offer: published data now lists the Databricks Priority cache-write rate.
  const c = {status: 'priced', in: 1, out: 2, cache_write: 0.5, model_match: 'confirmed', service_tier: 'standard', comparison_scope: 'global',
    variants: [{id: 'v', label: 'Priority', in: 2, out: 4, service_tier: 'priority', comparison_scope: 'global', model_match: 'confirmed'}]};
  const result = M.calculate(c, {...date, inputM: 1, outputM: 1, writeM: 0.5, variantId: 'v'});
  assert.equal(result.complete, false);
  assert.equal(result.offer.cache_write, undefined);
});

test('context threshold applies to the entire GPT request, including cached input', () => {
  const c = offer('openai/gpt-6.1-sol', 'official');
  close(M.calculate(c, {...date, promptTokens: 272000}).total, 16);
  close(M.calculate(c, {...date, promptTokens: 272001}).total, 27);
  close(M.calculate(c, {...date, promptTokens: 272001, cacheHit: 80, writeM: 0.5}).total, 18.38);
  close(M.calculate(c, {...date, promptTokens: 272001, variantId: tier(c, 'Global (api.openai.com)', 'priority')}).total, 54);
});

test('Gemini Pro uses the strict greater-than-200K context threshold', () => {
  const c = offer('google/gemini-3.1-pro');
  close(M.calculate(c, {...date, promptTokens: 200000}).total, 18);
  close(M.calculate(c, {...date, promptTokens: 200001}).total, 30);
});

test('xAI higher-context billing starts at 200K, while Vertex uses above 200K', () => {
  const direct = offer('xai/grok-4.7', 'official');
  const vertex = offer('xai/grok-4.7', 'gcloud');
  close(M.calculate(direct, {...date, promptTokens: 199999}).total, 12);
  close(M.calculate(direct, {...date, promptTokens: 200000}).total, 24);
  close(M.calculate(vertex, {...date, promptTokens: 200000}).total, 12);
  close(M.calculate(vertex, {...date, promptTokens: 200001}).total, 24);
});

test('future promotion changes apply after the last promotional day', () => {
  const c = offer('google/gemini-3.5-flash-lite');
  close(M.calculate(c, {asOf: '2027-01-31'}).total, 3.4);
  close(M.calculate(c, {asOf: '2027-02-01'}).total, 4.25);
  const flash = offer('google/gemini-3.8-flash');
  close(M.calculate(flash, {asOf: '2026-12-31'}).total, 6);
  close(M.calculate(flash, {asOf: '2027-01-01'}).total, 12);
});

test('a promotion with no verified future variant never extrapolates that tier', () => {
  const c = offer('openai/gpt-5.6-sol', 'official');
  const result = M.calculate(c, {asOf: '2026-11-22', variantId: tier(c, 'Global (api.openai.com)', 'priority')});
  assert.equal(result.complete, false);
  assert.equal(result.offer.status, 'unverified');
});

test('retirement affects Databricks only, starting on the published retirement date', () => {
  const dbx = offer('tml/inkling');
  assert.equal(M.calculate(dbx, {asOf: '2026-10-29'}).complete, true);
  assert.equal(M.calculate(dbx, {asOf: '2026-10-30'}).offer.status, 'retired');
  assert.equal(M.calculate(offer('tml/inkling', 'fireworks'), {asOf: '2026-10-30'}).complete, true);
});

test('customer DBU price scales Databricks and leaves other providers at their own rates', () => {
  close(M.calculate(offer('moonshot/kimi-k3'), {...date, dbuRate: 0.056}).total, 19.2);
  close(M.calculate(offer('moonshot/kimi-k3', 'bedrock'), {...date, dbuRate: 0.056}).total, 24);
});

test('the cheapest price in any region is compared like for like; unconfirmed snapshots are not', () => {
  const pro = M.cheapest(offer('deepseek/deepseek-v4-pro'), date);
  assert.equal(M.cheapest(offer('deepseek/deepseek-v4-pro', 'azure_foundry'), date), null);
  const azure = M.resolveOffer(offer('deepseek/deepseek-v4-pro', 'azure_foundry'), date);
  assert.match(M.delta(azure, pro).reason, /snapshot|checkpoint/);
  // Azure's only GLM 5.2 offer is Data Zone (Fireworks-hosted); Bedrock sells GPT-5.5 in-region only.
  const glm = M.cheapest(offer('zai/glm-5.2', 'azure_foundry'), date);
  close(M.delta(glm, M.cheapest(offer('zai/glm-5.2'), date)).value, (3 * 1.54 + 4.84) / (3 * 1.4 + 4.4) - 1);
  close(M.delta(M.cheapest(offer('openai/gpt-5.5', 'bedrock'), date), M.cheapest(offer('openai/gpt-5.5'), date)).value, 0.1);
  const maverick = M.cheapest(offer('meta/llama-4-maverick', 'bedrock'), date);
  close(M.delta(maverick, M.cheapest(offer('meta/llama-4-maverick'), date)).value, (3 * 0.24 + 0.97) / (3 * 0.5 + 1.5) - 1);
});

test('cheapest uses standard real-time prices only: not Batch, Flex, Priority or off-peak', () => {
  const peak = M.cheapest(offer('deepseek/deepseek-v4-pro', 'official'), date);
  assert.equal(peak.variant_id, undefined);
  close(peak.in, 1.32);
  const cell = offer('deepseek/deepseek-v4-pro', 'alicloud');
  const idle = cell.variants.find(v => v.service_tier === 'off-peak');
  assert.ok(idle.in < cell.in, 'idle-hour rates are listed');
  assert.notEqual(M.cheapest(cell, date).service_tier, 'off-peak');
  const kimi = M.cheapest(offer('moonshot/kimi-k3', 'bedrock'), date);
  close(kimi.in, 3);
  assert.equal(M.cheapest(offer('openai/gpt-6-sol', 'official'), date).service_tier, 'standard');
});

test('a cheaper standard variant becomes the platform price, at the selected blend', () => {
  const cell = {status: 'priced', in: 1, out: 4, model_match: 'confirmed', service_tier: 'standard', tier: 'Global',
    variants: [{id: 'v0', label: 'Input-heavy region', in: 0.5, out: 6, model_match: 'confirmed', service_tier: 'standard'}]};
  assert.equal(M.cheapest(cell, {...date, inputRatio: 10}).tier, 'Input-heavy region');
  assert.equal(M.cheapest(cell, {...date, inputRatio: 1}).tier, 'Global');
});

test('models with no comparable hyperscaler are excluded from parity claims', () => {
  const model = JSON.parse(JSON.stringify(data.models['moonshot/kimi-k3']));
  for (const pl of ['bedrock', 'azure_foundry', 'gcloud']) model.platforms[pl] = {status: 'unavailable'};
  const result = M.summarize([model], date);
  assert.equal(result.noCheaperModels, 0);
  assert.equal(result.comparedModels, 0);
  assert.equal(result.withoutComparison, 1);
  assert.deepEqual(result.gaps, {bedrock: 1, azure_foundry: 1, gcloud: 1});
});

test('a cheaper hyperscaler price in any processing scope counts against parity', () => {
  const model = data.models['openai/gpt-oss-120b'];
  const vertex = M.cheapest(model.platforms.gcloud, date);
  close(M.delta(vertex, M.cheapest(model.platforms.databricks, date)).value, (3 * 0.09 + 0.36) / (3 * 0.15 + 0.6) - 1);
  const result = M.summarize([model], date);
  assert.equal(result.comparedModels, 1);
  assert.equal(result.noCheaperModels, 0);
});

test('OSS parity counts every hyperscaler that undercuts Databricks', () => {
  const oss = [
    {platforms: {databricks: priced(1, 2), bedrock: priced(2, 4), gcloud: priced(0.5, 1)}},
    {platforms: {databricks: priced(1, 2), bedrock: priced(1, 2)}},
    {platforms: {databricks: priced(1, 2), bedrock: {status: 'unavailable'}}}
  ];
  const result = M.summarize(oss, date);
  assert.equal(result.comparedModels, 2);
  assert.equal(result.noCheaperModels, 1);
  assert.equal(result.withoutComparison, 1);
});

test('a cheaper price for an unconfirmed checkpoint keeps a model out of the parity claim', () => {
  const model = JSON.parse(JSON.stringify(data.models['deepseek/deepseek-v4-pro']));
  model.platforms.bedrock = {...model.platforms.azure_foundry, in: 0.5, out: 1, variants: []};
  model.platforms.gcloud = {...model.platforms.databricks, retires_on: undefined, in: 1.32, out: 3.96, dbu_rate_basis: undefined};
  const result = M.summarize([model], date);
  assert.equal(result.comparedModels, 1);
  assert.equal(result.noCheaperModels, 0);
});

test('availability gaps count only models Databricks currently prices', () => {
  const missing = {status: 'unavailable'};
  const models = [
    {platforms: {databricks: priced(1, 2), bedrock: missing, azure_foundry: priced(1, 2), gcloud: missing}},
    {platforms: {databricks: {...priced(1, 2), retires_on: '2026-10-30'}, bedrock: priced(1, 2), azure_foundry: missing, gcloud: missing}},
    {platforms: {databricks: {status: 'unverified'}, bedrock: missing, azure_foundry: missing, gcloud: missing}}
  ];
  assert.deepEqual(M.summarize(models, date).gaps, {bedrock: 1, azure_foundry: 1, gcloud: 2});
  assert.deepEqual(M.summarize(models, {asOf: '2026-10-30'}).gaps, {bedrock: 1, azure_foundry: 0, gcloud: 1});
});

test('expired promotions carry their published list-tier labels', () => {
  assert.equal(M.resolveOffer(offer('google/gemini-3.8-flash'), {asOf: '2026-12-31'}).tier, 'Intro promo (−50%) until 31 Dec 2026');
  assert.equal(M.resolveOffer(offer('google/gemini-3.8-flash'), {asOf: '2027-01-01'}).tier, 'Standard pay-per-token');
  assert.equal(M.resolveOffer(offer('google/gemini-3.8-flash', 'gcloud'), {asOf: '2027-01-01'}).tier, 'Global endpoint');
  assert.equal(M.resolveOffer(offer('google/gemini-3.1-pro'), {asOf: '2027-02-01'}).tier, 'Standard pay-per-token');
  const lite = offer('google/gemini-3.5-flash-lite');
  assert.equal(M.resolveOffer(lite, {asOf: '2027-02-01', variantId: selected(lite, 'Priority (promotion)')}).tier, 'Priority');
});

test('promotional long-context rates do not outlive the promotion', () => {
  const cell = {status: 'priced', in: 1, out: 2, context_threshold: 100, long_context: {in: 2, out: 4},
    promotion: {ends_on: '2026-10-31', after: {in: 1.5, out: 3, tier: 'List'}}};
  assert.equal(M.calculate(cell, {asOf: '2026-11-01', promptTokens: 200}).complete, false);
  close(M.calculate(cell, {asOf: '2026-10-31', promptTokens: 200}).total, 3 * 2 + 4);
});

test('tier cache and long-context rates are the published ones, never inherited from Standard', () => {
  // OpenAI publishes GPT-6 Sol Batch / Flex cache and long-context rates; each tier carries its own.
  const c = offer('openai/gpt-6-sol', 'official');
  const batch = M.resolveOffer(c, {...date, variantId: tier(c, 'Global (api.openai.com)', 'batch')});
  close(batch.cache_read, 0.1);
  close(batch.long_context.in, 2);
  // A derived rate names the rule it follows.
  for (const [key, m] of Object.entries(published.models)) for (const [pl, cell] of Object.entries(m.platforms))
    for (const v of cell.variants || []) if (v.derived) assert.ok(typeof v.derived === 'string' && v.derived.length > 10, key + ' ' + pl + ' ' + v.label);
});

test('Grok 4.6 Bedrock geographic and service tiers use their published cache charges', () => {
  const c = offer('xai/grok-4.6', 'bedrock');
  close(M.calculate(c, {...date, cacheHit: 80, variantId: tier(c, 'Global CRIS', 'priority')}).total, 14.7);
  close(M.calculate(c, {...date, cacheHit: 80, variantId: tier(c, 'Global CRIS', 'flex')}).total, 4.2);
  close(M.calculate(c, {...date, cacheHit: 80, variantId: tier(c, 'US CRIS', 'standard')}).total, 9.24);
});

test('Databricks GPT-6.1 Sol and Grok 4.7 use their own published DBU rates', () => {
  // Published 2026-10-06; until then both stayed unverified rather than copying a predecessor's price.
  const sol = M.resolveOffer(offer('openai/gpt-6.1-sol'), date);
  close(sol.in, 2); close(sol.out, 10); close(sol.cache_write, 2.5);
  close(M.resolveOffer(offer('openai/gpt-6.1-sol'), {...date, promptTokens: 272001}).in, 4);
  close(M.resolveOffer(offer('xai/grok-4.7'), date).in, 2);
  close(M.resolveOffer(offer('xai/grok-4.7'), {asOf: '2027-02-01'}).in, 2.5);
  assert.equal(offer('xai/grok-4.7').pricing_checked_at, '2026-10-06');
});

test('discontinued Fireworks serverless offers carry no per-token price', () => {
  for (const key of ['deepseek/deepseek-v4-pro', 'deepseek/deepseek-v4-flash', 'moonshot/kimi-k2.7']) {
    assert.equal(offer(key, 'fireworks').status, 'dedicated');
    assert.equal(M.calculate(offer(key, 'fireworks'), date).total, null);
  }
});

test('invalid volumes, cache percentages, dates and DBU rates are rejected', () => {
  const c = offer('moonshot/kimi-k3');
  for (const work of [{inputM: -1}, {outputM: Infinity}, {cacheHit: 101}, {inputM: 1, cacheHit: 100, writeM: 0.1}, {dbuRate: 0}, {asOf: '2026-02-30'}]) {
    const result = M.calculate(c, {...date, ...work});
    assert.equal(result.complete, false);
    assert.equal(result.total, null);
  }
});


test('Google DeepSeek V4.1 Flash introduction switches to its own verified list prices', () => {
  const c = reviewed.models['deepseek/deepseek-v4.1-flash'].platforms.gcloud;
  const free = M.calculate(c, {asOf: '2026-10-16', inputM: 3, outputM: 1, cacheHit: 50});
  const paid = M.calculate(c, {asOf: '2026-10-17', inputM: 3, outputM: 1, cacheHit: 50});
  close(free.total, 0);
  close(paid.total, 1.695);
  assert.equal(paid.offer.model_id, 'deepseek-v4.1-flash-maas');
  assert.equal(c.endpoints.cache_write, 'not-listed');
  assert.equal(M.calculate(c, {asOf: '2026-10-17', writeM: 1}).complete, false);
});

test('Fireworks 1017 prices remain separate from original and US-only checkpoints', () => {
  const c = reviewed.models['deepseek/deepseek-v4.1-flash'].platforms.fireworks;
  const rows = c.variants.filter(v => v.endpoint === 'Serverless 1017');
  assert.equal(rows.length, 3);
  const byTier = Object.fromEntries(rows.map(v => [v.tier_label || v.service_tier, v]));
  for (const [tier, rates, id, day] of [
    ['standard', [0.30, 0.006, 1.20], 'accounts/fireworks/models/deepseek-v4p1-flash-1017', '2026-10-19'],
    ['priority', [0.375, 0.0075, 1.50], 'accounts/fireworks/models/deepseek-v4p1-flash-1017', '2026-10-19'],
    ['Ultra-fast (Preview)', [2.40, 0.048, 9.60], 'accounts/fireworks/routers/deepseek-v4p1-flash-1017-ultrafast', '2026-11-04'],
  ]) {
    const row = byTier[tier];
    assert.deepEqual([row.in, row.cache_read, row.out], rates);
    assert.equal(row.model_id, id);
    assert.equal(row.snapshot, 'DeepSeek-V4.1-Flash-1017');
    assert.equal(row.model_match, 'unverified');
    assert.equal(M.comparable(row), false);
    assert.equal(row.pricing_checked_at, day);
  }
  assert.equal(c.snapshot, undefined);
  assert.equal(c.endpoint, 'Serverless');
  assert.equal(c.pricing_checked_at, '2026-10-04');
  assert.equal(c.availability_checked_at, '2026-10-04');
  assert.deepEqual([c.in, c.cache_read, c.out], [0.30, 0.006, 1.20]);
  const us = c.variants.filter(v => v.endpoint === 'US-only serverless');
  assert.equal(us.length, 2);
  assert.ok(us.every(v => !v.snapshot && !v.model_id?.endsWith('-1017')));
  const us1017 = c.variants.filter(v => v.endpoint === 'US-only serverless 1017');
  assert.equal(us1017.length, 2);
  for (const [service, rates] of [['standard', [0.45, 0.009, 1.80]], ['priority', [0.5625, 0.01125, 2.25]]]) {
    const row = us1017.find(v => v.service_tier === service);
    assert.deepEqual([row.in, row.cache_read, row.out], rates);
    assert.equal(row.model_id, 'accounts/fireworks/routers/deepseek-v4p1-flash-1017-us');
    assert.equal(row.comparison_scope, 'geographic');
    assert.equal(row.snapshot, 'DeepSeek-V4.1-Flash-1017');
    assert.equal(M.comparable(row), false);
    const result = M.calculate(c, {asOf: '2026-10-23', inputM: 1, outputM: 1, cacheHit: 50, variantId: row.id});
    close(result.total, rates[0] * 0.5 + rates[1] * 0.5 + rates[2]);
  }
});


test('GPT-6.1 Terra keeps exact platform tiers, context boundary and cache lifetimes', () => {
  const model = published.models['openai/gpt-6.1-terra'];
  assert.ok(model, 'new top-50 model must have its own offers');
  for (const platform of ['official', 'databricks', 'bedrock']) {
    const c = model.platforms[platform];
    const short = M.resolveOffer(c, {asOf:'2026-10-29', promptTokens:272000});
    const long = M.resolveOffer(c, {asOf:'2026-10-29', promptTokens:272001});
    close(short.in, 1); close(short.out, 5); close(short.cache_read, 0.05); close(short.cache_write, 1.25);
    close(long.in, 2); close(long.out, 7.5); close(long.cache_read, 0.1); close(long.cache_write, 2.5);
    assert.equal(c.variants.some(v => v.service_tier === 'batch'), platform === 'official');
    assert.equal('cache_write_12h' in c, platform === 'official');
  }
  const maker = model.platforms.official;
  close(maker.cache_write_12h, 2.5); close(maker.long_context.cache_write_12h, 5);
  const fast = maker.variants.find(v => v.service_tier === 'priority');
  close(fast.in, 2); close(fast.out, 10); close(fast.long_context.out, 15);
  const bedrock = model.platforms.bedrock;
  assert.ok(bedrock.variants.every(v => v.service_tier === 'standard'));
  close(bedrock.variants[0].in, 1.1); close(bedrock.variants[0].long_context.out, 8.25);
  const azure = model.platforms.azure_foundry;
  assert.equal(azure.status, 'priced');
  close(azure.in, 1); close(azure.out, 5); close(azure.cache_read, 0.05); close(azure.cache_write, 1.25); close(azure.cache_write_12h, 2.5);
  close(azure.long_context.in, 2); close(azure.long_context.out, 7.5);
  // Azure's Retail Prices API added 16 meters on 19 Dec 2026 whose SKU names read '61 terra … Flex' at eight times this model's Standard
  // rate; their meter names name GPT-6.3 Astra Standard ('6.3 astra … Std Gl' / '… Std DZ'), and Azure's pricing page lists GPT-6.1 Terra
  // at Standard rates only. From 23 Dec 2026 the Terra card has no Flex tier and the meters sit on the GPT-6.3 Astra card.
  assert.ok(!azure.variants.some(v => v.service_tier === 'flex'), 'the meters that looked like a Terra Flex tier are not shown here');
  assert.match(azure.endpoints.notes.find(([kind]) => kind === 'Flex meters · 23 Dec 2026')[1], /shown on the GPT-6.3 Astra card/);
  const compared = M.resolveOffer(azure, {asOf: '2026-12-23'});
  close(compared.in, 1); close(compared.out, 5);
});

test('Bedrock GPT-5.6 Sol, GPT-6.3 Astra and the Gemini API Argon retirement follow their sources', () => {
  const sol = M.resolveOffer(published.models['openai/gpt-5.6-sol'].platforms.bedrock, {asOf: '2026-12-13'});
  close(sol.in, 5); close(sol.out, 30); close(sol.cache_read, 0.5); close(sol.cache_write, 6.25);
  const astra = published.models['openai/gpt-6.3-astra'];
  for (const platform of ['official', 'bedrock']) {
    const c = astra.platforms[platform];
    const short = M.resolveOffer(c, {asOf: '2026-12-13', promptTokens: 272000});
    const long = M.resolveOffer(c, {asOf: '2026-12-13', promptTokens: 272001});
    close(short.in, 8); close(short.out, 40); close(short.cache_read, 0.4);
    close(long.in, 16); close(long.out, 60);
    assert.ok(!c.variants.some(v => /ultrafast/i.test(v.label)), 'no Ultrafast price is published for GPT-6.3 Astra');
  }
  assert.equal(astra.platforms.databricks.status, 'priced', 'Databricks priced GPT-6.3 Astra on 19 Dec 2026');
  assert.equal(astra.platforms.databricks.model_id, 'system.ai.gpt-6-3-astra');
  close(astra.platforms.databricks.in, 8); close(astra.platforms.databricks.out, 40);
  close(astra.platforms.databricks.cache_read, 0.4); close(astra.platforms.databricks.cache_write, 10);
  close(astra.platforms.databricks.long_context.in, 16); close(astra.platforms.databricks.long_context.out, 60);
  assert.equal(astra.platforms.databricks.available, undefined, 'a priced offer needs no availability flag');
  // Azure's sold-directly region table listed GPT-6.3 Astra for Global Standard and Data Zone Standard on 17 Dec 2026. Its Retail Prices
  // API meters are named '6.3 astra ShortCo Inp Std Gl' etc. while 16 still carry the SKU names '61 terra … Flex' (reviewed 23 Dec 2026):
  // Global Standard $8 / $40 / $0.40 with $10 30-minute and $20 12-hour cache writes, long context $16 / $60 / $0.80 / $20 / $40, and one
  // Data Zone meter set at +10%. The ten '63astra … Fl Gl' Flex meters add no tier: Azure lists no Flex deployment for the model.
  const azure = astra.platforms.azure_foundry;
  assert.equal(azure.status, 'priced');
  assert.equal(azure.model_id, 'gpt-6.3-astra');
  const short = M.resolveOffer(azure, {asOf: '2026-12-23', promptTokens: 272000});
  const long = M.resolveOffer(azure, {asOf: '2026-12-23', promptTokens: 272001});
  close(short.in, 8); close(short.out, 40); close(short.cache_read, 0.4); close(short.cache_write, 10); close(short.cache_write_12h, 20);
  close(long.in, 16); close(long.out, 60); close(long.cache_read, 0.8); close(long.cache_write, 20); close(long.cache_write_12h, 40);
  assert.deepEqual(azure.variants.map(v => v.label), ['Data Zone · Standard']);
  const dz = azure.variants[0];
  close(dz.in, 8.8); close(dz.out, 44); close(dz.cache_read, 0.44); close(dz.cache_write, 11); close(dz.cache_write_12h, 22);
  close(dz.long_context.in, 17.6); close(dz.long_context.out, 66);
  assert.ok(!('cache_write_12h' in dz.long_context), 'no 12-hour long-context Data Zone meter is named for this model');
  assert.equal(dz.comparison_scope, 'geographic');
  assert.match(azure.endpoints.notes.find(([kind]) => kind === 'Flex meters · 23 Dec 2026')[1], /not shown as a tier/);
  const argon = published.models['google/gemini-4-argon'].platforms;
  assert.equal(M.status(argon.official, '2026-12-14'), 'priced');
  assert.equal(M.status(argon.official, '2026-12-15'), 'retired');
  assert.equal(M.status(argon.gcloud, '2026-12-15'), 'priced');
});

test('Gemini 4 Carbon and Argon carry the list rates in force since 1 Dec 2026; Vertex keeps Opus 5.5 cache hits at $0.22 (issue #95)', () => {
  // The introductory rates ($2 / $10 Standard) ended on 30 Nov 2026. Gemini API pricing page and Vertex pricing page, read 23 Dec 2026:
  // Standard $4 / $20 / $0.20, Priority $7.20 / $36 / $0.36, Batch and Flex $2 / $10 / $0.10; Vertex non-global +10%.
  for (const key of ['google/gemini-4-carbon', 'google/gemini-4-argon']) {
    for (const platform of ['official', 'gcloud']) {
      const cell = published.models[key].platforms[platform];
      const by = (label) => cell.variants.find(v => v.label === label);
      const base = M.resolveOffer(cell, {asOf: '2026-12-23'});
      close(base.in, 4); close(base.out, 20); close(base.cache_read, 0.2); assert.equal(base.tier, 'Standard');
      close(by('Global · Priority').in, 7.2); close(by('Global · Priority').out, 36); close(by('Global · Priority').cache_read, 0.36);
      close(by('Global · Batch').in, 2); close(by('Global · Batch').out, 10); close(by('Global · Batch').cache_read, 0.1);
      // The reviewed data holds the list rates themselves: no expired promotion stands in for them.
      assert.equal(cell.in, 4); assert.equal(cell.out, 20); assert.equal(cell.cache_read, 0.2);
      assert.ok(!cell.promotion && cell.variants.every(v => !v.promotion), key + ' ' + platform + ' keeps no expired promotion');
      assert.match(cell.endpoints.notes.find(([kind]) => kind === 'Rates · 23 Dec 2026')[1], /1 Dec 2026/);
    }
    const multi = published.models[key].platforms.gcloud.variants.find(v => v.label === 'US / EU multi-region · Standard');
    close(multi.in, 4.4); close(multi.out, 22); close(multi.cache_read, 0.22);
  }
  assert.equal(published.models['google/gemini-4-argon'].platforms.official.variants.some(v => v.service_tier === 'flex'), true);
  // Vertex's EU Multi-Region tab lists an extra 'Opus 5.5 · Cache Hit · $0.275' row that matches no published Opus 5.5 input price.
  const opus = published.models['anthropic/claude-opus-5.5'].platforms.gcloud;
  const eu = opus.variants.find(v => v.label === 'EU multi-region · Standard');
  close(eu.in, 4.4); close(eu.cache_read, 0.22);
  assert.match(opus.endpoints.notes.find(([kind]) => kind === 'Cache hit row · 23 Dec 2026')[1], /The card keeps \$0\.22/);
});

test('Databricks Gemini 4 Carbon / Hydrogen / Neon are priced and live', () => {
  for (const [key, inp, out] of [
    ['google/gemini-4-carbon', 5, 25],
    ['google/gemini-4-neon', 3.75, 18.75],
    ['google/gemini-4-hydrogen', 1.875, 9.375],
  ]) {
    const dbx = published.models[key].platforms.databricks;
    const res = M.resolveOffer(dbx, {asOf: '2026-12-04'});
    assert.equal(res.status, 'priced', key + ' should be priced on Databricks');
    close(res.in, inp); close(res.out, out);
  }
  assert.equal(published.models['qwen/qwen4-max'].platforms.fireworks.status, 'priced');
  close(published.models['qwen/qwen4-max'].platforms.fireworks.in, 1.5);
  close(M.resolveOffer(published.models['openai/gpt-5.6-sol'].platforms.official, {asOf: '2026-12-04'}).in, 5);
});

test('GLM 5.4 uses its own published Z.ai, Bedrock and Alibaba rates', () => {
  const model = published.models['zai/glm-5.4'];
  assert.ok(model, 'arena top-50 model must have its own offers');
  const maker = M.resolveOffer(model.platforms.official, {asOf: '2026-12-07'});
  close(maker.in, 1.4); close(maker.out, 4.4); close(maker.cache_read, 0.26);
  assert.equal(model.platforms.official.endpoints.cache_write, 'input-rate', 'Z.ai bills new cache tokens at the input rate');
  const bedrock = model.platforms.bedrock;
  assert.equal(bedrock.model_id, 'zai.glm-5.4');
  close(bedrock.in, 1.4); close(bedrock.out, 4.4); close(bedrock.cache_read, 0.26); close(bedrock.cache_write, 1.75);
  for (const v of bedrock.variants) {
    const geo = v.endpoint === 'US CRIS';
    const [inp, out, read, write] = geo ? [1.54, 4.84, 0.286, 1.925] : [1.4, 4.4, 0.26, 1.75];
    const factor = v.service_tier === 'priority' ? 1.75 : 0.5;
    close(v.in, inp * factor); close(v.out, out * factor); close(v.cache_read, read * factor); close(v.cache_write, write * factor);
    assert.equal(v.comparison_scope, geo ? 'geographic' : 'global');
  }
  assert.equal(bedrock.variants.length, 4);
  assert.equal(bedrock.variants.some(v => v.service_tier === 'batch'), false);
  // Azure's Retail Prices API listed Baseten-hosted GLM 5.4 meters on 17 Dec 2026 at Z.ai's list price, Global Standard only.
  assert.equal(model.platforms.gcloud.status, 'unavailable', 'gcloud');
  // Fireworks' serverless pricing table listed GLM 5.4 on 30 Dec 2026 at Z.ai's list price; its model page is dated 16 Dec 2026.
  const fw = M.resolveOffer(model.platforms.fireworks, {asOf: '2026-12-30'});
  assert.equal(model.platforms.fireworks.status, 'priced');
  assert.equal(model.platforms.fireworks.model_id, 'accounts/fireworks/models/glm-5p4');
  close(fw.in, 1.4); close(fw.out, 4.4); close(fw.cache_read, 0.26);
  assert.deepEqual(model.platforms.fireworks.variants.map((v) => v.label), ['Serverless · Priority'], 'one published tier only');
  const fwPriority = model.platforms.fireworks.variants[0];
  close(fwPriority.in, 1.75); close(fwPriority.out, 5.5); close(fwPriority.cache_read, 0.325);
  const azure = model.platforms.azure_foundry;
  assert.equal(azure.status, 'priced');
  close(azure.in, 1.4); close(azure.out, 4.4); close(azure.cache_read, 0.14);
  // Azure's Retail Prices API listed Fireworks-hosted GLM 5.4 meters on 19 Dec 2026 ($1.40 / $4.40 with $0.18 cached input).
  // No Data Zone meter is published, and the catalog lists no model ID for the Fireworks-hosted deployment.
  assert.deepEqual((azure.variants || []).map(v => v.label), ['Global Standard · Fireworks-hosted meters']);
  const fwAzure = azure.variants[0];
  close(fwAzure.in, 1.4); close(fwAzure.out, 4.4); close(fwAzure.cache_read, 0.18);
  assert.equal(fwAzure.service_tier, 'standard'); assert.equal(fwAzure.model_match, 'confirmed');
  assert.equal(M.resolveOffer(azure, {asOf: '2026-12-19'}).cache_read, 0.14, 'the cheaper Baseten-hosted cache read stays the cell price');
  assert.equal(azure.model_id, null, 'no model ID is documented for the Baseten-hosted deployment');
  // Added 12 Dec 2026 from Alibaba's own table and cache guide: below the Z.ai / Bedrock list price, so it is the row's cheapest standard offer.
  const ali = M.resolveOffer(model.platforms.alicloud, {asOf: '2026-12-12'});
  close(ali.in, 1.131); close(ali.out, 3.957); close(ali.cache_read, 0.28275);
  close(ali.cache_read, ali.in * 0.25);
  assert.equal(model.platforms.alicloud.endpoints.cache_write, 'input-rate');
  const singapore = model.platforms.alicloud.variants.find((v) => v.endpoint === 'International (Singapore)');
  close(singapore.in, 1.4); close(singapore.out, 4.4); close(singapore.cache_read, singapore.in * 0.2);
  assert.deepEqual(model.platforms.alicloud.variants.map((v) => v.service_tier), ['standard', 'standard']);
});

test('GLM 5.4 on Databricks is priced at its own DBU-table Standard rates, with no Priority or regional tier', () => {
  // Databricks' pay-per-token table added GLM 5.4 beside 5.2 and 5.3 on 11 Dec 2026: 20.000 / 62.857 / 3.714 DBU at $0.07.
  // Its Priority table still names only GLM-5.2 and 5.3, and the row has no regional-processing marker.
  const model = published.models['zai/glm-5.4'];
  const cell = model.platforms.databricks;
  assert.equal(cell.status, 'priced');
  assert.equal(cell.in, 1.4); assert.equal(cell.out, 4.4); assert.equal(cell.cache_read, 0.26);
  assert.equal(cell.cache_write, undefined, 'no cache-write rate is published for GLM 5.4');
  assert.equal((cell.variants || []).length, 0, 'no Priority or regional-processing tier is published for GLM 5.4');
  assert.equal(cell.model_id, 'databricks-glm-5-4'); assert.equal(cell.dbu_rate_basis, 0.07);
  assert.deepEqual([20.000, 62.857, 3.714].map((dbu) => Math.round(dbu * cell.dbu_rate_basis * 100) / 100), [cell.in, cell.out, cell.cache_read]);
  assert.equal(cell.endpoints.cache_write, 'input-rate', 'a miss bills at the input rate; no write premium is published');
  assert.ok(cell.endpoints.notes.some(([, text]) => text.includes('system.ai.glm-5-4')), 'Unity Gateway service name is listed');
  const baseline = M.calculate(cell, {asOf: '2026-12-12'});
  assert.equal(baseline.complete, true, 'the priced Databricks offer is the delta baseline');
  const ali = M.cheapest(model.platforms.alicloud, {asOf: '2026-12-12'});
  assert.ok(M.delta(ali, baseline.offer).value < -0.1, "Alibaba's Global-scope price is below Databricks");
  const maker = M.cheapest(model.platforms.official, {asOf: '2026-12-12'});
  close(M.delta(maker, baseline.offer).value, 0);
});

test('Inkling 2 Small uses its own Fireworks and Tinker rates and is not the original Inkling', () => {
  const model = published.models['tml/inkling-2-small'];
  assert.ok(model, 'arena top-50 model must have its own offers');
  const fireworks = M.resolveOffer(model.platforms.fireworks, {asOf: '2026-12-11'});
  close(fireworks.in, 0.3); close(fireworks.out, 1); close(fireworks.cache_read, 0.03);
  assert.equal(model.platforms.fireworks.model_id, 'accounts/fireworks/models/inkling-2-small');
  const priority = model.platforms.fireworks.variants.find(v => v.service_tier === 'priority');
  close(priority.in, 0.375); close(priority.out, 1.25); close(priority.cache_read, 0.0375);
  assert.equal(priority.comparison_scope, 'unverified', 'Priority is listed, not compared');
  const tinker = M.resolveOffer(model.platforms.official, {asOf: '2026-12-11'});
  close(tinker.in, 0.3); close(tinker.out, 1); close(tinker.cache_read, 0.03);
  assert.equal(model.platforms.official.model_id, 'thinkingmachines/Inkling-2-Small:peft:262144:serving');
  for (const platform of ['databricks', 'bedrock', 'azure_foundry', 'gcloud', 'alicloud']) {
    assert.equal(model.platforms[platform].status, 'unavailable', platform);
  }
  const original = published.models['tml/inkling'].platforms;
  assert.equal(original.official.status, 'unavailable', 'Tinker no longer lists the original Inkling for serverless inference');
  assert.equal(original.official.in, undefined); assert.equal(original.official.pricing_checked_at, null);
});

test('Muse Ember 1.1 is priced from Vertex partner pricing and leaves its $0 introduction on 16 Dec 2026', () => {
  const cell = published.models['meta/muse-ember-1.1'].platforms.gcloud;
  const volumes = {inputM: 3, outputM: 1, cacheHit: 50};
  for (const asOf of ['2026-12-11', '2026-12-15']) {
    const free = M.calculate(cell, {...volumes, asOf});
    assert.equal(free.complete, true); close(free.total, 0);
  }
  const paid = M.calculate(cell, {...volumes, asOf: '2026-12-16'});
  assert.equal(paid.complete, true); close(paid.total, 1.5 * 0.07 + 1.5 * 0.002 + 0.35);
  assert.equal(cell.context_threshold, undefined, 'one price in both context columns'); assert.equal(cell.long_context, undefined);
  close(published.models['meta/muse-ember'].platforms.gcloud.in, 0.1, 'Muse Ember 1.0 keeps its own rates');
  for (const platform of ['databricks', 'bedrock', 'azure_foundry', 'fireworks', 'alicloud', 'official']) {
    assert.equal(published.models['meta/muse-ember-1.1'].platforms[platform].status, 'unavailable', platform);
  }
});

test('Amazon Ergo 1.0 is offered on Databricks through Unity Gateway, with no inferred price', () => {
  const cell = published.models['amazon/ergo-1.0'].platforms.databricks;
  assert.equal(cell.status, 'unverified'); assert.equal(cell.available, true);
  assert.equal(cell.in, undefined); assert.equal(cell.out, undefined); assert.equal(cell.pricing_checked_at, null);
  assert.equal(cell.model_id, 'databricks-amazon-ergo-1-0');
  assert.ok(cell.endpoints.ids.some(id => id.startsWith('system.ai.amazon-ergo-1-0')), 'Unity Gateway service name is listed');
  assert.ok(cell.endpoints.regions.length >= 3, 'regions come from the official region tables');
  assert.equal(cell.endpoints.notes.some(([kind]) => kind === 'Billing'), false, 'no DBU billing line without a published DBU price');
  close(published.models['amazon/ergo-1.0'].platforms.bedrock.in, 1);
});

test('Qwen4 Max lists Singapore under both Alibaba deployment scopes at unchanged Global rates', () => {
  for (const platform of ['official', 'alicloud']) {
    const cell = published.models['qwen/qwen4-max'].platforms[platform];
    close(cell.in, 1.413); close(cell.out, 4.24);
    const scopes = cell.endpoints.regions.filter(r => r[3].includes('Singapore')).map(r => r[2]);
    assert.deepEqual(scopes, ['International', 'Global'], platform);
    close(cell.variants.find(v => v.endpoint === 'International (Singapore)').in, 1.5);
  }
});

test('Claude Sonnet 5.5 Bedrock residency note and IDs follow the card-derived geo profiles', () => {
  const e = published.models['anthropic/claude-sonnet-5.5'].platforms.bedrock.endpoints;
  const profile = (scope, places) => e.regions.some(r => r[2] === scope && r[3] === places);
  const note = e.notes.find(([kind]) => kind === 'Residency')[1];
  for (const [short, scope, places] of [['jp', 'JP CRIS', 'Tokyo, Osaka'], ['au', 'AU CRIS', 'Sydney, Melbourne']]) {
    const listed = profile(scope, places);
    assert.equal(e.ids.some(id => id.startsWith(short + '.anthropic.claude-sonnet-5-5')), listed, short + ' inference profile');
    assert.equal(note.includes(scope.slice(0, 2) + ' (' + places.replace(', ', '/') + ')'), listed, scope + ' in the residency note');
  }
});

test('Alibaba cards list Singapore under the Global scope for Qwen4 Max, Qwen3.8 Flash and Qwen3.7 Plus', () => {
  for (const [key, inp, out] of [['qwen/qwen4-max', 1.413, 4.24], ['qwen/qwen3.8-flash', 0.113, 0.382], ['qwen/qwen3.7-plus', 0.276, 1.101]]) {
    for (const platform of ['official', 'alicloud']) {
      const cell = published.models[key].platforms[platform];
      close(cell.in, inp); close(cell.out, out);
      const places = cell.endpoints.regions.filter(r => r[2] === 'Global').map(r => r[3]).join(' · ');
      assert.ok(places.includes('Singapore'), key + ' Global scope lists Singapore');
    }
  }
});

test('Gemini 4 maker cards carry the 12 Jan 2027 cache-write notice without pricing a write before then', () => {
  // The Gemini API pricing page announced on or before 12 Dec 2026: cache writes on all Gemini 4 models cost 1.25x input from 12 Jan 2027.
  for (const key of ['google/gemini-4-argon', 'google/gemini-4-carbon', 'google/gemini-4-hydrogen', 'google/gemini-4-neon']) {
    const cell = published.models[key].platforms.official;
    assert.equal(cell.cache_write, undefined, key + ' publishes no cache-write charge before 12 Jan 2027');
    const caching = cell.endpoints.notes.find(([kind]) => kind === 'Caching')[1];
    assert.ok(caching.includes('From 12 Jan 2027, cache writes cost 1.25x'), key + ' notes the dated charge');
  }
});

test('DeepSeek API 1214 checkpoint and MiniMax M3 legacy listing follow their sources (issue #84)', () => {
  // DeepSeek's pricing page, 15 Dec 2026: deepseek-flash is served by DeepSeek-V4.1-Flash-1214; rates are unchanged.
  const ds = published.models['deepseek/deepseek-v4.1-flash'].platforms.official;
  assert.equal(ds.snapshot, 'DeepSeek-V4.1-Flash-1214');
  close(ds.in, 0.3); close(ds.out, 1.2); close(ds.cache_read, 0.006);
  const offPeak = ds.variants.find(v => v.service_tier === 'off-peak');
  close(offPeak.in, 0.15); close(offPeak.out, 0.6); close(offPeak.cache_read, 0.003);
  assert.ok(ds.endpoints.ids.every(id => id.includes('Flash-1214') && !id.includes('1017')));
  // Since 18 Dec 2026 the whole card follows the 1214 checkpoint Arena ranks; Azure and Google list no 1214 offer.
  assert.equal(published.models['deepseek/deepseek-v4.1-flash'].platforms.fireworks.model_id, 'accounts/fireworks/models/deepseek-v4p1-flash-1214');
  for (const platform of ['gcloud', 'azure_foundry']) {
    assert.notEqual(published.models['deepseek/deepseek-v4.1-flash'].platforms[platform]?.snapshot, 'DeepSeek-V4.1-Flash-1214');
    assert.equal(published.models['deepseek/deepseek-v4.1-flash'].platforms[platform].model_match, 'unverified', platform);
  }
  // MiniMax's pricing page, 15 Dec 2026: M3 sits under Legacy Models; Standard and Priority rates are unchanged.
  const mm = published.models['minimax/minimax-m3'].platforms.official;
  assert.match(mm.note, /Legacy Models/);
  close(mm.in, 0.3); close(mm.out, 1.2); close(mm.cache_read, 0.06);
  close(mm.variants.find(v => v.service_tier === 'priority').in, 0.45);
});

test('Kimi K3.1 Pro on Alibaba, Azure Baseten-hosted meters, the Azure rows for GPT-6.3 Astra and GPT-6 Luna, and Argon follow their sources (issue #88)', () => {
  // Alibaba Model Studio's pricing table, 17 Dec 2026: kimi-k3.1-pro per million input / output tokens.
  const ali = published.models['moonshot/kimi-k3.1-pro'].platforms.alicloud;
  close(ali.in, 1.837); close(ali.out, 9.611); close(ali.cache_read, 0.184);
  const byEndpoint = label => ali.variants.find(v => v.label === label);
  const singapore = byEndpoint('International (Singapore) · Standard');
  close(singapore.in, 2); close(singapore.out, 10); close(singapore.cache_read, 0.2);
  const us = byEndpoint('US (Virginia) · US scope · Standard');
  close(us.in, 2); close(us.out, 10);
  assert.equal(us.cache_read, undefined, "the cache guide does not list the model for Virginia's United States scope");
  assert.equal(us.comparison_scope, 'geographic');
  const beijing = byEndpoint('Chinese mainland (Beijing) · Standard');
  close(beijing.in, 1.837); close(beijing.out, 9.611);
  const fast = byEndpoint('International (Singapore) · Fast');
  close(fast.in, 4); close(fast.out, 20); assert.equal(fast.service_tier, 'priority');
  close(byEndpoint('Chinese mainland (Beijing) · Fast').in, 3.674);
  assert.equal(ali.endpoints.cache_write, 'not-listed', 'no model-specific cache-write price is published');
  assert.ok(ali.variants.every(v => v.model_match === 'confirmed'));
  // Azure's region table lists GPT-6.3 Astra for two deployment types; its Retail Prices API meters price both from 23 Dec 2026 (issue #95).
  const astra = published.models['openai/gpt-6.3-astra'].platforms.azure_foundry;
  assert.deepEqual(astra.endpoints.regions.map(r => r[2]).slice(1), ['Data Zone US', 'Data Zone EU', 'Data Zone APAC']);
  assert.equal(astra.status, 'priced');
  close(astra.in, 8); close(astra.out, 40);
  // Azure's Retail Prices API listed a Baseten-hosted Kimi K3.1 Pro meter at Moonshot's list price, beside the Fireworks-hosted rates.
  const azureKimi = published.models['moonshot/kimi-k3.1-pro'].platforms.azure_foundry;
  const baseten = azureKimi.variants.find(v => v.label === 'Global Standard · Baseten-hosted');
  close(baseten.in, 2); close(baseten.out, 10); close(baseten.cache_read, 0.2);
  close(azureKimi.in, 2.5); close(azureKimi.out, 12.5);
  close(azureKimi.variants.find(v => v.endpoint === 'Data Zone US').in, 3);
  assert.ok(!azureKimi.variants.some(v => v.label.includes('Baseten') && v.endpoint === 'Data Zone US'), 'no Data Zone meter is published for the Baseten-hosted model');
  // A second 'USA DZ' meter set appeared on 19 Dec 2026 at the Global rates; its deployment is undocumented, so it is a note only.
  assert.match(azureKimi.endpoints.notes.find(([kind]) => kind === 'USA DZ meters · 19 Dec 2026')[1], /beside the 'US DZ' meters at \$3\.00 \/ \$0\.30 \/ \$15\.00/);
  assert.equal(azureKimi.variants.filter(v => v.endpoint === 'Data Zone US').length, 1, 'the second meter set adds no Data Zone tier');
  close(M.resolveOffer(azureKimi, {asOf: '2026-12-19'}).in, 2.5, 'the card keeps the Fireworks-hosted Global rate as its base offer');
  close(M.cheapest(azureKimi, {asOf: '2026-12-19'}).in, 2, 'the compared Azure price is still the cheaper Baseten-hosted Global rate');
  // GPT-6 Luna's APAC Data Zone is listed without a published Data Zone price; its priced tiers are unchanged.
  const luna = published.models['openai/gpt-6-luna'].platforms.azure_foundry;
  const apac = luna.endpoints.regions.find(r => r[2] === 'Data Zone APAC');
  assert.match(apac[3], /no Data Zone price is published/);
  assert.deepEqual(luna.variants.map(v => v.endpoint), ['Data Zone US', 'Data Zone EU']);
  close(M.resolveOffer(luna, {asOf: '2026-12-17'}).in, 0.1);
  // The Gemini API publishes no Argon price any more; its last list rates still retire on 15 Dec 2026.
  const argon = published.models['google/gemini-4-argon'].platforms.official;
  assert.match(argon.endpoints.notes.find(([kind]) => kind === 'Deprecation')[1], /new projects cannot call gemini-4-argon/);
  // The card's reviewed rates are the list rates in force from 1 Dec 2026, the last ones the page published for Argon (read 16 Dec 2026).
  assert.equal(argon.pricing_checked_at, '2026-12-16');
  assert.equal(argon.in, 4); assert.equal(argon.out, 20); assert.equal(argon.cache_read, 0.2);
  assert.equal(M.status(argon, '2026-12-17'), 'retired');
});

test('MiniMax M4 uses its own published MiniMax API and Fireworks rates (issue #88)', () => {
  // MiniMax's pricing page and model guide, 17 Dec 2026: $0.80 / $3.10 / $0.05 cached; Highspeed $1.60 / $6.20 / $0.10.
  // Fireworks serverless pricing and model page, 17 Dec 2026: the same Standard rates; Priority $1.20 / $0.075 / $4.65.
  const model = published.models['minimax/minimax-m4'];
  assert.ok(model, 'arena top-50 model must have its own offers');
  assert.equal(model.ctx, '1M');
  const maker = M.resolveOffer(model.platforms.official, {asOf: '2026-12-17'});
  close(maker.in, 0.8); close(maker.out, 3.1); close(maker.cache_read, 0.05);
  assert.equal(model.platforms.official.model_id, 'MiniMax-M4');
  const highspeed = model.platforms.official.variants.find(v => v.label === 'MiniMax API · Highspeed');
  close(highspeed.in, 1.6); close(highspeed.out, 6.2); close(highspeed.cache_read, 0.1);
  assert.equal(highspeed.service_tier, 'priority');
  assert.equal(model.platforms.official.endpoints.cache_write, 'not-listed', 'no cache-write price is published for M4');
  const fw = M.resolveOffer(model.platforms.fireworks, {asOf: '2026-12-17'});
  close(fw.in, 0.8); close(fw.out, 3.1); close(fw.cache_read, 0.05);
  assert.equal(model.platforms.fireworks.model_id, 'accounts/fireworks/models/minimax-m4');
  const priority = model.platforms.fireworks.variants.find(v => v.label === 'Serverless · Priority');
  close(priority.in, 1.2); close(priority.out, 4.65); close(priority.cache_read, 0.075);
  assert.ok(!model.platforms.fireworks.variants.some(v => v.service_tier === 'batch'), 'Fireworks lists no batch price for M4');
  for (const platform of ['databricks', 'azure_foundry', 'bedrock', 'gcloud', 'alicloud']) {
    assert.equal(model.platforms[platform].status, 'unavailable', platform);
    assert.equal(model.platforms[platform].availability_checked_at, '2026-12-17', platform + ' was checked on the day of the review');
  }
});

test('MiniMax M4 US Hosting, wider Kimi Fast-endpoint regions and the DeepSeek V4.1 Flash 1214 checkpoint follow their sources (issue #89)', () => {
  // MiniMax's pricing page and model guide, 18 Dec 2026: US Hosting (by partners) runs M4 on api-us.minimax.io, pay-as-you-go only.
  const m4 = published.models['minimax/minimax-m4'].platforms.official;
  const usStandard = m4.variants.find(v => v.label === 'US Hosting (api-us.minimax.io) · Standard');
  const usHighspeed = m4.variants.find(v => v.label === 'US Hosting (api-us.minimax.io) · Highspeed');
  close(usStandard.in, 1.2); close(usStandard.out, 4.65); close(usStandard.cache_read, 0.075);
  close(usHighspeed.in, 2.4); close(usHighspeed.out, 9.3); close(usHighspeed.cache_read, 0.15);
  for (const v of [usStandard, usHighspeed]) {
    assert.equal(v.comparison_scope, 'geographic', 'US Hosting is a US-only offer, not a global price');
    assert.notEqual(v.endpoint, m4.endpoint, 'US Hosting is a separate endpoint, so it reads apart from the default offer');
  }
  assert.equal(usStandard.service_tier, 'standard'); assert.equal(usHighspeed.service_tier, 'priority');
  const maker = M.resolveOffer(m4, {asOf: '2026-12-18'});
  close(maker.in, 0.8); close(maker.out, 3.1); close(maker.cache_read, 0.05);
  assert.ok(m4.endpoints.regions.some(r => r[1] === 'geo' && r[2] === 'US Hosting (api-us.minimax.io)' && r[0] === 'Americas'));

  // Databricks' catalog and region tables, 18–19 Dec 2026: Kimi K3.1 Pro and Pro Fast in every listed region;
  // 1017 Fast in us-east-1 and us-west-2 on 18 Dec, and in the same AWS regions as the 1017 endpoint on 19 Dec.
  const kimi = published.models['moonshot/kimi-k3.1-pro'].platforms.databricks;
  const kimiFast = kimi.variants.find(v => v.tier_label === 'Fast');
  assert.ok(kimiFast, 'Kimi K3.1 Pro keeps its Fast tier');
  assert.equal(kimiFast.label, 'Fast endpoint', 'the Fast endpoint is no longer limited to us-east-1');
  close(kimiFast.in, 4); close(kimiFast.out, 20); close(kimiFast.cache_read, 0.4);
  const deepseek = published.models['deepseek/deepseek-v4.1-flash'].platforms;
  // DeepSeek 1017 Fast is also in those AWS regions; its card follows the 1214 checkpoint, so the fact is in the notes.
  assert.ok(JSON.stringify(deepseek.databricks).includes('the same AWS regions as the 1017 endpoint on 19 Dec 2026) at $0.60 / $2.40 / $0.014'));

  // Arena's board published 15 Dec ranks the 1214 entry at #17; the card follows it (owner's decision of 18 Dec 2026).
  const dbx = deepseek.databricks;
  assert.equal(dbx.status, 'priced'); assert.equal(dbx.available, undefined);
  assert.equal(dbx.model_id, 'databricks-deepseek-v4-1-flash-1214');
  // Databricks' pay-per-token DBU table added "DeepSeek V4.1 Flash (1214)" on 19 Dec 2026: 3.571 / 14.286 / 0.071 DBU at $0.07.
  const dbxNow = M.resolveOffer(dbx, {asOf: '2026-12-19'});
  close(dbxNow.in, 0.25); close(dbxNow.out, 1); close(dbxNow.cache_read, 0.005);
  assert.equal(dbx.cache_write, undefined, 'the table publishes no cache-write rate for 1214');
  assert.equal(dbx.endpoints.cache_write, 'input-rate');
  assert.equal((dbx.variants || []).filter(v => v.label === 'Priority').length, 1, 'the Priority row was absent through 30 Dec 2026 and added on 31 Dec 2026 (issue #106)');
  assert.ok(!JSON.stringify(dbx.variants || []).includes('Regional processing'), 'the 1214 row has no regional-processing marker');
  // Its Fast endpoint (databricks-deepseek-v4-1-flash-1214-fast) has its own DBU row: 7.143 / 28.571 / 0.143.
  const fast1214 = dbx.variants.find(v => v.tier_label === 'Fast');
  assert.equal(fast1214.label, 'Fast endpoint (1214 checkpoint)');
  close(fast1214.in, 0.5); close(fast1214.out, 2); close(fast1214.cache_read, 0.01);
  assert.equal(fast1214.service_tier, 'priority', 'a Fast endpoint is not compared');
  assert.notEqual(fast1214.endpoint, dbx.endpoint, 'the Fast endpoint reads apart from the default offer');
  assert.match(dbx.endpoints.notes.find(([kind]) => kind === 'Fast')[1], /no Databricks region table lists it yet/);
  assert.ok(JSON.stringify(dbx).includes('$0.30 / $1.20 / $0.007 Standard'), 'the 1017 endpoint rates stay in the notes');

  const fw = M.resolveOffer(deepseek.fireworks, {asOf: '2026-12-18'});
  close(fw.in, 0.15); close(fw.out, 0.6); close(fw.cache_read, 0.003);
  assert.equal(deepseek.fireworks.model_id, 'accounts/fireworks/models/deepseek-v4p1-flash-1214');
  assert.equal(deepseek.fireworks.tier, 'Serverless 1214 · Standard');
  // Fireworks' and Alibaba's pages name three checkpoints each, so their cards carry no single snapshot.
  for (const platform of ['fireworks', 'alicloud']) assert.equal(deepseek[platform].snapshot, undefined, platform);
  const byLabel = Object.fromEntries(deepseek.fireworks.variants.map(v => [v.label, v]));
  for (const [label, rates] of [
    ['Serverless 1214 · Priority', [0.1875, 0.75, 0.00375]],
    ['US-only serverless 1214 · Standard', [0.1875, 0.75, 0.00375]],
    ['US-only serverless 1214 · Priority', [0.234375, 0.9375, 0.0046875]],
    ['Serverless 1214 · Flex', [0.075, 0.6, 0]],
    ['Serverless 1214 · Ultra-fast (Preview)', [0.375, 1.5, 0.0075]],
  ]) {
    const v = byLabel[label]; assert.ok(v, label); assert.equal(v.model_match, 'confirmed', label);
    close(v.in, rates[0]); close(v.out, rates[1]); close(v.cache_read, rates[2]);
  }
  for (const v of deepseek.fireworks.variants) {
    if (!v.label.includes('1214')) assert.equal(v.model_match, 'unverified', v.label + ' is another checkpoint');
  }
  assert.equal(byLabel['Serverless 1214 · Flex'].model_id, 'accounts/fireworks/routers/deepseek-v4p1-flash-1214-flex');

  const ali = M.resolveOffer(deepseek.alicloud, {asOf: '2026-12-18'});
  close(ali.in, 0.283); close(ali.out, 1.131);
  assert.equal(deepseek.alicloud.model_id, 'deepseek-v4.1-flash-1214');
  assert.ok(deepseek.alicloud.variants.filter(v => v.model_match === 'confirmed').every(v => v.model_id === 'deepseek-v4.1-flash-1214'));
  // Alibaba's context-cache guide (updated 17 Dec 2026): cached tokens for all three DeepSeek V4.1 Flash model IDs at a fixed price in every region.
  close(ali.cache_read, 0.006);
  const aliVariants = Object.fromEntries(deepseek.alicloud.variants.map(v => [v.label, v]));
  close(aliVariants['Global · Off-peak'].cache_read, 0.003);
  close(aliVariants['International (Singapore) · Standard'].cache_read, 0.006);
  close(aliVariants['Global 1017 · Standard'].cache_read, 0.006);
  close(aliVariants['Global 1017 · Off-peak'].cache_read, 0.003);
});

test('Gemini Helium uses its own Gemini API and Vertex rates; Fireworks names its US-only 1214 router (issue #95)', () => {
  // Gemini API pricing page, 20 Dec 2026: Standard $1.50 / $7.50 / $0.075; Priority $2.70 / $13.50 / $0.135;
  // Batch and Flex $0.75 / $3.75 / $0.0375. Model page: gemini-helium (stable), 1,048,576-token context.
  const model = published.models['google/gemini-helium'];
  assert.ok(model, 'arena top-50 model must have its own offers');
  assert.equal(model.ctx, '1M unified');
  const api = M.resolveOffer(model.platforms.official, {asOf: '2026-12-20'});
  close(api.in, 1.5); close(api.out, 7.5); close(api.cache_read, 0.075);
  assert.equal(model.platforms.official.model_id, 'gemini-helium');
  for (const [label, i, o, c] of [['Global · Priority', 2.7, 13.5, 0.135], ['Global · Batch', 0.75, 3.75, 0.0375], ['Global · Flex', 0.75, 3.75, 0.0375]]) {
    const v = model.platforms.official.variants.find(x => x.label === label);
    close(v.in, i); close(v.out, o); close(v.cache_read, c);
  }
  assert.equal(model.platforms.official.endpoints.cache_write, 'input-rate', 'the Gemini API notice prices cache writes from 12 Jan 2027');
  // Vertex pricing page, 20 Dec 2026: the same Global rates; US multi-region +10%; the EU multi-region is not listed.
  const vertex = M.resolveOffer(model.platforms.gcloud, {asOf: '2026-12-20'});
  close(vertex.in, 1.5); close(vertex.out, 7.5); close(vertex.cache_read, 0.075);
  const us = model.platforms.gcloud.variants.find(v => v.label === 'US multi-region · Standard');
  close(us.in, 1.65); close(us.out, 8.25); close(us.cache_read, 0.0825);
  assert.equal(us.comparison_scope, 'geographic');
  assert.ok(!model.platforms.gcloud.variants.some(v => v.label.includes('EU')), 'Vertex does not list Helium for the EU multi-region');
  assert.equal(model.platforms.gcloud.endpoints.regions.find(r => r[0] === 'Europe')[1], 'none');
  assert.equal(model.platforms.gcloud.endpoints.cache_write, 'not-listed', 'Vertex cache-write prices start 12 Jan 2027');
  // No other compared platform lists it (checked 20 Dec 2026).
  for (const platform of ['azure_foundry', 'bedrock', 'fireworks', 'alicloud']) {
    assert.equal(model.platforms[platform].status, 'unavailable', platform);
    assert.equal(model.platforms[platform].availability_checked_at, '2026-12-20', platform + ' was checked on the day of the review');
  }
  // Databricks' supported-models catalog and proprietary DBU table list Helium from 23 Dec 2026 in Hydrogen's row
  // ("Gemini 4 Hydrogen, 4 Helium* ⌖"): 26.786 / 133.929 / 1.339 DBU at $0.07, Priority 48.214 / 241.071 / 2.411 / 60.268, ⌖ +10%.
  const dbx = model.platforms.databricks;
  assert.equal(dbx.status, 'priced');
  assert.equal(dbx.model_id, 'databricks-gemini-helium');
  close(dbx.in, 1.875); close(dbx.out, 9.375); close(dbx.cache_read, 0.09375);
  assert.equal(dbx.cache_write, undefined, "the Standard cache-write cell's footnote names Hydrogen and Neon only, so none is shown");
  const priority = dbx.variants.find(v => v.label === 'Priority');
  close(priority.in, 3.375); close(priority.out, 16.875); close(priority.cache_read, 0.16875); close(priority.cache_write, 4.21875);
  const regional = dbx.variants.find(v => v.comparison_scope === 'regional');
  close(regional.in, 2.0625); close(regional.out, 10.3125); close(regional.cache_read, 0.103125);
  assert.equal(dbx.pricing_checked_at, '2026-12-23');
  assert.ok(dbx.endpoints.ids.some(id => id.startsWith('system.ai.gemini-helium')), 'the Unity Gateway service name is shown');
  // Fireworks' US-only serverless page lists DeepSeek V4.1 Flash 1214 with its router ID on 20 Dec 2026; rates are unchanged.
  const fw = published.models['deepseek/deepseek-v4.1-flash'].platforms.fireworks;
  const usOnly = fw.variants.filter(v => v.label.startsWith('US-only serverless 1214'));
  assert.equal(usOnly.length, 2);
  for (const v of usOnly) assert.equal(v.model_id, 'accounts/fireworks/routers/deepseek-v4p1-flash-1214-us');
  close(usOnly.find(v => v.service_tier === 'standard').in, 0.1875);
  close(usOnly.find(v => v.service_tier === 'priority').out, 0.9375);
});

test('Claude Opus 5.6 and Claude Sonnet 5.6 carry their own published rates before Arena ranks them (issue #95)', () => {
  // Anthropic pricing page, 22 Dec 2026: Opus 5.6 $4 / $20 / $0.20 cache read / $5 5m write / $8 1h write,
  // Batch $2 / $10, Fast mode $8 / $40; Sonnet 5.6 $2 / $10 / $0.10 / $2.50 / $4, Batch $1 / $5, no Fast mode row.
  // US-only inference (inference_geo) adds 1.1x; cache multipliers stack with the Batch discount.
  for (const [line, inp, out, cached, write5, write1] of [['opus', 4, 20, 0.2, 5, 8], ['sonnet', 2, 10, 0.1, 2.5, 4]]) {
    const key = 'anthropic/claude-' + line + '-5.6';
    const model = published.models[key];
    assert.ok(model, key + ' has reviewed offers for the day Arena ranks it');
    assert.equal(model.ctx, '1M');
    const api = M.resolveOffer(model.platforms.official, {asOf: '2026-12-22'});
    close(api.in, inp); close(api.out, out); close(api.cache_read, cached); close(api.cache_write, write5); close(api.cache_write_1h, write1);
    assert.equal(model.platforms.official.model_id, 'claude-' + line + '-5-6');
    const variant = (label) => model.platforms.official.variants.find(x => x.label === label);
    close(variant('Claude API · global · Batch').in, inp / 2);
    close(variant('US-only inference · Standard').in, inp * 1.1);
    close(variant('US-only inference · Batch').out, out * 0.55);
    assert.equal(Boolean(variant('Claude API · global · Fast')), line === 'opus', 'only Opus 5.6 has a Fast mode price');
    // AWS AmazonBedrockFoundationModels price list 20261221193148: Global CRIS at Anthropic list rates, cross-region +10%, Batch rows for both models.
    const bedrock = M.resolveOffer(model.platforms.bedrock, {asOf: '2026-12-22'});
    close(bedrock.in, inp); close(bedrock.out, out); close(bedrock.cache_read, cached);
    assert.equal(model.platforms.bedrock.model_id, 'anthropic.claude-' + line + '-5-6');
    const geo = model.platforms.bedrock.variants.find(x => x.label === 'Geo CRIS · Standard');
    close(geo.in, inp * 1.1); close(geo.out, out * 1.1);
    const batch = model.platforms.bedrock.variants.find(x => x.label === 'Global CRIS · Batch');
    assert.equal(batch.service_tier, 'batch'); close(batch.in, inp / 2); close(batch.out, out / 2);
    const e = model.platforms.bedrock.endpoints;
    assert.deepEqual(e.tw, ['routed', 'Taipei (ap-east-2) through global cross-region inference only']);
    assert.equal(e.ids.some(id => id.startsWith('in.anthropic.claude-' + line + '-5-6')), line === 'sonnet', 'only Sonnet 5.6 has an India geo profile');
    // Vertex partner pricing page and model pages, 22 Dec 2026: GA, released 21 Dec 2026; Global, US and EU multi-region.
    const vertex = M.resolveOffer(model.platforms.gcloud, {asOf: '2026-12-22'});
    close(vertex.in, inp); close(vertex.out, out); close(vertex.cache_read, cached);
    assert.equal(model.platforms.gcloud.model_id, 'claude-' + line + '-5-6');
    for (const label of ['US multi-region · Standard', 'EU multi-region · Standard', 'US multi-region · Batch', 'EU multi-region · Batch']) {
      assert.ok(model.platforms.gcloud.variants.some(x => x.label === label), label);
    }
    // Azure Foundry bills both at Anthropic list rates. Only Sonnet 5.6 lists the Azure-hosted version with Data Zone Standard.
    const foundry = model.platforms.azure_foundry;
    close(foundry.in, inp); close(foundry.out, out);
    assert.equal(Boolean(foundry.variants.length), line === 'sonnet', 'Data Zone US exists only where version 2 (Hosted on Azure) is listed');
    assert.deepEqual(foundry.endpoints.regions[1], ['Europe', 'global', 'Global Standard', 'Sweden Central']);
    // Fireworks and Alibaba do not list them (checked 22 Dec 2026).
    for (const platform of ['fireworks', 'alicloud']) {
      assert.equal(model.platforms[platform].status, 'unavailable', platform);
      assert.equal(model.platforms[platform].availability_checked_at, '2026-12-22', platform + ' was checked on the day of the review');
    }
    // Databricks lists both from 23 Dec 2026, hosted through Amazon Bedrock and reached through Unity Gateway only. Its
    // proprietary DBU table adds them to the Opus 5.5 and Sonnet 5.5 rows at the same rates, with ⌖ +10% and no Priority row.
    const dbx = model.platforms.databricks;
    assert.equal(dbx.status, 'priced');
    assert.equal(dbx.model_id, 'databricks-claude-' + line + '-5-6');
    close(dbx.in, inp); close(dbx.out, out); close(dbx.cache_read, cached); close(dbx.cache_write, write5); close(dbx.cache_write_1h, write1);
    const regional = dbx.variants.find(v => v.comparison_scope === 'regional');
    close(regional.in, inp * 1.1); close(regional.out, out * 1.1); close(regional.cache_write_1h, write1 * 1.1);
    assert.ok(!dbx.variants.some(v => v.service_tier === 'priority'), 'the table lists no Priority row');
    assert.equal(dbx.pricing_checked_at, '2026-12-23');
  }
  // AWS's GLM 5.3 model card, 23 Dec 2026: Legacy since 16 Dec 2026, end of life 30 Jan 2027, no reasoning summaries.
  const glm = published.models['zai/glm-5.3'].platforms.bedrock.endpoints.notes.find(([kind]) => kind.startsWith('Lifecycle'));
  assert.ok(glm && glm[1].includes('30 Jan 2027') && glm[1].includes('16 Dec 2026'), 'the lifecycle dates are recorded as a dated note');
  // Databricks' retirement table and region pages, 23 Dec 2026: the 1017 checkpoint retires on 19 Feb 2027, 1017 Fast on 22 Jan 2027.
  const retired = published.models['deepseek/deepseek-v4.1-flash'].platforms.databricks.endpoints.notes.find(([kind]) => kind.startsWith('Retirement ·'));
  assert.ok(retired && retired[1].includes('19 Feb 2027') && retired[1].includes('22 Jan 2027'), 'the 1017 retirement dates are recorded as a dated note');
  // Databricks' DBU table marks the Carbon, Hydrogen and Helium rows with its 20% Gemini promotional footnote (ends 31 Jan 2027);
  // the cards keep the listed rates.
  for (const key of ['google/gemini-4-carbon', 'google/gemini-4-hydrogen', 'google/gemini-helium']) {
    const note = published.models[key].platforms.databricks.endpoints.notes.find(([kind]) => kind.startsWith('Promotion ·'));
    assert.ok(note && note[1].includes('20%') && note[1].includes('31 Jan 2027'), key + ' carries the dated promotion note');
  }
  close(published.models['google/gemini-4-carbon'].platforms.databricks.in, 5);
  // Databricks' supported-models page, 22 Dec 2026: Llama 3.3 70B Instruct retires in Europe and Asia Pacific on 31 January 2027.
  const llama = published.models['meta/llama-3.3-70b'].platforms.databricks.endpoints.notes.find(([kind]) => kind === 'Retirement');
  assert.ok(llama && llama[1].includes('31 January 2027'), 'the regional retirement date is recorded as a dated note');
});

test('Kimi K3.2 Flash uses its own published Kimi API and Fireworks rates (issue #106)', () => {
  // Kimi API pricing page and quickstart, 31 Dec 2026: $0.30 / $1.20 / $0.006 cached; cache writes $0.30 (5 min) and $0.60 (1 h).
  // Fireworks serverless pricing and model page, 31 Dec 2026: the same Standard rates; Priority $0.45 / $1.80 / $0.009; no Spot or batch price.
  const model = published.models['moonshot/kimi-k3.2-flash'];
  assert.ok(model, 'arena top-50 model must have its own offers');
  assert.equal(model.ctx, '1M');
  const maker = M.resolveOffer(model.platforms.official, {asOf: '2026-12-31'});
  close(maker.in, 0.3); close(maker.out, 1.2); close(maker.cache_read, 0.006);
  close(maker.cache_write, 0.3); close(maker.cache_write_1h, 0.6);
  assert.equal(model.platforms.official.model_id, 'kimi-k3.2-flash');
  assert.equal(model.platforms.official.endpoints.cache_write, 'priced');
  assert.equal((model.platforms.official.variants || []).length, 0, 'the Kimi API lists no other tier for kimi-k3.2-flash');
  const fw = M.resolveOffer(model.platforms.fireworks, {asOf: '2026-12-31'});
  close(fw.in, 0.3); close(fw.out, 1.2); close(fw.cache_read, 0.006);
  assert.equal(model.platforms.fireworks.model_id, 'accounts/fireworks/models/kimi-k3p2-flash');
  const priority = model.platforms.fireworks.variants.find(v => v.label === 'Serverless · Priority');
  close(priority.in, 0.45); close(priority.out, 1.8); close(priority.cache_read, 0.009);
  // Since 1 Jan 2027 the table lists a Flex row and a Spot price for Kimi K3.2 Flash (issue #108); no batch or US-only price.
  assert.equal(model.platforms.fireworks.variants.length, 2, 'Fireworks lists no batch or US-only price for Kimi K3.2 Flash');
  for (const platform of ['databricks', 'azure_foundry', 'gcloud', 'alicloud']) {
    assert.equal(model.platforms[platform].status, 'unavailable', platform);
    assert.equal(model.platforms[platform].availability_checked_at, '2026-12-31', platform + ' was checked on the day of the review');
  }
});

test('Bedrock lists Kimi K3.2 Flash and Fireworks lists Flex rows for both Kimi models (issue #108)', () => {
  // Bedrock model card, 1 Jan 2027 (model launch date 30 Dec 2026): Global CRIS $0.36 / $1.44 / $0.0072 / $0.54 (30-min cache write),
  // US CRIS $0.396 / $1.584 / $0.00792 / $0.594; Priority 1.75x and Flex 0.5x of the applicable Standard rate.
  const model = published.models['moonshot/kimi-k3.2-flash'];
  const bedrock = M.resolveOffer(model.platforms.bedrock, {asOf: '2027-01-01'});
  assert.equal(bedrock.status, 'priced');
  close(bedrock.in, 0.36); close(bedrock.out, 1.44); close(bedrock.cache_read, 0.0072); close(bedrock.cache_write, 0.54);
  assert.equal(model.platforms.bedrock.model_id, 'moonshotai.kimi-k3.2-flash');
  assert.equal(model.platforms.bedrock.endpoint, 'Global CRIS');
  assert.equal(model.platforms.bedrock.model_match, 'confirmed');
  const byLabel = Object.fromEntries(model.platforms.bedrock.variants.map(v => [v.label, v]));
  for (const [label, rates] of [
    ['US CRIS · Standard', [0.396, 1.584, 0.00792, 0.594]],
    ['Global CRIS · Priority', [0.63, 2.52, 0.0126, 0.945]],
    ['US CRIS · Priority', [0.693, 2.772, 0.01386, 1.0395]],
    ['Global CRIS · Flex', [0.18, 0.72, 0.0036, 0.27]],
    ['US CRIS · Flex', [0.198, 0.792, 0.00396, 0.297]],
  ]) {
    const v = byLabel[label]; assert.ok(v, label);
    close(v.in, rates[0]); close(v.out, rates[1]); close(v.cache_read, rates[2]); close(v.cache_write, rates[3]);
  }
  assert.match(model.platforms.bedrock.endpoints.notes.find(([kind]) => kind === 'Tiers')[1], /price feed did not list the model on 1 Jan 2027/);
  assert.equal(model.platforms.bedrock.endpoints.hk[0], 'none');
  assert.equal(model.platforms.bedrock.endpoints.tw[0], 'routed');

  // Fireworks serverless pricing, 1 Jan 2027: Kimi K3.2 Flash Flex $0.15 / $0.00 / $0.60, cached input free through 31 Jan 2027 then $0.003.
  const flex = model.platforms.fireworks.variants.find(v => v.label === 'Serverless · Flex');
  assert.equal(flex.model_id, 'accounts/fireworks/routers/kimi-k3p2-flash-flex');
  const flexNow = M.resolveOffer(model.platforms.fireworks, {asOf: '2027-01-15', variantId: flex.id});
  close(flexNow.in, 0.15); close(flexNow.out, 0.6); close(flexNow.cache_read, 0);
  assert.equal(flexNow.status, 'priced');
  const flexAfter = M.resolveOffer(model.platforms.fireworks, {asOf: '2027-02-01', variantId: flex.id});
  assert.equal(flexAfter.status, 'priced');
  close(flexAfter.in, 0.15); close(flexAfter.out, 0.6); close(flexAfter.cache_read, 0.003);
  assert.match(model.platforms.fireworks.endpoints.notes.find(([kind]) => kind === 'Spot & Flex · 1 Jan 2027')[1], /Spot costs 50% of Standard \(\$0\.15 \/ \$0\.60, cached input \$0\.003\)/);

  // Kimi K3.1 Pro Flex $1.00 / $0.10 / $5.00; its Spot cell stays "—".
  const pro = published.models['moonshot/kimi-k3.1-pro'].platforms.fireworks;
  const proFlex = pro.variants.find(v => v.label === 'Serverless · Flex');
  close(proFlex.in, 1); close(proFlex.out, 5); close(proFlex.cache_read, 0.1);
  assert.equal(proFlex.model_id, 'accounts/fireworks/routers/kimi-k3p1-pro-flex');
  assert.ok(!pro.variants.some(v => v.service_tier === 'batch' && v.label.includes('Spot')));
  assert.match(pro.endpoints.notes.find(([kind]) => kind === 'Spot & Flex · 1 Jan 2027')[1], /Spot column is not offered for Kimi K3\.1 Pro/);
});

test("Azure's GPT-5.6 Sol promotional rates end on 31 Dec 2026 (issue #108)", () => {
  // Azure Retail Prices API, 1 Jan 2027: rows effective 1 Sep-31 Dec 2026 at $4 / $20 / $0.40 (long context $8 / $30) and rows
  // from 1 Jan 2027 at $5 / $30 / $0.50 / $6.25 cache write (long context $10 / $45 / $1.00 / $12.50), the OpenAI list price.
  const azure = published.models['openai/gpt-5.6-sol'].platforms.azure_foundry;
  const during = M.resolveOffer(azure, {asOf: '2026-12-15'});
  close(during.in, 4); close(during.out, 20); close(during.cache_read, 0.4);
  close(during.long_context.in, 8); close(during.long_context.out, 30);
  const after = M.resolveOffer(azure, {asOf: '2027-01-01'});
  assert.equal(after.status, 'priced');
  close(after.in, 5); close(after.out, 30); close(after.cache_read, 0.5); close(after.cache_write, 6.25);
  close(after.long_context.in, 10); close(after.long_context.out, 45); close(after.long_context.cache_read, 1); close(after.long_context.cache_write, 12.5);
  const official = M.resolveOffer(published.models['openai/gpt-5.6-sol'].platforms.official, {asOf: '2027-01-01'});
  close(official.in, after.in); close(official.out, after.out); close(official.cache_read, after.cache_read);
  const byLabel = Object.fromEntries(azure.variants.map(v => [v.label, v]));
  for (const [label, i, o, cache, write, li, lo] of [
    ['Data Zone US / EU · Standard', 5.5, 33, 0.55, 6.875, 11, 49.5],
    ['Global Standard · Priority', 10, 60, 1.0, 12.5, null, null],
    ['Data Zone US · Priority', 11, 66, 1.1, 13.75, null, null],
    ['Global Standard · Flex', 2.5, 15, 0.25, 3.125, 5, 22.5],
  ]) {
    const v = byLabel[label]; assert.ok(v, label);
    assert.equal(v.promotion.ends_on, '2026-12-31', label);
    const r = M.resolveOffer(azure, {asOf: '2027-01-01', variantId: v.id});
    assert.equal(r.status, 'priced', label);
    close(r.in, i); close(r.out, o); close(r.cache_read, cache); close(r.cache_write, write);
    if (li !== null) { close(r.long_context.in, li); close(r.long_context.out, lo); }
    else assert.equal(r.long_context, undefined, label + ' stays short context only');
  }
});

test('Databricks added a Priority row for DeepSeek V4.1 Flash (1214) and named Gemini Helium in its cache-write footnote (issue #106)', () => {
  // Databricks' OSS DBU table, 31 Dec 2026: Priority Pay Per Token 6.250 / 25.000 / 0.125 DBU for the 1214 checkpoint.
  const dbx = published.models['deepseek/deepseek-v4.1-flash'].platforms.databricks;
  close(dbx.in, 0.25); close(dbx.out, 1); close(dbx.cache_read, 0.005);
  const priority = dbx.variants.find(v => v.label === 'Priority');
  assert.ok(priority, 'the Priority tier is priced from the table');
  close(priority.in, 0.4375); close(priority.out, 1.75); close(priority.cache_read, 0.00875);
  assert.equal(priority.service_tier, 'priority');
  assert.equal(priority.pricing_checked_at, '2026-12-31');
  // Databricks' proprietary DBU table, 31 Dec 2026: the *** footnote names Gemini 4 Hydrogen, Gemini 4 Helium and Gemini 4 Neon; effective 12 Jan 2027.
  const helium = published.models['google/gemini-helium'].platforms.databricks;
  assert.equal(helium.cache_write, undefined, 'Standard cache write is not charged before 12 Jan 2027');
  const note = helium.endpoints.notes.find(([kind]) => kind.startsWith('Cache write ·'));
  assert.ok(note && note[1].includes('12 Jan 2027') && note[1].includes('$2.34375'), 'the cache-write date is recorded as a dated note');
});
