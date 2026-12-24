// Copilot: a Resana OIDC client in the browser. It signs in with the authorization code flow and
// PKCE (client "resana-copilot"), then works only through the Platform API with the access token:
// /me/orgs, /agents/definitions, /agents/runs (and its SSE stream), /approvals. Nothing here
// trusts data it shows: every value from the API is set as text, never as markup.
(() => {
  "use strict";

  const root = document.getElementById("copilot");
  const configNode = document.getElementById("copilot-config");
  if (!root || !configNode) return;
  const cfg = JSON.parse(configNode.textContent);
  const messages = cfg.messages || {};
  const session = window.sessionStorage;
  const TOKEN = "resana.copilot.token";
  const PKCE = "resana.copilot.pkce";
  const ORG = "resana.copilot.org";
  const ACTIVE = ["queued", "running", "awaiting_approval"];
  const OUTCOME_TONE = { ok: "green", pending_approval: "amber", skipped: "", denied: "red", rejected: "red", error: "red" };
  const RUN_TONE = { queued: "", running: "sky", awaiting_approval: "amber", succeeded: "green", failed: "red", cancelled: "", budget_exhausted: "red" };
  const CLASS_TONE = { read: "", write: "sky", outward: "amber", critical: "red" };

  // decided: approval id -> its run, so a list fetched before a decision cannot bring its form back
  const state = { orgs: [], org: null, agents: new Map(), run: null, lastSeq: 0, stream: null, focus: null, decided: new Map() };

  class Redirecting extends Error {}

  function t(key, values) {
    let text = messages[key] ?? key;
    for (const [name, value] of Object.entries(values || {})) text = text.replaceAll(`{${name}}`, String(value));
    return text;
  }

  function el(tag, props, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value === undefined || value === null || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = value;
      else if (key === "dataset") Object.assign(node.dataset, value);
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? "" : value);
    }
    for (const child of children.flat()) {
      if (child === undefined || child === null || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  const $ = (id) => document.getElementById(id);
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const when = (iso) => (iso ? new Intl.DateTimeFormat(cfg.locale === "fa" ? "fa-IR" : "en-GB", { dateStyle: "medium", timeStyle: "short" }).format(new Date(iso)) : "");
  const badge = (text, tone) => el("span", { class: `badge ${tone || ""}`.trim(), text });

  function showError(message) {
    const box = $("cp-error");
    box.textContent = message;
    box.hidden = !message;
  }

  // ---- sign-in: authorization code + PKCE against Core's own OIDC endpoints ----------------------

  const b64url = (bytes) => btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

  async function signIn() {
    const verifier = b64url(crypto.getRandomValues(new Uint8Array(48)));
    const nonce = b64url(crypto.getRandomValues(new Uint8Array(16)));
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
    const back = location.pathname === cfg.callback_path ? cfg.home : location.pathname + location.search;
    session.setItem(PKCE, JSON.stringify({ verifier, state: nonce, back }));
    const query = new URLSearchParams({
      response_type: "code",
      client_id: cfg.client_id,
      redirect_uri: cfg.redirect_uri,
      scope: cfg.scope,
      state: nonce,
      code_challenge: b64url(new Uint8Array(digest)),
      code_challenge_method: "S256",
      ui_locales: cfg.locale,
    });
    location.assign(`${cfg.authorize}?${query}`);
    throw new Redirecting();
  }

  async function finishSignIn() {
    const query = new URLSearchParams(location.search);
    const saved = JSON.parse(session.getItem(PKCE) || "null");
    session.removeItem(PKCE);
    if (query.get("error")) throw new Error(t("error.signin", { reason: query.get("error_description") || query.get("error") }));
    if (!saved || !query.get("code") || query.get("state") !== saved.state) throw new Error(t("error.state"));
    const response = await fetch(cfg.token, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        grant_type: "authorization_code",
        code: query.get("code"),
        redirect_uri: cfg.redirect_uri,
        client_id: cfg.client_id,
        code_verifier: saved.verifier,
      }),
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(t("error.signin", { reason: body.error_description || body.error || response.status }));
    session.setItem(TOKEN, JSON.stringify({ access: body.access_token, until: Date.now() + (body.expires_in - 30) * 1000 }));
    history.replaceState(null, "", saved.back || cfg.home);
  }

  function accessToken() {
    const saved = JSON.parse(session.getItem(TOKEN) || "null");
    return saved && saved.until > Date.now() ? saved.access : null;
  }

  async function headers(extra) {
    const token = accessToken();
    if (!token) await signIn();
    const out = { Authorization: `Bearer ${token}`, Accept: "application/json", ...extra };
    if (state.org) out["X-Resana-Org"] = state.org;
    return out;
  }

  async function api(path, options = {}) {
    const init = { method: options.method || "GET", headers: await headers(options.body !== undefined ? { "Content-Type": "application/json" } : {}) };
    if (options.body !== undefined) init.body = JSON.stringify(options.body);
    const response = await fetch(cfg.api + path, init);
    if (response.status === 401) {
      session.removeItem(TOKEN);
      await signIn();
    }
    const body = response.status === 204 ? null : await response.json().catch(() => null);
    if (!response.ok) throw new Error((body && (body.detail || body.title)) || t("error.generic"));
    return body;
  }

  function signOut() {
    session.removeItem(TOKEN);
    const query = new URLSearchParams({ client_id: cfg.client_id, post_logout_redirect_uri: cfg.home_url });
    location.assign(`${cfg.logout}?${query}`);
  }

  // ---- organizations and agents ---------------------------------------------------------------

  async function loadOrgs() {
    state.org = null;
    state.orgs = (await api("/me/orgs")).items || [];
    const picker = $("cp-org");
    picker.replaceChildren(...state.orgs.map((org) => el("option", { value: org.id, text: cfg.locale === "en" && org.name_en ? org.name_en : org.name })));
    if (!state.orgs.length) {
      $("cp-no-org").hidden = false;
      $("cp-work").hidden = true;
      return false;
    }
    const saved = window.localStorage.getItem(ORG);
    state.org = state.orgs.some((org) => org.id === saved) ? saved : state.orgs[0].id;
    picker.value = state.org;
    return true;
  }

  function setOrg(orgId) {
    if (!orgId || orgId === state.org || !state.orgs.some((org) => org.id === orgId)) return;
    state.org = orgId;
    $("cp-org").value = orgId;
    window.localStorage.setItem(ORG, orgId);
  }

  async function loadAgents() {
    const items = (await api(`/agents/definitions?locale=${encodeURIComponent(cfg.locale)}`)).items || [];
    state.agents = new Map(items.filter((agent) => agent.executor === "core").map((agent) => [agent.id, agent]));
    const picker = $("cp-agent");
    picker.replaceChildren(...[...state.agents.values()].map((agent) => el("option", { value: agent.id, text: agent.name })));
    if (state.agents.has(cfg.default_agent)) picker.value = cfg.default_agent;
    showAgent();
  }

  function showAgent() {
    const agent = state.agents.get($("cp-agent").value);
    $("cp-agent-about").textContent = agent ? agent.description : "";
    const picker = $("cp-playbook");
    picker.replaceChildren(el("option", { value: "", text: t("free_chat") }), ...(agent ? agent.playbooks : []).map((p) => el("option", { value: p.id, text: p.title })));
    showPlaybook();
  }

  function showPlaybook() {
    const agent = state.agents.get($("cp-agent").value);
    const playbook = agent && agent.playbooks.find((p) => p.id === $("cp-playbook").value);
    const fields = $("cp-inputs");
    fields.replaceChildren(
      ...(playbook ? playbook.inputs : []).map((name) =>
        el("div", { class: "field" }, el("label", { for: `cp-in-${name}`, text: name.replaceAll("_", " ") }), el("input", { class: "input", id: `cp-in-${name}`, name, required: true, dataset: { input: name } })),
      ),
    );
    $("cp-inputs-hint").hidden = !(playbook && playbook.inputs.length);
    $("cp-message-field").hidden = Boolean(playbook);
    $("cp-message").required = !playbook;
  }

  // a value typed in a field: numbers, lists and objects as such, anything else as text
  function typed(text) {
    const raw = text.trim();
    if (/^(-?\d+(\.\d+)?|\[.*\]|\{.*\}|true|false)$/s.test(raw)) {
      try {
        return JSON.parse(raw);
      } catch (error) {
        return text;
      }
    }
    return text;
  }

  async function startRun(event) {
    event.preventDefault();
    const button = event.submitter || $("cp-start-button");
    button.disabled = true;
    try {
      const body = { agent: $("cp-agent").value, locale: cfg.locale };
      const playbook = $("cp-playbook").value;
      if (playbook) {
        body.playbook = playbook;
        body.inputs = Object.fromEntries([...document.querySelectorAll("[data-input]")].map((input) => [input.dataset.input, typed(input.value)]));
      } else {
        body.message = $("cp-message").value;
      }
      const run = await api("/agents/runs", { method: "POST", body });
      $("cp-message").value = "";
      showError("");
      await loadRuns();
      await openRun(run.id);
    } catch (error) {
      if (!(error instanceof Redirecting)) showError(error.message);
    } finally {
      button.disabled = false;
    }
  }

  // ---- runs -----------------------------------------------------------------------------------

  function agentName(id) {
    const agent = state.agents.get(id);
    return agent ? agent.name : id;
  }

  function runLabel(run) {
    const agent = state.agents.get(run.agent);
    const playbook = agent && run.input && agent.playbooks.find((p) => p.id === run.input.playbook);
    return run.title || (playbook ? playbook.title : null) || (run.input && run.input.message) || agentName(run.agent);
  }

  async function loadRuns() {
    const items = (await api("/agents/runs?limit=20")).items || [];
    const list = $("cp-runs");
    list.replaceChildren(
      ...items.map((run) =>
        el(
          "button",
          { type: "button", class: `cp-run ${state.run && state.run.id === run.id ? "active" : ""}`, dataset: { run: run.id }, onclick: () => openRun(run.id).catch(report) },
          el("span", { class: "cp-run-title", text: runLabel(run) }),
          el("span", { class: "row" }, badge(t(`run_status.${run.status}`), RUN_TONE[run.status]), el("span", { class: "faint", text: when(run.created_at) })),
        ),
      ),
    );
    $("cp-no-runs").hidden = items.length > 0;
  }

  function stopFollowing() {
    if (state.stream) state.stream.abort();
    state.stream = null;
  }

  async function openRun(runId) {
    stopFollowing();
    const run = await api(`/agents/runs/${encodeURIComponent(runId)}`);
    setOrg(run.org_id);
    state.run = run;
    state.lastSeq = 0;
    $("cp-empty").hidden = true;
    $("cp-run").hidden = false;
    $("cp-steps").replaceChildren();
    for (const step of run.step_list || []) addStep(step);
    showRun(run);
    history.replaceState(null, "", `${cfg.home}?run=${encodeURIComponent(run.id)}`);
    document.querySelectorAll(".cp-run").forEach((node) => node.classList.toggle("active", node.dataset.run === run.id));
    await loadApprovals();
    if (ACTIVE.includes(run.status) && run.status !== "awaiting_approval") follow(run.id);
  }

  function showRun(run) {
    $("cp-run-title").textContent = runLabel(run);
    $("cp-run-meta").replaceChildren(
      badge(t(`run_status.${run.status}`), RUN_TONE[run.status]),
      el("span", { class: "faint", text: `${agentName(run.agent)} · ${t("run.started", { when: when(run.created_at) })}` }),
    );
    $("cp-run").dataset.status = run.status;
    $("cp-cancel").hidden = !ACTIVE.includes(run.status);
    $("cp-follow-up").hidden = run.status === "cancelled" || !run.input || Boolean(run.input.playbook);
    const reason = run.error || (run.status === "awaiting_approval" ? null : run.status_reason);
    $("cp-run-reason").textContent = reason || "";
    $("cp-run-reason").hidden = !reason;
  }

  async function refreshRun() {
    if (!state.run) return;
    const run = await api(`/agents/runs/${encodeURIComponent(state.run.id)}?steps=false`);
    state.run = run;
    showRun(run);
    await loadApprovals();
    await loadRuns();
    return run;
  }

  // the run's server-sent events, read with fetch so the token goes in a header
  async function follow(runId) {
    stopFollowing();
    const control = new AbortController();
    state.stream = control;
    while (!control.signal.aborted) {
      let ended = null;
      try {
        const response = await fetch(`${cfg.api}/agents/runs/${encodeURIComponent(runId)}/stream?after=${state.lastSeq}`, {
          headers: { ...(await headers({ Accept: "text/event-stream" })), "Last-Event-ID": String(state.lastSeq) },
          signal: control.signal,
        });
        if (response.status === 401) {
          session.removeItem(TOKEN);
          await signIn();
        }
        if (!response.ok) throw new Error(t("error.generic"));
        const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
        let buffer = "";
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += value;
          let cut;
          while ((cut = buffer.indexOf("\n\n")) >= 0) {
            const block = buffer.slice(0, cut);
            buffer = buffer.slice(cut + 2);
            let event = "message";
            let data = "";
            for (const line of block.split("\n")) {
              if (line.startsWith("event: ")) event = line.slice(7);
              else if (line.startsWith("data: ")) data += line.slice(6);
            }
            if (event === "step" && data) addStep(JSON.parse(data));
            else if (event === "end" && data) ended = JSON.parse(data).status;
          }
        }
      } catch (error) {
        if (control.signal.aborted || error instanceof Redirecting) return;
        await sleep(2000);
        continue;
      }
      if (ended) {
        if (state.stream === control) state.stream = null;
        await refreshRun().catch(report);
        return;
      }
      await sleep(500);
    }
  }

  function addStep(step) {
    if (step.seq <= state.lastSeq) return;
    state.lastSeq = step.seq;
    const node = renderStep(step);
    if (node) $("cp-steps").append(node);
    if (step.kind === "status" && state.run) {
      state.run.status = step.payload.status;
      showRun(state.run);
    }
  }

  function preview(value) {
    const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
    return text.length > 1200 ? `${text.slice(0, 1200)}…` : text;
  }

  function renderStep(step) {
    const p = step.payload || {};
    const item = (who, ...body) => el("li", { class: `cp-step cp-${step.kind}`, dataset: { seq: step.seq, kind: step.kind } }, el("div", { class: "cp-step-head" }, el("strong", { text: who }), el("span", { class: "faint", text: when(step.at) })), ...body);
    switch (step.kind) {
      case "user_message":
        return item(p.author === "playbook" ? t("step.playbook") : t("step.you"), el("p", { class: "cp-text", text: p.content || "" }));
      case "assistant": {
        const calls = (p.tool_calls || []).map((call) => el("li", {}, el("code", { class: "ltr", text: call.name }), call.reason ? ` · ${call.reason}` : ""));
        const head = p.source === "plan" ? t("step.plan", { title: p.content || "" }) : p.content || "";
        return item(t("step.agent"), head ? el("p", { class: "cp-text", text: head }) : null, calls.length ? el("ul", { class: "cp-calls" }, calls) : null);
      }
      case "tool_result": {
        const outcome = p.outcome || {};
        const detail = outcome.message || (outcome.result !== undefined ? preview(outcome.result) : "");
        return item(
          t("step.result", { tool: p.tool || "" }),
          el("div", { class: "row" }, badge(t(`outcome.${p.status}`), OUTCOME_TONE[p.status]), badge(t(`class.${p.tool_class}`), CLASS_TONE[p.tool_class])),
          detail ? el("pre", { class: "cp-pre ltr", text: detail }) : null,
        );
      }
      case "status":
        return item(t("step.status", { status: t(`run_status.${p.status}`) }), p.reason ? el("p", { class: "faint", text: p.reason }) : null);
      case "recovered":
        return item(t("step.recovered"));
      case "error":
        return item(t("step.error", { message: p.message || "" }));
      default:
        return null;
    }
  }

  async function cancelRun() {
    if (!state.run || !window.confirm(t("confirm.cancel"))) return;
    stopFollowing();
    await api(`/agents/runs/${encodeURIComponent(state.run.id)}/cancel`, { method: "POST" });
    await openRun(state.run.id);
    await loadRuns();
  }

  async function sendMessage(event) {
    event.preventDefault();
    const input = $("cp-follow-text");
    if (!state.run || !input.value.trim()) return;
    await api(`/agents/runs/${encodeURIComponent(state.run.id)}/messages`, { method: "POST", body: { content: input.value } });
    input.value = "";
    await refreshRun();
    follow(state.run.id);
  }

  // ---- approvals ------------------------------------------------------------------------------

  async function loadApprovals() {
    const box = $("cp-approvals");
    if (!state.run) return;
    const runId = state.run.id;
    const query = new URLSearchParams({ run_id: runId, status: "pending" });
    const items = (await api(`/approvals?${query}`)).items || [];
    if (!state.run || state.run.id !== runId) return; // another run was opened meanwhile
    const pending = items.filter((approval) => !state.decided.has(approval.id)).map(approvalCard);
    const decided = [...state.decided].filter(([, run]) => run === runId).map(([id]) => decidedCard(id));
    box.replaceChildren(...pending, ...decided);
    $("cp-approvals-wrap").hidden = pending.length + decided.length === 0;
    if (state.focus) {
      const card = box.querySelector(`[data-approval="${CSS.escape(state.focus)}"]`);
      if (card) {
        card.classList.add("focus");
        card.scrollIntoView({ block: "center" });
      }
      state.focus = null;
    }
  }

  function decidedCard(id) {
    return el(
      "article",
      { class: "card flat cp-approval decided", dataset: { approval: id } },
      el("p", { class: "muted", text: t("approval.decided") }),
    );
  }

  function approvalCard(approval) {
    const summary = approval.summary || {};
    const editable = new Set(approval.editable || []);
    const payload = approval.payload || {};
    const fields = Object.entries(payload).map(([name, value]) => {
      const shown = typeof value === "string" ? value : JSON.stringify(value);
      const control = editable.has(name) && approval.can_decide
        ? (shown.length > 80 || shown.includes("\n")
            ? el("textarea", { class: "input ltr", rows: 4, dataset: { field: name }, "aria-label": name })
            : el("input", { class: "input", dataset: { field: name }, "aria-label": name }))
        : el("span", { class: "cp-value", text: shown });
      if (control.dataset.field) control.value = shown;
      return el("div", { class: "cp-field" }, el("span", { class: "cp-key ltr", text: name }), control);
    });
    const note = el("textarea", { class: "input", rows: 2, placeholder: t("approval.note"), "aria-label": t("approval.note") });
    const card = el(
      "article",
      { class: "card flat cp-approval", dataset: { approval: approval.id } },
      el("div", { class: "card-head" }, el("div", {}, el("h3", { text: summary[cfg.locale] || summary.en || approval.title || approval.action })), el("div", { class: "row" }, badge(t(`class.${approval.tool_class}`), CLASS_TONE[approval.tool_class]), approval.tool ? el("code", { class: "ltr", text: approval.tool }) : null)),
      el("div", { class: "cp-fields" }, fields),
      approval.expires_at ? el("p", { class: "faint", text: t("approval.expires", { when: when(approval.expires_at) }) }) : null,
    );
    if (!approval.can_decide) {
      card.append(el("p", { class: "muted", text: t("approval.not_yours") }));
      return card;
    }
    if (editable.size) card.append(el("p", { class: "faint", text: t("approval.edit_hint") }));
    const decide = async (decision, button) => {
      const edits = {};
      try {
        for (const input of card.querySelectorAll("[data-field]")) {
          const name = input.dataset.field;
          const before = payload[name];
          const shown = typeof before === "string" ? before : JSON.stringify(before);
          if (input.value === shown) continue;
          if (typeof before === "string") edits[name] = input.value;
          else {
            try {
              edits[name] = JSON.parse(input.value);
            } catch (error) {
              throw new Error(t("error.bad_value", { field: name }));
            }
          }
        }
        card.querySelectorAll("button").forEach((b) => { b.disabled = true; });
        const body = { decision };
        if (Object.keys(edits).length) body.edits = edits;
        if (note.value.trim()) body.note = note.value.trim();
        await api(`/approvals/${encodeURIComponent(approval.id)}/decision`, { method: "POST", body });
        state.decided.set(approval.id, approval.run_id || "");
        card.replaceWith(decidedCard(approval.id));
        showError("");
        if (state.run && approval.run_id === state.run.id) {
          await refreshRun();
          follow(state.run.id);
        }
      } catch (error) {
        card.querySelectorAll("button").forEach((b) => { b.disabled = false; });
        if (!(error instanceof Redirecting)) showError(error.message);
      }
      void button;
    };
    card.append(
      note,
      el(
        "div",
        { class: "row mt" },
        el("button", { type: "button", class: "btn sm", dataset: { decision: "approve" }, text: t("approval.approve"), onclick: (e) => decide("approve", e.currentTarget) }),
        el("button", { type: "button", class: "btn sm secondary", dataset: { decision: "request_changes" }, text: t("approval.changes"), onclick: (e) => decide("request_changes", e.currentTarget) }),
        el("button", { type: "button", class: "btn sm danger", dataset: { decision: "reject" }, text: t("approval.reject"), onclick: (e) => decide("reject", e.currentTarget) }),
      ),
    );
    return card;
  }

  // ?approval=<id>: the link a notification carries
  async function openApproval(approvalId) {
    const approval = await api(`/approvals/${encodeURIComponent(approvalId)}`);
    setOrg(approval.org_id);
    if (approval.run_id) {
      state.focus = approval.id;
      await openRun(approval.run_id);
      return;
    }
    $("cp-empty").hidden = true;
    $("cp-run").hidden = true;
    $("cp-approvals-wrap").hidden = false;
    const query = new URLSearchParams({ status: "pending" });
    const pending = ((await api(`/approvals?${query}`)).items || []).find((a) => a.id === approval.id);
    $("cp-approvals").replaceChildren(approvalCard(pending || { ...approval, can_decide: false }));
  }

  // ---- start ----------------------------------------------------------------------------------

  function report(error) {
    if (!(error instanceof Redirecting)) showError(error.message || t("error.generic"));
  }

  async function boot() {
    if (location.pathname === cfg.callback_path) await finishSignIn();
    if (!accessToken()) await signIn();
    $("cp-signing-in").hidden = true;
    if (!(await loadOrgs())) return;
    $("cp-work").hidden = false;
    await loadAgents();
    await loadRuns();
    const query = new URLSearchParams(location.search);
    if (query.get("approval")) await openApproval(query.get("approval"));
    else if (query.get("run")) await openRun(query.get("run"));
  }

  $("cp-org").addEventListener("change", (event) => {
    setOrg(event.target.value);
    stopFollowing();
    state.run = null;
    $("cp-run").hidden = true;
    $("cp-approvals-wrap").hidden = true;
    $("cp-empty").hidden = false;
    history.replaceState(null, "", cfg.home);
    loadRuns().catch(report);
  });
  $("cp-agent").addEventListener("change", showAgent);
  $("cp-playbook").addEventListener("change", showPlaybook);
  $("cp-start").addEventListener("submit", startRun);
  $("cp-cancel").addEventListener("click", () => cancelRun().catch(report));
  $("cp-follow-up").addEventListener("submit", (event) => sendMessage(event).catch(report));
  $("cp-signout").addEventListener("click", signOut);
  boot().catch(report);
})();
