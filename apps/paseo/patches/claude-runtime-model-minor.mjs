// SPDX-License-Identifier: AGPL-3.0-only
//
// claude-runtime-model-minor — a minor version is part of a Claude model id.
//
// Target: @getpaseo/server .../agent/providers/claude/model-manifest.js
//         (normalizeClaudeRuntimeModelId). This edits paseo's own bundle and is
//         therefore a derivative work of paseo — AGPL-3.0-only, see README.md.
//
// Why: the runtime normalizer tries an unanchored "claude-<line>-<major>" match
//      before "claude-<line>-<major>-<minor>". So "claude-fable-5-2" (not in the
//      manifest) and "anthropic/claude-fable-5-1" (in it) both became
//      "claude-fable-5". The result is stored as the session's lastOptionsModel on
//      SDK init, so a Fable 5.2 session was recorded — and shown — as Fable 5.
//      Fix: when the id carries a minor (1-2 digits, so a Bedrock date such as
//      "claude-opus-5-20260101" is still a major-only id), resolve it as
//      major-minor only. A major-minor id the manifest does not know returns null,
//      which every caller already treats as "keep the raw id".
//
// Contract: argv[2] = target model-manifest.js. One stdout line + exit code:
//   exit 10 = already patched (sentinel) -> skip
//   exit 20 = anchor missing (upstream drift) -> write nothing, skip
//   exit  0 = candidate written to <target>.paseo-new.mjs
//   exit  1 = usage / IO error
import fs from "node:fs";

const F = process.argv[2];
if (!F) { console.error("usage: claude-runtime-model-minor.mjs <model-manifest.js>"); process.exit(1); }

const SENTINEL = "[stationdesk-claude-runtime-model-minor]";
let src;
try { src = fs.readFileSync(F, "utf8"); }
catch (err) { console.error("read failed: " + String(err)); process.exit(1); }
if (src.includes(SENTINEL)) { console.log("ALREADY"); process.exit(10); }

const lines = (...value) => value.join("\n");
const OLD = lines(
    "    const singleSegmentMatch = trimmed.match(/claude[-_ ](fable|opus|sonnet|haiku)[-_ ]+(\\d+)(\\[1m\\])?/i);",
    "    if (singleSegmentMatch) {",
    "        const normalizedModelId = normalizeSingleSegmentClaudeModelId(singleSegmentMatch[1], singleSegmentMatch[2], trimmed.toLowerCase().includes(\"[1m]\"));",
    "        if (normalizedModelId) {",
    "            return normalizedModelId;",
    "        }",
    "    }",
    "    const runtimeMatch = trimmed.match(/claude[-_ ](fable|opus|sonnet|haiku)[-_ ]+(\\d+)[-.](\\d+)(\\[1m\\])?/i);",
    "    if (!runtimeMatch) {",
    "        return null;",
    "    }",
    "    return normalizeMajorMinorClaudeModelId(runtimeMatch[1], runtimeMatch[2], runtimeMatch[3], trimmed.toLowerCase().includes(\"[1m]\"));",
    "}",
);
const NEW = lines(
    `    // ${SENTINEL} a minor version is part of the id: never fall back to the major.`,
    "    const runtimeMatch = trimmed.match(/claude[-_ ](fable|opus|sonnet|haiku)[-_ ]+(\\d+)[-.](\\d{1,2})(?!\\d)(\\[1m\\])?/i);",
    "    if (runtimeMatch) {",
    "        return normalizeMajorMinorClaudeModelId(runtimeMatch[1], runtimeMatch[2], runtimeMatch[3], trimmed.toLowerCase().includes(\"[1m]\"));",
    "    }",
    "    const singleSegmentMatch = trimmed.match(/claude[-_ ](fable|opus|sonnet|haiku)[-_ ]+(\\d+)(\\[1m\\])?/i);",
    "    if (!singleSegmentMatch) {",
    "        return null;",
    "    }",
    "    return normalizeSingleSegmentClaudeModelId(singleSegmentMatch[1], singleSegmentMatch[2], trimmed.toLowerCase().includes(\"[1m]\"));",
    "}",
);
if (src.split(OLD).length !== 2) { console.error("SKIP: normalizeClaudeRuntimeModelId anchor missing"); process.exit(20); }

try { fs.writeFileSync(F + ".paseo-new.mjs", src.replace(OLD, NEW)); }
catch (err) { console.error("tmp write failed: " + String(err)); process.exit(1); }
console.log("CLAUDE RUNTIME MODEL MINOR");
