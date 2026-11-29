# OpsPilot AI: Demo Video Transcript

Video: `OpsPilot_AI_Demo.mp4` · duration 2:48.9 · narrator: macOS voice Samantha (en_US) · C11 Hackathon | Group 4

## Introduction (0:00.0–0:12.8)

Hi everyone. This is OpsPilot AI, a multi-agent DevOps incident analysis suite that automates incident investigation, remediation guidance and incident response.

## Dashboard (0:12.8–0:29.2)

This is the OpsPilot dashboard, running live in production on Render. DevOps and SRE teams see incidents by severity, incident trends, the most affected services, and execution statistics for every agent, all in one place.

## Upload incident logs (0:29.2–0:49.9)

Let's run a real scenario. Our payment service is hitting database connection timeouts, its connection pool is exhausted, and payments are failing. I upload the application log, give the incident a title, and start the analysis. OpsPilot returns an incident ID immediately and runs the workflow in the background.

## Multi-agent orchestration (0:49.9–1:08.8)

A LangGraph workflow orchestrates five specialised agents. The Log Reader parses and classifies the logs, the Remediation agent determines the probable root cause, and the Cookbook agent builds a runbook. These three have finished. The JIRA and Notification agents wait for a human decision.

## Incident analysis (1:08.8–1:34.0)

Here is the completed incident: critical severity, a database connection failure in the payment service, also affecting checkout. Duplicate errors are grouped, with exact log lines and trace IDs as evidence. The root cause separates confirmed facts from hypotheses, with a confidence score. In this run, OpsPilot used its rule-based engine and curated remediation playbooks.

## Remediation cookbook (1:34.0–1:49.9)

The Cookbook agent turns the recommendations into a practical checklist, with expected results, validation checks and rollback guidance. Risky production changes are flagged for approval, and OpsPilot never runs commands itself.

## Human approval (1:49.9–2:05.7)

Now an engineer reviews the analysis, adds a comment and approves. The decision is recorded in the audit log. Only then do the JIRA and Notification agents run, and the Agent Monitor shows all five agents completed successfully.

## Jira integration (2:05.7–2:20.9)

Here is the ticket the JIRA agent created for this incident, OPS-4, with highest priority, the incident summary, severity, affected services, the probable root cause, recommended actions and log references.

## Slack notification (2:20.9–2:35.3)

The Notification agent posted this alert to our Slack incident channel: a critical incident in the payment service, the error summary, the probable root cause, the next steps, and a direct link to OPS-4.

## Closing (2:35.3–2:48.9)

From log upload to incident analysis, remediation guidance, a JIRA ticket and a Slack notification, OpsPilot AI brings incident response together in one platform. Thank you.
