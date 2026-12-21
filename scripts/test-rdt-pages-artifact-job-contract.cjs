"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const workflow = fs.readFileSync(
  path.resolve(__dirname, "../.github/workflows/rdt-voice-pages.yml"),
  "utf8"
);

const buildStart = workflow.indexOf("\n  build:\n");
const deployStart = workflow.indexOf("\n  deploy:\n");

assert.ok(buildStart > 0, "Separate build job must exist.");
assert.ok(deployStart > buildStart, "Deploy job must follow build job.");

const build = workflow.slice(buildStart, deployStart);
const deploy = workflow.slice(deployStart);

assert.ok(build.includes("    needs: validate\n"));
assert.ok(build.includes("uses: actions/configure-pages@v6"));
assert.ok(build.includes("uses: actions/upload-pages-artifact@v5"));
assert.ok(build.includes(
  'run: node scripts/stage-rdt-voice-pages.cjs site "$RUNNER_TEMP/rdt-voice-pages-artifact"'
));
assert.ok(build.includes("uses: actions/setup-node@v7"));
assert.ok(build.includes(
  "          path: ${{ runner.temp }}/rdt-voice-pages-artifact"
));
assert.ok(!build.includes("          path: site"));
assert.ok(!build.includes("include-hidden-files: true"));
assert.ok(
  workflow.includes("run: node scripts/test-rdt-voice-pages-staging.cjs")
);
assert.ok(
  workflow.includes("run: node scripts/test-rdt-pages-artifact-job-contract.cjs")
);
assert.ok(!build.includes("actions/deploy-pages@"));

assert.ok(deploy.includes("    needs: build\n"));
assert.ok(deploy.includes("uses: actions/deploy-pages@v5"));
assert.ok(!deploy.includes("actions/upload-pages-artifact@"));
assert.ok(deploy.includes("      name: github-pages\n"));
assert.ok(deploy.includes("group: rdt-voice-pages-deployment"));

console.log("PASS: validate -> build/upload -> deploy dependency.");
console.log("PASS: artifact upload and deployment are separate jobs.");
console.log("PASS: explicit staged artifact excludes local/history material.");
console.log("PASS: Pages environment and deployment concurrency preserved.");
