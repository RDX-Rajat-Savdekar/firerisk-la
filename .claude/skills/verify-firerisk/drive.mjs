// Usage: node drive.mjs [url] [output folder]
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";

const [url = "http://localhost:8017", out = "verify-out"] = process.argv.slice(2);
const cache = path.join(os.homedir(), ".npm/_npx");
const places = [process.cwd(), ...(fs.existsSync(cache) ? fs.readdirSync(cache).map((d) => path.join(cache, d)) : [])];
const home = places.find((d) => fs.existsSync(path.join(d, "node_modules/playwright")));
if (!home) throw new Error("Playwright not found: npm i --no-save playwright");
const { chromium } = createRequire(path.join(home, "node_modules/"))("playwright");

fs.mkdirSync(out, { recursive: true });
const browser = await chromium.launch({ channel: "chromium" });
const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
page.on("console", (m) => m.type() === "error" && !/422/.test(m.text()) && errors.push(m.text()));
const api = async (p) => (await fetch(url + p)).json();
const text = (id) => page.locator(`#${id}`).textContent();
const shot = (name) => page.screenshot({ path: path.join(out, `${name}.png`) });
const claim = (ok, words) => { console.log(ok ? "ok  " : "FAIL", words); if (!ok) process.exitCode = 1; };
const legendSum = () => page.locator("#legend tr").evaluateAll((rows) => rows.filter((r) => !/fire seen|^squares/.test(r.textContent) && r.cells[1]?.textContent)
  .reduce((n, r) => n + (Number(r.cells[1].textContent.replaceAll(",", "")) || 0), 0));
const map = async (fx, fy) => { const b = await page.locator("#map").boundingBox(); await page.mouse.click(b.x + b.width * fx, b.y + b.height * fy); };
const { cells: total } = await api("/health");

// Hour by hour
await page.goto(url);
await page.waitForFunction(() => document.querySelectorAll("#legend tr").length > 3, null, { timeout: 30000 });
await page.waitForTimeout(2500);
claim(await legendSum() === total, `hour by hour: the legend counts all ${total} squares`);
await map(0.5, 0.5);
await page.locator("#trend svg").waitFor();
const cell = new URLSearchParams(new URL(page.url()).hash.slice(1)).get("cell");
const hours = await api(`/hourly/cells/${cell}`);
claim((await text("hour-place")).startsWith(`${Math.round(hours.ffwi[0])} at`), `clicked square shows the API's number (${hours.ffwi[0]})`);
await shot("1-hour-start");
const before = await text("time-label");
await page.click("#play");
await page.waitForTimeout(3000);
claim(await text("play") === "Pause" && await text("time-label") !== before, "play moves the clock");
await page.click("#play");
await page.locator("#time").fill("36");
claim((await text("hour-place")).startsWith(`${Math.round(hours.ffwi[36])} at`), `hour 36 shows the API's number (${hours.ffwi[36]})`);
await page.waitForTimeout(800);
await shot("2-hour-36");
for (const name of ["gust_ms", "rh", "temp_c", "wind_ms"]) {
  await page.selectOption("#hour-variable", name);
  await page.waitForFunction((n) => document.querySelector("#trend-title").textContent.startsWith(n), { gust_ms: "Gust", rh: "Humidity", temp_c: "Temperature", wind_ms: "Wind" }[name]);
  claim(await legendSum() === total, `${name}: the legend counts every square`);
}
await shot("3-wind");
const kept = page.url();
await page.reload();
await page.locator("#trend svg").waitFor();
claim(page.url() === kept, "a reload keeps the hour, the layer and the square");

// Daily data
await page.click("#mode-data");
await page.waitForFunction(() => /Strongest gust/.test(document.querySelector("#legend").textContent));
await page.waitForTimeout(1200);
claim(await legendSum() === total, "daily data: the legend counts every square");
await shot("4-daily");
await page.fill("#date", "2025-01-14");
await page.waitForFunction(() => /No weather forecast/.test(document.querySelector("#message").textContent));
claim(await legendSum() === total && /no data/.test(await text("legend")) && !/under 10/.test(await text("legend")), "a day without weather is all 'no data', not zero");

// Fire spread
await page.click("#mode-spread");
await page.locator("#test-note").waitFor();
await page.waitForTimeout(1500);
await shot("5-spread-test");
await map(0.97, 0.75);
await page.click("#run");
await page.waitForFunction(() => !document.querySelector("#message").hidden, null, { timeout: 40000 });
claim(/Cannot run/.test(await text("message")), `a spot that cannot burn is refused: ${await text("message")}`);
await map(0.36, 0.28);
await page.selectOption("#fire-hours", "12");
await page.click("#run");
await page.waitForFunction(() => !document.querySelector("#result").hidden || /Cannot/.test(document.querySelector("#message").textContent), null, { timeout: 60000 });
await page.waitForFunction(() => document.querySelector("#run").textContent !== "Simulating", null, { timeout: 60000 });
const acres = async () => (await text("hour-label")).match(/([\d,.]+) acres/g).map((s) => Number(s.replace(/[^\d.]/g, "")));
const end = await acres();
await page.waitForTimeout(700);
await shot("6-spread-hours");
await page.locator("#hour").fill("3");
const early = await acres();
claim(end[0] > early[0] && end[1] >= end[0], `the fire grows and "half agree" is the larger area: ${early} then ${end}`);

// Scorecard
await page.click("#mode-scorecard");
await page.locator("#rank-table").waitFor();
const rank = (await api("/scorecard/ranking")).targets.y_new_ignition.scores;
const shownRank = await page.locator("#rank-table tbody tr").evaluateAll((rows) => rows.map((r) => r.cells[3].textContent));
claim(shownRank.join() === Object.values(rank).map((r) => r.within_day_auc_big_days.toFixed(2)).join(), `scorecard: the ranking table shows the API's numbers (${shownRank})`);
await page.locator("#scorecard-panel button").click();
await page.waitForFunction(() => /Prob/.test(document.querySelector("#legend").textContent));
await page.waitForTimeout(800);
await shot("8-scorecard");
await page.locator("#rank-table").scrollIntoViewIfNeeded();
await shot("9-ranking");

// Town edge
await page.click("#mode-wui");
await page.locator("#wui-panel button").click();
await page.waitForFunction(() => /wildland/.test(document.querySelector("#legend").textContent));
await page.waitForTimeout(800);
const kinds = (await api("/wui/summary")).class_counts;
claim(Object.values(kinds).reduce((a, b) => a + b, 0) === total, "town edge: the classes add up to every square");
await shot("10-town-edge");

// Phone
await page.setViewportSize({ width: 375, height: 812 });
await page.click("#mode-hours");
await page.locator("#trend svg").waitFor();
await page.waitForTimeout(1200);
claim(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "phone width: nothing scrolls sideways");
await page.screenshot({ path: path.join(out, "7-phone.png"), fullPage: true });

claim(!errors.length, `no page errors ${errors.slice(0, 3).join(" | ")}`);
await browser.close();
