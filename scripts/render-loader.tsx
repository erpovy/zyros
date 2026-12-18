import { readFileSync, writeFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { InfinityLoader } from "@/components/ui/loader-13";

const file = "zyros/hud/index.html";
const html = readFileSync(file, "utf8");
const slot = /<!-- loader-13 -->[\s\S]*?<!-- end loader-13 -->/;
if (!slot.test(html)) throw new Error("Missing boot loader slot");
const markup = renderToStaticMarkup(<InfinityLoader size={112}>Yükleniyor…</InfinityLoader>);
const output = html.replace(slot, () => `<!-- loader-13 -->\n      ${markup}\n      <!-- end loader-13 -->`
  .replace(/\r?\n/g, html.includes("\r\n") ? "\r\n" : "\n"));
if (process.argv.includes("--check")) {
  if (output !== html) throw new Error("Refresh the HUD with npm run loader");
} else {
  writeFileSync(file, output);
}
