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
        version: "test", tasks: {}, memory_mb: 120, ram_percent: 35, free_gb: 10,
        startup: {status, total_ms: 1500, stages: [
          {stage: "tools", ms: 250}, {stage: "model", ms: 1250},
        ]},
      })}};
      document.querySelector("#lab-diagnostics").hidden = false;
      if (!document.querySelector("#lab").open) document.querySelector("#lab").showModal();
      await window.ZyrosLab.pages.diagnostics();
    }, status);
    const report = panel.locator(".startup-report");
    assert.equal(await report.locator("progress").count(), 2);
    const content = await report.innerText();
    assert.equal(content.includes("En uzun adım: Model"), status === "ready");
    assert(content.includes(status === "failed" ? "Startup failed" : "1,25 sn"));
    assert(await report.evaluate(el => el.scrollWidth <= el.clientWidth));
  }
  await panel.close();
  console.log("Boot, progress, motion, error, dismissal and timing checks passed");
} finally {
  await browser.close();
}
