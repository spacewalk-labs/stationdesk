// SPDX-License-Identifier: AGPL-3.0-only
// Behaviour check for a candidate models.js produced by claude-live-models.mjs.
// argv[2] = candidate (must sit next to the real model-manifest.js it imports).
import assert from "node:assert/strict";
import path from "node:path";
import { pathToFileURL } from "node:url";

const candidate = process.argv[2];
if (!candidate) {
    throw new Error("usage: claude-live-models.test.mjs <models.js candidate>");
}
const models = await import(pathToFileURL(path.resolve(candidate)).href + `?t=${Date.now()}`);

const manifest = [
    { provider: "claude", id: "claude-opus-5-5", label: "Opus 5.5" },
    { provider: "claude", id: "claude-fable-5-1", label: "Fable 5.1" },
    { provider: "claude", id: "claude-opus-4-8[1m]", label: "Opus 4.8 1M" },
    { provider: "claude", id: "claude-sonnet-5-5", label: "Sonnet 5.5" },
    { provider: "claude", id: "claude-haiku-4-5", label: "Haiku 4.5" },
];
const effort = { supported: true, low: { supported: true }, medium: { supported: true }, high: { supported: true }, xhigh: { supported: true }, max: { supported: true } };
// Shape and order as GET /v1/models returned them on 2026-11-14 (newest first).
const live = [
    { id: "claude-fable-5-2", display_name: "Claude Fable 5.2", max_input_tokens: 1000000, capabilities: { effort }, lifecycle: "active" },
    { id: "claude-haiku-5-5", display_name: "Claude Haiku 5.5", max_input_tokens: 200000, capabilities: {}, lifecycle: "active" },
    { id: "claude-sonnet-5-5", display_name: "Claude Sonnet 5.5" },
    { id: "claude-opus-5-5", display_name: "Claude Opus 5.5" },
    { id: "claude-fable-5-1", display_name: "Claude Fable 5.1" },
    { id: "claude-opus-4-7", display_name: "Claude Opus 4.7" },
    { id: "claude-haiku-4-5-20251001", display_name: "Claude Haiku 4.5" },
    { id: "claude-mist-1", display_name: "Claude Mist 1" },
    { id: "claude-mist-0-9", display_name: "Claude Mist 0.9" },
    { id: "claude-opus-6", display_name: "Claude Opus 6", lifecycle: "deprecated" },
];

const merged = models.withClaudeLiveModels(manifest, live);
assert.deepEqual(merged.map((model) => model.id), [
    "claude-fable-5-2", "claude-haiku-5-5", "claude-mist-1",
    ...manifest.map((model) => model.id),
], "only models newer than their manifest line (or the newest of a new line) are added, on top");

const fable = merged[0];
assert.equal(fable.label, "Fable 5.2");
assert.equal(fable.description, "Fable 5.2 · Latest release");
assert.equal(fable.contextWindowMaxTokens, 1000000);
assert.equal(fable.isDefault, undefined, "a discovered model never becomes the default");
assert.deepEqual(fable.thinkingOptions.map((option) => option.id), ["low", "medium", "high", "xhigh", "max", "ultracode"]);
assert.equal(fable.defaultThinkingOptionId, "high");
assert.equal(merged[1].thinkingOptions, undefined, "no effort capability -> no invented thinking options");

assert.deepEqual(models.withClaudeLiveModels(manifest, []), manifest, "no live data -> manifest unchanged");
assert.equal(manifest.length, 5, "manifest input is not mutated");

// No claude.ai login -> no request, manifest only — even with an API key and a
// compatible endpoint configured (that key is never sent to Anthropic).
const savedKey = process.env.ANTHROPIC_API_KEY;
delete process.env.ANTHROPIC_API_KEY;
const savedFetch = globalThis.fetch;
globalThis.fetch = () => { throw new Error("fetch must not run without credentials"); };
const logger = { debug() {}, warn() {} };
const offline = await models.getClaudeModelsWithSettings(logger, "/nonexistent-claude-config-dir");
assert.ok(offline.length > 0 && offline.every((model) => !model.id.startsWith("claude-mist")));
const savedBase = process.env.ANTHROPIC_BASE_URL;
process.env.ANTHROPIC_API_KEY = "test-third-party-key";
process.env.ANTHROPIC_BASE_URL = "https://compatible.example";
const viaBase = await models.getClaudeModelsWithSettings(logger, "/nonexistent-claude-config-dir");
assert.ok(viaBase.length > 0 && viaBase.every((model) => !model.id.startsWith("claude-mist")));
if (savedBase === undefined) delete process.env.ANTHROPIC_BASE_URL; else process.env.ANTHROPIC_BASE_URL = savedBase;
delete process.env.ANTHROPIC_API_KEY;
globalThis.fetch = savedFetch;
if (savedKey !== undefined) process.env.ANTHROPIC_API_KEY = savedKey;

console.log("claude live models: newer-than-manifest discovery, capabilities, offline and custom-endpoint fallback passed");
