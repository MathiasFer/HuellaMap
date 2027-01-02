
"use strict";

const fs = require("node:fs");
const path = require("node:path");
const newman = require("newman");

const load = (name) => JSON.parse(fs.readFileSync(path.join(__dirname, name), "utf8"));
const collection = load("huellamap.postman_collection.json");
const environment = load("local.postman_environment.json");
const groups = new Map(collection.item.map((group) => [group.name, group]));
const options = process.argv.slice(2);
// Only run-gateway.py --qa uses it. Without it, a token can only go to this computer.
const live = options[0] === "--qa";
const selected = [...new Set(live ? options.slice(1) : options)];
const LIVE_ORIGIN = "https://qa.huellamap.dynv6.net";

function main() {
  if (selected.length === 1 && selected[0] === "--list") {
    console.log([...groups.keys()].join("\n"));
    return;
  }
  if (!selected.length || selected.some((name) => !groups.has(name))) {
    throw new Error("Select one or more exact folder names. Use --list to see them.");
  }
  const values = new Map(environment.values.map((entry) => [entry.key, entry]));
  for (const [key, entry] of values) {
    if (entry.type === "secret" && entry.value) {
      throw new Error("Credential fields in the template must be empty.");
    }
    if (Object.hasOwn(process.env, key) && key !== "INVALID_TOKEN") {
      entry.value = process.env[key];
    }
  }
  for (const name of selected) {
    for (const {request} of groups.get(name).item) {
      const [, baseKey] = request.url.match(/^\{\{([A-Z_]+_BASE)\}\}/) || [];
      const value = values.get(baseKey)?.value;
      const base = value && URL.parse(value);
      if (!base || (live ? base.origin !== LIVE_ORIGIN : !["127.0.0.1", "localhost", "[::1]"].includes(base.hostname)) ||
          !["http:", "https:"].includes(base.protocol) || base.username || base.password ||
          base.pathname !== "/" || base.search || base.hash) {
        throw new Error(live ? "With --qa each base must be the QA origin." : "Each selected base must point to a loopback service root.");
      }
      if (request.auth.type === "bearer") {
        const key = request.auth.bearer[0].value.slice(2, -2);
        if (!values.get(key)?.value) {
          throw new Error("Missing required local environment variable: " + key);
        }
      }
    }
  }
  newman.run({
    collection, environment, folder: selected, reporters: [],
    ignoreRedirects: true, timeoutRequest: 10000, timeout: 120000,
  }, (error, summary) => {
    if (error || !summary) {
      process.exitCode = 1;
      console.error("Newman did not finish the selected smoke tests.");
      return;
    }
    const assertions = summary.run.stats.assertions;
    const requests = summary.run.stats.requests;
    const expected = selected.reduce((total, name) => total + groups.get(name).item.length, 0);
    console.log(JSON.stringify({
      groups: selected, requests: requests.total, assertions: assertions.total,
      failed: summary.run.failures.length,
    }));
    if (summary.run.failures.length) {
      console.error(JSON.stringify(summary.run.executions.map(({item, response}) => ({name: item.name, status: response?.code ?? null}))));
    }
    if (requests.total !== expected || assertions.total < expected || summary.run.failures.length) {
      process.exitCode = 1;
    }
  });
}

try {
  main();
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
