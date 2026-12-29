# Host and guest meetings

Open **Calendars** at `/app/calendars` or `/en/app/calendars`. Connect Google Calendar to check conflicts on the primary calendar. The default grant reads availability. To create Google Meet rooms, explicitly choose event writes and confirm the permissions in Core. Return to Calendars to verify synchronization and the active write target. A pending link prompts a status check on return. An administrator can enable locations in **Team → Booking page**.

Open **Event types** and choose a location. The picker shows the reason for a disabled option before you publish an event type.

| Location                | Host action                                                                                                                                                                       | Guest experience                                                                                                       |
| ----------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| Google Meet             | Select a synchronized Google write target first.                                                                                                                                  | A confirmed booking shows a waiting state while Calendar creates the meeting. Refresh the status if needed.            |
| Jitsi Meet              | Review the configured conference server. No link is needed.                                                                                                                       | Each confirmed booking gets a private room on that server.                                                             |
| Automatic Zoom          | Use a personal event type and an enrolled Zoom host account. No link is required.                                                                                                 | A fresh meeting is created after confirmation. A status panel checks the private booking until the guest link appears. |
| Zoom or Microsoft Teams | Paste a provider meeting link. Anyone with a confirmed booking for this event type can use this same room. Use the provider's lobby or a distinct meeting for private interviews. | The confirmation and management views show the provider and destination host.                                          |
| Sohbat                  | Enable the integration and this team location.                                                                                                                                    | The existing Sohbat integration handles the room.                                                                      |

Changing team permissions may require refreshing the event editor. Room links can grant access. Avoid sharing confirmation screenshots or management URLs. Opening an external room is always a separate guest action.

## Deployment

See [external Core configuration](../../docs/external-core.md) and [settings](../../docs/configuration.md). Keep Google credentials on Core. Web uses `APP_URL` matching `VAGHT_WEB_URL`, a private `SESSION_SECRET`, `API_INTERNAL_URL`, and the Core issuer. Supply `OIDC_PUBLIC_ISSUER` if the browser and server use different issuer origins. Keep `core.connections:write` in any `OIDC_SCOPES` override and sign in again when grants change.

Enable Google on the API and worker with `VAGHT_GOOGLE_CALENDAR=true` in HTTP platform mode. For Jitsi set `VAGHT_JITSI_BASE_URL` to a trusted HTTPS server, including any installation path. Review existing organization location policies before rollout. Serve the Next standalone app with `HOSTNAME=0.0.0.0`, the public directory (including `integrations/`) and `.next/static` behind your reverse proxy.

## Automatic Zoom

Provision the server-to-server Zoom account and host mapping on Core using `CORE_ZOOM_ACCOUNTS`. Keep credentials out of the web deployment. Run Core migrations, load the Vaght product manifest and enable `VAGHT_ZOOM_MANAGED_ENABLED=true` on the API and sync worker in HTTP platform mode. Permit `zoom_managed` under the organization's booking locations. The existing `zoom` option always uses a host-supplied link.

The editor checks the current host through `/v1/me`. A host without an enrolled account sees setup instructions. The guest page does not receive account identifiers or credentials. On confirmation, a pending booking shows a status panel. It polls the private booking at increasing intervals and offers a manual check. A provider error or changed reservation suppresses the join button. No guest receives a meeting host's start link.

## Acceptance checks in OpenSandbox

Use disposable organizations and synthetic guests. After installing the workspace dependencies, run these commands from `apps/web` in the sandbox.

```sh
pnpm run i18n
pnpm run typecheck
pnpm exec vitest run --maxWorkers=1
pnpm run build
```

1. In Persian and English, verify the initial Google selection is free/busy. Select event writes and review the scope in Core. Decline authorization and confirm the inactive link cannot enable Meet.
2. In the event editor, try a generic URL for Teams or Zoom and check that saving is disabled. Use a valid test meeting URL next. For Jitsi, check that the server appears and there is no editable room URL.
3. For automatic Zoom testing, register a synthetic account and host mapping on a disposable Core server. Replace the outbound Zoom HTTP transport in the test process as demonstrated in Core’s `tests/integration/test_zoom_booking.py`. Use only local traffic. Book a personal event and verify the pending response has no room URL. Process the queued booking with `vaght_sync.loops.process_writes`. Wait for the guest view to show the simulated join URL and confirm it agrees with the host view. Check that a returned Zoom start URL is absent.
4. In a separate browser context, open the public event page. Confirm the private link is absent before submission. Book an available slot. Compare the confirmed join destination with the management view and the authenticated host view. Keep navigation to the external room disabled for this check.
5. Verify the calendar draft URLs omit the management token. On a 390-pixel viewport verify that calendar and location controls fit with no horizontal scroll. Inspect provider icons for a local source, an adjacent translated name and an empty alternative text.
