// SPDX-License-Identifier: AGPL-3.0-only
// Behaviour check for a model-manifest.js candidate from claude-runtime-model-minor.mjs.
import assert from "node:assert/strict";
import path from "node:path";
import { pathToFileURL } from "node:url";

const candidate = process.argv[2];
if (!candidate) {
    throw new Error("usage: claude-runtime-model-minor.test.mjs <model-manifest.js candidate>");
}
const manifest = await import(pathToFileURL(path.resolve(candidate)).href + `?t=${Date.now()}`);
const normalize = manifest.normalizeClaudeRuntimeModelId;

// The defect: a minor-versioned id collapsed to its major.
assert.equal(normalize("claude-fable-5-2"), null, "unknown major-minor id keeps the raw id (null), not claude-fable-5");
assert.equal(normalize("claude-fable-5-2[1m]"), null);
assert.equal(normalize("anthropic/claude-fable-5-1"), "claude-fable-5-1");
assert.equal(normalize("us.anthropic.claude-opus-5-5-v1:0"), "claude-opus-5-5");

// Unchanged: manifest ids, major-only ids, dated and Bedrock-dated spellings.
assert.equal(normalize("claude-fable-5"), "claude-fable-5");
assert.equal(normalize("claude-opus-5-5"), "claude-opus-5-5");
assert.equal(normalize("claude-sonnet-5[1m]"), "claude-sonnet-5[1m]");
assert.equal(normalize("claude-haiku-4-5-20251001"), "claude-haiku-4-5");
assert.equal(normalize("us.anthropic.claude-opus-5-20260101-v1:0"), "claude-opus-5");
assert.equal(normalize("glm-5"), null);
assert.equal(normalize(""), null);
console.log("claude runtime model minor: minor-versioned ids no longer collapse to their major");
