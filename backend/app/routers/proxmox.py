"""Proxmox VE node supervision, cluster discovery & VM/LXC power control endpoints."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.config import get_settings
from app.services.pve_client import ProxmoxClient, RrdTimeframe


class SnapshotCreateRequest(BaseModel):
    """Payload for creating a guest snapshot."""

    name: str = Field(min_length=2, max_length=40)
    description: str = Field(default="", max_length=500)
    vmstate: bool = False

router = APIRouter(prefix="/api/pve", tags=["proxmox"])


@router.get("/nodes")
async def list_pve_nodes(request: Request) -> dict:
    """List all Proxmox VE cluster nodes with live status, CPU, RAM and uptime."""
    client = ProxmoxClient(request.app.state.pve_http)
    nodes = await client.list_nodes()
    return {
        "nodes": nodes,
        "default_node": get_settings().pve_node,
    }


@router.get("/overview")
async def get_pve_overview(
    request: Request,
    node: str | None = Query(
        default=None,
        description="Target Proxmox node name, or '*' / 'all' for multi-node cluster aggregation.",
    ),
) -> dict:
    """Return real-time Proxmox node/cluster metrics, storages, and VM/LXC list."""
    client = ProxmoxClient(request.app.state.pve_http)
    return await client.get_overview(node=node)


@router.get("/rrd")
async def get_pve_rrd(
    request: Request,
    node: str | None = Query(default=None, description="Node name, or '*' / 'all' to merge online nodes."),
    timeframe: RrdTimeframe = Query(default="day"),
) -> dict:
    """Return CPU, RAM and network history (Proxmox RRD) for a node or the whole cluster."""
    client = ProxmoxClient(request.app.state.pve_http)
    try:
        return await client.get_node_rrd(node=node, timeframe=timeframe)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{vm_type}/{vmid}/detail")
async def get_guest_detail(
    request: Request,
    vm_type: Literal["lxc", "qemu"],
    vmid: int,
    node: str | None = Query(default=None, description="Node hosting the guest."),
    timeframe: RrdTimeframe = Query(default="day"),
) -> dict:
    """Return the full guest sheet: status, config summary, RRD history, snapshots, backups and tasks."""
    client = ProxmoxClient(request.app.state.pve_http)
    try:
        return await client.get_guest_detail(vm_type, vmid, node=node, timeframe=timeframe)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


# Must be declared before the generic `/{vm_type}/{vmid}/{action}` route, which would
# otherwise capture `snapshots` as an action and answer 422.
@router.post("/{vm_type}/{vmid}/snapshots")
async def create_guest_snapshot(
    request: Request,
    vm_type: Literal["lxc", "qemu"],
    vmid: int,
    body: SnapshotCreateRequest,
    node: str | None = Query(default=None),
) -> dict:
    """Create a snapshot of a container or VM."""
    client = ProxmoxClient(request.app.state.pve_http)
    try:
        return await client.create_snapshot(
            vm_type, vmid, body.name, description=body.description, vmstate=body.vmstate, node=node
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/{vm_type}/{vmid}/snapshots/{snapname}/rollback")
async def rollback_guest_snapshot(
    request: Request,
    vm_type: Literal["lxc", "qemu"],
    vmid: int,
    snapname: str,
    node: str | None = Query(default=None),
) -> dict:
    """Roll a container or VM back to an existing snapshot."""
    client = ProxmoxClient(request.app.state.pve_http)
    try:
        return await client.rollback_snapshot(vm_type, vmid, snapname, node=node)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/{vm_type}/{vmid}/{action}")
async def control_vm_or_lxc(
    request: Request,
    vm_type: Literal["lxc", "qemu"],
    vmid: int,
    action: Literal["start", "stop", "reboot", "shutdown"],
    node: str | None = Query(
        default=None,
        description="Optional target Proxmox node name hosting the VM or container.",
    ),
) -> dict:
    """Execute power action (start/stop/reboot/shutdown) on a container or VM."""
    client = ProxmoxClient(request.app.state.pve_http)
    try:
        return await client.execute_action(vm_type, vmid, action, node=node)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
