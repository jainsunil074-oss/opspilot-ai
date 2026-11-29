// Renders the opening and closing title cards (1920x1080 PNG) with headless Chrome.
const path = require("path");
const { chromium } = require("playwright-core");

const OUT = process.argv[2];
const css = `
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body { width: 1920px; height: 1080px; background: #0B1F3A; color: #fff; font-family: Arial, Helvetica, sans-serif;
         display: flex; flex-direction: column; justify-content: center; padding: 0 160px; }
  .logo { width: 120px; height: 120px; border-radius: 50%; background: #F59E0B; display: flex; align-items: center;
          justify-content: center; margin-bottom: 56px; }
  .logo svg { width: 64px; height: 64px; }
  h1 { font-size: 120px; font-weight: 700; letter-spacing: -1px; }
  h2 { font-size: 52px; font-weight: 400; color: #F59E0B; margin-top: 24px; }
  p.tag { font-size: 36px; color: #CBD5E1; margin-top: 40px; }
  .team { position: absolute; left: 160px; bottom: 90px; font-size: 30px; color: #94A3B8; }
  .team b { color: #fff; }
  .pills { display: flex; flex-wrap: wrap; gap: 20px; margin-top: 56px; }
  .pill { font-size: 32px; padding: 16px 30px; border-radius: 999px; background: #14304F; color: #E2E8F0; }
  .end { font-size: 44px; color: #14B8A6; margin-top: 64px; font-weight: 700; }
`;
const bolt = `<svg viewBox="0 0 24 24" fill="#0B1F3A"><path d="M13 2L4 14h7l-1 8 9-12h-7z"/></svg>`;

const title = `<div class="logo">${bolt}</div>
  <h1>OpsPilot AI</h1>
  <h2>Multi-Agent DevOps Incident Analysis Suite</h2>
  <p class="tag">Automating Incident Analysis, Remediation and Response</p>
  <div class="team"><b>C11 Hackathon | Group 4</b> &nbsp;·&nbsp; Live on Render</div>`;

const closing = `<div class="logo">${bolt}</div>
  <h1 style="font-size:96px">From Logs to Actionable Insights</h1>
  <div class="pills"><span class="pill">Multi-Agent Analysis</span><span class="pill">LangGraph Orchestration</span>
    <span class="pill">Jira Automation</span><span class="pill">Slack Notifications</span></div>
  <div class="end">OpsPilot AI – Intelligent DevOps Incident Management</div>
  <div class="team"><b>C11 Hackathon | Group 4</b></div>`;

(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
  for (const [name, body] of [["title", title], ["closing", closing]]) {
    await page.setContent(`<html><head><style>${css}</style></head><body>${body}</body></html>`);
    await page.screenshot({ path: path.join(OUT, `${name}.png`) });
  }
  await browser.close();
  console.log("cards rendered");
})();
