# OpsPilot AI: 3-minute demo video

C11 Hackathon | Group 4

| File | What it is |
|---|---|
| `OpsPilot_AI_Demo.mp4` | Final video: 2:48.9, 1920×1080 (16:9), 30 fps, H.264 + AAC, with an embedded English subtitle track |
| `OpsPilot_AI_Voiceover.wav` | Narration only (48 kHz mono) |
| `OpsPilot_AI_Subtitles.srt` | 38 timed subtitle cues, matching the video |
| `OpsPilot_AI_Transcript.md` | Full narration by scene, with timestamps |
| `OpsPilot_AI_Storyboard.md` | Scene, timing, screen action and narration for each scene |
| `assets/payment-service-db-timeouts.log` | The incident log uploaded in the video |
| `assets/payment-service-db-timeouts-v2.log` | Variant (different DB host, so a new dedup fingerprint) for a future re-record |
| `scripts/` | The recorder, title cards and video builder |

## What the video shows (all real)

Every app scene is a recording of the **production deployment on Render** (2026-11-29), following **one incident** end to end:

1. A payment-service log with DB connection timeouts and pool exhaustion is uploaded through the Log Upload page.
2. The LangGraph workflow runs: Log Reader, Remediation and Cookbook succeed; JIRA and Notification wait for approval.
3. Incident `f9c0d2a1` is classified **CRITICAL · database_connection · payment-service**, with grouped issues, log evidence, trace IDs, root cause (facts vs hypotheses, 55% confidence) and recommendations.
4. The runbook (Cookbook) appears with validation, rollback and danger flags.
5. An engineer approves. The ticket **[OPS-4](https://jainsunil074.atlassian.net/browse/OPS-4)** (Highest priority) is created, and the Slack alert is posted to `#all-opspilot-incidents`, both for the same incident.

**About the AI in this recording:** production's LLM credentials were failing at the time (`OpenAIAuthenticationError`, an OpenRouter key/base-URL problem on Render). OpsPilot therefore used its **rule-based engine and curated playbooks**, as designed. The narration says so, and makes no LLM claims. Once production's LLM is fixed, re-record to show LLM root-cause analysis and knowledge-base citations (see below).

**Privacy:**
* Logins happened in a separate, unrecorded phase. No credentials appear in the video.
* The JIRA cookie banner is cropped out. Slack is cropped to the bot message only, with no channel list or other people's messages.
* The temporary browser profile holding the JIRA and Slack sessions was deleted after recording.

## How it was made

| Step | Tool |
|---|---|
| Screen capture | Playwright (`playwright-core` 1.49) driving the installed Google Chrome, capturing with Chrome DevTools `Page.startScreencast`: sharper than Playwright video. JPEG frames plus timestamps and scene markers |
| Narration | macOS `say`, voice **Samantha** (en_US), rate 165 |
| Title / closing cards | HTML rendered to PNG by headless Chrome |
| Editing | FFmpeg 7.1.1 in Docker (`linuxserver/ffmpeg:7.1.1`): each scene's real footage is retimed to its narration (0.5×–1.6× speed, last frame held). Fades, letterboxing, crops, loudness normalisation (−16 LUFS), concat, `mov_text` subtitles |

Nothing was installed on the host apart from npm packages in a temporary folder.

## Regenerate

Requirements: macOS (for `say`), Docker, Node 20+, Google Chrome.

```bash
WORK=$(mktemp -d) && cp scripts/* "$WORK"/ && cd "$WORK"
npm init -y >/dev/null && npm install playwright-core@1.49.1
docker pull linuxserver/ffmpeg:7.1.1

# 1) Record: opens Chrome with OpsPilot, JIRA and Slack tabs. Sign in yourself, then:
node record.js &          # wait for "LOGIN_PHASE" in status.txt
touch GO                  # after signing in: recording starts (about 4 min, includes ONE Approve click)
mkdir take1 && mv frames frames.jsonl markers.json take1/

# 2) Build the video, subtitles and voice-over into ./out
python3 build_video.py "$PWD/out"
rm -rf profile            # delete the browser session data
```

`record.js` creates **one real JIRA ticket and one real Slack message** when it clicks Approve. It refuses to approve unless the analysis used the LLM (`ABORT_NO_LLM`); remove that guard if you intentionally record the rule-based mode. Upload `assets/payment-service-db-timeouts-v2.log`, or change the log, so duplicate prevention doesn't just link back to OPS-4 (24 h for JIRA, 60 min for Slack).

## Remaining manual steps

* **Optional, for the AI version:** fix the LLM on Render. On `opspilot-backend`, set `OPENAI_BASE_URL=https://openrouter.ai/api/v1` and a valid OpenRouter `OPENAI_API_KEY`. Then **Re-index** the knowledge-base documents and re-record.
* **Clean up:** an incident from an aborted second take ("Payment service: DB connection timeouts", awaiting approval) is still on production. **Reject** it in OpsPilot; this sends nothing.
* **Better voice:** for a more natural voice, install a free *Premium* macOS voice, change `VOICE` in `build_video.py`, and rebuild (no re-record needed).
