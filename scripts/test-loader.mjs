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
  console.log("Boot, progress, motion, error and dismissal checks passed");
} finally {
  await browser.close();
}
