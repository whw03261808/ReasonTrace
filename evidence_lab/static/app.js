/* ReasonTrace front end. Vanilla ES2020, no external dependencies. */
(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
  const round = (value) => Math.round(Number(value || 0) * 1000) / 1000;

  const state = {
    paradigms: null,
    samples: [],
    stage: "symbolic",
    perturbation: "original",
    result: null,
    lastQuestion: "",
    requestSeq: 0,
    loading: false,
  };
  const validViews = new Set(["atlas", "lab", "check"]);

  async function getJSON(url) {
    const response = await fetch(url, { headers: { Accept: "application/json" } });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || `请求失败（${response.status}）`);
    return data;
  }

  /* ---------------- navigation ---------------- */
  function switchView(name, updateHash = true) {
    if (!validViews.has(name)) name = "atlas";
    $$(".nav-btn").forEach((button) => button.classList.toggle("is-active", button.dataset.view === name));
    $$(".view").forEach((view) => view.classList.toggle("is-active", view.id === `view-${name}`));
    document.body.dataset.view = name;
    if (updateHash && location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);
    window.scrollTo({ top: 0, behavior: "auto" });
  }

  window.addEventListener("hashchange", () => switchView(location.hash.slice(1), false));
  $$(".nav-btn").forEach((button) => button.addEventListener("click", () => switchView(button.dataset.view)));
  $$("[data-nav]").forEach((link) => link.addEventListener("click", (event) => { event.preventDefault(); switchView(link.dataset.nav); }));
  $("#go-lab").addEventListener("click", () => switchView("lab"));
  $("#go-check").addEventListener("click", () => switchView("check"));

  /* ---------------- atlas ---------------- */
  function renderAtlas(data) {
    state.paradigms = data;
    $("#atlas-eyebrow").textContent = data.eyebrow;
    $("#atlas-headline").innerHTML = data.headline.map((line) => `<span>${esc(line)}</span>`).join("");
    $("#atlas-intro").textContent = data.intro;
    $("#timeline").innerHTML = data.stages.map((stage) => `
      <button class="stage-card" type="button" data-stage="${esc(stage.id)}" aria-pressed="false">
        <span class="stage-top"><span class="stage-index">${esc(stage.index)}</span><span class="stage-era">${esc(stage.era)}</span></span>
        <h3>${esc(stage.name)}</h3>
        <div class="stage-english">${esc(stage.english)}</div>
        <p class="stage-tagline">${esc(stage.tagline)}</p>
        <span class="stage-methods">${stage.methods.map((method) => `<span>${esc(method)}</span>`).join("")}</span>
      </button>`).join("");
    $$(".stage-card").forEach((card) => card.addEventListener("click", () => {
      state.stage = card.dataset.stage;
      renderStage();
    }));
    $("#dimensions").innerHTML = data.dimensions.map((dimension) => `<div class="dimension"><b>${esc(dimension.name)}</b><span>${esc(dimension.text)}</span></div>`).join("");
    renderStage();
  }

  function renderStage() {
    if (!state.paradigms) return;
    const stage = state.paradigms.stages.find((item) => item.id === state.stage) || state.paradigms.stages[0];
    $$(".stage-card").forEach((card) => {
      const active = card.dataset.stage === stage.id;
      card.classList.toggle("is-active", active);
      card.setAttribute("aria-pressed", String(active));
    });
    $("#stage-detail").innerHTML = `
      <aside class="stage-stamp" aria-hidden="true">
        <div><div class="stamp-label">PARADIGM / 当前视角</div><div class="stamp-number">${esc(stage.index)}</div></div>
        <div><div class="stamp-name">${esc(stage.name)}</div><div class="stamp-line"></div></div>
      </aside>
      <div class="stage-body">
        <div class="stage-body-top"><h3>${esc(stage.name)}</h3><span>${esc(stage.english)}</span></div>
        <p class="stage-thesis">${esc(stage.thesis)}</p>
        <div class="stage-columns">
          <div class="stage-col"><div class="mini-heading">能力增益 / GAINS</div><ul>${stage.strengths.map((item) => `<li>${esc(item)}</li>`).join("")}</ul></div>
          <div class="stage-col limit"><div class="mini-heading">结构盲区 / BLIND SPOTS</div><ul>${stage.limits.map((item) => `<li>${esc(item)}</li>`).join("")}</ul></div>
          <div class="stage-col role"><div class="mini-heading">证据在哪里 / EVIDENCE</div><p>${esc(stage.evidenceRole)}</p></div>
        </div>
        <div class="stage-anchors"><b>代表工作</b>${stage.anchors.map((anchor) => `<span>${esc(anchor)}</span>`).join("")}</div>
      </div>`;
  }

  /* ---------------- evidence lab ---------------- */
  const questionInput = $("#question");
  const runButton = $("#run-review");
  const exportButton = $("#export-json");
  const errorBanner = $("#error-banner");

  function renderSamples() {
    $("#sample-chips").innerHTML = state.samples.map((sample, index) => `<button class="sample-chip" type="button" data-index="${index}" title="${esc(sample.hint)}">${esc(sample.label)}</button>`).join("");
    $$(".sample-chip").forEach((chip) => chip.addEventListener("click", () => {
      const sample = state.samples[Number(chip.dataset.index)];
      questionInput.value = sample.question;
      state.perturbation = "original";
      updateVariantButtons();
      updateActiveSample();
      runReview();
    }));
  }

  function updateActiveSample() {
    const value = questionInput.value.trim();
    $$(".sample-chip").forEach((chip) => {
      const sample = state.samples[Number(chip.dataset.index)];
      chip.classList.toggle("is-active", sample.question === value);
    });
  }

  function updateVariantButtons() {
    $$(".variant").forEach((button) => button.classList.toggle("is-active", button.dataset.perturbation === state.perturbation));
  }

  questionInput.addEventListener("input", () => {
    updateActiveSample();
    errorBanner.hidden = true;
  });
  questionInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      runReview();
    }
  });
  $$(".variant").forEach((button) => button.addEventListener("click", () => {
    state.perturbation = button.dataset.perturbation;
    updateVariantButtons();
    if (state.result && state.lastQuestion === questionInput.value.trim()) runReview();
  }));
  runButton.addEventListener("click", runReview);

  function showError(message) {
    errorBanner.textContent = message;
    errorBanner.hidden = false;
  }

  function setLoading(loading) {
    state.loading = loading;
    runButton.disabled = loading;
    runButton.querySelector("span").textContent = loading ? "正在检索与审校…" : "运行检索与审校";
  }

  async function runReview() {
    const question = questionInput.value.trim();
    errorBanner.hidden = true;
    if (!question) {
      showError("请先输入一个问题，或点击上方示例问题。");
      questionInput.focus();
      return;
    }
    const seq = ++state.requestSeq;
    setLoading(true);
    try {
      const response = await fetch("/api/review", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ question, perturbation: state.perturbation }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || `审校请求失败（${response.status}）`);
      if (seq !== state.requestSeq) return;
      state.result = data;
      state.lastQuestion = question;
      exportButton.disabled = false;
      renderResult(data);
    } catch (error) {
      if (seq === state.requestSeq) showError(error.message || "无法连接本地服务，请确认 server.py 仍在运行。");
    } finally {
      if (seq === state.requestSeq) setLoading(false);
    }
  }

  function renderEvidence(retrieval) {
    $("#retrieval-block").hidden = false;
    $("#threshold-label").textContent = `余弦门槛 ≥ ${retrieval.threshold.toFixed(2)} · 本轮最高 ${retrieval.top_score.toFixed(3)}`;
    const maxScore = retrieval.results[0]?.score || 1;
    if (retrieval.top_score === 0) {
      $("#evidence-list").innerHTML = `<div class="no-evidence"><b>没有词面相关的候选</b><span>当前小语料未覆盖该主题，系统不附会、不生成草稿。</span></div>`;
      return;
    }
    $("#evidence-list").innerHTML = retrieval.results.slice(0, 4).map((doc, index) => {
      const support = retrieval.accepted && index === 0;
      const width = Math.max(4, Math.min(100, Math.round((doc.score / maxScore) * 100)));
      return `
        <article class="evidence-item${support ? " is-support" : ""}">
          <div class="evidence-top"><span class="evidence-rank">${support ? "支撑" : `0${index + 1}`}</span><span class="evidence-title">${esc(doc.title)}</span><span class="evidence-score">${doc.score.toFixed(3)}</span></div>
          <div class="score-track" aria-hidden="true"><i style="width:${width}%"></i></div>
          <p class="evidence-text">${esc(doc.text)}</p>
          <div class="evidence-meta"><span><b>主题</b> ${esc(doc.topic)}</span><span><b>依据</b> ${esc(doc.anchor)}</span></div>
        </article>`;
    }).join("");
  }

  function renderResult(result) {
    $("#empty-state").hidden = true;
    const root = $("#result");
    root.hidden = false;
    root.dataset.action = result.audit.action;
    renderEvidence(result.retrieval);

    const sign = result.audit.action === "accept" ? "✓" : (result.audit.action === "repair" ? "!" : "×");
    $("#decision-sign").textContent = sign;
    $("#decision-title").textContent = result.audit.label;
    if (result.audit.action === "abstain") {
      $("#decision-detail").textContent = "最高相关性未达到检索门槛，不生成草稿，也不作出无依据断言。";
    } else if (result.audit.action === "repair") {
      $("#decision-detail").textContent = "主张级检查发现不一致，系统拦截高风险草稿并回退到检索原文。";
    } else {
      $("#decision-detail").textContent = "抽取式草稿未触发当前规则；它仍是需要回到原文核对的候选。";
    }
    $("#trace").innerHTML = result.trace.map((step) => `<span class="trace-step" data-status="${esc(step.status)}"><b>${esc(step.stage)}</b> ${esc(step.detail)}</span>`).join("");

    const abstain = result.audit.action === "abstain";
    $("#draft-block").hidden = abstain;
    $("#signal-grid").hidden = abstain;
    $("#claims-wrap").hidden = abstain;

    if (!abstain) {
      const modes = { original: "原文摘录", number: "附加 9999 数字", negate: "否定极性反转", offtopic: "附加校园通知句", manual: "人工草稿" };
      $("#draft-mode").textContent = modes[result.provenance.draft_mode] || "抽取式草稿";
      $("#draft-text").innerHTML = result.audit.claims.map((claim) => `<span class="claim-seg ${claim.status === "risk" ? "risk" : ""}">${esc(claim.text)}</span>`).join("");
      const claims = result.audit.claims;
      const numberRisk = claims.filter((claim) => claim.numbers.status === "risk").length;
      const polarityRisk = claims.filter((claim) => claim.polarity.status === "risk").length;
      const topicRisk = claims.filter((claim) => claim.topic.status === "risk").length;
      const signals = [
        { label: "数字支持检查", value: numberRisk ? `${numberRisk} 句含证据外数字` : "与证据数字一致", risk: numberRisk > 0, title: "检查草稿中的阿拉伯数字是否出现在所引证据中" },
        { label: "否定极性检查", value: polarityRisk ? `${polarityRisk} 句极性异常` : "与相近证据句一致", risk: polarityRisk > 0, title: "比较句子与最相近证据句中的否定线索数量" },
        { label: "主题支持检查", value: topicRisk ? `${topicRisk} 句缺少直接支持` : `通过 · 均分 ${result.audit.mean_support.toFixed(2)}`, risk: topicRisk > 0, title: "字词向量余弦与跨文档最近主题的对照；不是事实概率" },
      ];
      $("#signal-grid").innerHTML = signals.map((signal) => `<div class="signal${signal.risk ? " risk" : ""}" title="${esc(signal.title)}"><span class="signal-sign">${signal.risk ? "!" : "✓"}</span><span><small>${esc(signal.label)}</small><strong>${esc(signal.value)}</strong></span></div>`).join("");
      $("#claim-summary").textContent = result.audit.risk_claims ? `${result.audit.risk_claims} / ${result.audit.claim_count} 句触发风险` : `${result.audit.claim_count} 句均未触发规则风险`;
      $("#claim-list").innerHTML = claims.map((claim) => {
        const risk = claim.status === "risk";
        return `<article class="claim-card${risk ? " risk" : ""}">
          <div class="claim-head"><span class="claim-status">${risk ? "! 需回退核对" : "✓ 得到证据支持（候选）"}</span><span class="claim-score">词面支持信号 ${round(claim.support).toFixed(3)}</span></div>
          <p class="claim-text">${esc(claim.text)}</p>
          ${risk ? `<div class="claim-issue">${claim.issues.map((issue) => `<span>${esc(issue)}</span>`).join("")}</div>` : `<div class="claim-ok">数值一致 · 否定极性一致 · 主题关联通过</div>`}
        </article>`;
      }).join("");
    }
    $("#correction-label").textContent = abstain ? "拒答" : (result.correction_label || result.audit.label);
    $("#correction-text").textContent = result.correction;
    $("#audit-note").textContent = result.audit.note;
  }

  exportButton.addEventListener("click", () => {
    if (!state.result) return;
    const payload = { exported_at: new Date().toISOString(), tool: "思证 ReasonTrace v1.0 · 教学原型", result: state.result };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `reasonTrace_audit_${Date.now()}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });

  /* ---------------- self-check ---------------- */
  async function loadSelfcheck() {
    const seal = $("#score-seal");
    try {
      const report = await getJSON("/api/selfcheck");
      if (report.status === "passed") {
        $("#passed-count").textContent = report.passed;
        $("#total-count").textContent = `/${report.total} 项通过`;
        $("#selfcheck-summary").textContent = `最近一次真实运行于 ${new Date(report.generated_at).toLocaleString("zh-CN", { hour12: false })} 完成。${report.passed} 项断言全部通过，覆盖检索、扰动、逐句审校、拒答与 HTTP 接口。`;
        $("#case-list").innerHTML = report.cases.map((item) => `<li class="${item.status === "passed" ? "" : "fail"}">${esc(item.label || item.name)}</li>`).join("");
      } else if (report.status === "failed") {
        seal.style.borderColor = "#ff946f";
        $("#passed-count").textContent = report.passed;
        $("#total-count").textContent = `/${report.total} 项通过`;
        $("#selfcheck-summary").textContent = "最近一次自检未全部通过，请查看下列项目并重新运行测试。";
        $("#case-list").innerHTML = report.cases.map((item) => `<li class="${item.status === "passed" ? "" : "fail"}">${esc(item.label || item.name)}</li>`).join("");
      } else {
        $("#passed-count").textContent = "—";
        $("#total-count").textContent = "尚未运行";
        $("#selfcheck-summary").textContent = "尚未找到自检记录。请在项目目录运行 python -m unittest discover -s tests -v。";
      }
    } catch (error) {
      $("#selfcheck-summary").textContent = "无法读取自检记录：" + error.message;
    }
  }

  /* ---------------- bootstrap ---------------- */
  async function bootstrap() {
    state.stage = ["symbolic", "neural", "llm", "rag"][0];
    try {
      const [paradigms, samples, meta] = await Promise.all([getJSON("/api/paradigms"), getJSON("/api/samples"), getJSON("/api/meta")]);
      renderAtlas(paradigms);
      state.samples = samples.samples || [];
      renderSamples();
      $("#doc-count").textContent = String(meta.documents).padStart(2, "0");
      questionInput.value = state.samples[0]?.question || "";
      updateActiveSample();
      updateVariantButtons();
    } catch (error) {
      $("#atlas-intro").textContent = "无法读取本地数据：" + error.message + "。请确认已通过 python server.py 启动服务。";
      showError("无法读取本地服务数据，请确认 server.py 仍在运行。");
    }
    loadSelfcheck();
    switchView(location.hash.slice(1) || "atlas", false);
  }
  bootstrap();
})();
