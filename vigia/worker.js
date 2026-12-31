// Vigía de las webs (Cloudflare Worker, cada 5 minutos). Si una web no responde bien tres veces
// seguidas, abre un aviso en ilert, que llama. Cuando vuelve, lo cierra. Sin estado ni datos personales.
export const SITES = [
  { id: "iclinicas", name: "iClínicas", url: "https://www.iclinicas.es/", expect: "iClínicas" },
  { id: "proximiti", name: "Proximiti", url: "https://www.proximiti.es/", expect: "Proximiti" },
];
const ATTEMPTS = 3;
const PAUSE_MS = 20000;
const TIMEOUT_MS = 15000;

async function problem(site, fetcher) {
  try {
    const reply = await fetcher(site.url, { signal: AbortSignal.timeout(TIMEOUT_MS), headers: { "user-agent": "vigia-dvs" } });
    if (reply.status !== 200) return `responde ${reply.status}`;
    return (await reply.text()).includes(site.expect) ? null : "carga una página que no es la suya";
  } catch {
    return "no responde";
  }
}

export async function check(site, fetcher, pause) {
  let found = null;
  for (let attempt = 0; attempt < ATTEMPTS; attempt++) {
    if (attempt) await pause(PAUSE_MS);
    found = await problem(site, fetcher);
    if (!found) return null;
  }
  return found;
}

export async function watch(env, fetcher = fetch, pause = (ms) => new Promise((done) => setTimeout(done, ms))) {
  if (!env.ILERT_KEY) throw new Error("falta el secreto ILERT_KEY");
  const results = await Promise.allSettled(SITES.map(async (site, index) => {
    // PRUEBA=1 finge que cae la primera web, para oír la llamada sin tirar nada.
    const found = env.PRUEBA === "1" && index === 0 ? "prueba del vigía" : await check(site, fetcher, pause);
    const event = found
      ? { eventType: "ALERT", priority: "HIGH", summary: `La web ${site.name} está caída: ${found}` }
      : { eventType: "RESOLVE" };
    const sent = await fetcher("https://api.ilert.com/api/events", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ integrationKey: env.ILERT_KEY, alertKey: `web-${site.id}`, ...event }),
    });
    if (sent.status !== 202) throw new Error(`ilert respondió ${sent.status} para ${site.id}`);
  }));
  const failed = results.filter((r) => r.status === "rejected").map((r) => r.reason.message);
  if (failed.length) throw new Error(failed.join("; "));
}

export default {
  async scheduled(event, env) {
    await watch(env);
  },
};
