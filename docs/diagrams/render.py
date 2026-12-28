"""Architecture and deployment diagrams of this repo, rendered into docs/media/ by docs.yml.

    uv run --group docs python docs/diagrams/render.py      (needs Graphviz)

Nodes use the Resana product icons from the vendored design system and the Resana palette.
"""

from pathlib import Path

from diagrams import Cluster, Diagram, Edge
from diagrams.custom import Custom
from diagrams.k8s.clusterconfig import HPA
from diagrams.k8s.compute import Cronjob, Deployment, Job
from diagrams.k8s.network import Ingress, Netpol
from diagrams.k8s.podconfig import Secret
from diagrams.onprem.client import Users
from diagrams.onprem.database import Postgresql
from diagrams.onprem.inmemory import Redis
from diagrams.onprem.monitoring import Grafana, Prometheus
from diagrams.onprem.network import Envoy
from diagrams.onprem.queue import Kafka
from diagrams.onprem.security import Vault
from diagrams.programming.framework import FastAPI, NextJs
from diagrams.programming.language import Python

PRODUCT = "vaght"
TITLE = "Vaght"
ROOT = Path(__file__).resolve().parents[2]
MEDIA = ROOT / "docs" / "media"
BRAND = ROOT / "packages" / "ui" / "brand"
COPPER, RED, VIOLET, SKY = "#FF9A4D", "#FF5C47", "#8B5CF6", "#38BDF8"
INK, PAPER = "#0B1020", "#F6F4EF"
GRAPH = {
    "bgcolor": PAPER,
    "fontname": "Sora",
    "fontcolor": INK,
    "fontsize": "22",
    "pad": "0.5",
    "nodesep": "0.45",
    "ranksep": "0.8",
}
NODE = {"fontname": "Sora", "fontsize": "12", "fontcolor": INK}


def brand_icon(pid: str) -> str:
    product = BRAND / "products" / pid / f"{pid}-icon-512.png"
    return str(product if product.exists() else BRAND / "png" / "resana-icon-512.png")


def box(label: str, color: str) -> Cluster:
    attrs = {"bgcolor": "#FFFFFF", "pencolor": color, "penwidth": "2", "style": "rounded"}
    return Cluster(label, graph_attr=attrs | {"fontname": "Sora", "fontcolor": INK})


def line(color: str, label: str = "", style: str = "solid") -> Edge:
    return Edge(color=color, label=label, style=style, penwidth="2", fontname="Sora")


def architecture() -> None:
    with Diagram(
        f"{TITLE} — architecture",
        filename=str(MEDIA / "architecture"),
        show=False,
        direction="LR",
        graph_attr=GRAPH | {"splines": "spline"},
        node_attr=NODE,
        outformat="png",
    ):
        guests = Users("guests, candidates\nno account · phone or laptop")
        hosts = Users("hosts · recruiters\ncoordinators")
        agents = Users("agents\nJooya · Copilot")
        core = Custom(
            "Resana Core v2\nsign-in · Platform API\nMCP gateway · approvals\ncalendar · files · messages",
            brand_icon("resana"),
        )
        with box("apps", VIOLET):
            web = NextJs("vaght-web\nbooking pages · dashboard · ops\nvaght.resana.ai")
            api = FastAPI("vaght-api\nREST /v1 · MCP /mcp/\nslot engine · bookings · teams")
            sync = Python("vaght-sync\ncalendar busy · event writes")
            workers = Python("relay · consumer\n12 CronJobs")
        with box("state", SKY):
            db = Postgresql("PostgreSQL 18\nRLS · exclusion constraint\nbookings · busy cache")
            cache = Redis("Valkey\nslot cache · reservations\nrate limits")
        bus = Kafka("Kafka\nCloudEvents")
        guests >> line(COPPER, "SSR pages") >> web
        hosts >> line(COPPER) >> web
        web >> line(COPPER, "BFF · /v1/public") >> api
        web >> line(VIOLET, "Sign in with Resana", "dashed") >> core
        agents >> line(VIOLET) >> core
        core >> line(VIOLET, "exchanged token", "dashed") >> api
        api >> line(SKY) >> db
        api >> line(SKY) >> cache
        sync >> line(SKY) >> db
        workers >> line(SKY) >> db
        workers >> line(VIOLET, "outbox → vaght.*") >> bus
        bus >> line(VIOLET, "core.* events", "dashed") >> workers
        sync >> line(RED, "free/busy · events", "dashed") >> core
        api >> line(RED, "/platform/v1", "dashed") >> core


def deployment() -> None:
    with Diagram(
        f"{TITLE} on Kubernetes",
        filename=str(MEDIA / "deployment"),
        show=False,
        direction="TB",
        graph_attr=GRAPH | {"splines": "spline"},
        node_attr=NODE,
        outformat="png",
    ):
        gateway = Envoy("Envoy Gateway")
        core = Custom("Resana Core v2", brand_icon("resana"))
        bus = Kafka("Kafka")
        vault = Vault("Vault")
        with box(f"namespace: {PRODUCT}  ·  oci://ghcr.io/resana-ai/charts/{PRODUCT}", VIOLET):
            route = Ingress(f"HTTPRoute\n{PRODUCT}.resana.ai\n/ · /api")
            with box("web (Next.js) · HPA · canary", COPPER):
                web = Deployment(f"{PRODUCT}-web")
            with box("api (FastAPI) · HPA · canary", SKY):
                api = Deployment(f"{PRODUCT}-api")
            with box("workers · KEDA", VIOLET):
                sync = Deployment(f"{PRODUCT}-sync")
                relay = Deployment(f"{PRODUCT}-relay")
                consumer = Deployment(f"{PRODUCT}-consumer")
                keda = HPA("KEDA\nCPU · Kafka lag")
            with box("jobs", VIOLET):
                Cronjob("12 CronJobs\nAsia/Tehran")
                migrate = Job("migrations\nPreSync")
            with box("config & policy", RED):
                secret = Secret("ExternalSecret")
                Netpol("NetworkPolicy\ndefault deny")
            with box("state", SKY):
                db = Postgresql(f"{PRODUCT}-pg\nCloudNativePG + PgBouncer")
                cache = Redis("Valkey")
        prometheus = Prometheus("Prometheus\nSloth SLOs")
        grafana = Grafana("Grafana")
        gateway >> line(COPPER) >> route
        route >> line(COPPER, "/") >> web
        route >> line(SKY, "/api") >> api
        web >> line(COPPER) >> api
        keda >> line(VIOLET, style="dashed") >> [sync, consumer]
        api >> line(SKY) >> [db, cache]
        [sync, relay, consumer] >> line(SKY) >> db
        relay >> line(VIOLET, "outbox") >> bus
        bus >> line(VIOLET, "core.*", "dashed") >> consumer
        api >> line(VIOLET, "/platform/v1 · /mcp", "dashed") >> core
        vault >> line(RED, "ESO") >> secret
        migrate >> line(SKY, style="dashed") >> db
        api >> line(COPPER, "/metrics", "dashed") >> prometheus >> line(COPPER) >> grafana


if __name__ == "__main__":
    MEDIA.mkdir(parents=True, exist_ok=True)
    architecture()
    deployment()
