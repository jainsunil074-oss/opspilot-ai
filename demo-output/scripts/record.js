// Records the real OpsPilot workflow on production with Chrome's screencast (CDP).
// Phase 1: opens OpsPilot, JIRA and Slack tabs; the USER signs in (nothing recorded, no credentials seen).
// Phase 2: when the GO file appears, drives the real UI and records frames + scene markers.
const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright-core");

const WORK = __dirname;
const PROFILE = path.join(WORK, "profile"); // temp browser profile, deleted after recording
const FRAMES = path.join(WORK, "frames");
const STATUS = path.join(WORK, "status.txt");
const GO = path.join(WORK, "GO");
const OPS = "https://opspilot-frontend-4n83.onrender.com";
const JIRA_HOME = "https://jainsunil074.atlassian.net/jira/your-work";
const SLACK_CHANNEL = "https://opspilot-incidents.slack.com/archives/C0CM749KZAB";
const LOG_FILE = "/Users/smac/Desktop/hachthonC11/opspilot-ai/demo-output/assets/payment-service-db-timeouts-v2.log";
const TITLE = "Payment service: DB connection timeouts";
const VIEW = { width: 1440, height: 810 }; // x 4/3 device scale = 1920x1080 frames

const status = (msg) => {
  const line = `${new Date().toISOString()} ${msg}`;
  fs.appendFileSync(STATUS, line + "\n");
  console.log(line);
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ------------------------------------------------------------------ screencast recorder
const markers = [];
let frameNo = 0;
let active = null; // { page, cdp }
const frameLog = fs.createWriteStream(path.join(WORK, "frames.jsonl"));

async function recordOn(page, label) {
  if (active && active.page === page) return;
  if (active) await active.cdp.send("Page.stopScreencast").catch(() => {});
  await page.bringToFront();
  const cdp = await page.context().newCDPSession(page);
  cdp.on("Page.screencastFrame", async ({ data, metadata, sessionId }) => {
    const file = `f${String(frameNo++).padStart(6, "0")}.jpg`;
    fs.writeFileSync(path.join(FRAMES, file), Buffer.from(data, "base64"));
    frameLog.write(JSON.stringify({ file, t: metadata.timestamp, tab: label }) + "\n");
    await cdp.send("Page.screencastFrameAck", { sessionId }).catch(() => {});
  });
  await cdp.send("Page.startScreencast", { format: "jpeg", quality: 88, maxWidth: 1920, maxHeight: 1080,
                                            everyNthFrame: 1 });
  active = { page, cdp };
}
function mark(name, extra = {}) {
  markers.push({ name, t: Date.now() / 1000, ...extra });
  fs.writeFileSync(path.join(WORK, "markers.json"), JSON.stringify(markers, null, 1));
  status(`marker ${name}`);
}

// ------------------------------------------------------------------ UI helpers (Streamlit)
async function smoothScroll(page, dy, steps = 12, delay = 70) {
  await page.mouse.move(VIEW.width * 0.62, VIEW.height * 0.6);
  for (let i = 0; i < steps; i++) {
    await page.mouse.wheel(0, dy / steps);
    await sleep(delay);
  }
}
async function scrollTop(page) {
  await page.mouse.move(VIEW.width * 0.62, VIEW.height * 0.6);
  for (let i = 0; i < 15; i++) await page.mouse.wheel(0, -1500);
  await sleep(500);
}
async function nav(page, name) {
  await page.getByRole("link", { name, exact: true }).first().click();
  await page.waitForLoadState("networkidle").catch(() => {});
  await sleep(1500);
}
async function waitFor(fn, { timeout = 300000, every = 1000, what = "condition" } = {}) {
  const start = Date.now();
  while (Date.now() - start < timeout) {
    try {
      if (await fn()) return true;
    } catch { /* page still rendering */ }
    await sleep(every);
  }
  throw new Error(`Timed out waiting for ${what}`);
}

// ------------------------------------------------------------------ main
(async () => {
  fs.mkdirSync(FRAMES, { recursive: true });
  fs.writeFileSync(STATUS, "");
  if (fs.existsSync(GO)) fs.unlinkSync(GO);

  const ctx = await chromium.launchPersistentContext(PROFILE, {
    channel: "chrome",
    headless: false,
    viewport: VIEW,
    deviceScaleFactor: 4 / 3,
    args: ["--disable-infobars", "--no-default-browser-check", "--disable-features=Translate"],
  });
  const ops = ctx.pages()[0] || (await ctx.newPage());
  await ops.goto(OPS, { waitUntil: "domcontentloaded", timeout: 180000 });
  const jira = await ctx.newPage();
  await jira.goto(JIRA_HOME, { waitUntil: "domcontentloaded" }).catch(() => {});
  const slack = await ctx.newPage();
  await slack.goto(SLACK_CHANNEL, { waitUntil: "domcontentloaded" }).catch(() => {});
  await ops.bringToFront();
  status("LOGIN_PHASE: sign in to OpsPilot (tab 1), JIRA (tab 2) and Slack (tab 3), then tell Claude 'done'.");

  // ---------------- wait for the user's go-ahead, then verify all three sessions
  await waitFor(async () => fs.existsSync(GO), { timeout: 45 * 60000, every: 2000, what: "GO file" });
  const opsReady = await ops.getByRole("button", { name: "Sign out" }).isVisible().catch(() => false);
  const jiraReady = /atlassian\.net/.test(jira.url()) && !/id\.atlassian\.com|\/login/.test(jira.url());
  const slackReady = /app\.slack\.com\/client\//.test(slack.url());
  status(`SESSION_CHECK opspilot=${opsReady} jira=${jiraReady} slack=${slackReady}`);
  if (!opsReady || !jiraReady || !slackReady) {
    status("NOT_READY: please finish signing in where =false, then tell Claude again.");
    fs.unlinkSync(GO);
    await waitFor(async () => fs.existsSync(GO), { timeout: 45 * 60000, every: 2000, what: "GO file (retry)" });
  }

  try {
    // ---- pre-flight (not recorded): knowledge base must be embedded with the real model
    await nav(ops, "Knowledge Base");
    await sleep(2500);
    const kbIndexed = await ops.getByText("indexed", { exact: true }).count();
    const kbModel = (await ops.getByText("openai/text-embedding-3-small").count()) > 0;
    status(`KB_CHECK indexed_docs=${kbIndexed} openai_embeddings=${kbModel}`);

    // ================= Scene 2: Dashboard
    await nav(ops, "Dashboard");
    await recordOn(ops, "opspilot");
    mark("dashboard_start");
    await sleep(3500);
    await smoothScroll(ops, 650, 16, 90);
    await sleep(2500);
    await smoothScroll(ops, 650, 16, 90);
    await sleep(2500);
    await scrollTop(ops);
    mark("dashboard_end");

    // ================= Scene 3: Upload logs and start analysis
    await nav(ops, "Log Upload");
    mark("upload_start");
    await sleep(1500);
    await ops.locator('input[type="file"]').first().setInputFiles(LOG_FILE);
    await waitFor(async () => (await ops.getByText("ready", { exact: true }).count()) > 0,
                  { timeout: 30000, what: "upload table" });
    await sleep(1500);
    await ops.getByLabel("Incident title (optional)").click();
    await ops.getByLabel("Incident title (optional)").pressSequentially(TITLE, { delay: 45 });
    await ops.keyboard.press("Tab");
    await sleep(1000);
    await ops.getByRole("button", { name: "Start analysis" }).click();
    mark("analysis_started");
    await waitFor(async () => (await ops.getByText("Analysis in progress").count()) > 0 ||
                              (await ops.getByText("Approval required").count()) > 0,
                  { timeout: 120000, what: "incident page" });
    await sleep(4000);
    mark("upload_end");

    // ================= Scene 4: Multi-agent orchestration (Agent Monitor, live)
    await nav(ops, "Agent Monitor");
    mark("agents_start");
    await waitFor(async () => (await ops.locator(".ops-step .st", { hasText: "succeeded" }).count()) >= 3,
                  { timeout: 360000, every: 1500, what: "first three agents to succeed" });
    mark("agents_three_done");
    await sleep(3000);
    await smoothScroll(ops, 500, 12, 90);
    await sleep(3000);
    await scrollTop(ops);
    mark("agents_end");

    // ================= Scene 5: Incident analysis
    await nav(ops, "Incident Analysis");
    await waitFor(async () => (await ops.getByText("Approval required").count()) > 0,
                  { timeout: 120000, what: "approval panel" });
    mark("analysis_start");
    await sleep(3500);
    await smoothScroll(ops, 520, 14, 90);
    await sleep(2500);
    await ops.getByRole("tab", { name: "Issues & evidence" }).click();
    await sleep(3500);
    await smoothScroll(ops, 450, 12, 90);
    await sleep(3000);
    await ops.getByRole("tab", { name: "Root cause & remediation" }).click();
    mark("rootcause_tab");
    await sleep(4000);
    for (let i = 0; i < 6; i++) {
      await smoothScroll(ops, 420, 14, 90);
      await sleep(2800);
    }
    const llmUsed = (await ops.getByText("method: LLM (grounded)").count()) > 0;
    status(`LLM_CHECK llm_used=${llmUsed}`);
    if (!llmUsed) throw new Error("ABORT_NO_LLM: remediation used the rule-based fallback; not approving");
    mark("analysis_end");

    // ================= Scene 6: Cookbook
    await scrollTop(ops);
    await smoothScroll(ops, 520, 10, 60);
    await ops.getByRole("tab", { name: "Cookbook" }).click();
    mark("cookbook_start");
    await sleep(3500);
    for (let i = 0; i < 4; i++) {
      await smoothScroll(ops, 450, 14, 90);
      await sleep(2600);
    }
    mark("cookbook_end");

    // ================= Scene 7a: Approve (creates exactly one JIRA ticket + one Slack message)
    await scrollTop(ops);
    mark("approve_start");
    await sleep(2000);
    await ops.getByLabel("Comment (optional)").click();
    await ops.getByLabel("Comment (optional)").pressSequentially("Approved: payment-service DB outage demo",
                                                                  { delay: 40 });
    await ops.keyboard.press("Tab");
    await sleep(800);
    await ops.getByRole("button", { name: "Approve", exact: true }).click();
    mark("approved_clicked");
    await waitFor(async () => (await ops.getByRole("tab", { name: "JIRA & Slack" }).count()) > 0 &&
                              (await ops.getByText("Approval required").count()) === 0 &&
                              (await ops.getByText("Analysis in progress").count()) === 0,
                  { timeout: 180000, every: 1500, what: "approval to finish" });
    await sleep(1500);
    await smoothScroll(ops, 520, 10, 60);
    await ops.getByRole("tab", { name: "JIRA & Slack" }).click();
    await sleep(2500);
    const link = ops.locator('a[href*="/browse/"]').first();
    await waitFor(async () => (await link.count()) > 0, { timeout: 60000, what: "JIRA link in OpsPilot" });
    const issueUrl = await link.getAttribute("href");
    const issueKey = issueUrl.split("/browse/")[1];
    mark("approve_end", { issueUrl, issueKey });
    await sleep(3500);

    // agents: all five
    await nav(ops, "Agent Monitor");
    mark("agents_all_start");
    await sleep(4500);
    mark("agents_all_end");

    // ================= Scene 7: JIRA (the ticket created by THIS incident)
    await jira.goto(issueUrl, { waitUntil: "domcontentloaded" });
    await waitFor(async () => (await jira.getByText(issueKey).count()) > 0, { timeout: 90000, what: "JIRA issue" });
    await jira.getByRole("button", { name: "Only necessary" }).click({ timeout: 3000 }).catch(() => {});
    await sleep(3000);
    await recordOn(jira, "jira");
    mark("jira_start", { issueKey });
    await sleep(4000);
    for (let i = 0; i < 4; i++) {
      await smoothScroll(jira, 380, 14, 90);
      await sleep(2800);
    }
    mark("jira_end");

    // ================= Scene 8: Slack (the message for THIS incident)
    await slack.goto(SLACK_CHANNEL, { waitUntil: "domcontentloaded" }).catch(() => {});
    const msg = slack.locator('[data-qa="message_container"], [data-qa="virtual-list-item"], [role="listitem"]',
                              { hasText: issueKey }).last();
    await waitFor(async () => (await msg.count()) > 0, { timeout: 90000, what: "Slack message" });
    await msg.scrollIntoViewIfNeeded();
    await sleep(2500);
    await recordOn(slack, "slack");
    const box = await msg.boundingBox();
    mark("slack_start", { box, dsf: 4 / 3 });
    await sleep(9000);
    await msg.hover().catch(() => {});
    await sleep(3000);
    mark("slack_end", { box: await msg.boundingBox() });

    // ================= Scene 9: back to the dashboard (counts now include this incident)
    await recordOn(ops, "opspilot");
    await nav(ops, "Dashboard");
    mark("closing_start");
    await sleep(5000);
    mark("closing_end");
    status("RECORDING_DONE");
  } catch (err) {
    status(`ERROR ${err.message}`);
    await ops.screenshot({ path: path.join(WORK, "error-opspilot.png") }).catch(() => {});
  } finally {
    if (active) await active.cdp.send("Page.stopScreencast").catch(() => {});
    frameLog.end();
    await sleep(500);
    await ctx.close();
  }
})();
