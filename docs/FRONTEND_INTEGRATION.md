# Dashboard integration

Run `make setup`, `cp -n .env.example .env`, `make migrate`, then `make dev` from the repository root. Use `http://127.0.0.1:8000/api/v1`. The default browser origin is `http://localhost:5173`. Set ALLOWED_ORIGINS to a JSON array of exact origins in the root .env and restart if your port changes. Keep the development UI and backend on the same private machine.

See the [complete endpoint reference](API.md) and [OpenAPI contract](../contracts/openapi.json). Before the server is available you can use these linked responses from one **simulated** run.

| Screen | Response | Important fields |
| --- | --- | --- |
| Project | [project](../contracts/examples/project.json) | id, snapshot_id, analysis_id, assembly_id |
| Graph | [graph](../contracts/examples/graph.json) | nodes with id, type, label, path and edges with source, target, type |
| Selection | [module](../contracts/examples/module.json) | impact, status, supported_targets, interface |
| Approval | [plan](../contracts/examples/plan.json) | tasks, warnings, estimated_initial_calls, max_calls |
| Timeline | [events](../contracts/examples/progress.json) | event_id, stage, message |
| Benchmarks | [comparison](../contracts/examples/comparison.json) | performance, environment, evidence_source |
| Recommendation | [decision](../contracts/examples/decision.json) | selected, simulated_selection, rejected, failures, confidence |
| Export | [report](../contracts/examples/report.json) | notice, attempts, evidence, integration_status |

## Walkthrough

Use the following snippets in order. The example assumes a user-selected File called file containing the arithmetic ZIP and explicit consent. In the UI request that consent separately before setting ai_consent. Never send credentials or a verifier URL.

```js
const api = "http://127.0.0.1:8000/api/v1"
async function call(path, data, method = data === undefined ? "GET" : "POST") {
  const form = data instanceof FormData
  const response = await fetch(api + path, {
    method,
    headers: form || data === undefined ? {} : {"Content-Type":"application/json"},
    body: form ? data : JSON.stringify(data)
  })
  const result = await response.json()
  if (!response.ok) throw new Error(result.error.message + " " + result.request_id)
  return result
}
const action = path => call(path, undefined, "POST")
const project = await call("/projects", {name:"Arithmetic", ai_consent:true})
const base = "/projects/" + project.id
const form = new FormData()
form.append("file", file)
await call(base + "/upload", form)
const analysis = await action(base + "/analyze")
```

Subscribe to each 202 response using the returned job ID. GET /jobs/{id} is the authoritative state. Browser EventSource automatically sends Last-Event-ID on reconnect. Close the stream at terminal states, otherwise the browser may reconnect indefinitely. Persist event_id and ignore duplicates. On a new page use the job endpoint and replay the stream.

```js
function observe(id, render) {
  const stream = new EventSource(api + "/jobs/" + id + "/events")
  const end = ["COMPLETED","PARTIALLY_COMPLETED","FAILED","CANCELLED","INTERRUPTED"]
  stream.onmessage = ({data}) => {
    const event = JSON.parse(data)
    render(event)
    if (end.includes(event.stage)) stream.close()
  }
  return stream
}
observe(analysis.id, console.log)
```

After COMPLETED, load the graph and modules. A CALLS edge points from caller to callee. Use module IDs for plans. Show group members, callers and blockers from the impact endpoint. Only ELIGIBLE modules with supported targets can be selected.

```js
const graph = await call(base + "/graph")
const modules = await call(base + "/modules?limit=50&offset=0")
const unit = modules.items.find(m => m.name === "add")
const impact = await call("/modules/" + unit.id + "/impact")
const plan = await call(base + "/plans", {
  mode:"manual", module_ids:[unit.id], targets:["rust"], include_dependencies:true
})
```

For automatic selection use `{"mode":"automatic"}`. Add `"incremental":true` after uploading and analyzing a new version. For comparison send `{"mode":"comparison","module_ids":["<module UUID>"],"targets":["rust","blood","rattle"]}`. Show the increased call estimate before approval. Targets are filtered against eligibility. Rattle is limited to exact trusted example contents. Unsupported groups stay in C.

```js
// After the user approves the displayed plan
await action("/plans/" + plan.id + "/approve")
const job = await action("/plans/" + plan.id + "/migrate")
observe(job.id, console.log)
const migration = "/migrations/" + job.id
```

Cancel with POST /jobs/{id}/cancel. For cancelled, failed or interrupted jobs offer POST /jobs/{id}/resume and resubscribe. After completion, show candidates, diffs, attempts and decisions. A partial completion can include failed alternatives. Dry runs leave the original decision unchanged.

```js
const decisions = await call(migration + "/decisions")
const preview = await call(migration + "/reevaluate", {policy:"MEMORY_FIRST"})
await action(migration + "/assemble")
const report = await call(migration + "/report")
const download = api + migration + "/export"
```

Use download as a link to a ZIP. POST /migrations/{id}/rollback restores the previous active reference. Treat all strings, diffs and Markdown as untrusted content. Render as text or sanitize before display.

## Display rules

* Show **SIMULATED EVIDENCE — NOT A VERIFIED MIGRATION** for simulated jobs, reports and comparisons. Only selected represents a real recommendation. simulated_selection is illustrative. Never display simulated proof success as verification.
* Time values use milliseconds. Memory is bytes. Coverage, relative uncertainty and gain are fractions. Show absent metrics as unavailable. Keep the hardware and configuration identifiers visible.
* Error example — `{"error":{"code":409,"message":"Stale plan"},"request_id":"…"}`. Keep X-Request-ID for troubleshooting. Handle 403 for consent or origin, 404 for missing resources, 409 for state conflicts, 411 for missing length, 413 for limits, 422 for validation and 503 for disabled providers. Refresh the current snapshot before retrying a stale operation.
