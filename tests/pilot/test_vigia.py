"""The website watcher that runs outside GitHub: what it tells ilert, with no network."""

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SCRIPT = """
import assert from "node:assert/strict";
const { watch, SITES } = await import(process.argv[1]);
const pause = async () => {};

async function run(web, env = { ILERT_KEY: "k" }, ilert = 202) {
  const events = [];
  const calls = {};
  const fetcher = async (url, options) => {
    if (url.startsWith("https://api.ilert.com/")) {
      events.push(JSON.parse(options.body));
      return { status: ilert };
    }
    const site = SITES.find((s) => s.url === url);
    calls[site.id] = (calls[site.id] || 0) + 1;
    return web(site, calls[site.id]);
  };
  await watch(env, fetcher, pause);
  return { events: events.sort((a, b) => a.alertKey.localeCompare(b.alertKey)), calls };
}

const fine = (site) => ({ status: 200, text: async () => `<title>${site.expect}</title>` });
const kinds = (r) => r.events.map((e) => [e.alertKey, e.eventType]);

let r = await run(fine);
assert.deepEqual(kinds(r), [["web-iclinicas", "RESOLVE"], ["web-proximiti", "RESOLVE"]]);

// one bad answer is not an outage
r = await run((site, n) => (n === 1 ? { status: 500 } : fine(site)));
assert.deepEqual(r.events.map((e) => e.eventType), ["RESOLVE", "RESOLVE"]);

for (const broken of [
  () => ({ status: 503 }),
  () => ({ status: 200, text: async () => "Domain for sale" }),
  () => { throw new Error("dns"); },
]) {
  r = await run((site) => (site.id === "proximiti" ? broken() : fine(site)));
  assert.deepEqual(kinds(r), [["web-iclinicas", "RESOLVE"], ["web-proximiti", "ALERT"]]);
  assert.equal(r.events[1].priority, "HIGH");
  assert.match(r.events[1].summary, /Proximiti/);
  assert.equal(r.calls.proximiti, 3);
}

// the drill: one call, not two
r = await run(fine, { ILERT_KEY: "k", PRUEBA: "1" });
assert.deepEqual(r.events.map((e) => e.eventType), ["ALERT", "RESOLVE"]);

await assert.rejects(run(fine, {}), /ILERT_KEY/);
await assert.rejects(run(fine, { ILERT_KEY: "k" }, 400), /ilert respondió 400/);
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class Watcher(unittest.TestCase):
    def test_what_it_tells_ilert(self):
        reply = subprocess.run(["node", "--input-type=module", "-e", SCRIPT, (ROOT / "vigia/worker.js").as_uri()],
                               capture_output=True, text=True, timeout=60)
        self.assertEqual(reply.returncode, 0, reply.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
