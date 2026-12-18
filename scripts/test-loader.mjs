import assert from "node:assert/strict";
import { chromium } from "playwright-core";
import { pathToFileURL } from "node:url";

const browser = await chromium.launch({channel: process.env.BROWSER_CHANNEL || "msedge"});
try {

  for (const compact of [false, true]) {
    const page = await browser.newPage({
      viewport: compact ? {width: 360, height: 420} : {width: 900, height: 620},
      reducedMotion: compact ? "reduce" : "no-preference",
    });
    // Keep the real HUD markup, styles and assets, isolating the Python bridge.
    await page.route("**/*.js", route => route.request().url().endsWith("/flux-loader.js")
      ? route.continue() : route.abort());
    if (compact) await page.clock.install();
    await page.goto(pathToFileURL("zyros/hud/index.html").href);
    await page.evaluate(() => {
      window.loader = new window.ProgressiveFluxLoader(document.querySelector("#boot-splash"));
      window.loader.setProgress({value: 62, label: "Ses motoru", detail: "Piper"});
    });
    const path = page.locator(".infinity-loader .stroke-primary");
    assert.equal(await path.evaluate(el => getComputedStyle(el).stroke), "rgb(232, 197, 110)");
    assert.equal(await path.evaluate(el => getComputedStyle(el).animationName),
      compact ? "none" : "infinity-loader-travel");
    if (compact) {
      await page.clock.runFor(7100);
      assert.match(await page.locator("#flux-wait").innerText(), /[67] sn/);
      await page.evaluate(() => {
        window.loader.setProgress({value: 84, label: "mikrofon hazırlanıyor"});
        window.loader.setProgress({value: 35, label: "model yükleniyor"});
      });
      assert(await page.locator("#flux-wait").isHidden());
      assert.equal(await page.locator("#flux-stage").innerText(), "mikrofon hazırlanıyor");
    }
    await page.waitForFunction(() => Number(document.querySelector("#flux-track").ariaValueNow) >= 60);
    assert(await page.evaluate(() => document.querySelector(".flux-meta").getBoundingClientRect().bottom <= innerHeight));
    if (process.env.LOADER_PREVIEW) await page.screenshot({path: "build/loader-" + compact + ".png"});
    await page.evaluate(error => {
      window.loader.setProgress({value: 100, error, detail: "Startup exception"});
      window.loader.setProgress({value: 100, label: "late event"});
    }, compact);
    if (compact) {
      await page.clock.fastForward(8000);
      assert.equal(await page.evaluate(() => window.loader.raf), 0);
      assert(await page.locator("#flux-track").isHidden());
      assert(await page.locator("#flux-wait").isHidden());
      assert.equal(await page.locator("#flux-detail").innerText(), "Startup exception");
      assert.equal(await page.locator("#flux-skip").innerText(), "Arayüzü yine de aç");
      await page.click("#flux-skip");
    }
    await page.waitForSelector("#boot-splash", {state:"hidden", timeout:5000});
    assert.equal(await page.locator("body").getAttribute("data-booting"), null);
    await page.close();
  }
  const panel = await browser.newPage({viewport: {width: 1000, height: 760}});
  await panel.route("**/*.js", route => route.request().url().endsWith("/lab.js")
    ? route.continue() : route.abort());
  await panel.goto(pathToFileURL("zyros/hud/index.html").href);
  for (const status of ["running", "failed", "ready"]) {
    await panel.evaluate(async status => {
      document.documentElement.lang = status === "failed" ? "en" : "tr";
      window.pywebview = {api: {diagnostics: async () => ({
        version: "test", tasks: {failed: 2, interrupted: 1}, memory_mb: 120, ram_percent: 35, free_gb: 10,
        rollback: "PRIVATE_PATH", log: "PRIVATE_LOG",
        voice: {microphone: status === "failed" ? "error" : "paused", speech: "muted", device: "PRIVATE_DEVICE"},
        startup: {status, total_ms: 1500, stages: [
          {stage: "tools", ms: 250}, {stage: "model", ms: 1250},
        ]},
      })}};
      document.querySelector("#lab-diagnostics").hidden = false;
      if (!document.querySelector("#lab").open) document.querySelector("#lab").showModal();
      await window.ZyrosLab.pages.diagnostics();
    }, status);
    if (status === "failed") {
      assert.match(await panel.locator(".voice-report").innerText(), /microphone permissions/);
    }
    const report = panel.locator(".startup-report");
    assert.equal(await report.locator("progress").count(), 2);
    const content = await report.innerText();
    assert.equal(content.includes("En uzun adım: Model"), status === "ready");
    assert(content.includes(status === "failed" ? "Startup failed" : "1,25 sn"));
    assert(await report.evaluate(el => el.scrollWidth <= el.clientWidth));
  }
  const voice = panel.locator(".voice-report");
  assert.match(await voice.innerText(), /Mikrofon: Duraklatıldı/);
  await voice.locator("summary").click();
  const summary = await voice.locator("textarea").inputValue();
  assert(!summary.includes("PRIVATE"));
  assert(summary.includes("Hatalı veya kesilen görev: 3"));
  assert(summary.includes("Açılış: 1500 ms"));
  await panel.evaluate(() => {
    Object.defineProperty(navigator, "clipboard", {configurable: true, value: {
      writeText: async text => { window.copiedSummary = text; },
    }});
  });
  await voice.locator("button").click();
  assert.equal(await panel.evaluate(() => window.copiedSummary), summary);
  await panel.evaluate(() => { navigator.clipboard.writeText = async () => { throw Error("blocked"); }; });
  await voice.locator("button").click();
  assert.match(await voice.locator("[role=status]").innerText(), /Ctrl\+C/);
  assert.equal(await voice.locator("textarea").evaluate(el => el.selectionEnd - el.selectionStart), summary.length);
  await panel.evaluate(async () => {
    const tasks = ["done", "failed", "interrupted", "paused", "cancelled", "queued"].map((status, i) => ({
      id: String(i), status, title: i === 0 ? "İŞLEM Şubat" : "Task " + i, created: i + 1, elapsed: i === 2 ? 10 : 1,
      usage: {}, steps: ["Ölçüm"], cursor: 0, result: i === 0 ? "başarılı" : "",
      events: [{tool: "excel", detail: "ürün", elapsed: 1, ok: true, reversible: i === 0}],
    }));
    window.pywebview.api.task_action = async op => {
      if (op !== "list") throw Error("Search must not run a task");
      return tasks;
    };
    await window.ZyrosLab.open("tasks");
  });
  const cards = panel.locator("#task-list article");
  const query = panel.locator("#task-search");
  const filter = panel.locator("#task-filter");
  assert.equal(await cards.count(), 6);
  const sort = panel.locator("#task-sort");
  const ids = () => cards.evaluateAll(rows => rows.map(row => row.dataset.job));
  await sort.selectOption("newest");
  assert.deepEqual(await ids(), ["5", "4", "3", "2", "1", "0"]);
  await sort.selectOption("oldest");
  assert.deepEqual(await ids(), ["0", "1", "2", "3", "4", "5"]);
  await sort.selectOption("duration");
  assert.deepEqual(await ids(), ["2", "5", "4", "3", "1", "0"]);
  await filter.selectOption("issues");
  assert.deepEqual(await ids(), ["2", "1"]);
  await filter.selectOption("all");
  await query.fill("islem SUBAT urun excel olcum basarili");
  assert.equal(await cards.count(), 1);
  await filter.selectOption("undo");
  assert.equal(await cards.count(), 1);
  await filter.selectOption("paused");
  assert.equal(await cards.count(), 0);
  await panel.locator("#task-reset").click();
  assert.equal(await sort.inputValue(), "priority");
  assert.deepEqual(await ids(), ["0", "1", "2", "3", "4", "5"]);
  assert.equal(await cards.count(), 6);
  for (const option of ["done", "paused", "cancelled", "active"]) {
    await filter.selectOption(option);
    assert.equal(await cards.count(), 1);
  }
  await query.fill("old search");
  await panel.locator("#go-diagnostics").click();
  await panel.getByText("Hatalı veya kesilen görevleri incele").click();
  await panel.waitForFunction(() => document.querySelectorAll("#task-list article").length === 2);
  assert.equal(await query.inputValue(), "");
  assert.deepEqual(await cards.evaluateAll(rows => rows.map(row => row.dataset.job)), ["1", "2"]);
  await query.fill("private");
  await panel.locator("#lab-close").click();
  await panel.waitForFunction(() => !document.querySelector("#task-search").value);
  await panel.close();
  console.log("Startup, diagnostics, task search and sorting checks passed");
} finally {
  await browser.close();
}
