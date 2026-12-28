# Vaght · AI agents

[Introduction](index.md) · [Features](features.md) · **AI agents** · [Interfaces](interfaces.md) · [Deployment](deployment.md) · [فارسی](../fa/agents.md)

Set a 30-minute portfolio review with a ten-minute buffer. Check the time zone as a guest, reserve one slot and verify that rescheduling releases the original time.

<p align="center"><img src="../figures/ai.svg" alt="Request, assistant and review" width="496"></p>

## Try this request

> List my Vaght event types and their durations. Which one fits a half-hour portfolio review? Keep the booking page unchanged.

Open Copilot and check the active account, product and workspace. Choose a record you can inspect yourself. If several records match, identify the intended one before continuing.

![Vaght](../../images/assistant-guide.png)

## My hosted appointments

```mermaid
sequenceDiagram
    actor Person
    participant Run as Workflow
    participant P0 as Vaght
    Person->>Run: vaght_calendar
    Note over Person,Run: Check account, permissions and inputs
    Run->>P0: list_bookings
    P0-->>Run: Result or request for review
    Run-->>Person: Inspect the record and any outstanding decision
```

The diagram follows the published workflow definition. A free-form model request can choose a different route. Read the inputs and tool order below before starting.

A meeting link depends on the chosen provider. If calendar access was revoked, reconnect the host account and check conflicts again. Verify the guest link before sharing the invitation.

Open the booking from the guest’s time zone. Check the organizer’s calendar after a reschedule. If the meeting link is missing, verify the calendar connection before inviting the attendee again.

## Registered workflows

### Check availability and assessment kits

`interview_kit` · `resana.hire_copilot` · Tool sequence

**Inputs** —

1. `vaght.list_bookings`
2. `sohbat.list_interviews`
3. `tavan.list_assessments`

### My hosted appointments

`vaght_calendar` · `resana.hire_copilot` · Tool sequence

**Inputs** —

1. `vaght.list_bookings`

## Access and effects

<p align="center"><img src="../figures/access.svg" alt="Consent, scopes and restrictions" width="496"></p>

The list below describes registered tools. Product installation, consent, delegated scopes and the current role determine what a particular assistant can use. Direct product access and assistant access are checked separately.

`critical` × 7 · `outward` × 27 · `read` × 31 · `write` × 18

For a proposed change, compare the destination, contents, subject and effect with the source. Decline a stale proposal. After approval, open the resulting record in the product. For external actions, check the separate delivery or acceptance receipt.

[Interface and permission inventory](interfaces.md)

## Connect a model in Core

Configure inference on the Core service. Supply the credential through the server's secret manager. Keep it out of the browser, repository, image and logs. Free routes depend on provider capacity and the models currently in its catalogue.

```dotenv
CORE_AI_FREE_MODELS_ONLY=true
CORE_AI_OPENROUTER_DATA_COLLECTION=deny
CORE_AI_TRACE_CONTENT=false
```

For OpenRouter, provide `CORE_AI_OPENROUTER_API_KEY` on the server. Use a synthetic record and inspect the selected route, usage, cost, result and run identifier. A guided workflow may complete entirely through tools. Look for the actual inference receipt to confirm a model call.

## When a run stops

| Symptom | Next check |
| --- | --- |
| Tool unavailable | Check installation, account, scope and consent in that order. |
| Waiting for a decision | Inspect the revision, the eligible reviewer and required votes. |
| Incomplete model response | Keep the original draft. Inspect the finish reason and route capacity. |
| Unknown outcome after retry | Read the run history and target record before submitting another change. |

Track pending calendar synchronization separately from saved bookings. Inspect the booking record and the event in the connected calendar before retrying a meeting request. A delayed video link should not produce a second booking.

[Introduction](index.md) · [Features](features.md) · **AI agents** · [Interfaces](interfaces.md) · [Deployment](deployment.md)
