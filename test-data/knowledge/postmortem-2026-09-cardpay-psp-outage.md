# Postmortem: CardPay PSP invalid responses caused payment HTTP 500s (INC-2026-0917)

Date: 2026-09-17 · Severity: CRITICAL · Services: payment-api, checkout-web · Duration: 47 minutes

## Summary
payment-api returned HTTP 500 for ~38% of POST /v1/payments requests. The card processor CardPay
rolled out API version 2026-09 which changed the authorization response: `auth_result` moved under
`payment.authorization`. Our CardPayClient.parseAuthResponse dereferenced the old field and threw a
NullPointerException, surfaced to customers as HTTP 500 "upstream card processor returned invalid response".

## Detection
Error-rate alert on payment-api 5xx > 5% for 3 minutes. The circuit breaker for cardpay opened after
5 consecutive failures, which reduced load but did not restore payments because no fallback PSP was configured.

## Root cause
Unpinned PSP API version. CardPay serves the latest version unless the `CardPay-Version` header is sent.

## Resolution
1. Pinned `CardPay-Version: 2026-06` in the payment-api client config and redeployed (restored service).
2. Enabled failover routing to the secondary PSP (AdyenX) when the cardpay circuit breaker is OPEN.
3. Hardened parseAuthResponse to treat unknown response shapes as a retryable upstream error (HTTP 502),
   not a 500.

## Follow-ups
- Contract tests against the PSP sandbox for every new API version.
- Alert when the cardpay circuit breaker opens.
