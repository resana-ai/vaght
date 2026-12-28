# 6. No AI in the booking path, and none in the MVP

- Status: accepted
- Date: 2026-12-07

## Context

Scheduling must be deterministic and explainable; the spec (§7) says Vaght has no AI in the MVP and
`ai` is not in its Core module list. The prompts it lists (`availability_from_text`, `translate_page`,
`closure_notice_extract`) are post-MVP and panel-only drafts a person confirms.

## Decision

No call to `/platform/v1/ai/*` anywhere. Agents that call Vaght (Jooya, Core Copilot) bring their own
understanding of «Tuesday evening or Wednesday morning» and use `find_availability` and `create_booking`.
`prompts/` stays empty until a post-MVP prompt is added with its eval set.

## Consequences

- Nothing in the MVP degrades when no model answers: the manifest does not ask for `core.ai:use`.
- The buttons «از متن بساز» and «ترجمه کن» are absent, not disabled.
