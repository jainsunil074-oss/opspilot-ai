// OpsPilot AI - 10-minute hackathon demo deck (structured: theme, layouts, placeholders, sections).
const path = require("path");
const pptxgen = require("pptxgenjs");
const React = require("react");
const ReactDOMServer = require("react-dom/server");
const sharp = require("sharp");
const fa = require("react-icons/fa");
const { applyTheme } = require(
  "/Users/smac/.claude/skills/synced/6d27e8b8-1d37-4bec-a6de-5cca3bc731eb_4a28334c-fe98-45bc-a6f1-868d639fed37/pptx/scripts/apply_theme.js"
);

const OUT = process.argv[2] || path.join(__dirname, "OpsPilot-AI-Demo.pptx");
const LIVE_URL = "opspilot-frontend-4n83.onrender.com";

const THEME = {
  name: "OpsPilot Incident",
  headFontFace: "Arial",
  bodyFontFace: "Calibri",
  colors: {
    dk1: "0F172A", // text: near-black slate
    lt1: "FFFFFF",
    dk2: "0B1F3A", // dominant: incident-room navy
    lt2: "EEF2F7", // light panel
    accent1: "F59E0B", // amber: alert / human approval
    accent2: "14B8A6", // teal: resolution
    accent3: "EF4444", // red: critical
    accent4: "94A3B8", // muted slate (captions on dark)
    accent5: "64748B", // slate (captions on light)
    accent6: "22C55E", // green: success
    hlink: "14B8A6",
    folHlink: "0D9488",
  },
};
const HEX = THEME.colors;

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.333 x 7.5 in
const TEAM = "C11 Hackathon | Group 4";
pres.title = "OpsPilot AI - Hackathon Demo";
pres.author = TEAM;
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
const C = pres.SchemeColor;

// ------------------------------------------------------------------ layouts
const W = 13.333;
const titlePh = (color) => ({
  placeholder: {
    options: { name: "title", type: "title", x: 0.6, y: 0.4, w: W - 1.2, h: 0.9, fontSize: 36, bold: true,
               color, valign: "middle", margin: 0 },
    text: "",
  },
});
const footer = (color) => [
  { text: { text: `OpsPilot AI  ·  ${TEAM}`, options: { x: 0.6, y: 7.0, w: 6, h: 0.3, fontSize: 10, color,
                                                       margin: 0 } } },
];

pres.defineSlideMaster({
  title: "Title Dark",
  background: { color: HEX.dk2 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.8, y: 2.1, w: W - 1.6, h: 1.4, fontSize: 60,
                                bold: true, color: C.background1, valign: "bottom", align: "left", margin: 0 }, text: "" } },
    { placeholder: { options: { name: "subtitle", type: "body", x: 0.8, y: 3.65, w: W - 1.6, h: 0.8, fontSize: 26,
                                color: C.accent1, valign: "top", margin: 0 }, text: "" } },
    { placeholder: { options: { name: "meta", type: "body", x: 0.8, y: 6.3, w: W - 1.6, h: 0.5, fontSize: 14,
                                color: C.accent4, valign: "middle", margin: 0 }, text: "" } },
  ],
});
pres.defineSlideMaster({
  title: "Content Light",
  background: { color: HEX.lt1 },
  objects: [titlePh(C.text1), ...footer(C.accent5)],
  slideNumber: { x: W - 1.1, y: 7.0, w: 0.5, h: 0.3, fontSize: 10, color: C.accent5, align: "right" },
});
pres.defineSlideMaster({
  title: "Content Dark",
  background: { color: HEX.dk2 },
  objects: [titlePh(C.background1), ...footer(C.accent4)],
  slideNumber: { x: W - 1.1, y: 7.0, w: 0.5, h: 0.3, fontSize: 10, color: C.accent4, align: "right" },
});

// ------------------------------------------------------------------ helpers
async function icon(Component, hex, size = 256) {
  const svg = ReactDOMServer.renderToStaticMarkup(React.createElement(Component, { color: "#" + hex, size }));
  const png = await sharp(Buffer.from(svg)).png().toBuffer();
  return "image/png;base64," + png.toString("base64");
}

/** Icon in a colored circle: the deck's recurring motif. */
async function iconCircle(slide, { x, y, d, fill, Icon, iconHex, name }) {
  slide.addShape(pres.shapes.OVAL, { x, y, w: d, h: d, fill: { color: fill }, line: { type: "none" },
                                     objectName: `${name} circle` });
  const pad = d * 0.27;
  slide.addImage({ data: await icon(Icon, iconHex), x: x + pad, y: y + pad, w: d - 2 * pad, h: d - 2 * pad,
                   altText: name, objectName: `${name} icon` });
}

const cardShadow = () => ({ type: "outer", color: "0F172A", opacity: 0.12, blur: 8, offset: 2, angle: 90 });

function text(slide, value, opts) {
  slide.addText(value, { isTextBox: true, margin: 0, valign: "top", ...opts });
}

// ------------------------------------------------------------------ slides
async function build() {
  // ============================== 1. Title
  pres.addSection({ title: "Opening" });
  let s = pres.addSlide({ masterName: "Title Dark", sectionTitle: "Opening" });
  s.addText("OpsPilot AI", { placeholder: "title" });
  s.addText("From raw logs to an approved fix in under a minute", { placeholder: "subtitle" });
  s.addText([
    { text: TEAM, options: { bold: true, color: C.background1 } },
    { text: `   ·   Live on Render   ·   ${LIVE_URL}` },
  ], { placeholder: "meta" });
  await iconCircle(s, { x: 0.8, y: 0.8, d: 1.0, fill: C.accent1, Icon: fa.FaBolt, iconHex: HEX.dk2,
                        name: "Logo" });
  s.addNotes(
    "[0:00-0:30] Hi, we're Group 4 from the C11 Hackathon, and this is OpsPilot AI. When production breaks, the first half hour is an engineer reading logs, " +
      "guessing at the cause, digging for old runbooks and writing the ticket. OpsPilot does that first response " +
      "with five AI agents, in under a minute, and a human stays in control. Everything you'll see is running live on Render."
  );

  // ============================== 2. Problem
  s = pres.addSlide({ masterName: "Content Light", sectionTitle: "Opening" });
  s.addText("Incident triage is still manual", { placeholder: "title" });
  const pains = [
    [fa.FaStream, "Thousands of noisy lines", "The real error hides among retries, health checks and duplicates."],
    [fa.FaQuestion, "Root cause is a guess", "Past postmortems and runbooks exist, but nobody finds them at 3 a.m."],
    [fa.FaPenFancy, "Paperwork slows the fix", "Tickets and team alerts are written by hand, in the middle of the outage."],
  ];
  const cardW = 3.75, gap = 0.425, top = 1.75;
  for (let i = 0; i < pains.length; i++) {
    const [Icon, head, body] = pains[i];
    const x = 0.6 + i * (cardW + gap);
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y: top, w: cardW, h: 3.55, rectRadius: 0.12,
      fill: { color: C.background2 }, line: { type: "none" }, objectName: `Pain card ${i + 1}` });
    await iconCircle(s, { x: x + 0.35, y: top + 0.35, d: 0.9, fill: C.accent3, Icon, iconHex: HEX.lt1,
                          name: `Pain ${i + 1}` });
    text(s, head, { x: x + 0.35, y: top + 1.45, w: cardW - 0.7, h: 0.85, fontSize: 21, bold: true, color: C.text1,
                    fontFace: THEME.headFontFace, objectName: `Pain ${i + 1} heading` });
    text(s, body, { x: x + 0.35, y: top + 2.4, w: cardW - 0.7, h: 1.0, fontSize: 16, color: C.accent5,
                    objectName: `Pain ${i + 1} text` });
  }
  text(s, "Every minute of manual triage is a minute of downtime.", { x: 0.6, y: 5.75, w: W - 1.2, h: 0.6,
    fontSize: 22, italic: true, color: C.text2, valign: "middle", objectName: "Problem takeaway" });
  s.addNotes(
    "[0:30-1:30] Three problems. One: the signal is buried, a single timeout shows up hundreds of times next to " +
      "harmless noise. Two: the root cause is a guess. The fix was often written down in a postmortem last quarter, " +
      "but nobody finds it mid-incident. Three: the paperwork. Someone has to write the JIRA ticket and alert the " +
      "team while the system is still down."
  );

  // ============================== 3. Solution: the agent pipeline
  pres.addSection({ title: "Solution" });
  s = pres.addSlide({ masterName: "Content Light", sectionTitle: "Solution" });
  s.addText("Five AI agents, one human decision", { placeholder: "title" });
  const steps = [
    [fa.FaFileAlt, "Log Reader", "Parses, de-duplicates and scores severity", C.text2],
    [fa.FaSearch, "Remediation", "Root cause with evidence and cited runbooks", C.text2],
    [fa.FaClipboardList, "Cookbook", "Step-by-step fix, rollback, danger flags", C.text2],
    [fa.FaUserCheck, "You approve", "Nothing leaves OpsPilot without a human", C.accent1],
    [fa.FaJira, "JIRA Ticket", "Ticket with root cause and log evidence", C.accent2],
    [fa.FaSlack, "Notification", "Slack alert linking the ticket", C.accent2],
  ];
  const d = 1.25, slotW = (W - 1.2) / steps.length, rowY = 1.95;
  for (let i = 0; i < steps.length; i++) {
    const [Icon, head, body, fill] = steps[i];
    const cx = 0.6 + slotW * i + slotW / 2;
    if (i < steps.length - 1) {
      s.addShape(pres.shapes.LINE, { x: cx + d / 2 + 0.08, y: rowY + d / 2, w: slotW - d - 0.16, h: 0,
        line: { color: C.accent5, width: 2, endArrowType: "triangle" }, objectName: `Flow arrow ${i + 1}` });
    }
    await iconCircle(s, { x: cx - d / 2, y: rowY, d, fill, Icon,
                          iconHex: fill === C.accent1 ? HEX.dk2 : HEX.lt1, name: head });
    text(s, head, { x: cx - slotW / 2 + 0.05, y: rowY + d + 0.25, w: slotW - 0.1, h: 0.45, fontSize: 18,
                    bold: true, align: "center", color: C.text1, fontFace: THEME.headFontFace,
                    objectName: `${head} label` });
    text(s, body, { x: cx - slotW / 2 + 0.1, y: rowY + d + 0.75, w: slotW - 0.2, h: 1.0, fontSize: 14,
                    align: "center", color: C.accent5, objectName: `${head} description` });
  }
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 0.6, y: 5.6, w: W - 1.2, h: 1.0, rectRadius: 0.1,
    fill: { color: C.background2 }, line: { type: "none" }, objectName: "Orchestration panel" });
  text(s, [
    { text: "Orchestrated by LangGraph. ", options: { bold: true, color: C.text1 } },
    { text: "Progress is saved in PostgreSQL, so a paused or interrupted incident resumes after a restart. " +
            "Agents never run commands on your infrastructure.", options: { color: C.text1 } },
  ], { x: 0.95, y: 5.6, w: W - 1.9, h: 1.0, fontSize: 16, valign: "middle", objectName: "Orchestration text" });
  s.addNotes(
    "[1:30-2:30] Here's the pipeline. The Log Reader parses any log format, collapses duplicates and scores severity. " +
      "Remediation finds the root cause. It must quote real log lines as evidence, and it searches our knowledge base " +
      "of runbooks and past incidents. The Cookbook agent turns that into a step-by-step runbook with rollback. Then it " +
      "stops and waits for a human. Only after Approve does the JIRA agent open a ticket and the Notification agent " +
      "alert Slack. LangGraph saves progress in Postgres, so nothing is lost if the server restarts."
  );

  // ============================== 4. Live demo
  pres.addSection({ title: "Demo" });
  s = pres.addSlide({ masterName: "Content Dark", sectionTitle: "Demo" });
  s.addText("Live demo: a failing checkout", { placeholder: "title" });
  const demo = [
    ["Upload the payment HTTP 500 sample log", "0:00"],
    ["Watch the five agents run live", "0:30"],
    ["Root cause, evidence and the cited postmortem", "1:30"],
    ["Runbook with rollback and danger flags", "2:30"],
    ["Approve: JIRA ticket and Slack alert appear", "3:30"],
  ];
  const rowH = 0.92;
  for (let i = 0; i < demo.length; i++) {
    const y = 1.65 + i * rowH;
    s.addShape(pres.shapes.OVAL, { x: 0.6, y: y + 0.08, w: 0.6, h: 0.6, fill: { color: C.accent1 },
                                   line: { type: "none" }, objectName: `Demo step ${i + 1} badge` });
    text(s, String(i + 1), { x: 0.6, y: y + 0.08, w: 0.6, h: 0.6, fontSize: 20, bold: true, align: "center",
                             valign: "middle", color: C.text2, objectName: `Demo step ${i + 1} number` });
    text(s, demo[i][0], { x: 1.45, y, w: 5.6, h: 0.76, fontSize: 19, color: C.background1, valign: "middle",
                          objectName: `Demo step ${i + 1} text` });
    text(s, demo[i][1], { x: 7.05, y, w: 0.8, h: 0.76, fontSize: 15, color: C.accent4, valign: "middle",
                          align: "right", objectName: `Demo step ${i + 1} time` });
  }
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 8.45, y: 1.65, w: 4.28, h: 4.5, rectRadius: 0.12,
    fill: { color: "14304F" }, line: { type: "none" }, objectName: "Watch-for panel" });
  await iconCircle(s, { x: 8.8, y: 1.95, d: 0.75, fill: C.accent2, Icon: fa.FaEye, iconHex: HEX.lt1,
                        name: "Watch for" });
  text(s, "Watch for", { x: 9.7, y: 1.95, w: 2.8, h: 0.75, fontSize: 22, bold: true, color: C.background1,
                         valign: "middle", fontFace: THEME.headFontFace, objectName: "Watch-for heading" });
  text(s, [
    { text: "A past CardPay postmortem cited as the related incident", options: { bullet: true, breakLine: true } },
    { text: "Facts kept apart from hypotheses, with a confidence score", options: { bullet: true, breakLine: true } },
    { text: "The ticket and Slack message appear only after Approve", options: { bullet: true } },
  ], { x: 8.8, y: 2.95, w: 3.65, h: 3.0, fontSize: 16, color: C.background1, paraSpaceAfter: 10,
       objectName: "Watch-for list" });
  text(s, `Live:  ${LIVE_URL}`, { x: 0.6, y: 6.4, w: 7.3, h: 0.4, fontSize: 15, color: C.accent2,
                                  valign: "middle", objectName: "Live URL" });
  s.addNotes(
    "[2:30-7:00] LIVE DEMO (about 4.5 minutes). Before presenting: open the site a minute early (free Render services " +
      "sleep after 15 min idle) and sign in; have JIRA and Slack open in other tabs.\n" +
      "1) Log Upload, Sample log files, Analyze on 02_payment_http_500.json. Say: 11 log lines from a payment API returning 500s.\n" +
      "2) Point at the live agent pipeline while it runs (about 30-60 s). Log Reader finds CRITICAL http_5xx in payment-api.\n" +
      "3) Root cause tab: the card processor changed its API format. Show confirmed facts vs hypotheses, the confidence " +
      "score, and the CardPay postmortem under Related historical incidents: it learned from our own past incident.\n" +
      "4) Cookbook tab: steps with expected result, validation and rollback; dangerous steps are flagged. Download .md if time.\n" +
      "5) Click Approve. Switch to JIRA: new Highest-priority OPS ticket with root cause and log evidence. Switch to Slack: " +
      "the OpsPilot AI bot message with Open ticket / Open in OpsPilot buttons.\n" +
      "BACKUP if the network fails: run the same flow on the local Docker stack (docker compose up)."
  );

  // ============================== 5. Trust
  pres.addSection({ title: "Why it works" });
  s = pres.addSlide({ masterName: "Content Light", sectionTitle: "Why it works" });
  s.addText("Built to be trusted in production", { placeholder: "title" });
  const trust = [
    [fa.FaBalanceScale, "Grounded, not guessed",
      "Evidence must match the logs word for word. Claims the logs can't support become hypotheses."],
    [fa.FaUserCheck, "Human approval, always",
      "Nothing reaches JIRA or Slack until an engineer clicks Approve. Every decision is audited."],
    [fa.FaLock, "Secrets never leak",
      "Keys, tokens and passwords are redacted before storage, logging or any LLM call."],
    [fa.FaShieldAlt, "Secure by default",
      "Role-based access, tenant isolation, 0 known CVEs, security tests on every pull request."],
  ];
  const tW = (W - 1.2 - 0.4) / 2, tH = 2.25;
  for (let i = 0; i < trust.length; i++) {
    const [Icon, head, body] = trust[i];
    const x = 0.6 + (i % 2) * (tW + 0.4), y = 1.6 + Math.floor(i / 2) * (tH + 0.35);
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w: tW, h: tH, rectRadius: 0.12, fill: { color: C.background1 },
      line: { color: "E2E8F0", width: 1 }, shadow: cardShadow(), objectName: `Trust card ${i + 1}` });
    await iconCircle(s, { x: x + 0.35, y: y + 0.4, d: 0.95, fill: C.accent2, Icon, iconHex: HEX.lt1,
                          name: head });
    text(s, head, { x: x + 1.55, y: y + 0.35, w: tW - 1.85, h: 0.55, fontSize: 21, bold: true, color: C.text1,
                    fontFace: THEME.headFontFace, valign: "middle", objectName: `${head} heading` });
    text(s, body, { x: x + 1.55, y: y + 0.95, w: tW - 1.85, h: 1.15, fontSize: 16, color: C.accent5,
                    objectName: `${head} text` });
  }
  s.addNotes(
    "[7:00-7:45] Why can a team trust this? Grounding: the AI can't invent evidence, because every quote is checked " +
      "against the real logs, and anything unverifiable is labelled a hypothesis. Human approval gates every external " +
      "action. Secrets are stripped before anything is stored or sent to the LLM. And it's secure by default: roles, " +
      "tenant isolation, a clean dependency audit and security tests in CI."
  );

  // ============================== 6. Results
  s = pres.addSlide({ masterName: "Content Light", sectionTitle: "Why it works" });
  s.addText("Measured on the live system", { placeholder: "title" });
  const stats = [
    ["~30 s", "logs to root cause and runbook", C.text2],
    ["$0.0012", "LLM cost per incident", C.accent2],
    ["6 / 6", "sample incidents classified correctly", C.accent1],
    ["194", "automated tests, 94.6% coverage", C.text2],
  ];
  const sW = (W - 1.2 - 3 * 0.35) / 4;
  for (let i = 0; i < stats.length; i++) {
    const [num, label, color] = stats[i];
    const x = 0.6 + i * (sW + 0.35);
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y: 1.85, w: sW, h: 3.2, rectRadius: 0.12,
      fill: { color: C.background2 }, line: { type: "none" }, objectName: `Stat card ${i + 1}` });
    text(s, num, { x: x + 0.05, y: 2.25, w: sW - 0.1, h: 1.3, fontSize: 40, bold: true, color, align: "center",
                   valign: "middle", fontFace: THEME.headFontFace, objectName: `Stat ${i + 1} value` });
    text(s, label, { x: x + 0.3, y: 3.75, w: sW - 0.6, h: 1.0, fontSize: 16, color: C.text1, align: "center",
                     objectName: `Stat ${i + 1} label` });
  }
  text(s, "Measured on Render with gpt-4o-mini via OpenRouter, November 2026. Accuracy is on the 6 bundled, " +
          "labelled incident scenarios.", { x: 0.6, y: 5.45, w: W - 1.2, h: 0.5, fontSize: 12, color: C.accent5,
                                            objectName: "Results source note" });
  s.addNotes(
    "[7:45-8:30] The numbers: about 30 seconds from upload to root cause and runbook. About a tenth of a cent in LLM " +
      "cost per incident. All six bundled incident scenarios classified correctly: database, payments, memory, auth, " +
      "Kubernetes and network. And 194 automated tests with 94.6% coverage, running in CI on every change."
  );

  // ============================== 7. Architecture
  s = pres.addSlide({ masterName: "Content Light", sectionTitle: "Why it works" });
  s.addText("One stack, from laptop to cloud", { placeholder: "title" });
  const boxes = [
    [fa.FaDesktop, "Streamlit UI", "7 pages, live progress"],
    [fa.FaServer, "FastAPI", "26 REST endpoints + SSE"],
    [fa.FaProjectDiagram, "LangGraph", "5 agents, approval gate"],
    [fa.FaDatabase, "PostgreSQL", "pgvector knowledge base"],
  ];
  const bW = 2.55, bGap = (W - 1.2 - 4 * bW) / 3, bY = 1.75, bH = 1.9;
  for (let i = 0; i < boxes.length; i++) {
    const [Icon, head, body] = boxes[i];
    const x = 0.6 + i * (bW + bGap);
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y: bY, w: bW, h: bH, rectRadius: 0.12,
      fill: { color: i === 2 ? C.text2 : C.background2 }, line: { type: "none" }, objectName: `${head} box` });
    await iconCircle(s, { x: x + bW / 2 - 0.35, y: bY + 0.2, d: 0.7, fill: i === 2 ? C.accent1 : C.text2, Icon,
                          iconHex: i === 2 ? HEX.dk2 : HEX.lt1, name: head });
    text(s, head, { x: x + 0.1, y: bY + 1.0, w: bW - 0.2, h: 0.4, fontSize: 18, bold: true, align: "center",
                    color: i === 2 ? C.background1 : C.text1, fontFace: THEME.headFontFace, objectName: `${head} name` });
    text(s, body, { x: x + 0.1, y: bY + 1.4, w: bW - 0.2, h: 0.4, fontSize: 14, align: "center",
                    color: i === 2 ? C.accent4 : C.accent5, objectName: `${head} detail` });
    if (i < boxes.length - 1) {
      s.addShape(pres.shapes.LINE, { x: x + bW + 0.08, y: bY + bH / 2, w: bGap - 0.16, h: 0,
        line: { color: C.accent5, width: 2, endArrowType: "triangle" }, objectName: `Stack arrow ${i + 1}` });
    }
  }
  // External services hang off LangGraph
  const lgCx = 0.6 + 2 * (bW + bGap) + bW / 2;
  s.addShape(pres.shapes.LINE, { x: lgCx, y: bY + bH + 0.05, w: 0, h: 0.5,
    line: { color: C.accent5, width: 2, endArrowType: "triangle" }, objectName: "To externals arrow" });
  const ext = [[fa.FaBrain, "OpenRouter LLM"], [fa.FaJira, "JIRA Cloud"], [fa.FaSlack, "Slack"]];
  const eW = 2.0, eY = bY + bH + 0.65, eStart = lgCx - (3 * eW + 2 * 0.2) / 2;
  for (let i = 0; i < ext.length; i++) {
    const [Icon, name] = ext[i];
    const x = eStart + i * (eW + 0.2);
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y: eY, w: eW, h: 0.6, rectRadius: 0.1, fill: { color: C.background1 },
      line: { color: C.accent2, width: 1.5 }, objectName: `${name} chip` });
    s.addImage({ data: await icon(Icon, HEX.accent2), x: x + 0.18, y: eY + 0.15, w: 0.3, h: 0.3, altText: name,
                 objectName: `${name} icon` });
    text(s, name, { x: x + 0.55, y: eY, w: eW - 0.6, h: 0.6, fontSize: 14, color: C.text1, valign: "middle",
                    objectName: `${name} label` });
  }
  const runs = [[fa.FaDocker, "Docker Compose locally"], [fa.FaCloud, "Render Blueprint in the cloud"],
                [fa.FaGithub, "GitHub Actions CI on every PR"]];
  const rW = (W - 1.2 - 2 * 0.35) / 3, rY = 5.75;
  for (let i = 0; i < runs.length; i++) {
    const [Icon, label] = runs[i];
    const x = 0.6 + i * (rW + 0.35);
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y: rY, w: rW, h: 0.75, rectRadius: 0.1,
      fill: { color: C.background2 }, line: { type: "none" }, objectName: `${label} chip` });
    s.addImage({ data: await icon(Icon, HEX.dk2), x: x + 0.3, y: rY + 0.2, w: 0.35, h: 0.35, altText: label,
                 objectName: `${label} icon` });
    text(s, label, { x: x + 0.85, y: rY, w: rW - 1.0, h: 0.75, fontSize: 16, color: C.text1, valign: "middle",
                     objectName: `${label} text` });
  }
  s.addNotes(
    "[8:30-9:15] Under the hood, all in Python: a Streamlit UI, a FastAPI backend with live progress over server-sent " +
      "events, LangGraph orchestrating the five agents, and Postgres with pgvector holding incidents, workflow " +
      "checkpoints and the knowledge base. The LLM goes through OpenRouter; JIRA and Slack are the real APIs. " +
      "The same containers run on a laptop with Docker Compose and on Render from one Blueprint file, and CI checks every PR."
  );

  // ============================== 8. Close
  pres.addSection({ title: "Close" });
  s = pres.addSlide({ masterName: "Content Dark", sectionTitle: "Close" });
  s.addText("From log chaos to an approved plan", { placeholder: "title" });
  await iconCircle(s, { x: 0.6, y: 1.75, d: 0.75, fill: C.accent1, Icon: fa.FaRoute, iconHex: HEX.dk2,
                        name: "Next" });
  text(s, "What's next", { x: 1.55, y: 1.75, w: 5, h: 0.75, fontSize: 24, bold: true, color: C.background1,
                           valign: "middle", fontFace: THEME.headFontFace, objectName: "Next heading" });
  text(s, [
    { text: "SSO and MFA for enterprise sign-in", options: { bullet: true, breakLine: true } },
    { text: "PagerDuty and Microsoft Teams integrations", options: { bullet: true, breakLine: true } },
    { text: "Direct ingestion from Datadog, Elastic and CloudWatch", options: { bullet: true, breakLine: true } },
    { text: "Auto-generated postmortems for the knowledge base", options: { bullet: true } },
  ], { x: 0.6, y: 2.8, w: 6.6, h: 3.0, fontSize: 19, color: C.background1, paraSpaceAfter: 12,
       objectName: "Next steps list" });
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 7.9, y: 1.75, w: 4.83, h: 4.05, rectRadius: 0.14,
    fill: { color: "14304F" }, line: { type: "none" }, objectName: "Try it panel" });
  text(s, "Try it live", { x: 8.3, y: 2.1, w: 4.0, h: 0.5, fontSize: 22, bold: true, color: C.accent1,
                           fontFace: THEME.headFontFace, objectName: "Try it heading" });
  text(s, LIVE_URL, { x: 8.3, y: 2.7, w: 4.1, h: 0.5, fontSize: 16, color: C.accent2, objectName: "Try it URL" });
  text(s, "Questions?", { x: 8.3, y: 4.1, w: 4.1, h: 1.1, fontSize: 44, bold: true, color: C.background1,
                          valign: "middle", fontFace: THEME.headFontFace, objectName: "Questions" });
  s.addNotes(
    "[9:15-10:00] To close: OpsPilot turns log chaos into an approved plan in under a minute, without taking the " +
      "decision away from people. Next we'd add SSO, PagerDuty and Teams, pull logs straight from Datadog or " +
      "CloudWatch, and generate postmortems that feed back into the knowledge base, so it gets smarter with every " +
      "incident. It's live at the URL on screen. Thank you, happy to take questions."
  );

  await pres.writeFile({ fileName: OUT });
  await applyTheme(OUT, THEME);
  console.log("wrote", OUT);
}

build().catch((err) => {
  console.error(err);
  process.exit(1);
});
