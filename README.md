<p align="center"><img src="apps/web/public/reference/mark.svg" alt="Vaght" width="64" height="64"></p>

<h1 align="center">Vaght</h1>

<p align="center"><strong>Book an interview that works in both time zones</strong></p>

Vaght lets candidates choose an interview time from the hours your team can actually offer. Set buffers and notice periods, share a booking link and keep the meeting details together when someone needs to reschedule.

<p align="center">
<a href="docs/guide/en/features.md"><img src="docs/guide/badges/features.svg" alt="11 Guides" height="28"></a>
<a href="docs/guide/en/interfaces.md#http-operations"><img src="docs/guide/badges/interfaces.svg" alt="123 API" height="28"></a>
<a href="docs/guide/en/agents.md#registered-workflows"><img src="docs/guide/badges/agents.svg" alt="2 Workflows" height="28"></a>
<a href="docs/guide/en/interfaces.md#mcp-tools"><img src="docs/guide/badges/tools.svg" alt="83 MCP tools" height="28"></a>
<a href="docs/guide/en/deployment.md#deploy-kubernetes"><img src="docs/guide/badges/kubernetes.svg" alt="5 Workloads" height="28"></a>
</p>

<p align="center">
<a href="DEVELOPMENT.md"><img src="docs/guide/badges/python.svg" alt="Python" height="28"></a>
<a href="docs/guide/en/interfaces.md"><img src="docs/guide/badges/fastapi.svg" alt="FastAPI" height="28"></a>
<a href="docs/architecture/system.json"><img src="docs/guide/badges/postgres.svg" alt="PostgreSQL" height="28"></a>
<a href="docs/guide/en/index.md"><img src="docs/guide/badges/web.svg" alt="Next.js" height="28"></a>
</p>

<p align="center">
<a href="docs/guide/en/index.md">Start here</a> · <a href="docs/guide/en/features.md">Features</a> · <a href="docs/guide/en/agents.md">AI agents</a> · <a href="docs/guide/en/deployment.md#deploy-kubernetes">Kubernetes</a> · <a href="docs/guide/en/deployment.md#deploy-infrastructure">OpenTofu &amp; Terraform</a> · <a href="docs/guide/en/interfaces.md">API and MCP</a> · <a href="docs/explore.html">Interactive manual (open from checkout)</a>
</p>

<p align="center">
<a href="docs/guide/en/features.md">
<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/journey.png">
  <img src="docs/images/journey.gif" alt="Vaght workflow. Set working hours → Set booking rules → Manage a reservation" width="100%">
</picture>
</a>
</p>

**1** [Set working hours](docs/guide/en/features.md#topic-availability) · **2** [Set booking rules](docs/guide/en/features.md#topic-event-types) · **3** [Manage a reservation](docs/guide/en/features.md#topic-guest-changes)

### Inside Vaght

Turn availability into an interview both people can keep. Booking pages and meeting scheduling with a Jalali calendar — free times, one-time links for candidates, round-robin and panels, reminders.

[![Vaght home in dark mode](docs/images/resana-dark.png)](docs/guide/en/index.md)

## Start with a real task

### Book an interview across time zones

Set a 30-minute portfolio review with a ten-minute buffer. Check the time zone as a guest, reserve one slot and verify that rescheduling releases the original time.

**[Find a meeting type by owner, length or availability and see which pages are active.](docs/guide/en/features.md#topic-event-types)**

![Find a meeting type by owner, length or availability and see which pages are active.](docs/images/workspace.png)

### Follow the workflow

<p align="center"><img src="docs/guide/figures/guide-availability.svg" alt="Set working hours" width="624"></p>

| Step | Guide | How to check your work |
| --- | --- | --- |
| 1 | [Set working hours](docs/guide/en/features.md#topic-availability) | Open the public booking page and check one expected time against your calendar. |
| 2 | [Set booking rules](docs/guide/en/features.md#topic-event-types) | Check the duration, notice period and meeting location from the guest’s perspective. |
| 3 | [Manage a reservation](docs/guide/en/features.md#topic-guest-changes) | Reopen the reservation after a change and confirm its time and status. |

**[Set weekly working hours in the host’s time zone.](docs/guide/en/features.md#topic-availability)**

![Set weekly working hours in the host’s time zone.](docs/images/workflow.png)

> [!TIP]
> **The organizer and guest see the same instant.** Open the booking from the guest’s time zone. Check the organizer’s calendar after a reschedule. If the meeting link is missing, verify the calendar connection before inviting the attendee again.

The web client requests approval access at sign-in. If that permission is declined, follow the link to Core for the decision. Calendar availability and video meeting creation require their own connections.

**[Preview available 45-minute portfolio reviews in London.](docs/guide/en/features.md#topic-host-profile)**

![Preview available 45-minute portfolio reviews in London.](docs/images/detail.png)

### Find a booked interview

Search by guest or meeting title. Switch between your calendar and team bookings to locate the right host before rescheduling. To change future availability, edit the event type instead.

**[Find upcoming bookings by guest or meeting.](docs/guide/en/features.md#topic-host-bookings)**

![Find upcoming bookings by guest or meeting.](docs/images/page.png)

## AI agents and human review

<p>
<a href="docs/guide/en/agents.md"><img src="docs/guide/badges/copilot.svg" alt="AI assistant" height="28"></a>
<a href="docs/guide/en/agents.md#access-and-effects"><img src="docs/guide/badges/permissions.svg" alt="Permissions" height="28"></a>
</p>

Open Copilot in the relevant account. Try this request against a record you can inspect.

<p align="center"><img src="docs/guide/figures/ai.svg" alt="Request, assistant and review in Vaght" width="624"></p>

> [!NOTE]
> List my Vaght event types and their durations. Which one fits a half-hour portfolio review? Keep the booking page unchanged.

Choose **My hosted appointments** in the workflow guide. The registered agent is `resana.hire_copilot`. This sequence uses registered tools. A meeting link depends on the chosen provider. If calendar access was revoked, reconnect the host account and check conflicts again. Verify the guest link before sharing the invitation.

<details>
<summary>Trace the agent’s tool calls</summary>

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

</details>

> [!IMPORTANT]
> Check the active account and workspace before confirming a proposal. If a tool stops at a permission or approval step, inspect the saved record before retrying.

[![The Vaght AI guide and example request](docs/images/assistant-guide.png)](docs/guide/en/agents.md)

> [!CAUTION]
> Rescheduling can leave a stale meeting link in someone’s calendar. Check the invitation each participant received and the status of the original slot.

**[Filter active event types by title and check the duration of each slot.](docs/guide/en/features.md#topic-event-types)**

![Filter active event types by title and check the duration of each slot.](docs/images/context.png)

## System design

Vaght associates each booking with a host, availability window and guest. Check the time zone and the calendar connection before sharing a meeting link. Use Vaght for availability, Sohbat for the interview structure and Tavan for assessments. The Core interview guide lists what each connected service can provide.

[![Vaght system architecture, components and data flow](docs/images/system-design.png)](docs/images/system-design.svg)

Open the [architecture explorer](docs/architecture/explore.html) in your checkout. Select a service to follow the request, trace a Copilot review or change replica counts to see how Kubernetes resource requests change.

[Open the vector diagram](docs/images/system-design.svg) · [Diagram source](docs/architecture/system.py) · [Components and data paths](docs/architecture/system.json) · [Rendering instructions](docs/architecture/render.md)

<details>
<summary>Trace an individual request</summary>

```mermaid
flowchart LR
  U["Interview coordinator"] --> W["Event and availability"]
  W --> P["Vaght API"]
  P --> C["Time zone and conflicts"]
  C --> S[("A booking")]
  U -. "Connected workflow" .-> A["Resana Copilot"]
  A --> G["Core identity and tool policy"]
  G --> P
  A -. "Optional inference" .-> M["Model router"]
  S --> V["Bookings"]
```

</details>

**123 documented HTTP operations** · **83 MCP tools** · **2 guided workflows** · **11 feature guides**

Use the [interface inventory](docs/guide/en/interfaces.md) to identify the operation and its product. The [interactive reference](apps/web/public/reference/index.html) includes the exported request and response definitions. A registered tool still needs the relevant user's access and an enabled product.

## Install with Docker

<p>
<a href="docs/guide/en/deployment.md#deploy-docker"><img src="docs/guide/badges/docker.svg" alt="Docker Compose" height="28"></a>
</p>

Run these commands in a checkout of this repository with Docker, Compose v2 and Make available. The Make target prepares .env.dev and combines compose.yaml with compose.core.yaml. Leave the bundled Core port available. Use two separate browser profiles for the host and a guest. Connect an external calendar only for an authorized account.

```bash
set -eu
test -f .env.dev || cp .env.dev.example .env.dev
make dev
```

Open [the development site](http://localhost:3500). Reserve the published host ports `2525`, `3500`, `8025`, `8080`, `9500`, `55432` when running the complete development stack. Use the same Compose project when reading the logs.

```bash
docker compose -f compose.yaml -f compose.core.yaml ps
docker compose -f compose.yaml -f compose.core.yaml logs --tail=60 web api sync scheduler
```

[Deployment guide](docs/guide/en/deployment.md) · [First workflow](docs/guide/en/features.md) · [Developer setup](DEVELOPMENT.md)

## Kubernetes and Helm

<p>
<a href="docs/guide/en/deployment.md#deploy-kubernetes"><img src="docs/guide/badges/helm.svg" alt="Helm" height="28"></a>
</p>

<p align="center"><img src="docs/guide/figures/kubernetes.svg" alt="Vaght Helm chart and 5 workloads" width="624"></p>

The [vaght chart](deploy/helm/vaght/Chart.yaml) describes 5 application components. Inspect its [values](deploy/helm/vaght/values.yaml) and render a preview before selecting an environment.

```bash
set -eu
umask 077
chart=deploy/helm/vaght
helm dependency build "$chart" --skip-refresh
helm lint "$chart"
preview=$(mktemp)
helm template vaght "$chart" --namespace resana > "$preview"
grep '^kind:' "$preview" | sort | uniq -c
printf 'Review %s locally\n' "$preview"
```

| Chart key | Enabled | Replicas | CPU request | Memory request | Autoscaling |
| --- | --- | --- | --- | --- | --- |
| `components.web` | Yes | 3 | 150m | 192Mi | HPA 3–16 |
| `components.api` | Yes | 3 | 250m | 256Mi | HPA 3–20 |
| `components.relay` | Yes | 1 | 50m | 160Mi | Off |
| `components.consumer` | Yes | 1 | 100m | 192Mi | KEDA 1–4 |
| `components.sync` | Yes | 2 | 100m | 192Mi | KEDA 2–8 |

At the chart minimum, 10 application pods request 1.55 CPU cores and 2,080 MiB of RAM. [Compare replica counts](docs/explore.html?lang=en#kubernetes) in the downloaded guide and export the estimate as JSON.

The table shows requests per replica and the chart’s autoscaling range. A dash means the value is unspecified. KEDA workloads require its operator and event sources.

> [!WARNING]
> Allow capacity for data services, system pods and overlapping replicas during a rollout. Keep cluster credentials and production values out of the checkout.

Track pending calendar synchronization separately from saved bookings. Inspect the booking record and the event in the connected calendar before retrying a meeting request. A delayed video link should not produce a second booking.

## Ansible release checks

<p>
<a href="docs/guide/en/deployment.md#deploy-ansible"><img src="docs/guide/badges/ansible.svg" alt="Ansible" height="28"></a>
</p>

Use [the release playbook](deploy/ansible/release.yml) from the product checkout. The initial check leaves the cluster unchanged. Prepare an absolute, private values file for your target environment.

```bash
python3.13 -m venv .release-venv
. .release-venv/bin/activate
python -m pip install ansible==13.8.0
ansible-galaxy collection list kubernetes.core
helm version --short
ansible-playbook -i localhost, deploy/ansible/release.yml --check
```

[Review values, rollout and recovery](docs/guide/en/deployment.md) before enabling an install. Choose a single owner for a release. Check the existing state before switching tools.

## OpenTofu, Terraform and GitOps

<p>
<a href="docs/guide/en/deployment.md#deploy-infrastructure"><img src="docs/guide/badges/tofu.svg" alt="OpenTofu" height="28"></a>
<a href="deploy/cloud/preview/main.tf"><img src="docs/guide/badges/terraform.svg" alt="Terraform" height="28"></a>
<a href="docs/guide/en/deployment.md#deploy-vagrant"><img src="docs/guide/badges/vagrant.svg" alt="Vagrant" height="28"></a>
<a href="docs/guide/en/deployment.md#deploy-flux"><img src="docs/guide/badges/flux.svg" alt="Flux GitOps" height="28"></a>
</p>

<p align="center"><img src="docs/guide/figures/infrastructure.svg" alt="OpenTofu, Helm and Terraform" width="624"></p>

Compare a local render of the vaght chart with the Helm provider. Install Python 3.10+, Helm 3 and one of the two supported engines. Pick one command and set the preview Kubernetes version to match your target.

```bash
python3 deploy/cloud/run.py preview tofu --kube-version 1.35.0
python3 deploy/cloud/run.py preview terraform --kube-version 1.35.0
```

The sample chart renders **54 Kubernetes objects** without test hooks. Open the [OpenTofu guide](docs/explore.html?lang=en&engine=tofu#infrastructure) or [Terraform guide](docs/explore.html?lang=en&engine=terraform#infrastructure) in the checkout to compare the JSON counts, then review the plan with the release owner.

| Path | What it does |
| --- | --- |
| [OpenTofu and Terraform](deploy/cloud/preview/main.tf) | Compare resources by kind with a provider plan. The preview has no writable release. |
| [Remote state](deploy/cloud/release/main.tf) | Prepare a separate stage, review the Kubernetes namespace and lock state before applying a plan. |
| [Vagrant lab](deploy/cloud/Vagrantfile) | Package the chart at HEAD. Compare both engines in an isolated Ubuntu or Debian guest. |
| [Flux GitOps](deploy/cloud/run.py) | Generate a suspended HelmRelease for a reviewed Git source and a namespace-scoped values Secret. |

### Verify a release from GitHub and GHCR

<p>
<a href="docs/releases.md"><img src="docs/guide/badges/ghcr.svg" alt="GHCR" height="28"></a>
<a href=".github/workflows/release.yml"><img src="docs/guide/badges/signatures.svg" alt="Signatures" height="28"></a>
</p>

[Download the release package](https://github.com/resana-ai/vaght/releases) · [Browse GitHub Packages](https://github.com/orgs/resana-ai/packages)

Before rolling out Vaght, match the signed container images to the Helm chart and Git commit. The [release guide](docs/releases.md) lists the image paths, checksums and verification commands.

[Follow the release, VM and GitOps instructions](docs/guide/en/deployment.md) · [Explore the interactive guide](docs/explore.html#infrastructure)

## Explore the guides

[![Vaght interactive manual in dark mode](docs/images/manual-dark.png)](docs/explore.html)

Open `docs/explore.html` from the checkout in your browser. Select a numbered part of the illustration, search for a feature with **Ctrl+K** and follow its links to the relevant API and agent tools. The Markdown editions work directly in the repository.

[English guides](docs/guide/en/index.md) · [Workflow steps](docs/guide/en/agents.md) · [API inventory](docs/guide/en/interfaces.md)

[Docker Compose](docs/guide/en/deployment.md#deploy-docker) · [Helm](docs/guide/en/deployment.md#deploy-kubernetes) · [Ansible](docs/guide/en/deployment.md#deploy-ansible) · [OpenTofu and Terraform](docs/guide/en/deployment.md#deploy-infrastructure) · [Vagrant](docs/guide/en/deployment.md#deploy-vagrant) · [Flux](docs/guide/en/deployment.md#deploy-flux)
