import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";
import { chromium } from "playwright-core";

const browser = await chromium.launch({channel: process.platform === "win32" ? "msedge" : undefined});
try {
  const page = await browser.newPage({reducedMotion:"reduce"});
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  page.setDefaultTimeout(6000);
  await page.goto(pathToFileURL(process.argv[2] || "zyros/hud/index.html").href);
  await page.evaluate(() => {
    window.calls = [];
    window.pywebview = {api:{
      wake: () => calls.push("wake"),
      set_mic_paused: v => calls.push(["pause",v]),
      set_tts_muted: v => calls.push(["mute",v]),
      task_action: () => [],
    }};
  });
  const send = (event, data) => page.evaluate(([e,d]) => window.zyros.on(e,d),[event,data]);
  const view = view => send("voice_view",{view});
  const visible = selector => page.locator(selector).isVisible();
  assert.doesNotMatch(await page.textContent("#mic-badge"), /Mikrofon açık/i);
  await send("setup",{voice:true,wake_word:"Nova"});
  await send("state",{state:"idle"});
  await page.waitForSelector("#boot-splash",{state:"hidden"});
  assert.match(await page.textContent("#vh-caption"), /Nova/);
  await send("heard_ignored",{text:"private"});
  assert.doesNotMatch(await page.textContent("#voice-home"),/private/);
  for (const [width,height] of [[320,225],[390,740],[1024,600],[1320,820]]) {
    await page.setViewportSize({width,height});
    for (const id of ["vh-orb","vh-mic","vh-history","vh-tasks","vh-help","vh-settings"]) {
      const box = await page.locator("#"+id).boundingBox();
      assert(box && box.x >= 0 && box.y >= 0 && box.x+box.width <= width && box.y+box.height <= height,id);
    }
  }
  await page.click("#vh-orb");
  await page.click("#vh-mic");
  await page.click("#vh-volume");
  assert.deepEqual(await page.evaluate(()=>calls),["wake",["pause",true],["mute",true]]);
  await send("mic_state",{paused:true});
  assert.equal(await page.getAttribute("#vh-mic","aria-pressed"),"false");
  await send("mic_state",{paused:false});
  await send("mic_health",{ready:false,reconnecting:true});
  assert.equal(await page.textContent("#vh-title"),"Mikrofon bağlanıyor");
  await send("mic_health",{ready:false});
  assert.equal(await page.textContent("#vh-title"),"Mikrofon hazır değil");
  assert(await visible("#voice-home[data-quiet]"));
  await send("mic_health",{ready:true});
  assert(!await visible("#voice-home[data-quiet]"));
  await page.emulateMedia({reducedMotion:"no-preference"});
  for (const [state,title] of [["listening","Dinliyorum"],["thinking","Düşünüyorum"],["speaking","Konuşuyorum"]]) {
    await send("state",{state});
    await send(state === "speaking" ? "voice" : "mic",{level:.6});
    assert.equal(await page.textContent("#vh-title"),title);
  }
  await send("state",{state:"idle"});
  await send("history",{messages:[{role:"user",text:"Merhaba"}]});
  await view("history");
  assert.match(await page.innerText("#vh-panel"),/Merhaba/);
  await send("history",{messages:[]});
  assert(!await visible("#vh-panel"));
  await view("help");
  assert.match(await page.innerText("#vh-panel"),/Nova, Görevleri aç/);
  assert.match(await page.innerText("#vh-panel"),/Nova, Sonraki bölümü oku/);
  const scroll = async direction => {
    await send("voice_scroll",{direction});
    return page.locator("#vh-panel").evaluate(el => el.scrollTop);
  };
  assert(await scroll("down") > 0);
  assert.equal(await scroll("up"),0);
  await send("history",{messages:Array.from({length:30},(_,i)=>({role:"user",text:"Test "+i}))});
  await view("history");
  const bottom = await scroll("end");
  assert(bottom > 0);
  assert.equal(await scroll("start"),0);
  const reading = await scroll("down");
  assert(reading > 0 && reading < bottom);
  await send("reply",{text:"Yeni yanıt"});
  assert.equal(await page.locator("#vh-panel").evaluate(el => el.scrollTop),reading);
  await send("confirm",{question:"Devam edilsin mi?"});
  await view("cockpit");
  assert(await visible("#vh-approval #no"));
  assert.match(await page.innerText("#vh-confirm-hint"),/Hayır/);
  assert.equal(await page.evaluate(()=>document.activeElement.id),"no");
  await send("confirm_done",{approved:false});
  await view("settings");
  await page.waitForSelector("#settings");
  await view("close");
  assert(!await visible("#settings"));
  await page.click("#vh-tasks");
  await page.waitForSelector("#lab-tasks");
  await view("close");
  assert(!await visible("#lab"));
  await view("cockpit");
  assert(await visible(".app"));
  await view("home");
  await send("compact_mode",{compact:true});
  assert(!await visible("#voice-home"));
  await send("compact_mode",{compact:false});
  assert(await visible("#voice-home"));
  await send("setup",{voice:false});
  assert(!await visible("#voice-home"));
  assert.match(await page.textContent("#mic-badge"), /Yazılı mod/);
  await send("state",{state:"thinking"});
  await send("tool",{name:"skill_eposta_asistan",args:{action:"inbox"}});
  await send("state",{state:"confirm"});
  await send("state",{state:"thinking"});
  await send("tool_result",{name:"skill_eposta_asistan",result:"QA 4321"});
  assert.match(await page.locator(".trace-payload pre").last().textContent(), /QA 4321/);
  await send("tool",{name:"skill_youtube_play",args:{action:"search"}});
  await send("tool_result",{name:"skill_youtube_play",result:"HATA: sonuç yok"});
  assert.equal(await page.locator(".trace-pill").last().textContent(),"hata");
  assert.deepEqual(errors,[]);
  console.log("Voice home checks passed");
} finally {
  await browser.close();
}
