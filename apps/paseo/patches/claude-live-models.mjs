// SPDX-License-Identifier: AGPL-3.0-only
//
// claude-live-models — let the Claude picker learn new models from Anthropic, the
// way the Codex picker learns from `model/list` and the agy picker from `agy models`.
//
// Target: @getpaseo/server .../agent/providers/claude/models.js
//         (getClaudeModelsWithSettings). This edits paseo's own bundle and is
//         therefore a derivative work of paseo — AGPL-3.0-only, see README.md.
//
// Why: the Claude catalog is the pinned CLAUDE_MODEL_MANIFEST, so a model released
//      after the Paseo build (Fable 5.2, 2026-11) never reaches the picker until
//      someone edits the manifest by hand. Anthropic's GET /v1/models lists what
//      the signed-in account can use. Each model that is newer than every manifest
//      entry of its line (fable, opus, sonnet, haiku) joins the top of the picker,
//      with the effort levels and context window that /v1/models reports. Older
//      ids the manifest dropped on purpose stay dropped.
//
// Credentials: only the claude.ai OAuth token Claude Code keeps in
//      <claude config dir>/.credentials.json — an Anthropic credential by construction.
//      ANTHROPIC_API_KEY is never read: it may belong to a compatible endpoint set by
//      ANTHROPIC_BASE_URL (env or settings.json). No login, or the request fails
//      (offline, 5 s timeout, non-2xx) → the manifest alone, as before.
//
// Contract: argv[2] = manifest|models, argv[3] = target. One stdout line + exit code:
//   manifest  model-manifest.js: export buildThinkingOptions, so discovered models
//             get exactly the thinking options manifest models get.
//   models    models.js: merge /v1/models into getClaudeModelsWithSettings.
//             Imports buildThinkingOptions — apply `manifest` first.
//   exit 10 = already patched -> skip
//   exit 20 = anchor missing (upstream drift) -> write nothing, skip
//   exit  0 = candidate written to <target>.paseo-new.mjs
//   exit  1 = usage / IO error
import fs from "node:fs";

const mode = process.argv[2];
const F = process.argv[3];
if (!F || !["manifest", "models"].includes(mode)) {
    console.error("usage: claude-live-models.mjs <manifest|models> <target.js>");
    process.exit(1);
}

const SENTINEL = "[stationdesk-claude-live-models]";
let src;
try { src = fs.readFileSync(F, "utf8"); }
catch (err) { console.error("read failed: " + String(err)); process.exit(1); }
const write = (out, line) => {
    try { fs.writeFileSync(F + ".paseo-new.mjs", out); }
    catch (err) { console.error("tmp write failed: " + String(err)); process.exit(1); }
    console.log(line);
    process.exit(0);
};

if (mode === "manifest") {
    const EXPORTED = "export function buildThinkingOptions(effortLevels, supportsThinkingDisabled) {";
    if (src.includes(EXPORTED)) { console.log("ALREADY"); process.exit(10); }
    const LOCAL = "\nfunction buildThinkingOptions(effortLevels, supportsThinkingDisabled) {";
    if (!src.includes(LOCAL)) { console.error("SKIP: buildThinkingOptions anchor missing"); process.exit(20); }
    write(src.replace(LOCAL, `\n// ${SENTINEL} exported for models discovered from /v1/models.\n` + EXPORTED), "CLAUDE MANIFEST EXPORT");
}

if (src.includes(SENTINEL)) { console.log("ALREADY"); process.exit(10); }
const OLD_IMPORT = "import { getClaudeCustomModelThinkingOptions, getClaudeManifestModels,";
const NEW_IMPORT = "import { CLAUDE_DEFAULT_THINKING_OPTION_ID, buildThinkingOptions, getClaudeCustomModelThinkingOptions, getClaudeManifestModels,";
if (!src.includes(OLD_IMPORT)) { console.error("SKIP: model-manifest import anchor missing"); process.exit(20); }
src = src.replace(OLD_IMPORT, NEW_IMPORT);

const OLD_CALL = "    const hardcodedModels = getClaudeModels(claudeCodeVersion);\n";
const NEW_CALL = [
    `    // ${SENTINEL} models released after the pinned manifest come from /v1/models.`,
    "    const hardcodedModels = withClaudeLiveModels(getClaudeModels(claudeCodeVersion), await readClaudeLiveModels(logger, configDir));",
    "",
].join("\n");
if (!src.includes("export async function getClaudeModelsWithSettings(logger, configDir, claudeCodeVersion) {\n" + OLD_CALL)) {
    console.error("SKIP: getClaudeModelsWithSettings anchor missing");
    process.exit(20);
}
for (const needed of ["import * as fs from \"node:fs/promises\";", "import * as path from \"node:path\";", "function resolveClaudeConfigDir(configDir) {"]) {
    if (!src.includes(needed)) { console.error(`SKIP: ${needed} missing`); process.exit(20); }
}

const HELPERS = `
// ${SENTINEL} Anthropic's /v1/models says which Claude models exist for this account.
// A model newer than every manifest entry of its line joins the picker; the rest
// of the manifest (and what it deliberately pruned) is unchanged.
const CLAUDE_LIVE_MODELS_URL = "https://api.anthropic.com/v1/models?limit=100";
const CLAUDE_LIVE_EFFORT_LEVELS = ["low", "medium", "high", "xhigh", "max"];
async function readClaudeLiveModels(logger, configDir) {
    // Only Claude Code's own claude.ai login is used. It is an Anthropic credential by
    // construction; an API key from the environment may belong to a compatible endpoint
    // (ANTHROPIC_BASE_URL in env or settings.json) and must never be sent here.
    let token;
    try {
        const credentials = JSON.parse(await fs.readFile(path.join(resolveClaudeConfigDir(configDir), ".credentials.json"), "utf8"));
        token = credentials?.claudeAiOauth?.accessToken;
    }
    catch (error) {
        logger.debug({ err: error }, "No Claude login for live model discovery");
        return [];
    }
    if (typeof token !== "string" || token.length === 0) {
        return [];
    }
    const headers = {
        "anthropic-version": "2023-06-01",
        "anthropic-beta": "oauth-2025-04-20",
        authorization: \`Bearer \${token}\`,
    };
    try {
        const response = await fetch(CLAUDE_LIVE_MODELS_URL, { headers, signal: AbortSignal.timeout(5000) });
        if (!response.ok) {
            logger.debug({ status: response.status }, "Claude live model discovery failed");
            return [];
        }
        const body = await response.json();
        return Array.isArray(body?.data) ? body.data : [];
    }
    catch (error) {
        logger.debug({ err: error }, "Claude live model discovery failed");
        return [];
    }
}
// "claude-fable-5-2" -> { line: "fable", version: [5, 2] }. Dated snapshots and
// "[1m]" variants are not lines of their own and parse to null.
function parseClaudeLineVersion(id) {
    const match = typeof id === "string" ? /^claude-([a-z]+)-(\\d+)(?:-(\\d{1,2}))?$/.exec(id) : null;
    return match ? { line: match[1], version: [Number(match[2]), Number(match[3] ?? 0)] } : null;
}
function compareClaudeLineVersion(left, right) {
    return left[0] - right[0] || left[1] - right[1];
}
export function withClaudeLiveModels(models, liveModels) {
    const newestKnown = new Map();
    for (const model of models) {
        const parsed = parseClaudeLineVersion(model.id);
        const known = parsed && newestKnown.get(parsed.line);
        if (parsed && (!known || compareClaudeLineVersion(parsed.version, known) > 0)) {
            newestKnown.set(parsed.line, parsed.version);
        }
    }
    const added = [];
    const addedLines = new Set();
    for (const entry of liveModels) {
        const parsed = parseClaudeLineVersion(entry?.id);
        if (!parsed || (entry.lifecycle !== undefined && entry.lifecycle !== "active")) {
            continue;
        }
        if (models.some((model) => model.id === entry.id) || added.some((model) => model.id === entry.id)) {
            continue;
        }
        const known = newestKnown.get(parsed.line);
        // A line the manifest never carried gets only its newest model (/v1/models lists newest first).
        if (known ? compareClaudeLineVersion(parsed.version, known) <= 0 : addedLines.has(parsed.line)) {
            continue;
        }
        added.push(claudeLiveModelDefinition(entry));
        addedLines.add(parsed.line);
    }
    return [...added, ...models];
}
function claudeLiveModelDefinition(entry) {
    const label = String(entry.display_name || entry.id).replace(/^Claude\\s+/, "");
    const definition = { provider: "claude", id: entry.id, label, description: \`\${label} · Latest release\` };
    if (Number.isFinite(entry.max_input_tokens)) {
        definition.contextWindowMaxTokens = entry.max_input_tokens;
    }
    const effort = entry.capabilities?.effort;
    const levels = CLAUDE_LIVE_EFFORT_LEVELS.filter((level) => effort?.[level]?.supported === true);
    if (levels.length > 0) {
        // Same builder as manifest models; thinking-off is not offered until measured.
        definition.thinkingOptions = buildThinkingOptions(levels, false);
        definition.defaultThinkingOptionId = CLAUDE_DEFAULT_THINKING_OPTION_ID;
    }
    return definition;
}
`;

write(src.replace(OLD_CALL, NEW_CALL) + HELPERS, "CLAUDE LIVE MODELS");
