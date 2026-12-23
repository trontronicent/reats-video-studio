// When may the editor save? (static/build.js)  Run:  node --test tests/build.test.cjs
const test = require("node:test");
const assert = require("node:assert");
const B = require("../static/build.js");

test("page and studio fit", () => assert.equal(B.decide({ build: "a", stale: false }, { build: "a", stale: false }), "ok"));
test("files changed while both were running", () => assert.equal(B.decide({ build: "a", stale: false }, { build: "a", stale: true }), "update"));
test("page loaded after the files changed", () => assert.equal(B.decide({ build: "a", stale: true }, { build: "a", stale: true }), "restart"));
test("studio older than this check", () => assert.equal(B.decide({ stale: false }, {}), "restart"));
test("studio restarted with other files", () => {
  assert.equal(B.decide({ build: "a", stale: true }, { build: "b", stale: false }), "reload");
  assert.equal(B.decide({ stale: false }, { build: "b", stale: false }), "reload");
});
test("the files are back to what runs: only the page is wrong", () => assert.equal(B.decide({ build: "a", stale: true }, { build: "a", stale: false }), "reload"));
test("nothing is saved before the first answer", () => assert.equal(B.held(), true));
